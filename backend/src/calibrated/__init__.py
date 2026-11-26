"""Calibrated decision layer.

Upstream CodeKB makes several yes-or-no decisions with hand-set rules: is this
function worth describing, does this call point at that function, is this
search result the answer. None of them reports how sure it is, and none is
checked against what later turned out to be true.

This package puts those decisions behind one interface. Each decision returns a
value together with a probability, is written to a log, and can be scored
against outcomes mined from the repository's own Git history.

Decision points:

    relevance   Will a developer task need this function?         (relevance.py)
    edge        Does this call site reach that function?          (edges.py)
    match       Does this search result set contain the answer?   (search.py)

Modes (CODEKB_CALIBRATED, or the console toggle):

    off      Upstream behaviour only. Nothing is computed.
    observe  Upstream behaviour decides. Calibrated decisions are computed and
             logged next to it so the two can be compared. This is the default.
    on       Calibrated decisions take effect: which functions are skipped,
             how search results are ordered, which dependencies are reported.
"""

from __future__ import annotations

import os

MODES = ("off", "observe", "on")


def default_mode() -> str:
    value = (os.environ.get("CODEKB_CALIBRATED") or "observe").strip().lower()
    return value if value in MODES else "observe"


def get_mode() -> str:
    from .store import get_store

    value = get_store().get_setting("mode")
    return value if value in MODES else default_mode()


def set_mode(mode: str) -> str:
    from .store import get_store

    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    get_store().set_setting("mode", mode)
    return mode
