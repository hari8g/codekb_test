"""SQLite stand-in for the S3 Vectors client methods CodeKB uses.

One table holds key, vector (float32 bytes) and metadata (JSON). A query loads
the candidate rows, computes cosine distance with numpy and returns the nearest.
This is an exact search, which is fine up to a few hundred thousand vectors on
a laptop; S3 Vectors is approximate and built for far more.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

import numpy as np

from .errors import NotFoundException


class _Exceptions:
    NotFoundException = NotFoundException


def _matches(metadata: dict, flt: Any) -> bool:
    """Evaluate the subset of the S3 Vectors filter language CodeKB sends."""
    if not flt:
        return True
    for field, condition in flt.items():
        if field == "$and":
            if not all(_matches(metadata, sub) for sub in condition):
                return False
            continue
        if field == "$or":
            if not any(_matches(metadata, sub) for sub in condition):
                return False
            continue
        present = field in metadata
        value = metadata.get(field)
        if not isinstance(condition, dict):
            condition = {"$eq": condition}
        for op, operand in condition.items():
            if op == "$eq":
                ok = present and value == operand
            elif op == "$ne":
                ok = value != operand
            elif op == "$in":
                ok = present and value in operand
            elif op == "$nin":
                ok = value not in operand
            elif op == "$exists":
                ok = present == bool(operand)
            elif op in ("$gt", "$gte", "$lt", "$lte"):
                if not present or value is None:
                    ok = False
                else:
                    ok = {
                        "$gt": value > operand,
                        "$gte": value >= operand,
                        "$lt": value < operand,
                        "$lte": value <= operand,
                    }[op]
            else:
                raise ValueError(f"Unsupported filter operator: {op}")
            if not ok:
                return False
    return True


class LocalVectors:
    exceptions = _Exceptions()

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._connections: dict[str, sqlite3.Connection] = {}

    def _db(self, bucket: str, index: str) -> sqlite3.Connection:
        name = f"{bucket}__{index}.sqlite"
        with self._lock:
            conn = self._connections.get(name)
            if conn is None:
                conn = sqlite3.connect(self.folder / name, check_same_thread=False)
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS vectors ("
                    "key TEXT PRIMARY KEY, space_id TEXT, dim INTEGER, "
                    "data BLOB NOT NULL, metadata TEXT NOT NULL)"
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_space ON vectors(space_id)")
                conn.commit()
                self._connections[name] = conn
            return conn

    # ── writes ──────────────────────────────────────────────────────────

    def put_vectors(self, vectorBucketName: str, indexName: str, vectors: list, **kw: Any) -> dict:
        conn = self._db(vectorBucketName, indexName)
        rows = []
        for item in vectors:
            data = np.asarray(item["data"]["float32"], dtype=np.float32)
            metadata = item.get("metadata") or {}
            rows.append(
                (
                    item["key"],
                    metadata.get("space_id"),
                    int(data.shape[0]),
                    data.tobytes(),
                    json.dumps(metadata),
                )
            )
        with self._lock:
            conn.executemany(
                "INSERT INTO vectors(key, space_id, dim, data, metadata) VALUES (?,?,?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET space_id=excluded.space_id, dim=excluded.dim, "
                "data=excluded.data, metadata=excluded.metadata",
                rows,
            )
            conn.commit()
        return {}

    def delete_vectors(self, vectorBucketName: str, indexName: str, keys: list, **kw: Any) -> dict:
        conn = self._db(vectorBucketName, indexName)
        with self._lock:
            conn.executemany("DELETE FROM vectors WHERE key = ?", [(k,) for k in keys])
            conn.commit()
        return {}

    # ── reads ───────────────────────────────────────────────────────────

    @staticmethod
    def _simple_space_filter(flt: Any) -> list[str] | None:
        """Space ids when the filter is only a space_id match, so SQL can narrow rows."""
        if not isinstance(flt, dict) or list(flt) != ["space_id"]:
            return None
        cond = flt["space_id"]
        if isinstance(cond, str):
            return [cond]
        if isinstance(cond, dict) and list(cond) == ["$eq"]:
            return [cond["$eq"]]
        if isinstance(cond, dict) and list(cond) == ["$in"]:
            return list(cond["$in"])
        return None

    def query_vectors(
        self,
        vectorBucketName: str,
        indexName: str,
        queryVector: dict,
        topK: int,
        filter: Any = None,
        returnDistance: bool = False,
        returnMetadata: bool = False,
        **kw: Any,
    ) -> dict:
        conn = self._db(vectorBucketName, indexName)
        query = np.asarray(queryVector["float32"], dtype=np.float32)
        spaces = self._simple_space_filter(filter)
        with self._lock:
            if spaces is not None:
                marks = ",".join("?" * len(spaces))
                rows = conn.execute(
                    f"SELECT key, data, metadata FROM vectors WHERE dim = ? AND space_id IN ({marks})",
                    [int(query.shape[0]), *spaces],
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT key, data, metadata FROM vectors WHERE dim = ?",
                    (int(query.shape[0]),),
                ).fetchall()
        candidates = []
        for key, blob, meta_json in rows:
            metadata = json.loads(meta_json)
            if spaces is None and not _matches(metadata, filter):
                continue
            candidates.append((key, blob, metadata))
        if not candidates:
            return {"vectors": []}

        matrix = np.frombuffer(b"".join(c[1] for c in candidates), dtype=np.float32).reshape(
            len(candidates), -1
        )
        q_norm = float(np.linalg.norm(query)) or 1.0
        norms = np.linalg.norm(matrix, axis=1)
        norms[norms == 0] = 1.0
        distances = 1.0 - (matrix @ query) / (norms * q_norm)
        order = np.argsort(distances, kind="stable")[: max(int(topK), 0)]
        results = []
        for i in order:
            entry: dict[str, Any] = {"key": candidates[i][0]}
            if returnDistance:
                entry["distance"] = float(distances[i])
            if returnMetadata:
                entry["metadata"] = candidates[i][2]
            results.append(entry)
        return {"vectors": results}

    def get_vectors(
        self,
        vectorBucketName: str,
        indexName: str,
        keys: list,
        returnMetadata: bool = False,
        returnData: bool = False,
        **kw: Any,
    ) -> dict:
        if not keys:
            return {"vectors": []}
        conn = self._db(vectorBucketName, indexName)
        marks = ",".join("?" * len(keys))
        with self._lock:
            rows = conn.execute(
                f"SELECT key, data, metadata FROM vectors WHERE key IN ({marks})", list(keys)
            ).fetchall()
        return {"vectors": [self._entry(r, returnMetadata, returnData) for r in rows]}

    def list_vectors(
        self,
        vectorBucketName: str,
        indexName: str,
        maxResults: int = 500,
        nextToken: str | None = None,
        segmentCount: int | None = None,
        segmentIndex: int | None = None,
        returnMetadata: bool = False,
        returnData: bool = False,
        **kw: Any,
    ) -> dict:
        conn = self._db(vectorBucketName, indexName)
        sql = "SELECT key, data, metadata FROM vectors WHERE key > ?"
        params: list[Any] = [nextToken or ""]
        if segmentCount and segmentCount > 1:
            sql += " AND (rowid % ?) = ?"
            params += [int(segmentCount), int(segmentIndex or 0)]
        sql += " ORDER BY key LIMIT ?"
        params.append(int(maxResults) + 1)
        with self._lock:
            rows = conn.execute(sql, params).fetchall()
        more = len(rows) > maxResults
        rows = rows[:maxResults]
        result: dict[str, Any] = {
            "vectors": [self._entry(r, returnMetadata, returnData) for r in rows]
        }
        if more and rows:
            result["nextToken"] = rows[-1][0]
        return result

    @staticmethod
    def _entry(row: tuple, with_metadata: bool, with_data: bool) -> dict:
        entry: dict[str, Any] = {"key": row[0]}
        if with_metadata:
            entry["metadata"] = json.loads(row[2])
        if with_data:
            entry["data"] = {"float32": np.frombuffer(row[1], dtype=np.float32).tolist()}
        return entry

    # ── infrastructure checks ───────────────────────────────────────────

    def get_vector_bucket(self, vectorBucketName: str, **kw: Any) -> dict:
        return {"vectorBucket": {"vectorBucketName": vectorBucketName}}

    def get_index(self, vectorBucketName: str, indexName: str, **kw: Any) -> dict:
        self._db(vectorBucketName, indexName)
        return {"index": {"indexName": indexName, "distanceMetric": "cosine"}}

    def count(self, vectorBucketName: str, indexName: str) -> int:
        conn = self._db(vectorBucketName, indexName)
        with self._lock:
            return int(conn.execute("SELECT COUNT(*) FROM vectors").fetchone()[0])
