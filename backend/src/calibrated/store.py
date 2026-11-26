"""SQLite storage for the calibrated layer: settings, decisions, results, models."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable

_SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    space_id TEXT NOT NULL,
    point TEXT NOT NULL,
    subject TEXT NOT NULL,
    value TEXT NOT NULL,
    probability REAL NOT NULL,
    fixed_value TEXT,
    backend TEXT NOT NULL,
    mode TEXT NOT NULL,
    detail TEXT NOT NULL,
    outcome TEXT,
    outcome_ts REAL
);
CREATE INDEX IF NOT EXISTS idx_decisions_space ON decisions(space_id, point, ts);
CREATE TABLE IF NOT EXISTS relevance (
    space_id TEXT NOT NULL,
    component_id TEXT NOT NULL,
    probability REAL NOT NULL,
    band TEXT NOT NULL,
    fixed_score REAL NOT NULL,
    fixed_tier TEXT NOT NULL,
    features TEXT NOT NULL,
    reasons TEXT NOT NULL,
    PRIMARY KEY (space_id, component_id)
);
CREATE TABLE IF NOT EXISTS edges (
    space_id TEXT NOT NULL,
    caller TEXT NOT NULL,
    callee TEXT NOT NULL,
    confidence REAL NOT NULL,
    kind TEXT NOT NULL,
    call_name TEXT NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (space_id, caller, callee)
);
CREATE TABLE IF NOT EXISTS space_state (
    space_id TEXT PRIMARY KEY,
    version TEXT NOT NULL,
    computed_at REAL NOT NULL,
    backend TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS models (
    space_id TEXT NOT NULL,
    point TEXT NOT NULL,
    model TEXT NOT NULL,
    trained_at REAL NOT NULL,
    PRIMARY KEY (space_id, point)
);
CREATE TABLE IF NOT EXISTS calibration_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    space_id TEXT NOT NULL,
    ts REAL NOT NULL,
    status TEXT NOT NULL,
    report TEXT NOT NULL
);
"""


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def _all(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, tuple(params)).fetchall()

    def _run(self, sql: str, params: Iterable[Any] = ()) -> None:
        with self._lock:
            self._conn.execute(sql, tuple(params))
            self._conn.commit()

    # ── settings ────────────────────────────────────────────────────────

    def get_setting(self, key: str) -> str | None:
        rows = self._all("SELECT value FROM settings WHERE key = ?", (key,))
        return rows[0]["value"] if rows else None

    def set_setting(self, key: str, value: str) -> None:
        self._run(
            "INSERT INTO settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    # ── decisions ───────────────────────────────────────────────────────

    def log_decisions(self, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        now = time.time()
        with self._lock:
            self._conn.executemany(
                "INSERT INTO decisions(ts, space_id, point, subject, value, probability, "
                "fixed_value, backend, mode, detail) VALUES (?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        now,
                        r["space_id"],
                        r["point"],
                        r["subject"],
                        r["value"],
                        float(r["probability"]),
                        r.get("fixed_value"),
                        r.get("backend", "prior"),
                        r.get("mode", "observe"),
                        json.dumps(r.get("detail") or {}),
                    )
                    for r in rows
                ],
            )
            self._conn.commit()

    def decisions(self, space_id: str, point: str | None = None, limit: int = 200) -> list[dict]:
        sql = "SELECT * FROM decisions WHERE space_id = ?"
        params: list[Any] = [space_id]
        if point:
            sql += " AND point = ?"
            params.append(point)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        out = []
        for row in self._all(sql, params):
            item = dict(row)
            item["detail"] = json.loads(item["detail"])
            out.append(item)
        return out

    def decision_counts(self, space_id: str) -> dict[str, int]:
        rows = self._all(
            "SELECT point, COUNT(*) AS n FROM decisions WHERE space_id = ? GROUP BY point",
            (space_id,),
        )
        return {row["point"]: row["n"] for row in rows}

    # ── per-space results ───────────────────────────────────────────────

    def state(self, space_id: str) -> dict | None:
        rows = self._all("SELECT * FROM space_state WHERE space_id = ?", (space_id,))
        return dict(rows[0]) if rows else None

    def replace_space(
        self,
        space_id: str,
        version: str,
        backend: str,
        relevance: list[dict[str, Any]],
        edges: list[dict[str, Any]],
    ) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM relevance WHERE space_id = ?", (space_id,))
            self._conn.execute("DELETE FROM edges WHERE space_id = ?", (space_id,))
            self._conn.executemany(
                "INSERT INTO relevance VALUES (?,?,?,?,?,?,?,?)",
                [
                    (
                        space_id,
                        r["component_id"],
                        r["probability"],
                        r["band"],
                        r["fixed_score"],
                        r["fixed_tier"],
                        json.dumps(r["features"]),
                        json.dumps(r["reasons"]),
                    )
                    for r in relevance
                ],
            )
            self._conn.executemany(
                "INSERT OR REPLACE INTO edges VALUES (?,?,?,?,?,?,?)",
                [
                    (
                        space_id,
                        e["caller"],
                        e["callee"],
                        e["confidence"],
                        e["kind"],
                        e["call_name"],
                        e["reason"],
                    )
                    for e in edges
                ],
            )
            self._conn.execute(
                "INSERT INTO space_state VALUES (?,?,?,?) ON CONFLICT(space_id) DO UPDATE SET "
                "version = excluded.version, computed_at = excluded.computed_at, "
                "backend = excluded.backend",
                (space_id, version, time.time(), backend),
            )
            self._conn.commit()

    def relevance(self, space_id: str) -> list[dict]:
        out = []
        for row in self._all("SELECT * FROM relevance WHERE space_id = ?", (space_id,)):
            item = dict(row)
            item["features"] = json.loads(item["features"])
            item["reasons"] = json.loads(item["reasons"])
            out.append(item)
        return out

    def relevance_map(self, space_id: str) -> dict[str, float]:
        rows = self._all(
            "SELECT component_id, probability FROM relevance WHERE space_id = ?", (space_id,)
        )
        return {row["component_id"]: row["probability"] for row in rows}

    def edges(self, space_id: str, kind: str | None = None) -> list[dict]:
        sql = "SELECT * FROM edges WHERE space_id = ?"
        params: list[Any] = [space_id]
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        return [dict(row) for row in self._all(sql + " ORDER BY confidence DESC", params)]

    def forget_space(self, space_id: str) -> None:
        with self._lock:
            for table in ("relevance", "edges", "space_state"):
                self._conn.execute(f"DELETE FROM {table} WHERE space_id = ?", (space_id,))
            self._conn.commit()

    # ── models and calibration runs ─────────────────────────────────────

    def get_model(self, space_id: str, point: str) -> dict | None:
        rows = self._all(
            "SELECT model FROM models WHERE space_id = ? AND point = ?", (space_id, point)
        )
        return json.loads(rows[0]["model"]) if rows else None

    def save_model(self, space_id: str, point: str, model: dict) -> None:
        self._run(
            "INSERT INTO models VALUES (?,?,?,?) ON CONFLICT(space_id, point) DO UPDATE SET "
            "model = excluded.model, trained_at = excluded.trained_at",
            (space_id, point, json.dumps(model), time.time()),
        )

    def delete_models(self, space_id: str) -> None:
        self._run("DELETE FROM models WHERE space_id = ?", (space_id,))

    def start_run(self, space_id: str) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO calibration_runs(space_id, ts, status, report) VALUES (?,?,?,?)",
                (space_id, time.time(), "running", json.dumps({"step": "starting"})),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def update_run(self, run_id: int, status: str, report: dict) -> None:
        self._run(
            "UPDATE calibration_runs SET status = ?, report = ? WHERE id = ?",
            (status, json.dumps(report), run_id),
        )

    def latest_run(self, space_id: str) -> dict | None:
        rows = self._all(
            "SELECT * FROM calibration_runs WHERE space_id = ? ORDER BY id DESC LIMIT 1",
            (space_id,),
        )
        if not rows:
            return None
        item = dict(rows[0])
        item["report"] = json.loads(item["report"])
        return item


_store: Store | None = None
_store_lock = threading.Lock()


def get_store() -> Store:
    global _store
    with _store_lock:
        if _store is None:
            from ..local import data_dir

            _store = Store(data_dir() / "calibrated.sqlite")
        return _store


def reset_store() -> None:
    """Drop the cached store (tests, or after changing the data directory)."""
    global _store
    with _store_lock:
        _store = None
