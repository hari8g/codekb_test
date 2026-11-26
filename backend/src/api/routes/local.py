"""Routes that exist only on a local instance.

PUT /api/local/upload/{token}  receives a zip the console would send straight
                               to S3 on AWS, and stores it in local storage.
GET /api/local/status          what this instance is running on, for the
                               Settings page.
"""

from __future__ import annotations

import os

from fastapi import APIRouter, HTTPException, Request

from ...core.config import get_config
from ...local import (
    aws_client,
    data_dir,
    embedding_provider,
    is_local,
    llm_provider,
    secret_masking_enabled,
)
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
    provider = llm_provider()
    base = (os.environ.get("CODEKB_LLM_BASE_URL") or "").strip()
    return {
        "local": True,
        "data_dir": str(data_dir()),
        "llm_provider": provider,
        "llm_endpoint": base or ("api.anthropic.com" if provider == "anthropic" else None),
        "llm_key_set": bool(
            os.environ.get("CODEKB_LLM_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
        ),
        "embedding_provider": embedding_provider(),
        "embedding_model": os.environ.get("CODEKB_EMBEDDING_MODEL") or None,
        "secret_masking": secret_masking_enabled(),
        "vector_count": vector_count,
    }
