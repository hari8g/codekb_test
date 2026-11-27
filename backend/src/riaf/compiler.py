"""Context pack compiler: the least a coding agent needs to act correctly.

Given a routed request and a composed policy, this picks anchors (the functions
the request is about), gathers candidate evidence of each kind around them,
fills the token budget kind by kind, and stamps every item with where it came
from and why it was chosen. Items that do not fit as source are tried as a
summary before being dropped, and anything dropped is listed, so the agent and
the developer can both see what is missing.
"""

from __future__ import annotations

import hashlib
import logging
import math
import time
import uuid
from typing import Any

from ..calibrated import get_mode
from ..calibrated import search as search_point
from ..calibrated.store import get_store as calibrated_store
from . import intent as intent_point
from . import policies
from .repo import RepoView

logger = logging.getLogger(__name__)

HEADER_TOKENS = 250
ITEM_OVERHEAD = 30
MAX_ANCHORS = 6
_LANGUAGES = {
    ".py": "python", ".ts": "typescript", ".tsx": "tsx", ".js": "javascript", ".jsx": "jsx",
    ".java": "java", ".kt": "kotlin", ".go": "go", ".rs": "rust", ".cs": "csharp", ".cpp": "cpp",
    ".c": "c", ".h": "c", ".php": "php", ".rb": "ruby", ".tf": "hcl", ".dart": "dart", ".md": "markdown",
}


def tokens(text: str) -> int:
    """Token estimate: characters divided by four. Good enough to budget with."""
    return math.ceil(len(text) / 4) + ITEM_OVERHEAD


def _stamp(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:12]


def _language(path: str) -> str:
    dot = path.rfind(".")
    return _LANGUAGES.get(path[dot:].lower(), "") if dot >= 0 else ""


def _find_anchors(view: RepoView, request: str, route: dict) -> tuple[list[dict], dict, int]:
    """Anchors from names in the request and from search over stored descriptions."""
    anchors: dict[str, dict] = {}
    for found in route["anchors"]["found"]:
        for component_id in found["components"][:3]:
            anchors.setdefault(
                component_id,
                {"component_id": component_id, "score": 1.0, "origin": "named in the request",
                 "why": f"named in the request as `{found['name']}`", "confidence": 1.0},
            )
    grounded = len(anchors)

    pool: list[dict] = []
    try:
        from ..vector.s3_vectors_client import S3VectorsClient

        pool = S3VectorsClient().retrieve_with_metadata_filter(
            request, {"space_id": view.space_id}, top_k=search_point.POOL_SIZE
        )
    except Exception as e:
        logger.info(f"riaf: search unavailable for '{view.space_id}': {e}")
    store = calibrated_store()
    match = search_point.match_decision(pool, store.get_model(view.space_id, "match"))
    ordered = pool
    if pool and get_mode() == "on":
        from ..calibrated.service import rerank_allowed

        if rerank_allowed(view.space_id):
            ordered = search_point.rerank(pool, view.relevance, len(pool))
    trust = {"strong": 1.0, "moderate": 0.8}.get(match["label"], 0.6)
    top = search_point.similarity(ordered[0]) if ordered else 0.0
    wanted = 3 if grounded else MAX_ANCHORS
    for rank, hit in enumerate(ordered[:wanted], 1):
        component_id = hit.get("key", "")
        if component_id not in view.components or component_id in anchors:
            continue
        closeness = search_point.similarity(hit)
        anchors[component_id] = {
            "component_id": component_id,
            "score": round(0.85 * trust * (closeness / top if top > 0 else 0.0), 3),
            "origin": "search over descriptions",
            "why": f"its description is among the closest to the request (rank {rank}, closeness {closeness:.2f})",
            "confidence": round(trust, 2),
        }
    ranked = sorted(anchors.values(), key=lambda a: -a["score"])[:MAX_ANCHORS]
    return ranked, match, grounded


def _candidates(view: RepoView, anchors: list[dict], callee_source: bool) -> list[dict]:
    out: list[dict] = []

    def component_item(kind: str, component_id: str, rank: float, why: str, origin: str, confidence: float, full: bool, extra: str = "") -> None:
        component = view.components.get(component_id)
        if component is None:
            return
        description = view.descriptions([component_id]).get(component_id, "")
        source = view.source(component)
        summary = view.signature(component)
        if description:
            summary += "\n" + description
        else:
            summary += "\n" + "\n".join(source.splitlines()[1:8])
        if extra:
            summary += "\n" + extra
        rel = view.rel(view.path(component))
        out.append(
            {
                "key": component_id, "kind": kind, "component_id": component_id, "title": view.short(component_id),
                "file": rel, "start": component.line_number, "end": component.end_line_number,
                "rank": round(rank, 3), "why": why, "origin": origin, "confidence": round(confidence, 2),
                "full": (source + ("\n" + extra if extra and full else "")) if full else None,
                "summary": summary, "language": _language(rel),
            }
        )

    for anchor in anchors:
        component_item("anchor", anchor["component_id"], anchor["score"], anchor["why"], anchor["origin"], anchor["confidence"], full=True)

    for anchor in anchors[:4]:
        component = view.components[anchor["component_id"]]
        name = view.short(component.id)
        for edge in sorted(view.out_edges.get(component.id, []), key=lambda e: -e["confidence"])[:8]:
            origin = (
                "call edge found by the analyzer" if edge["kind"] == "resolved" and edge["confidence"] >= 0.9
                else f"{'doubtful' if edge['kind'] == 'resolved' else 'probable'} call edge, {round(edge['confidence'] * 100)}% sure: {edge['reason']}"
            )
            component_item("callees", edge["callee"], anchor["score"] * edge["confidence"] * 0.8,
                           f"called by `{name}`", origin, edge["confidence"], full=callee_source)
        for edge in sorted(view.in_edges.get(component.id, []), key=lambda e: -e["confidence"])[:8]:
            caller = view.components.get(edge["caller"])
            if caller is None:
                continue
            simple = component.get_simple_name()
            start = caller.line_number
            sites = [
                f"line {start + i}: {line.strip()}"
                for i, line in enumerate(view.source(caller).splitlines())
                if simple in line and i > 0
            ][:2]
            origin = (
                "call edge found by the analyzer" if edge["kind"] == "resolved" and edge["confidence"] >= 0.9
                else f"{'doubtful' if edge['kind'] == 'resolved' else 'probable'} call edge, {round(edge['confidence'] * 100)}% sure: {edge['reason']}"
            )
            component_item("callers", edge["caller"], anchor["score"] * edge["confidence"] * 0.7,
                           f"calls `{name}`", origin, edge["confidence"], full=False,
                           extra=("Call site: " + " | ".join(sites)) if sites else "")
        siblings = sorted(view.siblings(component), key=lambda c: -view.relevance.get(c.id, 0.5))[:6]
        for sibling in siblings:
            component_item("siblings", sibling.id, 0.5 * anchor["score"] * (0.5 + 0.5 * view.relevance.get(sibling.id, 0.5)),
                           f"sits beside `{name}` in the same {'class' if component.parent_component else 'file'}",
                           "same class or file", 1.0, full=False)

    for anchor in anchors[:3]:
        component = view.components[anchor["component_id"]]
        for excerpt in view.tests_mentioning(component.get_simple_name(), 2):
            rel = view.rel(excerpt["path"])
            out.append(
                {
                    "key": f"{rel}:{excerpt['start']}", "kind": "tests", "component_id": None, "title": f"test in {rel}",
                    "file": rel, "start": excerpt["start"], "end": excerpt["end"], "rank": round(0.7 * anchor["score"], 3),
                    "why": f"mentions `{component.get_simple_name()}`", "origin": "test file read from disk (tests are not indexed)",
                    "confidence": 0.8, "full": excerpt["text"], "summary": "\n".join(excerpt["text"].splitlines()[:8]),
                    "language": _language(rel),
                }
            )

    for position, doc in enumerate(view.overview()):
        out.append(
            {
                "key": f"overview:{doc['title']}", "kind": "overview", "component_id": None, "title": doc["title"],
                "file": doc["origin"], "start": None, "end": None, "rank": round(0.6 - 0.1 * position, 3),
                "why": "says what this part of the system is for", "origin": doc["origin"], "confidence": 1.0,
                "full": doc["text"], "summary": "\n".join(doc["text"].splitlines()[:15]), "language": "markdown",
            }
        )

    seen_files: list[str] = []
    for anchor in anchors[:2]:
        rel = view.rel(view.path(view.components[anchor["component_id"]]))
        if rel in seen_files:
            continue
        seen_files.append(rel)
        log = view.history(rel)
        if log:
            out.append(
                {
                    "key": f"history:{rel}", "kind": "history", "component_id": None, "title": f"recent commits to {rel}",
                    "file": rel, "start": None, "end": None, "rank": 0.5, "why": "shows what was changed here recently",
                    "origin": "git log", "confidence": 1.0, "full": log, "summary": "\n".join(log.splitlines()[:3]), "language": "",
                }
            )
    return out


def _fill(candidates: list[dict], shares: dict[str, float], budget: int) -> tuple[list[dict], list[dict], dict]:
    """Fill each kind's share of the budget, then spend what is left over on the best of the rest."""
    available = max(budget - HEADER_TOKENS, 0)
    by_kind = {kind: {"share": shares[kind], "budget": int(available * shares[kind]), "used": 0, "items": 0} for kind in policies.KINDS}
    chosen: dict[str, dict] = {}
    waiting: list[dict] = []

    def take(candidate: dict, text: str, tier: int, note: str) -> None:
        cost = tokens(text)
        item = {k: candidate[k] for k in ("key", "kind", "component_id", "title", "file", "start", "end", "rank", "why", "origin", "confidence", "language")}
        item.update({"tier": tier, "text": text, "tokens": cost, "hash": _stamp(text), "note": note, "also": []})
        chosen[candidate["key"]] = item
        by_kind[candidate["kind"]]["used"] += cost
        by_kind[candidate["kind"]]["items"] += 1

    for kind in policies.KINDS:
        for candidate in sorted((c for c in candidates if c["kind"] == kind), key=lambda c: -c["rank"]):
            if candidate["key"] in chosen:
                # Wanted for a second reason: record it rather than paying for it twice.
                if candidate["why"] not in chosen[candidate["key"]]["also"]:
                    chosen[candidate["key"]]["also"].append(candidate["why"])
                chosen[candidate["key"]]["rank"] = round(chosen[candidate["key"]]["rank"] + 0.5 * candidate["rank"], 3)
                continue
            room = by_kind[kind]["budget"] - by_kind[kind]["used"]
            if candidate["full"] is not None and tokens(candidate["full"]) <= room:
                take(candidate, candidate["full"], 1, "")
            elif tokens(candidate["summary"]) <= room:
                take(candidate, candidate["summary"], 2, "summary only, to fit the budget" if candidate["full"] is not None else "")
            else:
                waiting.append(candidate)

    used = sum(k["used"] for k in by_kind.values())
    dropped: list[dict] = []
    for candidate in sorted(waiting, key=lambda c: -c["rank"]):
        if candidate["key"] in chosen:
            continue
        spare = available - used
        if candidate["full"] is not None and tokens(candidate["full"]) <= spare:
            take(candidate, candidate["full"], 1, "added from budget other kinds did not use")
        elif tokens(candidate["summary"]) <= spare:
            take(candidate, candidate["summary"], 2, "summary, added from budget other kinds did not use")
        else:
            dropped.append(
                {"title": candidate["title"], "kind": candidate["kind"], "file": candidate["file"], "rank": candidate["rank"],
                 "tokens": tokens(candidate["full"] or candidate["summary"]), "reason": "did not fit in the budget"}
            )
            continue
        used = sum(k["used"] for k in by_kind.values())

    order = {kind: i for i, kind in enumerate(policies.KINDS)}
    items = sorted(chosen.values(), key=lambda i: (order[i["kind"]], -i["rank"]))
    for item in items:
        del item["key"]
    return items, dropped, by_kind


def compile_pack(codekb_service: Any, space_id: str, request: str, budget_tokens: int = 8000, use_model: bool = True) -> dict[str, Any]:
    request = (request or "").strip()
    if not request:
        raise ValueError("Enter a request to compile a context pack for.")
    budget_tokens = max(1000, min(int(budget_tokens), 200_000))
    view = RepoView(codekb_service, space_id)

    def ground(names: list[str]) -> tuple[list[dict], list[str], list[str], int]:
        return view.ground(names)

    route = intent_point.route(request, ground=ground, use_model=use_model)
    policy = policies.compose(route)
    total = int(budget_tokens * (1 + policy["margin"]))

    anchors, match, grounded = _find_anchors(view, request, route)
    candidates = _candidates(view, anchors, policy["callee_source"])
    items, dropped, by_kind = _fill(candidates, policy["shares"], total)
    used = HEADER_TOKENS + sum(i["tokens"] for i in items)

    open_lookups = [
        f"`{name}` is named in the request but was not found in the index. It may be new, misspelled, or in a file the index skips."
        for name in route["anchors"]["missing"]
    ]
    if not anchors:
        sufficiency = {"value": "ask", "reason": "Nothing in the repository matched the request. Name a function, class or file, or describe the behaviour in other words."}
    elif not grounded and match["label"] in ("weak", "unknown"):
        sufficiency = {"value": "widen", "reason": "No name in the request matched the repository and the best search match is weak. Treat the pack as a starting point and explore before editing."}
        open_lookups.append("Confirm the starting point: search the repository for the behaviour described before changing anything.")
    elif any(d["rank"] >= 0.5 for d in dropped):
        sufficiency = {"value": "widen", "reason": "Some strongly relevant items did not fit. A larger budget would include them."}
    else:
        sufficiency = {"value": "sufficient", "reason": "The anchors were found and their main evidence fits the budget."}
    if route["question"]:
        open_lookups.insert(0, route["question"])

    pack = {
        "id": uuid.uuid4().hex[:12],
        "space_id": space_id,
        "created_at": time.time(),
        "request": request,
        "route": route,
        "policy": policy,
        "budget": {"requested": budget_tokens, "margin": policy["margin"], "total": total, "used": used, "by_kind": by_kind},
        "anchors": [{**a, "name": view.short(a["component_id"])} for a in anchors],
        "items": items,
        "dropped": dropped[:30],
        "sufficiency": sufficiency,
        "open_lookups": open_lookups,
        "match": match,
        "stages": [
            {"order": i + 1, "text": u["text"], "intent": u["top"], "after": (u["depends_on"] + 1) if u["depends_on"] is not None else None}
            for i, u in enumerate(route["units"])
        ],
        "provenance": {
            "commit": view.commit,
            "index": (calibrated_store().state(space_id) or {}).get("version"),
            "token_estimate": "characters divided by four",
            "files": sorted({i["file"] for i in items if i["component_id"] or i["kind"] == "tests"}),
        },
    }
    _log(pack)
    try:
        from .store import get_store

        get_store().save_pack(pack)
    except Exception as e:
        logger.warning(f"riaf: could not store the pack: {e}")
    return pack


def _log(pack: dict) -> None:
    route = pack["route"]
    mode = get_mode()
    try:
        calibrated_store().log_decisions(
            [
                {"space_id": pack["space_id"], "point": "intent", "subject": pack["request"][:200], "value": route["top"],
                 "probability": route["probabilities"][route["top"]], "fixed_value": "one label", "backend": route["backend"], "mode": mode,
                 "detail": {"pack": pack["id"], "probabilities": route["probabilities"], "entropy": route["entropy"], "branch": route["branch"], "scope": route["scope"], "risk": route["risk"]}},
                {"space_id": pack["space_id"], "point": "budget", "subject": pack["request"][:200], "value": route["branch"],
                 "probability": route["probabilities"][route["top"]], "fixed_value": "one policy", "backend": "policy composer", "mode": mode,
                 "detail": {"pack": pack["id"], "shares": pack["policy"]["shares"], "weights": pack["policy"]["weights"], "total": pack["budget"]["total"], "used": pack["budget"]["used"]}},
                {"space_id": pack["space_id"], "point": "sufficiency", "subject": pack["request"][:200], "value": pack["sufficiency"]["value"],
                 "probability": pack["match"]["probability"] if pack["match"]["probability"] is not None else 0.0, "fixed_value": "not assessed",
                 "backend": pack["match"]["backend"], "mode": mode,
                 "detail": {"pack": pack["id"], "items": len(pack["items"]), "dropped": len(pack["dropped"]), "files": pack["provenance"]["files"]}},
            ]
        )
    except Exception as e:
        logger.warning(f"riaf: decision log unavailable: {e}")
