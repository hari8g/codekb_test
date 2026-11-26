"""Compute, store and serve the calibrated results for a space."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from . import edges as edge_point
from . import get_mode
from . import relevance as relevance_point
from . import search as search_point
from .store import get_store

logger = logging.getLogger(__name__)
_compute_lock = threading.Lock()


def _version(ctx: Any) -> str:
    etag = getattr(ctx, "etag", None)
    count = len(ctx.knowledge_base.components)
    return f"{etag}:{count}" if etag else f"mem:{id(ctx.knowledge_base)}:{count}"


def _source_root(codekb_service: Any, space_id: str) -> Path | None:
    try:
        return Path(codekb_service.source_provider.source_root(space_id))
    except Exception as e:  # source may not be hydrated yet during a pipeline run
        logger.debug(f"calibrated: no source root for '{space_id}': {e}")
        return None


def ensure_computed(
    codekb_service: Any, space_id: str, force: bool = False, log: bool = True
) -> dict[str, Any]:
    """Compute relevance and edge confidence for a space if the stored copy is stale."""
    store = get_store()
    ctx = codekb_service._load_context(space_id)
    model = store.get_model(space_id, "relevance")
    backend = "learned" if model else "prior"
    version = _version(ctx)
    state = store.state(space_id)
    if not force and state and state["version"] == version and state["backend"] == backend:
        return state

    with _compute_lock:
        state = store.state(space_id)
        if not force and state and state["version"] == version and state["backend"] == backend:
            return state
        components = list(ctx.knowledge_base.components)
        call_graph = getattr(ctx.flow_analyzer, "_call_graph", None) or (
            ctx.knowledge_base.call_graph or {}
        )
        source_root = _source_root(codekb_service, space_id)
        all_edges = edge_point.compute(components, call_graph, source_root)
        probable_callers: dict[str, float] = {}
        probable_links: dict[str, float] = {}
        for edge in all_edges:
            if edge["kind"] == "probable":
                probable_callers[edge["callee"]] = (
                    probable_callers.get(edge["callee"], 0.0) + edge["confidence"]
                )
                for end in (edge["caller"], edge["callee"]):
                    probable_links[end] = probable_links.get(end, 0.0) + edge["confidence"]
        metadata = getattr(ctx.knowledge_base, "analysis_metadata", {}) or {}
        rows = relevance_point.compute(
            components,
            call_graph,
            metadata.get("business_context"),
            source_root,
            probable_callers,
            probable_links,
            model,
        )
        store.replace_space(space_id, version, backend, rows, all_edges)
        mode = get_mode()
        allow_skip = skip_allowed(space_id)
        store.log_decisions(
            []
            if not log
            else
            [
                {
                    "space_id": space_id,
                    "point": "relevance",
                    "subject": row["component_id"],
                    "value": _skip_value(row["probability"], allow_skip),
                    "probability": row["probability"],
                    "fixed_value": "skip" if row["fixed_tier"] == "low" else "describe",
                    "backend": backend,
                    "mode": mode,
                    "detail": {"band": row["band"], "fixed_score": row["fixed_score"]},
                }
                for row in rows
            ]
            + [
                {
                    "space_id": space_id,
                    "point": "edge",
                    "subject": f"{edge['caller']} -> {edge['callee']}",
                    "value": "keep",
                    "probability": edge["confidence"],
                    "fixed_value": "keep" if edge["kind"] == "resolved" else "drop",
                    "backend": "prior",
                    "mode": mode,
                    "detail": {"kind": edge["kind"], "reason": edge["reason"]},
                }
                for edge in all_edges
                if edge["kind"] == "probable" or edge["confidence"] < edge_point.RESOLVED
            ]
        )
        logger.info(
            f"calibrated: computed '{space_id}': {len(rows)} functions, "
            f"{sum(1 for e in all_edges if e['kind'] == 'probable')} probable edges, backend={backend}"
        )
        return store.state(space_id) or {}


def _skip_value(probability: float, allowed: bool = True) -> str:
    return "skip" if allowed and probability <= relevance_point.SKIP_AT_OR_BELOW else "describe"


def guards(space_id: str) -> dict[str, Any]:
    """What calibration found about this space's decisions. Empty before calibration.

    A decision whose claims did not hold up against history is switched off:
    "skip" stops the layer skipping any function, "rerank" stops it reordering
    search results. Before calibration both are allowed, as stated priors.
    """
    return get_store().get_model(space_id, "guards") or {}


def skip_allowed(space_id: str) -> bool:
    return bool((guards(space_id).get("skip") or {}).get("trusted", True))


def rerank_allowed(space_id: str) -> bool:
    return bool((guards(space_id).get("rerank") or {}).get("trusted", True))


def _short(component_id: str) -> str:
    return component_id.split("::")[-1]


# ── read models for the API ─────────────────────────────────────────────


def relevance_rows(codekb_service: Any, space_id: str) -> list[dict[str, Any]]:
    ensure_computed(codekb_service, space_id)
    rows = []
    allow_skip = skip_allowed(space_id)
    for row in get_store().relevance(space_id):
        fixed_decision = "skip" if row["fixed_tier"] == "low" else "describe"
        calibrated_decision = _skip_value(row["probability"], allow_skip)
        rows.append(
            {
                "component_id": row["component_id"],
                "name": _short(row["component_id"]),
                "probability": row["probability"],
                "band": row["band"],
                "fixed_score": row["fixed_score"],
                "fixed_tier": row["fixed_tier"],
                "fixed_decision": fixed_decision,
                "calibrated_decision": calibrated_decision,
                "differs": fixed_decision != calibrated_decision,
                "reasons": row["reasons"],
            }
        )
    rows.sort(key=lambda r: (-int(r["differs"]), -r["probability"]))
    return rows


def edge_rows(codekb_service: Any, space_id: str) -> list[dict[str, Any]]:
    ensure_computed(codekb_service, space_id)
    out = []
    for edge in get_store().edges(space_id):
        if edge["kind"] == "resolved" and edge["confidence"] >= edge_point.RESOLVED:
            continue
        out.append({**edge, "caller_name": _short(edge["caller"]), "callee_name": _short(edge["callee"])})
    return out


def summary(codekb_service: Any, space_id: str) -> dict[str, Any]:
    state = ensure_computed(codekb_service, space_id)
    store = get_store()
    rows = store.relevance(space_id)
    all_edges = store.edges(space_id)
    bands = {"likely_relevant": 0, "uncertain": 0, "likely_irrelevant": 0}
    fixed_skip = calibrated_skip = rescued = 0
    allow_skip = skip_allowed(space_id)
    for row in rows:
        bands[row["band"]] += 1
        fixed = row["fixed_tier"] == "low"
        calibrated = allow_skip and row["probability"] <= relevance_point.SKIP_AT_OR_BELOW
        fixed_skip += fixed
        calibrated_skip += calibrated
        rescued += fixed and not calibrated
    run = store.latest_run(space_id)
    return {
        "space_id": space_id,
        "mode": get_mode(),
        "backend": state.get("backend", "prior"),
        "functions": len(rows),
        "bands": bands,
        "fixed_would_skip": fixed_skip,
        "calibrated_would_skip": calibrated_skip,
        "kept_by_calibrated_only": rescued,
        "resolved_edges": sum(1 for e in all_edges if e["kind"] == "resolved"),
        "suspect_resolved_edges": sum(
            1 for e in all_edges if e["kind"] == "resolved" and e["confidence"] < edge_point.RESOLVED
        ),
        "probable_edges": sum(1 for e in all_edges if e["kind"] == "probable"),
        "guards": guards(space_id),
        "decisions_logged": store.decision_counts(space_id),
        "calibration": {"status": run["status"], "ts": run["ts"]} if run else None,
    }


def compare_search(codekb_service: Any, space_id: str, query: str, limit: int = 10) -> dict[str, Any]:
    """Run one query both ways, for the console's side-by-side view."""
    from ..vector.s3_vectors_client import S3VectorsClient

    ensure_computed(codekb_service, space_id)
    store = get_store()
    pool = S3VectorsClient().retrieve_with_metadata_filter(
        query, {"space_id": space_id}, top_k=search_point.POOL_SIZE
    )
    match = search_point.match_decision(pool, store.get_model(space_id, "match"))
    calibrated = search_point.rerank(pool, store.relevance_map(space_id), limit)

    def view(result: dict[str, Any]) -> dict[str, Any]:
        metadata = result.get("metadata") or {}
        return {
            "component_id": result.get("key"),
            "name": _short(result.get("key", "")),
            "similarity": round(search_point.similarity(result), 3),
            "relevance": metadata.get("calibrated_relevance"),
            "score": metadata.get("calibrated_score"),
            "similarity_rank": metadata.get("similarity_rank"),
            "description": (metadata.get("description") or "")[:300],
        }

    return {
        "query": query,
        "reordering_in_use": rerank_allowed(space_id),
        "match": match,
        "fixed": [view(r) for r in pool[:limit]],
        "calibrated": [view(r) for r in calibrated],
    }
