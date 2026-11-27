"""RIAF tools for MCP: let a coding agent ask for a context pack itself."""

import asyncio
import logging

from mcp.server.fastmcp import Context

from ...service.codekb_service import CodeKBService
from .common import gate_space_read, with_error_handling

logger = logging.getLogger(__name__)


@with_error_handling
async def compile_context(space_id: str, request: str, budget_tokens: int = 8000, ctx: Context = None) -> str:
    """Compile a context pack for a coding task in one call.

    Call this FIRST when asked to change, fix, extend, test or explain code in an
    indexed repository. It classifies the request, finds the functions it is
    about, and returns the source, callers, callees, neighbouring patterns, tests
    and background that fit the budget, each with where it came from. Use the
    result as your starting context, then read further files only as needed.

    Args:
        space_id: The space (indexed repository) the task is in. See list_spaces.
        request: The task in the developer's own words.
        budget_tokens: Approximate size of the pack. 8000 suits most tasks.
    """
    await asyncio.to_thread(gate_space_read, ctx, space_id)
    from ...riaf import compiler, render

    pack = await asyncio.to_thread(
        compiler.compile_pack, CodeKBService.instance(), space_id, request, budget_tokens
    )
    return render.markdown(pack, for_agent=True)


@with_error_handling
async def classify_request(space_id: str, request: str, ctx: Context = None) -> str:
    """Classify a developer request without compiling context.

    Returns the probability of each kind of work (bug fix, feature, refactor,
    explain, tests, configuration, review), how ambiguous the request is, its
    scope and risk, and one clarifying question when the request is too vague.

    Args:
        space_id: The space the request is about.
        request: The request in the developer's own words.
    """
    await asyncio.to_thread(gate_space_read, ctx, space_id)
    import json

    from ...riaf import intent
    from ...riaf.repo import RepoView

    def work() -> str:
        view = RepoView(CodeKBService.instance(), space_id)
        routed = intent.route(request, ground=view.ground)
        return json.dumps(
            {k: routed[k] for k in ("ranked", "entropy", "branch", "confidence", "scope", "risk", "question", "units", "anchors")},
            indent=1,
        )

    return await asyncio.to_thread(work)
