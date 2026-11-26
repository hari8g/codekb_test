"""Decision point: does this call site reach that function?

Upstream resolves calls by name and by the variable types it can track. When it
cannot tell, it drops the call, on the view that a wrong arrow is worse than a
missing one. That is a sound rule for a yes-or-no graph, but it throws away
calls it was nearly sure about: a module-level `orders = OrderService()` is not
tracked, so `orders.place_order()` yields no edge.

This module keeps every edge and attaches a confidence:

resolved   Edges the upstream analyzer found. High confidence, except a
           `self.x()` call that was linked to a method of another class.
probable   Call sites the analyzer left unresolved, matched here by name and
           by evidence in the file (what the receiver was assigned from, what
           it is called, whether the target is in the same file).

The confidences are stated priors. They are not yet checked against outcomes.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..core.models import Component, ComponentType

MIN_CONFIDENCE = 0.2
RESOLVED = 0.95
RESOLVED_SUSPECT = 0.35

_CALL = re.compile(r"(?<![\w.])([A-Za-z_]\w*(?:\s*\.\s*[A-Za-z_]\w*)*)\s*\(")
# A name followed by "(" right after one of these words is being defined, not called.
_DEFINITION = re.compile(r"(?:\bdef|\bfunction|\bfunc|\bfn|\bfun|\bclass|\bsub)\s+$")
# Languages where a bare call inside a class can reach another member of that class.
_BARE_REACHES_MEMBERS = frozenset({"java", "csharp", "cpp", "kotlin", "dart", "c", "php"})
_SELF = {"self", "this", "cls"}
_NOT_CALLS = frozenset(
    """if for while switch catch return print len str int float bool list dict set tuple range
    super isinstance type def class function elif else try except raise new await async assert
    with lambda yield in not and or sizeof typeof instanceof echo require include import from
    throw throws do case when match fn func let var const void public private protected static
    get items keys values append extend join split format strip replace open close read write
    map filter reduce sum min max abs round sorted reversed enumerate zip any all info debug
    warning error log push pop then catch finally toString equals hashCode valueOf""".split()
)


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _read_lines(path: Path, cache: dict[Path, list[str]]) -> list[str]:
    if path not in cache:
        try:
            cache[path] = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            cache[path] = []
    return cache[path]


def _resolve_path(component: Component, source_root: Path | None) -> Path:
    path = Path(component.file_path)
    if not path.is_absolute() and source_root is not None:
        path = source_root / path
    return path


def _class_name(component: Component) -> str | None:
    parent = component.parent_component
    return parent.split(".")[-1] if parent else None


def _receiver_type(receiver: str, file_text: str) -> str | None:
    """Class the receiver was assigned from or declared as, if the file says so."""
    name = re.escape(receiver)
    patterns = (
        rf"\b{name}\s*(?::\s*[\w\.\[\], ]+)?=\s*(?:new\s+)?([A-Z]\w*)\s*\(",  # x = Foo(  /  x = new Foo(
        rf"\b{name}\s*:\s*([A-Z]\w*)\b",  # x: Foo
        rf"\b([A-Z]\w*)(?:<[^>]*>)?\s+{name}\s*[=;,)]",  # Foo x =   /  Foo x;
    )
    for pattern in patterns:
        match = re.search(pattern, file_text)
        if match:
            return match.group(1)
    return None


def compute(
    components: list[Component],
    call_graph: dict[str, list[Any]],
    source_root: Path | None,
) -> list[dict[str, Any]]:
    """Return every edge with a confidence: resolved ones first, then probable ones."""
    callables = [
        c for c in components if c.type in (ComponentType.FUNCTION, ComponentType.METHOD)
    ]
    by_id = {c.id: c for c in callables}
    by_name: dict[str, list[Component]] = {}
    for component in callables:
        by_name.setdefault(component.get_simple_name(), []).append(component)

    file_cache: dict[Path, list[str]] = {}
    edges: list[dict[str, Any]] = []
    class_ids = {
        c.id for c in components if c.type not in (ComponentType.FUNCTION, ComponentType.METHOD)
    }
    by_file: dict[Path, list[Component]] = {}
    for component in callables:
        by_file.setdefault(_resolve_path(component, source_root), []).append(component)

    for caller in callables:
        path = _resolve_path(caller, source_root)
        lines = _read_lines(path, file_cache)
        body_lines = lines[caller.line_number - 1 : caller.end_line_number]
        # A function defined inside this one makes its own calls; blank its lines
        # so they are not counted as this function's.
        for inner in by_file.get(path, ()):
            if (
                inner.id != caller.id
                and inner.line_number > caller.line_number
                and inner.end_line_number <= caller.end_line_number
            ):
                first = inner.line_number - caller.line_number + 1  # keep the def line out too
                last = inner.end_line_number - caller.line_number
                for index in range(max(first - 1, 0), min(last + 1, len(body_lines))):
                    body_lines[index] = ""
        body = "\n".join(body_lines)
        file_text = "\n".join(lines)
        caller_class = _class_name(caller)

        resolved_targets: set[str] = set()
        resolved_names: set[str] = set()
        for call in call_graph.get(caller.id, []) or []:
            callee_id = call[0] if isinstance(call, (list, tuple)) else call
            callee = by_id.get(callee_id)
            if callee is None or callee_id in resolved_targets:
                continue
            resolved_targets.add(callee_id)
            name = callee.get_simple_name()
            resolved_names.add(name)
            confidence, reason = RESOLVED, "resolved by the analyzer"
            callee_class = _class_name(callee)
            if (
                re.search(rf"\b(?:self|this)\s*\.\s*{re.escape(name)}\s*\(", body)
                and callee_class
                and caller_class
                and callee_class != caller_class
            ):
                confidence = RESOLVED_SUSPECT
                reason = (
                    f"written as a call on its own object, but linked to {callee_class}, "
                    f"a different class from {caller_class}"
                )
            edges.append(
                {
                    "caller": caller.id,
                    "callee": callee_id,
                    "confidence": confidence,
                    "kind": "resolved",
                    "call_name": name,
                    "reason": reason,
                }
            )

        best: dict[str, dict[str, Any]] = {}
        own_name = caller.get_simple_name()
        for match in _CALL.finditer(body):
            if _DEFINITION.search(body[max(0, match.start() - 12) : match.start()]):
                continue
            expression = re.sub(r"\s+", "", match.group(1))
            parts = expression.split(".")
            name = parts[-1]
            if name in resolved_names or name in _NOT_CALLS or len(name) < 3:
                continue
            receiver = parts[-2] if len(parts) > 1 else None
            if name.startswith("__") or (name == own_name and receiver in (None, *_SELF)):
                continue  # special methods and plain recursion tell us nothing new
            candidates = [c for c in by_name.get(name, []) if c.id != caller.id]
            if receiver is None:
                candidates = [
                    c for c in candidates if _bare_call_can_reach(caller, c, class_ids)
                ]
            if not candidates:
                continue
            for candidate, confidence, reason in _score(
                candidates, receiver, caller, caller_class, path, file_text, source_root
            ):
                if confidence < MIN_CONFIDENCE or candidate.id in resolved_targets:
                    continue
                current = best.get(candidate.id)
                if current is None or confidence > current["confidence"]:
                    best[candidate.id] = {
                        "caller": caller.id,
                        "callee": candidate.id,
                        "confidence": round(confidence, 2),
                        "kind": "probable",
                        "call_name": expression,
                        "reason": reason,
                    }
        edges.extend(best.values())
    return edges


def _bare_call_can_reach(caller: Component, candidate: Component, class_ids: set[str]) -> bool:
    """Whether `name()` with no receiver, written in ``caller``, could mean ``candidate``."""
    parent = candidate.parent_component
    if not parent:
        return True  # a top-level function
    if parent in class_ids:
        # A method: only its own class's members, and only in languages that allow it.
        return (
            parent == caller.parent_component
            and (caller.language or "").lower() in _BARE_REACHES_MEMBERS
        )
    # A function nested in another function: visible to that function and its siblings.
    return parent in (caller.id, caller.parent_component)


def _score(
    candidates: list[Component],
    receiver: str | None,
    caller: Component,
    caller_class: str | None,
    caller_path: Path,
    file_text: str,
    source_root: Path | None,
) -> list[tuple[Component, float, str]]:
    count = len(candidates)
    share = 1.0 / count
    out: list[tuple[Component, float, str]] = []

    if receiver in _SELF:
        same = [c for c in candidates if _class_name(c) == caller_class and caller_class]
        if same:
            return [(c, 0.9, f"call on its own object, and {caller_class} has this method") for c in same]
        # Possibly inherited: weak evidence spread over the candidates.
        return [(c, min(0.3, share * 0.5), "call on its own object; may be inherited") for c in candidates]

    if receiver is None:
        same_file = [c for c in candidates if _resolve_path(c, source_root) == caller_path]
        if same_file:
            return [(c, 0.9 / len(same_file), "defined in the same file") for c in same_file]
        functions = [c for c in candidates if not c.parent_component] or candidates
        imported = [c for c in functions if Path(str(c.file_path)).stem in file_text]
        if len(imported) == 1:
            return [(imported[0], 0.8, "its module is named in this file")]
        if len(functions) == 1:
            return [(functions[0], 0.6, "the only function with this name in the repository")]
        return [(c, min(0.4, 1.0 / len(functions)), f"one of {len(functions)} functions with this name") for c in functions]

    declared = _receiver_type(receiver, file_text)
    if declared:
        typed = [c for c in candidates if _class_name(c) == declared]
        if typed:
            return [(c, 0.9, f"'{receiver}' is assigned from or declared as {declared} in this file") for c in typed]

    receiver_norm = _norm(receiver).rstrip("s")
    for candidate in candidates:
        class_name = _class_name(candidate)
        class_norm = _norm(class_name or "")
        if class_norm and len(receiver_norm) >= 4 and (receiver_norm in class_norm or class_norm in receiver_norm):
            out.append((candidate, 0.45, f"'{receiver}' resembles the class name {class_name}"))
    if out:
        return out
    if count == 1:
        return [(candidates[0], 0.5, "the only method with this name in the repository")]
    if count <= 4:
        return [(c, share * 0.8, f"one of {count} methods with this name") for c in candidates]
    return []
