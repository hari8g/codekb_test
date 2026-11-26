"""Build the agent-library model for chat and overview generation.

Upstream constructs a Bedrock model directly. This picks the model class that
matches CODEKB_LLM_PROVIDER, from the same resolved settings.
"""

from __future__ import annotations

import os
from typing import Any

from . import is_local, llm_provider


def make_agent_model(settings: Any, bedrock_kwargs: dict[str, Any]) -> Any:
    """Return a model for ``settings``.

    ``bedrock_kwargs`` is what upstream would pass to its Bedrock model class
    (model id, max tokens, extra request fields, guardrail). It is used as is
    when local mode is off.
    """
    if not is_local():
        from strands.models.bedrock import BedrockModel

        return BedrockModel(**bedrock_kwargs)

    provider = llm_provider()
    max_tokens = int(bedrock_kwargs.get("max_tokens") or settings.max_tokens or 16000)
    extra = dict(bedrock_kwargs.get("additional_request_fields") or {})

    if provider == "demo":
        from .demo import DemoModel

        return DemoModel(model_id=settings.model_id)

    if provider == "anthropic":
        from strands.models.anthropic import AnthropicModel

        client_args: dict[str, Any] = {
            "api_key": os.environ.get("CODEKB_LLM_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
        }
        base = (os.environ.get("CODEKB_LLM_BASE_URL") or "").strip()
        if base:
            client_args["base_url"] = base
        return AnthropicModel(
            client_args=client_args,
            model_id=settings.model_id,
            max_tokens=max_tokens,
            params=extra or None,
        )

    if provider == "openai":
        from strands.models.openai import OpenAIModel

        params: dict[str, Any] = {"max_tokens": max_tokens}
        effort = (extra.get("output_config") or {}).get("effort")
        if effort in ("low", "medium", "high"):
            params["reasoning_effort"] = effort
        return OpenAIModel(
            client_args={
                "api_key": os.environ.get("CODEKB_LLM_API_KEY") or "not-needed",
                "base_url": (os.environ.get("CODEKB_LLM_BASE_URL") or "").rstrip("/"),
            },
            model_id=settings.model_id,
            params=params,
        )

    raise ValueError(f"Unknown CODEKB_LLM_PROVIDER '{provider}'. Use anthropic, openai or demo.")
