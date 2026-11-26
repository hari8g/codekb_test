"""Stand-in for the bedrock-runtime client.

Upstream sends two kinds of InvokeModel request:

* text generation, as an Anthropic Messages body, and
* embeddings, as a Titan body ({"inputText": ..., "dimensions": ...}).

This client accepts both and answers in the same shapes, but reaches the model
through the provider chosen with CODEKB_LLM_PROVIDER:

    anthropic  the Anthropic API with CODEKB_LLM_API_KEY
    openai     any OpenAI-compatible endpoint (a LiteLLM proxy, for example)
               at CODEKB_LLM_BASE_URL
    demo       no network; literal descriptions for trying the app
"""

from __future__ import annotations

import io
import json
import logging
import os
import time
from typing import Any

import httpx

from . import llm_provider, secret_masking_enabled
from .embeddings import embed
from .errors import client_error
from .masking import mask_secrets

logger = logging.getLogger(__name__)

_ANTHROPIC_URL = "https://api.anthropic.com"
_ANTHROPIC_VERSION = "2023-06-01"
_RETRY_STATUS = {429, 500, 502, 503, 504, 529}


def _response(payload: dict) -> dict:
    return {"body": io.BytesIO(json.dumps(payload).encode("utf-8")), "contentType": "application/json"}


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        if isinstance(block, dict) and block.get("type", "text") == "text":
            parts.append(block.get("text", ""))
    return "\n".join(parts)


def _mask_messages(messages: list[dict]) -> tuple[list[dict], int]:
    if not secret_masking_enabled():
        return messages, 0
    masked, total = [], 0
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            text, count = mask_secrets(content)
            masked.append({**message, "content": text})
            total += count
        elif isinstance(content, list):
            blocks = []
            for block in content:
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    text, count = mask_secrets(block["text"])
                    blocks.append({**block, "text": text})
                    total += count
                else:
                    blocks.append(block)
            masked.append({**message, "content": blocks})
        else:
            masked.append(message)
    return masked, total


class LocalModelRuntime:
    """Implements ``invoke_model`` for text generation and embeddings."""

    def __init__(self) -> None:
        self._http = httpx.Client(timeout=self._timeout())

    @staticmethod
    def _timeout() -> httpx.Timeout:
        read = float(os.environ.get("CODEKB_BEDROCK_READ_TIMEOUT") or 1800)
        return httpx.Timeout(connect=20.0, read=read, write=120.0, pool=120.0)

    def invoke_model(self, modelId: str, body: Any, **kwargs: Any) -> dict:
        request = json.loads(body) if isinstance(body, (str, bytes, bytearray)) else dict(body)
        if "inputText" in request:
            return _response(embed(request["inputText"], int(request.get("dimensions") or 1024)))
        return _response(self._generate(modelId, request))

    # ── text generation ─────────────────────────────────────────────────

    def _generate(self, model_id: str, request: dict) -> dict:
        provider = llm_provider()
        messages, masked = _mask_messages(request.get("messages") or [])
        if masked:
            logger.info(f"Masked {masked} secret-like value(s) before sending to the model")
        request = {**request, "messages": messages}

        if provider == "demo":
            from .demo import answer

            prompt = "\n".join(_text_of(m.get("content")) for m in messages)
            return {
                "content": [{"type": "text", "text": answer(prompt)}],
                "model": "demo-model",
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 0, "output_tokens": 0},
            }
        if provider == "anthropic":
            return self._anthropic(model_id, request)
        if provider == "openai":
            return self._openai(model_id, request)
        raise client_error(
            "ValidationException",
            f"Unknown CODEKB_LLM_PROVIDER '{provider}'. Use anthropic, openai or demo.",
            "InvokeModel",
        )

    def _post(self, url: str, headers: dict, payload: dict) -> dict:
        last: Exception | None = None
        for attempt in range(3):
            try:
                response = self._http.post(url, headers=headers, json=payload)
            except httpx.HTTPError as e:
                last = e
                time.sleep(2 * (attempt + 1))
                continue
            if response.status_code in _RETRY_STATUS and attempt < 2:
                time.sleep(3 * (attempt + 1))
                continue
            if response.status_code >= 400:
                try:
                    detail = response.json()
                    message = (
                        (detail.get("error") or {}).get("message")
                        if isinstance(detail.get("error"), dict)
                        else None
                    ) or json.dumps(detail)[:800]
                except ValueError:
                    message = response.text[:800]
                if response.status_code == 429:
                    code = "ThrottlingException"
                elif response.status_code in (401, 403):
                    code = "AccessDeniedException"
                elif response.status_code < 500:
                    code = "ValidationException"
                else:
                    code = "ServiceUnavailableException"
                raise client_error(code, message, "InvokeModel", response.status_code)
            return response.json()
        raise client_error(
            "ServiceUnavailableException",
            f"Could not reach the model endpoint: {last}",
            "InvokeModel",
            503,
        )

    def _anthropic(self, model_id: str, request: dict) -> dict:
        key = os.environ.get("CODEKB_LLM_API_KEY") or os.environ.get("ANTHROPIC_API_KEY") or ""
        if not key:
            raise client_error(
                "AccessDeniedException",
                "CODEKB_LLM_API_KEY is not set (needed for CODEKB_LLM_PROVIDER=anthropic).",
                "InvokeModel",
                401,
            )
        base = (os.environ.get("CODEKB_LLM_BASE_URL") or _ANTHROPIC_URL).rstrip("/")
        payload = {k: v for k, v in request.items() if k != "anthropic_version"}
        payload["model"] = model_id
        headers = {
            "x-api-key": key,
            "anthropic-version": _ANTHROPIC_VERSION,
            "content-type": "application/json",
        }
        return self._post(f"{base}/v1/messages", headers, payload)

    def _openai(self, model_id: str, request: dict) -> dict:
        base = (os.environ.get("CODEKB_LLM_BASE_URL") or "").rstrip("/")
        if not base:
            raise client_error(
                "ValidationException",
                "CODEKB_LLM_BASE_URL is not set (needed for CODEKB_LLM_PROVIDER=openai), "
                "for example http://localhost:4000/v1 for a LiteLLM proxy.",
                "InvokeModel",
            )
        key = os.environ.get("CODEKB_LLM_API_KEY") or ""
        messages = []
        if request.get("system"):
            messages.append({"role": "system", "content": _text_of(request["system"])})
        for message in request.get("messages") or []:
            messages.append({"role": message["role"], "content": _text_of(message.get("content"))})
        payload: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "max_tokens": request.get("max_tokens"),
        }
        effort = (request.get("output_config") or {}).get("effort")
        if effort in ("low", "medium", "high"):
            payload["reasoning_effort"] = effort
        headers = {"content-type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        body = self._post(f"{base}/chat/completions", headers, payload)
        choice = (body.get("choices") or [{}])[0]
        usage = body.get("usage") or {}
        text = (choice.get("message") or {}).get("content") or ""
        result: dict[str, Any] = {
            "model": body.get("model", model_id),
            "stop_reason": "max_tokens" if choice.get("finish_reason") == "length" else "end_turn",
            "usage": {
                "input_tokens": usage.get("prompt_tokens", 0),
                "output_tokens": usage.get("completion_tokens", 0),
            },
            "content": [{"type": "text", "text": text}] if text else [],
        }
        return result
