"""Repositories that live on this machine.

Upstream accepts only https and ssh Git URLs on an allowlisted host, which is
right for a shared service. A local instance also accepts a folder on disk that
is a Git repository, written as an absolute path or a file:// URL. CodeKB still
clones it (so a refresh sees new commits and uncommitted work is left alone).
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import is_local

LOCAL_SCHEME = "file://"


def is_local_repo_url(git_url: str | None) -> bool:
    return bool(git_url) and str(git_url).strip().lower().startswith(LOCAL_SCHEME)


def _looks_like_path(value: str) -> bool:
    if value.lower().startswith(LOCAL_SCHEME):
        return True
    if value.startswith(("/", "~")):
        return True
    # Windows drive path such as C:\code\repo
    return len(value) > 2 and value[1] == ":" and value[2] in "\\/"


def local_repo_url(candidate: str) -> str | None:
    """Return a canonical file:// URL when ``candidate`` names a local Git folder.

    Returns None when it is not a path, or when local mode is off, so the normal
    URL validation runs (and rejects file:// as upstream does).
    Raises ValueError with a plain message when it is a path but cannot be used.
    """
    value = (candidate or "").strip()
    if not is_local() or not _looks_like_path(value):
        return None
    if os.environ.get("CODEKB_LOCAL_ALLOW_FOLDERS", "true").strip().lower() in ("0", "false", "no"):
        raise ValueError("Adding local folders is switched off (CODEKB_LOCAL_ALLOW_FOLDERS).")

    raw = unquote(urlparse(value).path) if value.lower().startswith(LOCAL_SCHEME) else value
    path = Path(raw).expanduser()
    try:
        path = path.resolve(strict=True)
    except (OSError, RuntimeError):
        raise ValueError(f"Folder not found: {raw}") from None
    if not path.is_dir():
        raise ValueError(f"Not a folder: {path}")
    if not ((path / ".git").exists() or (path / "HEAD").is_file() and (path / "objects").is_dir()):
        raise ValueError(
            f"{path} is not a Git repository. Run 'git init' and commit there first, "
            "or upload the folder as a zip."
        )
    return path.as_uri()
