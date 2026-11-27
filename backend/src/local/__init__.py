"""Local-only backends for CodeKB.

This package lets CodeKB run on one machine with no AWS account. It stands in
for the four AWS services the upstream code talks to:

    S3            -> files under the data directory           (s3.py)
    S3 Vectors    -> a SQLite file with brute-force cosine     (vectors.py)
    KMS           -> a master key file on disk                 (kms.py)
    Bedrock       -> a cloud model reached with an API key or
                     an OpenAI-compatible gateway such as a
                     LiteLLM proxy, or a built-in demo model   (runtime.py)

Each stand-in exposes the same method names and response shapes as the boto3
client it replaces, so the rest of CodeKB is unchanged. ``aws_client`` is the
single switch: call sites ask it for a client and get either the local stand-in
or the real boto3 client (when CODEKB_LOCAL_MODE=false).
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

_TRUE = {"1", "true", "yes", "on"}
_lock = threading.Lock()
_clients: dict[str, Any] = {}


def _flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in _TRUE


def is_local() -> bool:
    """True unless CODEKB_LOCAL_MODE is explicitly switched off."""
    return _flag("CODEKB_LOCAL_MODE", True)


def data_dir() -> Path:
    """Root folder for everything the local instance stores."""
    root = Path(os.environ.get("CODEKB_DATA_DIR") or (Path.home() / ".codekb-local")).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    return root


def llm_provider() -> str:
    """anthropic | openai | demo. ``openai`` means any OpenAI-compatible endpoint."""
    value = (os.environ.get("CODEKB_LLM_PROVIDER") or "demo").strip().lower()
    aliases = {"litellm": "openai", "openai_compatible": "openai", "gateway": "openai"}
    return aliases.get(value, value)


def embedding_provider() -> str:
    """openai | lexical. Defaults to the gateway when the LLM uses one, else lexical."""
    value = (os.environ.get("CODEKB_EMBEDDING_PROVIDER") or "").strip().lower()
    if value in {"litellm", "openai_compatible", "gateway"}:
        return "openai"
    if value:
        return value
    return "openai" if llm_provider() == "openai" else "lexical"


def secret_masking_enabled() -> bool:
    return _flag("CODEKB_LOCAL_SECRET_MASKING", True)


# Environment defaults that make upstream configuration validation pass on a
# laptop. Applied with setdefault, so anything the user sets wins.
_LOCAL_ENV_DEFAULTS = {
    "CODEKB_AWS_ACCOUNT_ID": "000000000000",
    "CODEKB_STORAGE_BACKEND": "s3_vectors",
    "CODEKB_S3_BUCKET": "local-knowledgebase",
    "CODEKB_S3_REGION": "local",
    "CODEKB_S3_VECTORS_BUCKET": "local-vectors",
    "CODEKB_S3_VECTORS_INDEX": "codekb-index",
    "CODEKB_S3_VECTORS_REGION": "local",
    "CODEKB_BEDROCK_REGION": "local",
    "CODEKB_BEDROCK_GUARDRAIL_ENABLED": "false",
    "CODEKB_REQUIRE_AUTHENTICATION": "false",
    "CODEKB_REQUIRE_AUTHORIZATION": "false",
    "CODEKB_GIT_CREDENTIALS_KMS_KEY_ARN": "local-master-key",
    "CODEKB_ALLOWED_GIT_HOSTS": "github.com,gitlab.com,bitbucket.org",
    "CODEKB_BEDROCK_MAX_TOKENS": "32000",
    "CODEKB_SUMMARIZATION_CONCURRENCY": "4",
    "OTEL_LOGS_EXPORTER": "none",
    "OTEL_SDK_DISABLED": "true",
}


def apply_local_env_defaults(include_saved: bool = True) -> None:
    """Fill in the settings a local instance needs. Call before config loads.

    Settings saved from the console's Settings page are applied first and
    override .env; everything else is filled in only where nothing is set.
    """
    if not is_local():
        return
    if include_saved:
        try:
            from .model_settings import apply_saved

            apply_saved()
        except Exception as e:  # a bad settings file must not stop the app starting
            import logging

            logging.getLogger(__name__).warning(f"Saved model settings ignored: {e}")
    for key, value in _LOCAL_ENV_DEFAULTS.items():
        os.environ.setdefault(key, value)
    # One friendly name for the model: CODEKB_LLM_MODEL feeds the upstream setting.
    model = (os.environ.get("CODEKB_LLM_MODEL") or "").strip()
    if model:
        os.environ.setdefault("CODEKB_BEDROCK_MODEL_ID", model)
    elif llm_provider() == "demo":
        os.environ.setdefault("CODEKB_BEDROCK_MODEL_ID", "demo-model")
    elif llm_provider() == "anthropic":
        os.environ.setdefault("CODEKB_BEDROCK_MODEL_ID", "claude-sonnet-5-5")
    # The model can be changed from the console while the app runs, so a check
    # made once at startup would mislead. Settings has a "Test connection" button.
    os.environ.setdefault("CODEKB_LLM_STARTUP_CHECK", "false")


def aws_client(service: str, **kwargs: Any) -> Any:
    """Return the client for ``service``: a local stand-in, or boto3 when not local."""
    if not is_local():
        import boto3

        return boto3.client(service, **kwargs)

    with _lock:
        client = _clients.get(service)
        if client is None:
            if service == "s3":
                from .s3 import LocalS3

                client = LocalS3(data_dir() / "storage")
            elif service == "s3vectors":
                from .vectors import LocalVectors

                client = LocalVectors(data_dir() / "vectors")
            elif service == "kms":
                from .kms import LocalKMS

                client = LocalKMS(data_dir() / "secrets")
            elif service == "bedrock-runtime":
                from .runtime import LocalModelRuntime

                client = LocalModelRuntime()
            else:
                raise ValueError(f"No local stand-in for AWS service '{service}'")
            _clients[service] = client
        return client


def reset_clients() -> None:
    """Drop cached stand-ins (tests, or after changing the data directory)."""
    with _lock:
        _clients.clear()
