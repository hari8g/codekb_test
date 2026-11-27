"""A stand-in "model" that needs no network or API key.

Demo mode exists so the whole pipeline (analysis, descriptions, search, chat,
overviews, refresh) can be exercised on a fresh install. It writes descriptions
from the words it finds in each function, so the text is rough and literal.
Switch CODEKB_LLM_PROVIDER to a real model to judge description quality.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from typing import Any, AsyncIterable

from strands.models.model import Model

from .claude_code import answer as claude_code_answer

_NODE = re.compile(r"^\s*(.+?)\s+\((function|method)\)\s*$")
_CALL = re.compile(r"\b([A-Za-z_][A-Za-z0-9_\.]*)\s*\(")
_STRING = re.compile(r"[\"']([A-Za-z][^\"'\n]{6,80})[\"']")
_COMMENT = re.compile(r"(?:#|//)\s*(.{8,120})")
_KEYWORDS = frozenset(
    "if for while return def class print len str int float list dict set range super "
    "isinstance function switch catch new await async elif else try except raise".split()
)
DEMO_NOTE = "(Demo mode: written without an AI model.)"


def _words(identifier: str) -> str:
    name = identifier.split("::")[-1]
    name = re.sub(r"_[0-9a-f]{12}(?=\.|$)", "", name)  # module ids carry a path hash
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    return re.sub(r"[_\.\s]+", " ", name).strip().lower()


def describe_function(func_id: str, source: str) -> str:
    """One literal description built from a function's own text."""
    calls: list[str] = []
    for match in _CALL.findall(source):
        short = match.split(".")[-1]
        if short not in _KEYWORDS and short not in calls and short != func_id.split(".")[-1]:
            calls.append(short)
    notes = [m.strip() for m in _COMMENT.findall(source)][:2]
    strings = [m.strip() for m in _STRING.findall(source)][:2]
    text = f"Handles {_words(func_id)}."
    if notes:
        text += " " + " ".join(n.rstrip(".") + "." for n in notes)
    if calls:
        text += " It calls " + ", ".join(_words(c) for c in calls[:6]) + "."
    if strings:
        text += " Mentions: " + "; ".join(strings) + "."
    text += " " + DEMO_NOTE
    return text.replace('"', "'").replace("\\", " ").replace("\n", " ").replace("\t", " ")


def summarize_call_graph(prompt: str) -> str:
    """Answer the summarizer prompt: a JSON object of function id -> description."""
    lines = prompt.split("\n")
    descriptions: dict[str, str] = {}
    i = 0
    while i < len(lines):
        match = _NODE.match(lines[i])
        if match and i + 1 < len(lines) and lines[i + 1].strip() == "SOURCE:":
            func_id = match.group(1).strip()
            body: list[str] = []
            j = i + 2
            while j < len(lines) and lines[j] != "":
                body.append(lines[j])
                j += 1
            descriptions[func_id] = describe_function(func_id, "\n".join(body))
            i = j
            continue
        i += 1
    return json.dumps(descriptions)


def answer(prompt: str) -> str:
    """Route a prompt from the InvokeModel path to the right canned behaviour."""
    if "business_terms" in prompt and "entrypoint_patterns" in prompt:
        return json.dumps(
            {
                "business_terms": [],
                "technical_terms": [],
                "business_modules": [],
                "entrypoint_patterns": [],
                "confidence": 0.0,
            }
        )
    if "SOURCE:" in prompt and "full_function_id" in prompt:
        return summarize_call_graph(prompt)
    return "OK"


_MARKER = re.compile(r"<<<[A-Z_0-9a-f]*(?:BEGIN|END)>>>\n?")


def _format_hits(tool_text: str) -> str:
    """Turn the search tool's JSON into a short readable list."""
    cleaned = _MARKER.sub("", tool_text)
    try:
        hits = json.loads(cleaned)
    except ValueError:
        return "```\n" + cleaned[:3000] + "\n```"
    if not isinstance(hits, list) or not hits:
        return "No matching components were found."
    lines = []
    for hit in hits[:5]:
        if not isinstance(hit, dict):
            continue
        name = str(hit.get("id", "")).split("::")[-1]
        desc = _MARKER.sub("", str(hit.get("description", ""))).strip()
        where = str(hit.get("file_path", "")).split("/")[-1]
        lines.append(f"- `{name}` ({where}): {desc}")
    return "\n".join(lines) or "No matching components were found."


class DemoModel(Model):
    """Agent model for demo mode: one search, then a plain summary of the hits."""

    def __init__(self, **config: Any) -> None:
        self._config = {"model_id": "demo-model", **config}

    def update_config(self, **model_config: Any) -> None:
        self._config.update(model_config)

    def get_config(self) -> Any:
        return self._config

    async def structured_output(self, output_model, prompt, system_prompt=None, **kwargs):  # type: ignore[override]
        raise NotImplementedError("Demo mode does not support structured output.")
        yield {}  # pragma: no cover

    @staticmethod
    def _last_user(messages: list) -> tuple[str, str]:
        """Return (kind, text): kind is 'tool' when the last turn is a tool result."""
        if not messages:
            return "user", ""
        tool_text, user_text = [], []
        for block in messages[-1].get("content", []):
            if "toolResult" in block:
                for part in block["toolResult"].get("content", []):
                    if "text" in part:
                        tool_text.append(part["text"])
            elif "text" in block:
                user_text.append(block["text"])
        if tool_text:
            return "tool", "\n".join(tool_text)
        return "user", "\n".join(user_text)

    @staticmethod
    def _question(messages: list) -> str:
        for message in reversed(messages):
            if message.get("role") != "user":
                continue
            for block in message.get("content", []):
                if "text" in block:
                    return block["text"]
        return ""

    async def stream(  # type: ignore[override]
        self, messages, tool_specs=None, system_prompt=None, **kwargs: Any
    ) -> AsyncIterable[dict]:
        kind, text = self._last_user(messages)
        tool_names = {spec.get("name") for spec in (tool_specs or [])}
        yield {"messageStart": {"role": "assistant"}}

        if kind == "user" and "semantic_search" in tool_names:
            yield {
                "contentBlockStart": {
                    "start": {
                        "toolUse": {
                            "name": "semantic_search",
                            "toolUseId": f"demo-{uuid.uuid4().hex[:12]}",
                        }
                    }
                }
            }
            yield {
                "contentBlockDelta": {
                    "delta": {"toolUse": {"input": json.dumps({"query": text[:500], "limit": 5})}}
                }
            }
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "tool_use"}}
        else:
            if kind == "tool":
                formatted = _format_hits(text)
                reply = await asyncio.to_thread(
                    claude_code_answer, self._question(messages), formatted or text
                )
                if not reply:
                    reply = (
                        "**Demo mode.** No AI model is configured, so these are the closest "
                        "search results for your question, not a reasoned answer.\n\n"
                        f"{formatted}\n\n"
                        "Set `CODEKB_LLM_PROVIDER` to `anthropic` or `openai` for real answers."
                    )
            else:
                reply = (
                    "# Demo output\n\nNo AI model is configured, so this document could not be "
                    "written. Set `CODEKB_LLM_PROVIDER` to `anthropic` or `openai` and generate "
                    "it again.\n"
                )
            yield {"contentBlockStart": {"start": {}}}
            yield {"contentBlockDelta": {"delta": {"text": reply}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "end_turn"}}

        yield {
            "metadata": {
                "usage": {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0},
                "metrics": {"latencyMs": 0},
            }
        }
