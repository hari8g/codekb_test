"""Render a context pack as the prompt handed to a coding agent."""

from __future__ import annotations

from typing import Any

from . import policies
from .intent import LABELS


def _percent(value: float) -> str:
    return f"{round(value * 100)}%"


def markdown(pack: dict[str, Any], for_agent: bool = True) -> str:
    route = pack["route"]
    lines: list[str] = ["# Task", "", pack["request"], ""]

    if len(pack["stages"]) > 1:
        lines += ["Work through it in this order:", ""]
        for stage in pack["stages"]:
            after = f" (after step {stage['after']})" if stage["after"] else ""
            lines.append(f"{stage['order']}. {stage['text']}{after}")
        lines.append("")

    reading = ", ".join(f"{LABELS[r['intent']]} {_percent(r['probability'])}" for r in route["ranked"] if r["probability"] >= 0.05)
    lines += [
        "# How this context was chosen",
        "",
        f"- Reading of the task: {reading}.",
        f"- Confidence in that reading: {route['confidence']}. Scope: {route['scope'].replace('_', ' ')}. Risk: {route['risk']}.",
        f"- Budget: about {pack['budget']['used']:,} of {pack['budget']['total']:,} tokens, {len(pack['items'])} items"
        + (f", {len(pack['dropped'])} left out for space." if pack["dropped"] else "."),
        f"- Completeness: {pack['sufficiency']['value']}. {pack['sufficiency']['reason']}",
    ]
    if pack["provenance"]["commit"]:
        lines.append(f"- Indexed at commit {pack['provenance']['commit'][:12]}. Line numbers refer to that commit.")
    lines.append("")
    if pack["open_lookups"]:
        lines += ["Open points to settle before or while working:", ""] + [f"- {point}" for point in pack["open_lookups"]] + [""]

    lines += ["# Context", ""]
    for kind in policies.KINDS:
        items = [i for i in pack["items"] if i["kind"] == kind]
        if not items:
            continue
        lines += [f"## {policies.KIND_TITLES[kind]}", ""]
        for item in items:
            where = item["file"] + (f":{item['start']}-{item['end']}" if item["start"] else "")
            lines.append(f"### `{item['title']}` ({where})")
            reasons = item["why"] + ("; it also " + " and ".join(item["also"]) if item["also"] else "")
            lines.append(f"Why it is here: {reasons}. Source: {item['origin']}.")
            if item["tier"] == 2 and item["component_id"]:
                lines.append("Shown as a summary. Open the file if you need the body.")
            lines += ["", f"```{item['language']}", item["text"], "```", ""]

    if pack["dropped"]:
        lines += ["## Left out for space", ""]
        lines += [f"- `{d['title']}` in {d['file']} ({policies.KIND_TITLES[d['kind']].lower()})" for d in pack["dropped"][:12]]
        lines.append("")

    if for_agent:
        lines += [
            "# Working agreement",
            "",
            "- Start from the code listed first. Items marked probable or doubtful are unconfirmed links: check them before relying on them.",
            "- This pack is a starting point chosen within a budget. Read further files when you need to.",
            "- Follow the patterns in the neighbouring code and existing tests. Add or update tests for what you change.",
            "- Keep the change to what the task asks. Do not reformat or rename unrelated code.",
            "- Finish with a short summary: what you changed, in which files, and anything you could not verify.",
            "",
        ]
    return "\n".join(lines)
