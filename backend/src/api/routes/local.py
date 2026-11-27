"""Routes that exist only on a local instance.

PUT /api/local/upload/{token}  receives a zip the console would send straight
                               to S3 on AWS, and stores it in local storage.
GET /api/local/status          what this instance is running on, for the
                               Settings page.
"""

from __future__ import annotations

import os

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ...core.config import get_config
from ...local import (
    aws_client,
    data_dir,
    embedding_provider,
    is_local,
    llm_provider,
    secret_masking_enabled,
)
from ...local import model_settings
from ..auth import require_current_user

router = APIRouter()


@router.put("/upload/{token}")
async def upload(token: str, request: Request) -> dict:
    if not is_local():
        raise HTTPException(status_code=404, detail="Not found")
    require_current_user(request)
    s3 = aws_client("s3")
    target = s3.redeem_upload_token(token)
    if target is None:
        raise HTTPException(status_code=403, detail="Upload link is invalid or has expired.")
    bucket, key = target
    limit = int(get_config("storage.s3.max_upload_size_mb", 500)) * 1024 * 1024
    path = s3._path(bucket, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.upload.tmp")
    size = 0
    try:
        with open(tmp, "wb") as handle:
            async for chunk in request.stream():
                size += len(chunk)
                if size > limit:
                    raise HTTPException(status_code=413, detail="Upload is larger than the limit.")
                handle.write(chunk)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return {"stored": True, "bytes": size}


class ModelSettingsRequest(BaseModel):
    provider: str = Field(..., description="demo, anthropic or openai")
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = Field(default=None, description="Omit to keep the stored key")
    embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_base_url: str | None = None
    embedding_api_key: str | None = None


def _local_only() -> None:
    if not is_local():
        raise HTTPException(status_code=404, detail="Not found")


@router.get("/model-settings")
async def read_model_settings(request: Request) -> dict:
    _local_only()
    require_current_user(request)
    return model_settings.status()


@router.put("/model-settings")
async def write_model_settings(body: ModelSettingsRequest, request: Request) -> dict:
    _local_only()
    require_current_user(request)
    try:
        return model_settings.save(body.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/model-settings")
async def clear_model_settings(request: Request) -> dict:
    _local_only()
    require_current_user(request)
    return model_settings.clear()


@router.post("/model-settings/test")
async def test_model_settings(request: Request) -> dict:
    _local_only()
    require_current_user(request)
    import asyncio

    return await asyncio.to_thread(model_settings.test_connection)


@router.get("/status")
async def status(request: Request) -> dict:
    require_current_user(request)
    if not is_local():
        return {"local": False}
    storage = get_config("storage", {})
    vectors = storage.get("s3_vectors", {})
    try:
        vector_count = aws_client("s3vectors").count(
            vectors.get("bucket_name"), vectors.get("index_name")
        )
    except Exception:
        vector_count = None
    from ...local.claude_code import available as claude_code_available

    provider = llm_provider()
    base = (os.environ.get("CODEKB_LLM_BASE_URL") or "").strip()
    return {
        "local": True,
        "data_dir": str(data_dir()),
        "llm_provider": provider,
        "chat_via": "claude-code" if provider == "demo" and claude_code_available() else provider,
        "llm_endpoint": base or ("api.anthropic.com" if provider == "anthropic" else None),
        "llm_key_set": bool(
            os.environ.get("CODEKB_LLM_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
        ),
        "embedding_provider": embedding_provider(),
        "embedding_model": os.environ.get("CODEKB_EMBEDDING_MODEL") or None,
        "secret_masking": secret_masking_enabled(),
        "vector_count": vector_count,
    }
