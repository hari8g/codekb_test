"""Mask secrets in text before it is sent to a cloud model.

Upstream relies on an Amazon Bedrock Guardrail for this. A local instance has
no guardrail, and the model is a cloud service, so source code is masked here
first. This is a pattern-based safety net, not a guarantee: review what you
index if a repository is known to hold credentials.
"""

from __future__ import annotations

import re

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "PRIVATE_KEY",
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL
        ),
    ),
    ("AWS_ACCESS_KEY", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GITHUB_TOKEN", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b")),
    ("GITHUB_TOKEN", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{40,}\b")),
    ("GITLAB_TOKEN", re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}\b")),
    ("API_KEY", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_\-]{20,}\b")),
    ("SLACK_TOKEN", re.compile(r"\bxox[abpors]-[A-Za-z0-9\-]{10,}\b")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b")),
    ("BEARER_TOKEN", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9_\-\.=]{20,}")),
    (
        "CONNECTION_STRING",
        re.compile(r"\b[a-z][a-z0-9+]{2,}://[^\s:/@\"']+:[^\s@/\"']+@[^\s\"']+"),
    ),
]

# name = "value" assignments where the name says it is a secret.
_ASSIGNMENT = re.compile(
    r"""(?ix)
    \b([A-Za-z0-9_\-\.]*(?:password|passwd|secret|api[_\-]?key|access[_\-]?key|
        private[_\-]?key|auth[_\-]?token|client[_\-]?secret)[A-Za-z0-9_\-\.]*)
    (\s*[:=]\s*)
    (["'])([^"'\n]{6,})\3
    """
)


def mask_secrets(text: str) -> tuple[str, int]:
    """Return ``text`` with secrets replaced by ``{LABEL}`` and how many were masked."""
    if not text:
        return text, 0
    total = 0
    for label, pattern in _PATTERNS:
        text, count = pattern.subn("{" + label + "}", text)
        total += count

    def _assignment(match: re.Match[str]) -> str:
        return f"{match.group(1)}{match.group(2)}{match.group(3)}{{SECRET}}{match.group(3)}"

    text, count = _ASSIGNMENT.subn(_assignment, text)
    return text, total + count
