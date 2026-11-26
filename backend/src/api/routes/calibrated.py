"""Calibrated decision layer API.

GET  /api/calibrated/mode                      current mode
PUT  /api/calibrated/mode                      set off | observe | on
GET  /api/calibrated/{space}/summary           counts and status
GET  /api/calibrated/{space}/relevance         per function: fixed score vs probability
GET  /api/calibrated/{space}/edges             probable and doubtful call edges
GET  /api/calibrated/{space}/search?q=         one query, fixed vs calibrated order
POST /api/calibrated/{space}/calibrate         replay Git history (background)
GET  /api/calibrated/{space}/calibration       latest calibration run
GET  /api/calibrated/{space}/decisions         decision log
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ...calibrated import MODES, get_mode, history, set_mode
from ...calibrated import service as calibrated
from ...calibrated.store import get_store
from ...service.codekb_service import CodeKBService, SpaceNotFoundError
from ..auth import require_current_user
from ..gates import gate_read

router = APIRouter()

_MODE_HELP = {
    "off": "Upstream behaviour only. Nothing is computed.",
    "observe": "Upstream rules decide. Calibrated decisions are logged alongside for comparison.",
    "on": "Calibrated decisions take effect in skipping, search order and dependency reports.",
}


class ModeRequest(BaseModel):
    mode: str = Field(..., description="off, observe or on")


class CalibrateRequest(BaseModel):
    max_commits: int = Field(default=300, ge=20, le=2000)


def _guard(fn, space_id: str, *args):
    try:
        return fn(CodeKBService.instance(), space_id, *args)
    except SpaceNotFoundError:
        raise HTTPException(status_code=404, detail=f"Space not found: {space_id}")


@router.get("/mode")
async def read_mode(request: Request) -> dict:
    require_current_user(request)
    mode = get_mode()
    return {"mode": mode, "modes": [{"mode": m, "description": _MODE_HELP[m]} for m in MODES]}


@router.put("/mode")
async def write_mode(body: ModeRequest, request: Request) -> dict:
    require_current_user(request)
    try:
        return {"mode": set_mode(body.mode.strip().lower())}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/{space_id}/summary")
async def summary(request: Request, space_id: str, _authz: None = Depends(gate_read)) -> dict:
    require_current_user(request)
    return _guard(calibrated.summary, space_id)


@router.get("/{space_id}/relevance")
async def relevance(request: Request, space_id: str, _authz: None = Depends(gate_read)) -> list[dict]:
    require_current_user(request)
    return _guard(calibrated.relevance_rows, space_id)


@router.get("/{space_id}/edges")
async def edges(request: Request, space_id: str, _authz: None = Depends(gate_read)) -> list[dict]:
    require_current_user(request)
    return _guard(calibrated.edge_rows, space_id)


@router.get("/{space_id}/search")
async def search(
    request: Request,
    space_id: str,
    q: str = Query(..., min_length=1),
    limit: int = Query(10, ge=1, le=50),
    _authz: None = Depends(gate_read),
) -> dict:
    require_current_user(request)
    return _guard(calibrated.compare_search, space_id, q, limit)


@router.post("/{space_id}/calibrate", status_code=202)
async def calibrate(
    body: CalibrateRequest, request: Request, space_id: str, _authz: None = Depends(gate_read)
) -> dict:
    user = require_current_user(request)
    sub = getattr(user, "sub", None) if user is not None else None
    try:
        CodeKBService.instance()._load_context(space_id)
    except SpaceNotFoundError:
        raise HTTPException(status_code=404, detail=f"Space not found: {space_id}")
    return history.start(CodeKBService.instance(), space_id, body.max_commits, sub)


@router.get("/{space_id}/calibration")
async def calibration(request: Request, space_id: str, _authz: None = Depends(gate_read)) -> dict:
    require_current_user(request)
    run = get_store().latest_run(space_id)
    return run or {"status": "never_run", "report": {}}


@router.get("/{space_id}/decisions")
async def decisions(
    request: Request,
    space_id: str,
    point: str | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    _authz: None = Depends(gate_read),
) -> list[dict]:
    require_current_user(request)
    return get_store().decisions(space_id, point, limit)
