"""File-system stand-in for the S3 client methods CodeKB uses.

Objects live at ``<root>/<bucket>/<key>``. ETags are the MD5 of the content, as
on S3 for simple uploads, so the conditional writes (IfMatch / IfNoneMatch) that
CodeKB uses to claim a job behave the same way.
"""

from __future__ import annotations

import hashlib
import io
import os
import secrets
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .errors import NoSuchKey, client_error

_UPLOAD_ROUTE = "/api/local/upload/"


class _Exceptions:
    NoSuchKey = NoSuchKey


class _Paginator:
    def __init__(self, client: "LocalS3") -> None:
        self._client = client

    def paginate(self, **kwargs: Any) -> Iterator[dict]:
        yield self._client.list_objects_v2(**kwargs)


class LocalS3:
    exceptions = _Exceptions()

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._etags: dict[str, tuple[int, int, str]] = {}
        self._upload_tokens: dict[str, tuple[str, str, float]] = {}

    # ── helpers ─────────────────────────────────────────────────────────

    def _path(self, bucket: str, key: str) -> Path:
        base = (self.root / bucket).resolve()
        path = (base / key).resolve()
        if base != path and base not in path.parents:
            raise client_error("InvalidArgument", f"Invalid key: {key}", "S3")
        return path

    def _etag(self, path: Path) -> str:
        stat = path.stat()
        cached = self._etags.get(str(path))
        if cached and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
            return cached[2]
        digest = hashlib.md5(path.read_bytes(), usedforsecurity=False).hexdigest()
        etag = f'"{digest}"'
        self._etags[str(path)] = (stat.st_mtime_ns, stat.st_size, etag)
        return etag

    @staticmethod
    def _modified(path: Path) -> datetime:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)

    @staticmethod
    def _to_bytes(body: Any) -> bytes:
        if body is None:
            return b""
        if isinstance(body, bytes):
            return body
        if isinstance(body, (bytearray, memoryview)):
            return bytes(body)
        if isinstance(body, str):
            return body.encode("utf-8")
        if hasattr(body, "read"):
            data = body.read()
            return data.encode("utf-8") if isinstance(data, str) else data
        raise client_error("InvalidArgument", "Unsupported Body type", "PutObject")

    # ── object operations ───────────────────────────────────────────────

    def put_object(self, Bucket: str, Key: str, Body: Any = None, **kwargs: Any) -> dict:
        data = self._to_bytes(Body)
        path = self._path(Bucket, Key)
        with self._lock:
            exists = path.is_file()
            if_match = kwargs.get("IfMatch")
            if if_match is not None and (not exists or self._etag(path) != if_match):
                raise client_error(
                    "PreconditionFailed", "At least one precondition failed", "PutObject", 412
                )
            if kwargs.get("IfNoneMatch") == "*" and exists:
                raise client_error(
                    "PreconditionFailed", "At least one precondition failed", "PutObject", 412
                )
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
            tmp.write_bytes(data)
            os.replace(tmp, path)
            return {"ETag": self._etag(path)}

    def get_object(self, Bucket: str, Key: str, **kwargs: Any) -> dict:
        path = self._path(Bucket, Key)
        with self._lock:
            if not path.is_file():
                raise NoSuchKey(Key)
            data = path.read_bytes()
            return {
                "Body": io.BytesIO(data),
                "ETag": self._etag(path),
                "ContentLength": len(data),
                "LastModified": self._modified(path),
            }

    def head_object(self, Bucket: str, Key: str, **kwargs: Any) -> dict:
        path = self._path(Bucket, Key)
        with self._lock:
            if not path.is_file():
                raise client_error("404", "Not Found", "HeadObject", 404)
            return {
                "ETag": self._etag(path),
                "ContentLength": path.stat().st_size,
                "LastModified": self._modified(path),
            }

    def delete_object(self, Bucket: str, Key: str, **kwargs: Any) -> dict:
        path = self._path(Bucket, Key)
        with self._lock:
            if path.is_file():
                path.unlink()
                self._etags.pop(str(path), None)
                self._prune(path.parent, self.root / Bucket)
        return {}

    def delete_objects(self, Bucket: str, Delete: dict, **kwargs: Any) -> dict:
        deleted = []
        for obj in Delete.get("Objects", []):
            self.delete_object(Bucket=Bucket, Key=obj["Key"])
            deleted.append({"Key": obj["Key"]})
        return {"Deleted": deleted}

    def copy_object(self, Bucket: str, Key: str, CopySource: Any, **kwargs: Any) -> dict:
        if isinstance(CopySource, dict):
            src_bucket, src_key = CopySource["Bucket"], CopySource["Key"]
        else:
            src_bucket, _, src_key = str(CopySource).lstrip("/").partition("/")
        src = self._path(src_bucket, src_key)
        dst = self._path(Bucket, Key)
        with self._lock:
            if not src.is_file():
                raise NoSuchKey(src_key, "CopyObject")
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_name(f".{dst.name}.{secrets.token_hex(4)}.tmp")
            shutil.copyfile(src, tmp)
            os.replace(tmp, dst)
            return {"CopyObjectResult": {"ETag": self._etag(dst)}}

    def _prune(self, folder: Path, stop: Path) -> None:
        """Remove now-empty folders so prefixes disappear with their last object."""
        stop = stop.resolve()
        folder = folder.resolve()
        while folder != stop and stop in folder.parents:
            try:
                folder.rmdir()
            except OSError:
                return
            folder = folder.parent

    # ── listing ─────────────────────────────────────────────────────────

    def list_objects_v2(
        self, Bucket: str, Prefix: str = "", Delimiter: str | None = None, **kwargs: Any
    ) -> dict:
        base = self.root / Bucket
        contents: list[dict] = []
        prefixes: set[str] = set()
        with self._lock:
            if base.is_dir():
                for path in sorted(base.rglob("*")):
                    if not path.is_file() or path.name.endswith(".tmp"):
                        continue
                    key = path.relative_to(base).as_posix()
                    if not key.startswith(Prefix):
                        continue
                    if Delimiter:
                        rest = key[len(Prefix) :]
                        cut = rest.find(Delimiter)
                        if cut >= 0:
                            prefixes.add(Prefix + rest[: cut + len(Delimiter)])
                            continue
                    contents.append(
                        {
                            "Key": key,
                            "Size": path.stat().st_size,
                            "LastModified": self._modified(path),
                            "ETag": self._etag(path),
                        }
                    )
        result: dict[str, Any] = {
            "IsTruncated": False,
            "KeyCount": len(contents) + len(prefixes),
            "Name": Bucket,
            "Prefix": Prefix,
        }
        if contents:
            result["Contents"] = contents
        if prefixes:
            result["CommonPrefixes"] = [{"Prefix": p} for p in sorted(prefixes)]
        return result

    def get_paginator(self, operation: str) -> _Paginator:
        if operation != "list_objects_v2":
            raise ValueError(f"Unsupported paginator: {operation}")
        return _Paginator(self)

    def head_bucket(self, Bucket: str, **kwargs: Any) -> dict:
        (self.root / Bucket).mkdir(parents=True, exist_ok=True)
        return {}

    # ── browser uploads ─────────────────────────────────────────────────

    def generate_presigned_url(
        self, ClientMethod: str, Params: dict | None = None, ExpiresIn: int = 3600, **kwargs: Any
    ) -> str:
        """Return a same-origin URL the console can PUT a zip to.

        On AWS the browser uploads straight to S3. Locally the equivalent is a
        one-time token that the /api/local/upload route redeems.
        """
        if ClientMethod != "put_object":
            raise ValueError(f"Unsupported presigned method: {ClientMethod}")
        params = Params or {}
        token = secrets.token_urlsafe(32)
        with self._lock:
            now = time.time()
            self._upload_tokens = {
                t: v for t, v in self._upload_tokens.items() if v[2] > now
            }
            self._upload_tokens[token] = (params["Bucket"], params["Key"], now + ExpiresIn)
        return _UPLOAD_ROUTE + token

    def redeem_upload_token(self, token: str) -> tuple[str, str] | None:
        with self._lock:
            entry = self._upload_tokens.pop(token, None)
        if not entry or entry[2] < time.time():
            return None
        return entry[0], entry[1]
