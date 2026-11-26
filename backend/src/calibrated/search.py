"""Decision point: does this search result set contain the answer?

Upstream search returns the 20 nearest descriptions, ordered by closeness only,
and always returns something. Two things are added here:

Reordering   closeness is combined with the relevance probability, so a
             well-worded utility does not outrank the function that matters.
Match        a probability that the top results contain what was asked for.
             A low value is the system saying it is unsure, where upstream
             would show 20 confident-looking rows.

Before calibration the match probability is a prior based on how far the best
result stands out from the rest. After calibration (history.py) it is fitted to
how often past questions were actually answered by the top results.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .mathutil import predict_logistic, sigmoid

POOL_SIZE = 50
RELEVANCE_FLOOR = 0.6  # a function judged irrelevant keeps 60% of its closeness
STRONG_AT_OR_ABOVE = 0.7
WEAK_BELOW = 0.4


def similarity(result: dict[str, Any]) -> float:
    return 1.0 - float(result.get("distance", 1.0))


def match_features(results: list[dict[str, Any]]) -> dict[str, float] | None:
    """How much the best result stands out. None when there is too little to judge."""
    if len(results) < 5:
        return None
    sims = np.array([similarity(r) for r in results], dtype=np.float64)
    rest = sims[1:]
    spread = float(rest.std()) or 1e-6
    return {
        "top_similarity": round(float(sims[0]), 4),
        "standout": round(float((sims[0] - rest.mean()) / spread), 3),
        "gap_to_second": round(float(sims[0] - sims[1]), 4),
    }


def match_decision(results: list[dict[str, Any]], model: dict[str, Any] | None) -> dict[str, Any]:
    features = match_features(results)
    if features is None:
        return {"label": "unknown", "probability": None, "backend": "none", "features": {}}
    if model is not None:
        vector = np.array([[features[name] for name in model["features"]]])
        probability = float(predict_logistic(model, vector)[0])
        backend = "learned"
    else:
        # A list whose closeness falls away evenly has a standout near 2, which is
        # no evidence of a match, so the prior only passes 50% at 3.
        probability = float(sigmoid(1.2 * (features["standout"] - 3.0)))
        backend = "prior"
    if probability >= STRONG_AT_OR_ABOVE:
        label = "strong"
    elif probability < WEAK_BELOW:
        label = "weak"
    else:
        label = "moderate"
    return {
        "label": label,
        "probability": round(probability, 3),
        "backend": backend,
        "features": features,
    }


def rerank(
    results: list[dict[str, Any]], relevance: dict[str, float], limit: int
) -> list[dict[str, Any]]:
    """Order by closeness scaled by relevance. Unknown functions are treated as 0.5."""
    scored = []
    for position, result in enumerate(results):
        probability = relevance.get(result.get("key", ""), 0.5)
        score = similarity(result) * (RELEVANCE_FLOOR + (1 - RELEVANCE_FLOOR) * probability)
        scored.append((-score, position, result, probability, score))
    scored.sort(key=lambda item: (item[0], item[1]))
    out = []
    for rank, (_, position, result, probability, score) in enumerate(scored[:limit]):
        item = dict(result)
        metadata = dict(item.get("metadata") or {})
        metadata["calibrated_relevance"] = round(probability, 3)
        metadata["calibrated_score"] = round(score, 4)
        metadata["similarity_rank"] = position + 1
        item["metadata"] = metadata
        out.append(item)
    return out
