"""Intent router: what kind of help does this request need?

A request is rarely one clean thing. "Fix the null check and add a flag so ops
can turn it off" is a bug fix and a feature; "this module feels fragile" could
be a review or a refactor. So intent is a probability distribution, scored per
task unit, and the amount of ambiguity decides what happens next:

    single    one intent clearly leads: use its retrieval policy alone
    blended   two or three are plausible: blend their policies by weight
    probe     too flat to call: check each reading against the repository
              (do the names in the request exist?) and re-weight
    clarify   still flat after probing: compile a general pack and offer one
              question with the two leading readings

Two scorers. A lexicon scorer runs locally on every request. When a real model
is configured and the lexicon is not confident, the model is asked for the same
distribution as typed JSON and the two are combined.
"""

from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass, field
from typing import Any

from . import INTENTS

logger = logging.getLogger(__name__)

SINGLE_MAX_ENTROPY = 0.35
SINGLE_MIN_TOP = 0.70
BLEND_MAX_ENTROPY = 0.70
BLEND_FLOOR = 0.15  # an intent below this share does not contribute to a blend
HIGH_CONFIDENCE = 0.80
MEDIUM_CONFIDENCE = 0.50

LABELS = {
    "bug_fix": "bug fix",
    "feature": "new feature",
    "refactor": "refactor",
    "explain": "explain",
    "test": "tests",
    "config": "configuration",
    "review": "review",
    "other": "other",
}

# (pattern, weight). Weights are stated priors, tuned by hand on sample requests.
_LEXICON: dict[str, list[tuple[str, float]]] = {
    "bug_fix": [
        (r"\b(fix|fixes|fixing|fixed)\b", 2.4), (r"\bbugs?\b", 2.4), (r"\b(errors?|exceptions?)\b", 1.6),
        (r"\b(crash\w*|fail(s|ed|ing|ure)?|broken|breaks?)\b", 1.8), (r"\b(wrong|incorrect|unexpected)\b", 1.4),
        (r"\b(null|none|undefined|nan)\b", 0.9), (r"\b(traceback|stack ?trace|regression)\b", 2.0),
        (r"(doesn'?t|does not|isn'?t|not) work", 2.0), (r"\b(timeouts?|times out|leaks?|hangs?|deadlock)\b", 1.4),
        (r"\bshould (not|have|be|return)\b", 0.8), (r"\binstead of\b", 0.6),
    ],
    "feature": [
        (r"\b(add|adds|adding)\b", 1.7), (r"\b(implement|introduce|support|enable|allow)\w*\b", 1.9),
        (r"\bnew\b", 1.2), (r"\b(create|build)\b", 1.1), (r"\bso (that|ops|users?|we) can\b", 1.0),
        (r"\b(endpoint|option|flag|parameter|field|button|page)\b", 0.8), (r"\b(feature|capability)\b", 1.8),
    ],
    "refactor": [
        (r"\brefactor\w*\b", 3.0), (r"\b(clean ?up|tidy|simplif\w+|restructur\w+|reorgani[sz]\w+)\b", 2.2),
        (r"\b(rename|extract|inline|split|merge|dedup\w*|consolidat\w+)\b", 1.8),
        (r"\b(move|migrate|replace|moderni[sz]e)\b", 1.2), (r"\b(tech(nical)? debt|duplicat\w+|fragile|messy)\b", 1.6),
        (r"\bwithout changing behaviou?r\b", 2.0),
    ],
    "explain": [
        (r"\b(explain|describe|summari[sz]e|document)\b", 2.4), (r"\bhow (does|do|is|are)\b", 2.2),
        (r"\b(what|why|where|which) (does|do|is|are|happens)\b", 1.9), (r"\b(understand|walk me through|overview)\b", 2.0),
        (r"\?\s*$", 0.9),
    ],
    "test": [
        (r"\b(unit |integration )?tests?\b", 2.2), (r"\b(coverage|pytest|jest|junit|mock\w*|assert\w*)\b", 1.8),
        (r"\b(write|add) (a |some |more )?tests?\b", 1.6), (r"\btest cases?\b", 1.2),
    ],
    "config": [
        (r"\bconfig\w*\b", 2.2), (r"\b(settings?|env(ironment)?( var\w*)?|yaml|toml|\.env)\b", 1.6),
        (r"\b(threshold|default value|feature flag|toggle)\b", 1.3), (r"\b(deploy\w*|pipeline|docker\w*|ci)\b", 1.3),
    ],
    "review": [
        (r"\b(review|audit|assess|evaluate|inspect)\b", 2.6), (r"\b(security|vulnerab\w+|unsafe|injection)\b", 1.8),
        (r"\b(impact|risk|safe to)\b", 1.5), (r"\b(check|verify) (if|whether|that)\b", 1.2),
        (r"\bwhat (would|will) break\b", 2.0),
    ],
    "other": [],
}
_OTHER_BIAS = 1.0

# How each intent reads when offered back to the developer as a question.
READINGS = {
    "bug_fix": "fixing a bug",
    "feature": "adding something new",
    "refactor": "restructuring existing code",
    "explain": "explaining how it works",
    "test": "writing tests",
    "config": "changing configuration",
    "review": "reviewing it for problems",
    "other": "something else",
}

_VERBS = (
    "add|fix|implement|refactor|rename|write|update|remove|delete|explain|test|create|make|change|move|"
    "review|check|extract|replace|support|introduce|enable|document|clean|simplify|migrate|audit|describe"
)
_SPLIT = re.compile(
    rf"(?:\s*;\s*|\.\s+(?=[A-Z])|\s*,?\s+(?:and then|then|and also|after that|afterwards|finally)\s+|"
    rf"\s*,?\s+and\s+(?=(?:{_VERBS})\b))",
    re.IGNORECASE,
)
_ORDER = re.compile(r"\b(first|then|after that|afterwards|finally|before|once)\b", re.IGNORECASE)
_IDENT = re.compile(
    r"`([^`\n]{2,80})`"                                   # anything in backticks
    r"|\b([A-Za-z_][\w]*(?:\.[A-Za-z_]\w*)+\(?\)?)"       # dotted: Order.place_order()
    r"|\b([a-z]+(?:_[a-z0-9]+)+|[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+|[a-z]+[A-Z]\w*)\b"  # snake_case, CamelCase
    r"|\b([\w\-./]+\.(?:py|ts|tsx|js|jsx|java|kt|go|rs|cs|cpp|c|h|php|rb|tf|dart))\b"  # file paths
)
_RISK_WORDS = re.compile(
    r"\b(auth\w*|password|token|secret|permission|payment|billing|charge|refund|invoice|delete|drop|"
    r"migrat\w+|database|schema|security|encrypt\w*|prod(uction)?|pii|gdpr)\b",
    re.IGNORECASE,
)
_WIDE_WORDS = re.compile(r"\b(across|everywhere|all (the|of)|entire|whole|every|repo-?wide|codebase)\b", re.IGNORECASE)


@dataclass
class Unit:
    text: str
    depends_on: int | None = None
    probabilities: dict[str, float] = field(default_factory=dict)
    anchors: list[str] = field(default_factory=list)


def softmax(scores: dict[str, float], temperature: float = 0.8) -> dict[str, float]:
    peak = max(scores.values())
    exps = {k: math.exp((v - peak) / temperature) for k, v in scores.items()}
    total = sum(exps.values())
    return {k: v / total for k, v in exps.items()}


def entropy(probabilities: dict[str, float]) -> float:
    """Normalised entropy: 0 when one intent has everything, 1 when all are equal."""
    h = -sum(p * math.log(p) for p in probabilities.values() if p > 0)
    return h / math.log(len(probabilities))


def lexicon_scores(text: str) -> dict[str, float]:
    scores = {intent: 0.0 for intent in INTENTS}
    scores["other"] = _OTHER_BIAS
    for intent, patterns in _LEXICON.items():
        for pattern, weight in patterns:
            if re.search(pattern, text, re.IGNORECASE):
                scores[intent] += weight
    return scores


def decompose(request: str) -> list[Unit]:
    """Split a request into task units, one per thing being asked for."""
    parts = [p.strip(" ,.") for p in _SPLIT.split(request.strip()) if p and p.strip(" ,.")]
    if not parts:
        parts = [request.strip()]
    units: list[Unit] = []
    for index, part in enumerate(parts):
        depends = index - 1 if index > 0 and (_ORDER.search(part) or _ORDER.search(parts[index - 1])) else None
        units.append(Unit(text=part, depends_on=depends))
    return units


def extract_anchors(text: str) -> list[str]:
    """Names in the request that could be symbols or files in the repository."""
    found: list[str] = []
    for match in _IDENT.finditer(text):
        value = next(g for g in match.groups() if g)
        value = value.strip().rstrip("()")
        if value and value not in found:
            found.append(value)
    return found


def _combine(units: list[Unit]) -> dict[str, float]:
    """Request-level distribution: units weighted by their length."""
    weights = [max(len(u.text.split()), 1) for u in units]
    total = float(sum(weights))
    return {
        intent: sum(u.probabilities[intent] * w for u, w in zip(units, weights)) / total
        for intent in INTENTS
    }


def _band(top: float) -> str:
    if top >= HIGH_CONFIDENCE:
        return "high"
    return "medium" if top >= MEDIUM_CONFIDENCE else "low"


def _probe(probabilities: dict[str, float], grounded: int, ungrounded: int, has_error_text: bool) -> dict[str, float]:
    """Re-weight each reading by whether the repository supports it.

    Names that exist favour work on existing code. Names that do not exist yet
    favour a new feature. No names at all favours explaining or a general ask.
    """
    factor = {intent: 1.0 for intent in INTENTS}
    if grounded:
        for intent in ("bug_fix", "refactor", "test", "review"):
            factor[intent] *= 1.3
    if ungrounded:
        factor["feature"] *= 1.3
    if not grounded and not ungrounded:
        factor["explain"] *= 1.3
        factor["other"] *= 1.3
    if has_error_text:
        factor["bug_fix"] *= 1.4
    scaled = {k: probabilities[k] * factor[k] for k in INTENTS}
    total = sum(scaled.values())
    return {k: v / total for k, v in scaled.items()}


def model_scores(request: str) -> dict[str, Any] | None:
    """Ask the configured model for the same decision as typed JSON. None on any failure."""
    import os

    from ..local import aws_client, llm_provider

    if llm_provider() == "demo":
        return None
    prompt = (
        "Classify a software developer's request. Reply with JSON only, no prose.\n"
        f'Shape: {{"intent": {{{", ".join(f"{chr(34)}{i}{chr(34)}: 0.0" for i in INTENTS)}}}, '
        '"scope": "single_file|module|cross_module|repo_wide", "risk": "low|medium|high"}\n'
        "The intent values are probabilities that sum to 1. Spread them when the request mixes "
        "several kinds of work or is vague.\n\nRequest:\n" + request[:4000]
    )
    try:
        response = aws_client("bedrock-runtime").invoke_model(
            modelId=os.environ.get("CODEKB_BEDROCK_MODEL_ID") or "",
            body=json.dumps(
                {
                    "anthropic_version": "bedrock-2023-05-31",
                    "max_tokens": 300,
                    "messages": [{"role": "user", "content": prompt}],
                }
            ),
        )
        body = json.loads(response["body"].read())
        text = next((b.get("text", "") for b in body.get("content", []) if b.get("type") == "text"), "")
        data = json.loads(text[text.find("{") : text.rfind("}") + 1])
        raw = {i: max(float(data["intent"].get(i, 0.0)), 0.0) for i in INTENTS}
        total = sum(raw.values())
        if total <= 0:
            return None
        return {
            "intent": {k: v / total for k, v in raw.items()},
            "scope": data.get("scope") if data.get("scope") in ("single_file", "module", "cross_module", "repo_wide") else None,
            "risk": data.get("risk") if data.get("risk") in ("low", "medium", "high") else None,
        }
    except Exception as e:
        logger.info(f"riaf: model arbiter unavailable, using the lexicon alone: {e}")
        return None


def smooth(current: dict[str, float], prior: dict[str, float], alpha: float = 0.62) -> dict[str, float]:
    """Blend this frame with the previous one in log space.

    Streaming intent uses an exponential moving average of log-probabilities so
    a single new character cannot flip a settled reading, while a genuinely
    different request still takes over within a frame or two.
    """
    mixed: dict[str, float] = {}
    for intent in INTENTS:
        now = max(float(current.get(intent, 0.0)), 1e-6)
        was = max(float(prior.get(intent, 0.0)), 1e-6)
        mixed[intent] = math.exp((1.0 - alpha) * math.log(was) + alpha * math.log(now))
    total = sum(mixed.values())
    return {intent: value / total for intent, value in mixed.items()}


def route(request: str, ground: Any = None, use_model: bool = True, prior: dict[str, float] | None = None) -> dict[str, Any]:
    """Classify a request. ``ground(names)`` returns (found, missing, files, max_callers).

    ``prior`` is the distribution from the previous keystroke. When it is set,
    the lexicon posterior is smoothed against it before any model check. That
    is the partial-utterance cascade: a local score on every update, then the
    model only if the smoothed reading is still uncertain.
    """
    units = decompose(request)
    for unit in units:
        unit.probabilities = softmax(lexicon_scores(unit.text))
        unit.anchors = extract_anchors(unit.text)
    probabilities = _combine(units)
    smoothed = False
    if prior:
        probabilities = smooth(probabilities, prior)
        smoothed = True
    backend = "lexicon"

    anchors = extract_anchors(request)
    found, missing, files, max_callers = ground(anchors) if ground else ([], anchors, [], 0)
    has_error_text = bool(re.search(r"(Traceback|Exception|Error:|\bat [\w.$]+\(.*:\d+\))", request))

    scope_hint = risk_hint = None
    if use_model and _band(max(probabilities.values())) != "high":
        arbiter = model_scores(request)
        if arbiter:
            mixed = {k: math.sqrt(probabilities[k] * max(arbiter["intent"][k], 1e-6)) for k in INTENTS}
            total = sum(mixed.values())
            probabilities = {k: v / total for k, v in mixed.items()}
            scope_hint, risk_hint = arbiter["scope"], arbiter["risk"]
            backend = "lexicon + model"

    h = entropy(probabilities)
    top_intent = max(probabilities, key=probabilities.get)
    top = probabilities[top_intent]
    probed = False
    if h < SINGLE_MAX_ENTROPY and top > SINGLE_MIN_TOP:
        branch = "single"
    elif h < BLEND_MAX_ENTROPY:
        branch = "blended"
    else:
        probabilities = _probe(probabilities, len(found), len(missing), has_error_text)
        probed = True
        h = entropy(probabilities)
        top_intent = max(probabilities, key=probabilities.get)
        top = probabilities[top_intent]
        branch = "probe" if h < BLEND_MAX_ENTROPY else "clarify"

    ranked = sorted(probabilities.items(), key=lambda kv: -kv[1])
    question = None
    if branch == "clarify":
        named = [k for k, _ in ranked if k != "other"][:2]
        question = (
            f"I can read this two ways: {READINGS[named[0]]}, or {READINGS[named[1]]}. "
            "Which is closer to what you want?"
        )

    if _WIDE_WORDS.search(request):
        scope = "repo_wide"
    elif len(files) >= 3:
        scope = "cross_module"
    elif len(files) == 1:
        scope = "single_file"
    else:
        scope = scope_hint or "module"
    if _RISK_WORDS.search(request) or max_callers >= 8:
        risk = "high"
    elif max_callers >= 3 or top_intent in ("refactor", "config"):
        risk = "medium"
    else:
        risk = risk_hint or ("low" if top_intent in ("explain", "review", "test") else "medium")

    return {
        "request": request,
        "units": [
            {
                "text": u.text,
                "depends_on": u.depends_on,
                "probabilities": {k: round(v, 3) for k, v in u.probabilities.items()},
                "top": max(u.probabilities, key=u.probabilities.get),
                "anchors": u.anchors,
            }
            for u in units
        ],
        "probabilities": {k: round(v, 3) for k, v in probabilities.items()},
        "ranked": [{"intent": k, "label": LABELS[k], "probability": round(v, 3)} for k, v in ranked],
        "top": top_intent,
        "entropy": round(h, 3),
        "branch": branch,
        "probed": probed,
        "confidence": _band(top),
        "question": question,
        "scope": scope,
        "risk": risk,
        "anchors": {"found": found, "missing": missing, "files": files},
        "backend": backend,
        "smoothed": smoothed,
        "method": "partial-utterance cascade",
    }

