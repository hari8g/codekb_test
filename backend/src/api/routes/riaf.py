"""RIAF API: route a request, compile a context pack, hand it to Claude Code.

POST /api/riaf/{space}/route          intent distribution for a request
POST /api/riaf/{space}/compile        full context pack, plus the prompt as markdown
GET  /api/riaf/{space}/packs          recent packs
GET  /api/riaf/packs/{pack}           one pack with its prompt
GET  /api/riaf/claude-code            whether Claude Code can be launched here
POST /api/riaf/packs/{pack}/build     start a Claude Code run on a pack
GET  /api/riaf/runs/{run}             run status and result
DELETE /api/riaf/runs/{run}           delete one finished or failed run
GET  /api/riaf/{space}/runs           recent runs
DELETE /api/riaf/{space}/runs         delete finished and/or failed runs
POST /api/riaf/{space}/intent         classify a request as it is being typed
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ...riaf import compiler, intent, policies, render, runner
from ...riaf.repo import RepoView
from ...riaf.store import get_store
from ...service.codekb_service import CodeKBService, SpaceNotFoundError
from ..auth import require_current_user
from ..gates import gate_read

router = APIRouter()
logger = logging.getLogger(__name__)


class RequestBody(BaseModel):
    request: str = Field(..., min_length=1, max_length=20000)
    budget_tokens: int = Field(default=8000, ge=1000, le=200000)
    use_model: bool = Field(default=True, description="Let the configured model help classify an unclear request")


class LiveIntentBody(BaseModel):
    request: str = Field(..., min_length=1, max_length=20000)
    prior: dict[str, float] | None = Field(
        default=None, description="Distribution from the previous keystroke, used to smooth this frame"
    )
    use_model: bool = Field(
        default=False,
        description="False while typing. True after a pause, and only then is an uncertain reading sent to the model.",
    )


def _route(space_id: str, body: RequestBody) -> dict:
    view = RepoView(CodeKBService.instance(), space_id)
    routed = intent.route(body.request, ground=view.ground, use_model=body.use_model)
    return {"route": routed, "policy": policies.compose(routed)}


def _compile(space_id: str, body: RequestBody) -> dict:
    pack = compiler.compile_pack(CodeKBService.instance(), space_id, body.request, body.budget_tokens, body.use_model)
    return {"pack": pack, "prompt": render.markdown(pack)}


async def _run(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except SpaceNotFoundError:
        raise HTTPException(status_code=404, detail=f"Space not found: {args[0]}")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/claude-code")
async def claude_code_status(request: Request) -> dict:
    require_current_user(request)
    return await asyncio.to_thread(runner.status)


@router.get("/packs/{pack_id}")
async def read_pack(pack_id: str, request: Request) -> dict:
    require_current_user(request)
    pack = get_store().get_pack(pack_id)
    if not pack:
        raise HTTPException(status_code=404, detail="Pack not found")
    return {"pack": pack, "prompt": render.markdown(pack)}


@router.post("/packs/{pack_id}/build", status_code=202)
async def build(pack_id: str, request: Request) -> dict:
    require_current_user(request)
    try:
        return await asyncio.to_thread(runner.start, CodeKBService.instance(), pack_id)
    except runner.RunError as e:
        raise HTTPException(status_code=400, detail=str(e))


_DELETABLE = {"completed", "failed"}


def _refuse_running(run: dict) -> None:
    if run.get("status") == "running":
        raise HTTPException(status_code=409, detail="A job that is still running cannot be deleted.")


def _drop(runs: list[dict]) -> dict:
    for run in runs:
        _refuse_running(run)
    for run in runs:
        try:
            runner.discard(run.get("detail") or {})
        except Exception as e:
            logger.warning("Job folder could not be removed: %s", e)
    return {"deleted": [run["id"] for run in runs]}


@router.get("/runs/{run_id}")
async def read_run(run_id: str, request: Request) -> dict:
    require_current_user(request)
    run = get_store().get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    run["detail"]["console"] = runner.playback(run["detail"])
    return run


@router.delete("/runs/{run_id}")
async def delete_run(run_id: str, request: Request) -> dict:
    require_current_user(request)
    run = get_store().get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    _refuse_running(run)
    get_store().delete_run(run_id)
    return _drop([run])


@router.post("/{space_id}/intent")
async def live_intent(body: LiveIntentBody, request: Request, space_id: str, _authz: None = Depends(gate_read)) -> dict:
    """Classify the text the user has typed so far.

    The fast call scores the partial sentence locally and smooths it against the
    previous frame. The slow call, sent after the user pauses, grounds that
    reading in the repository and asks the model only when it is still uncertain.
    """
    require_current_user(request)

    def run(for_space: str) -> dict:
        ground = None
        if body.use_model:
            ground = RepoView(CodeKBService.instance(), for_space).ground
        return intent.route(body.request, ground=ground, use_model=body.use_model, prior=body.prior)

    return {"route": await _run(run, space_id)}


@router.post("/{space_id}/route")
async def route_request(body: RequestBody, request: Request, space_id: str, _authz: None = Depends(gate_read)) -> dict:
    require_current_user(request)
    return await _run(_route, space_id, body)


@router.post("/{space_id}/compile")
async def compile_request(body: RequestBody, request: Request, space_id: str, _authz: None = Depends(gate_read)) -> dict:
    require_current_user(request)
    return await _run(_compile, space_id, body)


@router.get("/{space_id}/packs")
async def recent_packs(request: Request, space_id: str, _authz: None = Depends(gate_read)) -> list[dict]:
    require_current_user(request)
    return get_store().recent_packs(space_id)


def _job(run: dict) -> dict:
    """A run as a short list entry. The live console is loaded only when a job is opened."""
    detail = run.get("detail") or {}
    files = detail.get("changed_files") or []
    return {
        "id": run["id"],
        "space_id": run["space_id"],
        "status": run["status"],
        "ts": run["ts"],
        "request": detail.get("request") or "",
        "step": detail.get("step"),
        "branch": detail.get("branch"),
        "files": len(files) if isinstance(files, list) else 0,
        "error": str(detail.get("error") or "")[:180],
    }


@router.get("/{space_id}/runs")
async def recent_runs(request: Request, space_id: str, _authz: None = Depends(gate_read)) -> list[dict]:
    require_current_user(request)
    return [_job(run) for run in get_store().recent_runs(space_id, limit=30)]


@router.delete("/{space_id}/runs")
async def delete_runs(request: Request, space_id: str, status: str = "settled", _authz: None = Depends(gate_read)) -> dict:
    """Delete finished jobs, failed jobs, or both. A running job is left alone."""
    require_current_user(request)
    choice = (status or "").strip().lower()
    if choice == "settled":
        statuses = set(_DELETABLE)
    elif choice in _DELETABLE:
        statuses = {choice}
    else:
        raise HTTPException(status_code=400, detail="Status must be completed, failed, or settled.")
    runs = get_store().delete_matching(space_id, statuses)
    return _drop(runs)
