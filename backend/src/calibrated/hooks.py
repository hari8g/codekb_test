"""The few places upstream code asks the calibrated layer for a decision.

Every hook is a no-op in mode "off", and never lets an error here break the
upstream operation it sits inside.
"""

from __future__ import annotations

import logging
from typing import Any

from . import get_mode
from . import search as search_point
from .store import get_store

logger = logging.getLogger(__name__)


def summarizer_skip(codekb_service: Any, space_id: str, component_ids: list[str]) -> set[str] | None:
    """Functions the summarizer should not start a description for.

    Returns None to leave the upstream rule (skip the "low" tier) in charge.
    Only called when the cost-saver option is on.
    """
    try:
        mode = get_mode()
        if mode == "off":
            return None
        from .relevance import SKIP_AT_OR_BELOW
        from .service import ensure_computed, skip_allowed

        ensure_computed(codekb_service, space_id)
        if mode != "on":
            return None
        if not skip_allowed(space_id):
            return set()  # history showed the skip band is unreliable here: describe everything
        relevance = get_store().relevance_map(space_id)
        return {cid for cid in component_ids if relevance.get(cid, 0.5) <= SKIP_AT_OR_BELOW}
    except Exception as e:
        logger.warning(f"calibrated: skip decision unavailable, using the fixed rule: {e}")
        return None


def search_pool_size(requested: int | None) -> int | None:
    """How many nearest results to fetch. Larger in mode "on" so reordering has room."""
    try:
        if get_mode() == "on":
            return max(int(requested or 0), search_point.POOL_SIZE)
    except Exception:
        pass
    return requested


def search_results(
    query: str, results: list[dict[str, Any]], requested: int | None, default_limit: int
) -> list[dict[str, Any]]:
    """Log the match decision; in mode "on" also reorder and annotate the results."""
    try:
        mode = get_mode()
        if mode == "off" or not results:
            return results
        limit = int(requested or default_limit)
        store = get_store()
        spaces = {(r.get("metadata") or {}).get("space_id") for r in results}
        spaces.discard(None)
        single = next(iter(spaces)) if len(spaces) == 1 else None
        match = search_point.match_decision(results, store.get_model(single, "match") if single else None)
        store.log_decisions(
            [
                {
                    "space_id": single or "(several)",
                    "point": "match",
                    "subject": query[:200],
                    "value": match["label"],
                    "probability": match["probability"] if match["probability"] is not None else 0.0,
                    "fixed_value": "return results",
                    "backend": match["backend"],
                    "mode": mode,
                    "detail": match["features"],
                }
            ]
        )
        if mode != "on":
            return results
        from .service import rerank_allowed

        relevance: dict[str, float] = {}
        for space_id in spaces:
            if rerank_allowed(space_id):
                relevance.update(store.relevance_map(space_id))
        if relevance:
            ranked = search_point.rerank(results, relevance, limit)
        else:
            # Reordering did not help on this space's history: keep the fixed order.
            ranked = [{**r, "metadata": dict(r.get("metadata") or {})} for r in results[:limit]]
        for item in ranked:
            item["metadata"]["match_label"] = match["label"]
            if match["probability"] is not None:
                item["metadata"]["match_probability"] = match["probability"]
        return ranked
    except Exception as e:
        logger.warning(f"calibrated: search hook failed, returning the fixed order: {e}")
        return results


def dependencies(codekb_service: Any, space_id: str, component_id: str, deps: dict[str, Any]) -> dict[str, Any]:
    """Add probable and suspect edges to a dependency report."""
    try:
        if get_mode() == "off":
            return deps
        from .edges import RESOLVED
        from .service import ensure_computed

        ensure_computed(codekb_service, space_id)
        possible_out, possible_in, suspect = [], [], []
        for edge in get_store().edges(space_id):
            entry = {"confidence": edge["confidence"], "reason": edge["reason"]}
            if edge["kind"] == "probable":
                if edge["caller"] == component_id:
                    possible_out.append({"component": edge["callee"], **entry})
                elif edge["callee"] == component_id:
                    possible_in.append({"component": edge["caller"], **entry})
            elif edge["confidence"] < RESOLVED and edge["caller"] == component_id:
                suspect.append({"component": edge["callee"], **entry})
        if possible_out:
            deps["possible_dependencies"] = possible_out
        if possible_in:
            deps["possible_dependents"] = possible_in
        if suspect:
            deps["doubtful_dependencies"] = suspect
        return deps
    except Exception as e:
        logger.warning(f"calibrated: dependency hook failed: {e}")
        return deps
