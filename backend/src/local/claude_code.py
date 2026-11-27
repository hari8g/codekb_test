"""Answer Dev agent questions with the Claude Code login on this machine.

Demo mode has no model of its own. When the `claude` command is installed and
already signed in, chat uses that session. No API key is copied out of the
keychain. Set CODEKB_CHAT_VIA=demo to keep the placeholder answers.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess

logger = logging.getLogger(__name__)

_cached: bool | None = None


def available() -> bool:
    """True when Claude Code is installed and the current login can answer."""
    global _cached
    if _cached is not None:
        return _cached
    if os.environ.get("CODEKB_CHAT_VIA", "").strip().lower() == "demo":
        _cached = False
        return False
    if not shutil.which("claude"):
        _cached = False
        return False
    try:
        proc = subprocess.run(
            ["claude", "auth", "status"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        data = json.loads(proc.stdout or "{}")
        _cached = bool(data.get("loggedIn"))
    except (OSError, subprocess.TimeoutExpired, ValueError):
        _cached = False
    return _cached


def answer(question: str, evidence: str) -> str | None:
    """One plain-text answer, or None when Claude Code cannot answer."""
    if not available():
        return None
    prompt = (
        "Question:\n"
        f"{question.strip()[:4000]}\n\n"
        "Code search results:\n"
        f"{evidence.strip()[:12000]}\n"
    )
    try:
        proc = subprocess.run(
            [
                "claude",
                "-p",
                "--tools",
                "",
                "--permission-mode",
                "plan",
                "--permission-prompts",
                "none",
                "--strict-mcp-config",
                "--safe-mode",
                "--output-format",
                "text",
                "--system-prompt",
                "You are Dev agent. Answer the question using only the code search results "
                "in the user message. Name the files and functions you rely on. If the results "
                "are not enough, say so. Do not mention demo mode. Do not offer to edit files.",
                prompt,
            ],
            capture_output=True,
            text=True,
            timeout=120,
            cwd="/tmp",
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning(f"Claude Code answer failed: {type(e).__name__}")
        return None
    text = (proc.stdout or "").strip()
    if proc.returncode != 0 or not text:
        logger.warning("Claude Code returned no answer (exit %s)", proc.returncode)
        return None
    return text
