"""Retrieval policies: what evidence each kind of request needs.

A policy says how to split a token budget across kinds of evidence. The
composer blends the policies of every plausible intent by its probability, so a
request that is 60% bug fix and 30% feature gets mostly bug-fix evidence with a
real share of feature evidence, where a single label would drop one of them.

Kinds of evidence:

    anchor      source of the functions the request is about
    callees     what those functions call (how they work)
    callers     what calls them (what could break)
    siblings    neighbouring functions in the same class or file (patterns to follow)
    tests       existing tests that exercise them (how to prove a change)
    overview    what this part of the system is for
    history     recent commits to those files (why it is the way it is)

The shares are stated priors. They are logged with every pack so they can be
tuned from what the agent went on to use.
"""

from __future__ import annotations

from . import INTENTS
from .intent import BLEND_FLOOR

KINDS = ("anchor", "callees", "callers", "siblings", "tests", "overview", "history")

KIND_TITLES = {
    "anchor": "Code this task is about",
    "callees": "What it calls",
    "callers": "What calls it (check these still work)",
    "siblings": "Neighbouring code (patterns to follow)",
    "tests": "Existing tests",
    "overview": "Background",
    "history": "Recent history",
}

POLICIES: dict[str, dict[str, float]] = {
    "bug_fix":  {"anchor": 0.40, "callees": 0.20, "callers": 0.15, "siblings": 0.00, "tests": 0.15, "overview": 0.00, "history": 0.10},
    "feature":  {"anchor": 0.25, "callees": 0.10, "callers": 0.10, "siblings": 0.30, "tests": 0.15, "overview": 0.10, "history": 0.00},
    "refactor": {"anchor": 0.25, "callees": 0.10, "callers": 0.40, "siblings": 0.10, "tests": 0.15, "overview": 0.00, "history": 0.00},
    "explain":  {"anchor": 0.25, "callees": 0.20, "callers": 0.15, "siblings": 0.00, "tests": 0.00, "overview": 0.30, "history": 0.10},
    "test":     {"anchor": 0.35, "callees": 0.20, "callers": 0.00, "siblings": 0.10, "tests": 0.35, "overview": 0.00, "history": 0.00},
    "config":   {"anchor": 0.30, "callees": 0.00, "callers": 0.20, "siblings": 0.20, "tests": 0.00, "overview": 0.20, "history": 0.10},
    "review":   {"anchor": 0.30, "callees": 0.10, "callers": 0.25, "siblings": 0.00, "tests": 0.20, "overview": 0.00, "history": 0.15},
    "other":    {"anchor": 0.30, "callees": 0.15, "callers": 0.15, "siblings": 0.10, "tests": 0.00, "overview": 0.30, "history": 0.00},
}

# Intents where the callee's full source matters more than a summary of it.
CALLEE_SOURCE = {"bug_fix", "test"}
MEDIUM_MARGIN = 0.15  # extra budget when the reading of the request is only moderately sure


def compose(route: dict) -> dict:
    """Blend the policies of the plausible intents into one budget split."""
    probabilities = route["probabilities"]
    branch = route["branch"]
    if branch == "single":
        weights = {route["top"]: 1.0}
    else:
        kept = {k: v for k, v in probabilities.items() if v >= BLEND_FLOOR}
        if not kept:
            kept = {route["top"]: probabilities[route["top"]]}
        if branch == "clarify":
            # Too unsure to commit: half the pack is a general one.
            kept = {k: v * 0.5 for k, v in kept.items()}
            kept["other"] = kept.get("other", 0.0) + 0.5 * sum(kept.values())
        total = sum(kept.values())
        weights = {k: v / total for k, v in kept.items()}

    shares = {kind: sum(w * POLICIES[i][kind] for i, w in weights.items()) for kind in KINDS}
    total = sum(shares.values())
    shares = {kind: value / total for kind, value in shares.items()}
    callee_source = sum(w for i, w in weights.items() if i in CALLEE_SOURCE) >= 0.5
    margin = MEDIUM_MARGIN if route["confidence"] == "medium" or branch in ("probe", "clarify") else 0.0
    return {
        "weights": {k: round(v, 3) for k, v in sorted(weights.items(), key=lambda kv: -kv[1])},
        "shares": {k: round(v, 3) for k, v in shares.items()},
        "callee_source": callee_source,
        "margin": margin,
    }


assert all(abs(sum(p.values()) - 1.0) < 1e-9 and set(p) == set(KINDS) for p in POLICIES.values())
assert set(POLICIES) == set(INTENTS)
