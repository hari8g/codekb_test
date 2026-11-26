"""Embeddings for a local instance.

``openai``  : any OpenAI-compatible /embeddings endpoint, such as a LiteLLM proxy.
``lexical`` : built in, no network. Hashes words and word pairs into a fixed-size
              vector. It matches on shared vocabulary, not on meaning, so it is
              for trying the app out, not for judging search quality.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
from typing import Any

import httpx

from . import embedding_provider

_WORD = re.compile(r"[A-Za-z][a-z]+|[A-Z]+(?![a-z])|[0-9]+")
_STOP = frozenset(
    "a an and are as at be by for from has in is it its of on or that the this to was "
    "were will with which who what when where how does do we our you your can".split()
)


def _stem(word: str) -> str:
    for suffix in ("ations", "ation", "ments", "ment", "ings", "ing", "ies", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def tokenize(text: str) -> list[str]:
    return [_stem(w.lower()) for w in _WORD.findall(text) if w.lower() not in _STOP]


def lexical_embedding(text: str, dimensions: int = 1024) -> list[float]:
    tokens = tokenize(text)
    counts: dict[str, float] = {}
    for token in tokens:
        counts[token] = counts.get(token, 0.0) + 1.0
    for first, second in zip(tokens, tokens[1:]):
        pair = f"{first}_{second}"
        counts[pair] = counts.get(pair, 0.0) + 0.5
    vector = [0.0] * dimensions
    for feature, count in counts.items():
        digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
        slot = int.from_bytes(digest[:4], "big") % dimensions
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[slot] += sign * (1.0 + math.log(count))
    norm = math.sqrt(sum(v * v for v in vector))
    if norm:
        vector = [v / norm for v in vector]
    return vector


def embed(text: str, dimensions: int = 1024) -> dict[str, Any]:
    """Return a Titan-shaped result: {"embedding": [...], "inputTextTokenCount": n}."""
    provider = embedding_provider()
    if provider == "lexical":
        return {
            "embedding": lexical_embedding(text, dimensions),
            "inputTextTokenCount": max(1, len(text) // 4),
        }
    if provider != "openai":
        raise ValueError(
            f"Unknown CODEKB_EMBEDDING_PROVIDER '{provider}'. Use 'openai' or 'lexical'."
        )

    base = (
        os.environ.get("CODEKB_EMBEDDING_BASE_URL") or os.environ.get("CODEKB_LLM_BASE_URL") or ""
    ).rstrip("/")
    model = (os.environ.get("CODEKB_EMBEDDING_MODEL") or "").strip()
    key = os.environ.get("CODEKB_EMBEDDING_API_KEY") or os.environ.get("CODEKB_LLM_API_KEY") or ""
    if not base or not model:
        raise ValueError(
            "Gateway embeddings need CODEKB_EMBEDDING_MODEL and a base URL "
            "(CODEKB_EMBEDDING_BASE_URL or CODEKB_LLM_BASE_URL)."
        )
    payload: dict[str, Any] = {"model": model, "input": text}
    wanted = (os.environ.get("CODEKB_EMBEDDING_DIMENSIONS") or "").strip()
    if wanted:
        payload["dimensions"] = int(wanted)
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    response = httpx.post(f"{base}/embeddings", json=payload, headers=headers, timeout=120)
    response.raise_for_status()
    body = response.json()
    return {
        "embedding": body["data"][0]["embedding"],
        "inputTextTokenCount": (body.get("usage") or {}).get("prompt_tokens", 0),
    }
