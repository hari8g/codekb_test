"""Storage for compiled packs and Claude Code runs."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS packs (
    id TEXT PRIMARY KEY, space_id TEXT NOT NULL, ts REAL NOT NULL, request TEXT NOT NULL, pack TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_packs_space ON packs(space_id, ts);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, pack_id TEXT NOT NULL, space_id TEXT NOT NULL, ts REAL NOT NULL,
    status TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_runs_space ON runs(space_id, ts);
"""


class RiafStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def save_pack(self, pack: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO packs VALUES (?,?,?,?,?)",
                (pack["id"], pack["space_id"], pack["created_at"], pack["request"], json.dumps(pack)),
            )
            self._conn.commit()

    def get_pack(self, pack_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT pack FROM packs WHERE id = ?", (pack_id,)).fetchone()
        return json.loads(row["pack"]) if row else None

    def recent_packs(self, space_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, ts, request FROM packs WHERE space_id = ? ORDER BY ts DESC LIMIT ?", (space_id, limit)
            ).fetchall()
        return [dict(row) for row in rows]

    def save_run(self, run_id: str, pack_id: str, space_id: str, status: str, detail: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO runs VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                "status = excluded.status, detail = excluded.detail",
                (run_id, pack_id, space_id, time.time(), status, json.dumps(detail)),
            )
            self._conn.commit()

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if not row:
            return None
        item = dict(row)
        item["detail"] = json.loads(item["detail"])
        return item

    def recent_runs(self, space_id: str, limit: int = 10) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM runs WHERE space_id = ? ORDER BY ts DESC LIMIT ?", (space_id, limit)
            ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["detail"] = json.loads(item["detail"])
            out.append(item)
        return out

    def delete_run(self, run_id: str) -> dict[str, Any] | None:
        run = self.get_run(run_id)
        if not run:
            return None
        with self._lock:
            self._conn.execute("DELETE FROM runs WHERE id = ?", (run_id,))
            self._conn.commit()
        return run

    def delete_matching(self, space_id: str, statuses: set[str]) -> list[dict[str, Any]]:
        """Delete runs in this repository whose status is one of ``statuses``."""
        allowed = tuple(sorted(statuses))
        if not allowed:
            return []
        marks = ",".join("?" for _ in allowed)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM runs WHERE space_id = ? AND status IN ({marks})",
                (space_id, *allowed),
            ).fetchall()
            if not rows:
                return []
            self._conn.execute(
                f"DELETE FROM runs WHERE space_id = ? AND status IN ({marks})",
                (space_id, *allowed),
            )
            self._conn.commit()
        out = []
        for row in rows:
            item = dict(row)
            item["detail"] = json.loads(item["detail"])
            out.append(item)
        return out


_store: RiafStore | None = None
_lock = threading.Lock()


def get_store() -> RiafStore:
    global _store
    with _lock:
        if _store is None:
            from ..local import data_dir

            _store = RiafStore(data_dir() / "riaf.sqlite")
        return _store


def reset_store() -> None:
    global _store
    with _lock:
        _store = None
