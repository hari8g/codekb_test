"""AI model settings saved from the console.

The Settings page can choose the model provider and store an API key, so a
laptop user does not have to edit .env and restart. Saved settings live in
``<data dir>/settings/model.json``. API keys are never stored in the clear:
each is sealed with a data key wrapped by the local master key (the same
envelope the saved Git tokens use), and no endpoint ever returns a key.

Saved settings override .env. Clearing them returns to whatever .env and the
shell provided when the app started.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import secrets
import threading
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import aws_client, data_dir

logger = logging.getLogger(__name__)

PROVIDERS = ("demo", "anthropic", "openai")
EMBEDDING_PROVIDERS = ("lexical", "openai")
DEFAULT_MODELS = {"anthropic": "claude-sonnet-5-5", "demo": "demo-model"}

# Saved field -> environment variable the rest of the app reads.
_ENV = {
    "provider": "CODEKB_LLM_PROVIDER",
    "model": "CODEKB_LLM_MODEL",
    "base_url": "CODEKB_LLM_BASE_URL",
    "embedding_provider": "CODEKB_EMBEDDING_PROVIDER",
    "embedding_model": "CODEKB_EMBEDDING_MODEL",
    "embedding_base_url": "CODEKB_EMBEDDING_BASE_URL",
}
_SECRET_ENV = {"api_key": "CODEKB_LLM_API_KEY", "embedding_api_key": "CODEKB_EMBEDDING_API_KEY"}
_MANAGED = (*_ENV.values(), *_SECRET_ENV.values(), "CODEKB_BEDROCK_MODEL_ID")

_lock = threading.Lock()
_baseline: dict[str, str | None] | None = None  # environment before saved settings applied


def _path() -> Path:
    folder = data_dir() / "settings"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "model.json"


def _context(name: str) -> dict[str, str]:
    return {"purpose": "model-settings", "field": name}


def _seal(name: str, value: str) -> dict[str, str]:
    kms = aws_client("kms")
    key = kms.generate_data_key(KeyId="local-master-key", KeySpec="AES_256", EncryptionContext=_context(name))
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(key["Plaintext"]).encrypt(nonce, value.encode("utf-8"), name.encode())
    return {
        "wrapped_key": base64.b64encode(key["CiphertextBlob"]).decode(),
        "nonce": base64.b64encode(nonce).decode(),
        "ciphertext": base64.b64encode(ciphertext).decode(),
        "hint": value[-4:] if len(value) >= 12 else "",
    }


def _unseal(name: str, entry: dict[str, str]) -> str | None:
    try:
        kms = aws_client("kms")
        key = kms.decrypt(
            CiphertextBlob=base64.b64decode(entry["wrapped_key"]), EncryptionContext=_context(name)
        )["Plaintext"]
        return AESGCM(key).decrypt(
            base64.b64decode(entry["nonce"]), base64.b64decode(entry["ciphertext"]), name.encode()
        ).decode("utf-8")
    except Exception as e:  # unreadable key (wrong master key, damaged file): treat as not set
        logger.warning(f"Saved {name} could not be read and will be ignored: {type(e).__name__}")
        return None


def _read() -> dict[str, Any]:
    try:
        return json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}


def _write(saved: dict[str, Any]) -> None:
    path = _path()
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(saved, handle, indent=1)
    os.replace(tmp, path)


def _remember_baseline() -> None:
    global _baseline
    if _baseline is None:
        _baseline = {name: os.environ.get(name) for name in _MANAGED}


def _restore_baseline() -> None:
    for name, value in (_baseline or {}).items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def apply_saved() -> bool:
    """Put saved settings into the environment. Returns True when any were applied."""
    with _lock:
        _remember_baseline()
        saved = _read()
        if not saved:
            return False
        _restore_baseline()
        for field, env in _ENV.items():
            value = (saved.get(field) or "").strip()
            if value:
                os.environ[env] = value
            elif field in saved:
                os.environ.pop(env, None)
        for field, env in _SECRET_ENV.items():
            entry = saved.get(field)
            if entry:
                secret = _unseal(field, entry)
                if secret:
                    os.environ[env] = secret
        provider = (saved.get("provider") or "").strip().lower()
        model = (saved.get("model") or "").strip() or DEFAULT_MODELS.get(provider, "")
        if model:
            os.environ["CODEKB_LLM_MODEL"] = model
            os.environ["CODEKB_BEDROCK_MODEL_ID"] = model
        return True


def _refresh_live_config() -> None:
    """Make the already-loaded configuration follow the environment."""
    from ..core.config import get_config_manager

    manager = get_config_manager()
    model = os.environ.get("CODEKB_BEDROCK_MODEL_ID") or os.environ.get("CODEKB_LLM_MODEL")
    if model:
        manager._set_nested_value(manager._config, "llm.defaults.model_id", model)


def status() -> dict[str, Any]:
    """What is in effect now. Never includes a key, only whether one is set."""
    from . import embedding_provider, llm_provider
    from .claude_code import available as claude_code_available

    saved = _read()
    provider = llm_provider()
    chat_via = "claude-code" if provider == "demo" and claude_code_available() else provider
    key_entry = saved.get("api_key") or {}
    embedding_key_entry = saved.get("embedding_api_key") or {}
    return {
        "source": "saved in the console" if saved else ".env file or defaults",
        "saved": bool(saved),
        "provider": provider,
        "chat_via": chat_via,
        "model": os.environ.get("CODEKB_BEDROCK_MODEL_ID") or os.environ.get("CODEKB_LLM_MODEL") or "",
        "base_url": os.environ.get("CODEKB_LLM_BASE_URL") or "",
        "api_key_set": bool(os.environ.get("CODEKB_LLM_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")),
        "api_key_hint": key_entry.get("hint", "") if saved else "",
        "embedding_provider": embedding_provider(),
        "embedding_model": os.environ.get("CODEKB_EMBEDDING_MODEL") or "",
        "embedding_base_url": os.environ.get("CODEKB_EMBEDDING_BASE_URL") or "",
        "embedding_api_key_set": bool(os.environ.get("CODEKB_EMBEDDING_API_KEY")),
        "embedding_api_key_hint": embedding_key_entry.get("hint", "") if saved else "",
        "default_models": DEFAULT_MODELS,
    }


def save(update: dict[str, Any]) -> dict[str, Any]:
    """Validate and store settings from the console, then apply them at once.

    ``api_key`` and ``embedding_api_key``: a non-empty value replaces the stored
    key, None or a missing field keeps it, and an empty string removes it.
    """
    provider = str(update.get("provider") or "").strip().lower()
    if provider not in PROVIDERS:
        raise ValueError(f"Provider must be one of: {', '.join(PROVIDERS)}.")
    embedding = str(update.get("embedding_provider") or "").strip().lower() or (
        "openai" if provider == "openai" else "lexical"
    )
    if embedding not in EMBEDDING_PROVIDERS:
        raise ValueError(f"Embeddings must be one of: {', '.join(EMBEDDING_PROVIDERS)}.")

    def text(name: str) -> str:
        return str(update.get(name) or "").strip()

    base_url = text("base_url")
    embedding_base_url = text("embedding_base_url")
    for url in (base_url, embedding_base_url):
        if url and not url.lower().startswith(("http://", "https://")):
            raise ValueError("Endpoint addresses must start with http:// or https://.")
    if provider == "openai" and not base_url:
        raise ValueError("A gateway needs its address, for example http://localhost:4000/v1.")
    model = text("model") or DEFAULT_MODELS.get(provider, "")
    if provider == "openai" and not model:
        raise ValueError("Enter the model name as your gateway knows it.")
    if embedding == "openai" and not text("embedding_model"):
        raise ValueError("Gateway embeddings need an embeddings model name.")
    if embedding == "openai" and not (embedding_base_url or base_url):
        raise ValueError("Gateway embeddings need an address: set the embeddings address or the gateway address.")

    with _lock:
        _remember_baseline()
        saved = _read()
        new: dict[str, Any] = {
            "provider": provider,
            "model": model,
            "base_url": base_url,
            "embedding_provider": embedding,
            "embedding_model": text("embedding_model"),
            "embedding_base_url": embedding_base_url,
        }
        for field in _SECRET_ENV:
            value = update.get(field)
            if value is None:
                if saved.get(field):
                    new[field] = saved[field]
            elif str(value).strip():
                new[field] = _seal(field, str(value).strip())
        if provider == "anthropic" and not new.get("api_key") and not (
            (_baseline or {}).get("CODEKB_LLM_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
        ):
            raise ValueError("Enter an Anthropic API key.")
        _write(new)
    apply_saved()
    _refresh_live_config()
    return status()


def clear() -> dict[str, Any]:
    """Forget saved settings and return to what .env provided at startup."""
    with _lock:
        _remember_baseline()
        try:
            _path().unlink()
        except FileNotFoundError:
            pass
        _restore_baseline()
        from . import apply_local_env_defaults

        apply_local_env_defaults(include_saved=False)
    _refresh_live_config()
    return status()


def test_connection() -> dict[str, Any]:
    """Send one very small request with the settings now in effect."""
    from . import llm_provider

    provider = llm_provider()
    model = os.environ.get("CODEKB_BEDROCK_MODEL_ID") or ""
    if provider == "demo":
        return {"ok": True, "message": "Demo mode needs no connection. Choose a provider to use a real model."}
    try:
        client = aws_client("bedrock-runtime")
        response = client.invoke_model(
            modelId=model,
            body=json.dumps(
                {
                    "anthropic_version": "bedrock-2023-05-31",
                    "max_tokens": 16,
                    "messages": [{"role": "user", "content": "Reply with the single word: ready"}],
                }
            ),
        )
        body = json.loads(response["body"].read())
        reply = next((b.get("text", "") for b in body.get("content", []) if b.get("type") == "text"), "")
        return {"ok": True, "message": f"Connected. {model} replied: {reply.strip()[:60] or '(empty reply)'}"}
    except Exception as e:
        detail = getattr(e, "response", {}).get("Error", {}).get("Message") if hasattr(e, "response") else None
        return {"ok": False, "message": (detail or str(e))[:400]}
