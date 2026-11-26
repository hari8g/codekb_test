"""Decision point: will a developer task need this function?

Upstream answers with a points formula and a hard cut: below 25 points a
function is "low" and may be skipped. This module keeps the same signals but
returns a probability.

Two backends:

prior    Before any calibration. The upstream points are mapped onto a
         probability, then pulled toward 0.5 for functions the call graph says
         nothing about. A function with no callers and no callees has only its
         name and folder as evidence, and that is weak evidence either way.
learned  After calibration against Git history (history.py). Two candidates
         are fitted on the older half of the history and scored on the newer
         half: the prior rescaled (same ordering, corrected confidence), and a
         logistic model over all the signals. The better one is used, and only
         if it beats the prior.

Bands: 0.8 and above is likely relevant, 0.2 and below is likely irrelevant,
anything between is uncertain. Only "likely irrelevant" is ever skipped.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np

from ..analysis.business_relevance_analyzer import BusinessRelevanceAnalyzer
from ..core.models import SPACE_SEP, Component, ComponentType
from .mathutil import predict_logistic, sigmoid

SKIP_AT_OR_BELOW = 0.2
RELEVANT_AT_OR_ABOVE = 0.8
# Prior mapping: the upstream cut at 25 points lands near 0.27, 50 near 0.73.
_PRIOR_MIDPOINT = 37.5
_PRIOR_SCALE = 12.5
# How much of the keyword evidence survives when the call graph is silent.
_ORPHAN_WEIGHT = 0.4

EXTRA_FEATURES = ("orphan", "probable_callers", "log_lines", "prior_logit")

_LABELS = {
    "call_depth": "levels of calls beneath it",
    "fan_in": "called by other functions",
    "fan_out": "calls other functions",
    "generic_business_name_hits": "business words in its name",
    "repo_business_name_hits": "this repository's business words in its name",
    "generic_business_path_hits": "business folder or file name",
    "repo_business_path_hits": "this repository's business folders",
    "repo_entrypoint_hits": "matches an entry-point pattern",
    "domain_concepts": "domain concepts detected",
    "business_facing_patterns": "controller or service pattern",
    "documentation": "has a doc comment",
    "public_visibility": "public",
    "complexity": "branching complexity",
    "substantial_implementation": "20 lines or more",
    "very_small_implementation": "3 lines or fewer",
    "generic_technical_name_hits": "technical words in its name",
    "repo_technical_name_hits": "this repository's technical words in its name",
    "generic_technical_path_hits": "technical folder",
    "orphan": "no callers and no callees found",
    "probable_callers": "probable callers the analyzer could not confirm",
    "log_lines": "size",
}


def band_for(probability: float) -> str:
    if probability >= RELEVANT_AT_OR_ABOVE:
        return "likely_relevant"
    if probability <= SKIP_AT_OR_BELOW:
        return "likely_irrelevant"
    return "uncertain"


def _relative_path(component: Component, source_root: Path | None) -> str:
    path = Path(component.file_path)
    if source_root is not None:
        try:
            return path.relative_to(source_root).as_posix()
        except ValueError:
            pass
    return path.name if path.is_absolute() else path.as_posix()


def compute(
    components: list[Component],
    call_graph: dict[str, list[Any]],
    business_context: dict[str, Any] | None,
    source_root: Path | None,
    probable_callers: dict[str, float],
    probable_links: dict[str, float],
    model: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Score every function and method. Returns one row per callable."""
    analyzer = BusinessRelevanceAnalyzer(business_context)
    callables = [
        c for c in components if c.type in (ComponentType.FUNCTION, ComponentType.METHOD)
    ]
    callable_ids = {c.id for c in callables}
    graph = analyzer._normalize_call_graph(call_graph, callable_ids)
    reverse = analyzer._build_reverse_graph(graph)
    depths = analyzer._calculate_depths(graph)

    rows: list[dict[str, Any]] = []
    for component in callables:
        fan_out = len(graph.get(component.id, []))
        fan_in = len(reverse.get(component.id, []))
        depth = depths.get(component.id, 0)

        # The fixed score, exactly as upstream computes it, for comparison.
        fixed = analyzer._score_contributions(component, depth, fan_in, fan_out)
        fixed_score = max(0.0, min(100.0, sum(fixed.values())))

        # The calibrated signals read the name without the space prefix and the
        # path relative to the repository. Upstream matches keywords against the
        # full id and the absolute path, so a space called "payments" or a
        # checkout under /home/me/build/ shifts every score.
        local_id = component.id.split(SPACE_SEP, 1)[-1]
        view = SimpleNamespace(
            id=local_id,
            file_path=_relative_path(component, source_root),
            attributes=component.attributes,
            business_behavior=component.business_behavior,
            line_number=component.line_number,
            end_line_number=component.end_line_number,
        )
        features = analyzer._score_contributions(view, depth, fan_in, fan_out)
        lines = component.attributes.line_count or (
            component.end_line_number - component.line_number + 1
        )
        probable = float(probable_callers.get(component.id, 0.0))
        # Orphan: neither the analyzer nor the probable edges connect it to anything.
        linked = float(probable_links.get(component.id, 0.0)) >= 0.5
        features["orphan"] = 1.0 if (fan_in == 0 and fan_out == 0 and not linked) else 0.0
        features["probable_callers"] = round(probable, 3)
        features["log_lines"] = round(float(np.log1p(max(lines, 0))), 3)

        probability, reasons = _prior(features)
        # The prior on the log-odds scale. A "rescaled" model keeps the prior's
        # ordering and only corrects how confident it is.
        clipped = min(max(probability, 1e-4), 1 - 1e-4)
        features["prior_logit"] = round(float(np.log(clipped / (1 - clipped))), 4)
        if model is not None:
            vector = np.array([[features.get(name, 0.0) for name in model["features"]]])
            probability = float(predict_logistic(model, vector)[0])
            if model.get("kind") == "rescaled":
                reasons = reasons + ["rescaled to match how often such functions changed"]
            else:
                reasons = _learned_reasons(model, features)

        rows.append(
            {
                "component_id": component.id,
                "probability": round(probability, 4),
                "band": band_for(probability),
                "fixed_score": round(fixed_score, 1),
                "fixed_tier": analyzer._tier_for_score(fixed_score),
                "features": features,
                "reasons": reasons,
            }
        )
    return rows


def _prior(features: dict[str, float]) -> tuple[float, list[str]]:
    points = sum(v for k, v in features.items() if k not in EXTRA_FEATURES)
    probability = float(sigmoid((points - _PRIOR_MIDPOINT) / _PRIOR_SCALE))
    reasons = [
        f"{_LABELS[name]} ({value:+.0f})"
        for name, value in sorted(features.items(), key=lambda kv: -abs(kv[1]))
        if name not in EXTRA_FEATURES and value
    ][:4]
    if features.get("orphan"):
        probability = 0.5 + (probability - 0.5) * _ORPHAN_WEIGHT
        reasons.insert(0, "no callers or callees found, so the evidence is weak")
    elif features.get("probable_callers"):
        reasons.append("has probable callers the analyzer could not confirm")
    return probability, reasons


def _learned_reasons(model: dict[str, Any], features: dict[str, float]) -> list[str]:
    parts = []
    for name, mean, std, weight in zip(model["features"], model["mean"], model["std"], model["w"]):
        effect = weight * (features.get(name, 0.0) - mean) / std
        if abs(effect) >= 0.05:
            parts.append((effect, name))
    parts.sort(key=lambda item: -abs(item[0]))
    return [
        f"{_LABELS.get(name, name)} ({'raises' if effect > 0 else 'lowers'} it)"
        for effect, name in parts[:4]
    ]


def feature_names() -> list[str]:
    """Stable feature order for training."""
    return [name for name in _LABELS]


def prior_from_features(features: dict[str, float]) -> float:
    """The prior probability for a stored feature row."""
    return _prior({k: v for k, v in features.items() if k != "prior_logit"})[0]
