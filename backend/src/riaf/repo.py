"""A read-only view of one indexed repository, for the context compiler.

Gathers what the rest of the app already knows about a space behind a few
lookups: components by name, call edges in both directions with confidence
(the analyzer's edges plus the calibrated layer's probable ones), stored
descriptions, relevance, and the source files themselves.
"""

from __future__ import annotations

import logging
import re
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from ..core.models import SPACE_SEP, Component, ComponentType

logger = logging.getLogger(__name__)

_TEST_PATH = re.compile(r"(^|/)(tests?|__tests__|spec|specs)(/|$)|(^|/)(test_[^/]+|[^/]+_test|[^/]+\.(test|spec))\.[a-z]+$", re.IGNORECASE)
_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "dist", "build", "__pycache__", "target", ".idea"}
_MAX_TEST_FILES = 1500
_MAX_FILE_BYTES = 300_000


class RepoView:
    def __init__(self, codekb_service: Any, space_id: str) -> None:
        from ..calibrated.service import ensure_computed
        from ..calibrated.store import get_store

        self.service = codekb_service
        self.space_id = space_id
        ctx = codekb_service._load_context(space_id)
        ensure_computed(codekb_service, space_id)
        self.components: dict[str, Component] = {c.id: c for c in ctx.knowledge_base.components}
        self.callables: list[Component] = [
            c for c in self.components.values() if c.type in (ComponentType.FUNCTION, ComponentType.METHOD)
        ]
        self.by_name: dict[str, list[Component]] = {}
        for component in self.callables:
            self.by_name.setdefault(component.get_simple_name().lower(), []).append(component)
        try:
            self.source_root: Path | None = Path(codekb_service.source_provider.source_root(space_id))
        except Exception:
            self.source_root = None
        store = get_store()
        self.relevance: dict[str, float] = store.relevance_map(space_id)
        self.out_edges: dict[str, list[dict]] = {}
        self.in_edges: dict[str, list[dict]] = {}
        for edge in store.edges(space_id):
            self.out_edges.setdefault(edge["caller"], []).append(edge)
            self.in_edges.setdefault(edge["callee"], []).append(edge)
        status = codekb_service._read_status(space_id) or {}
        self.git_url: str | None = status.get("git_url")
        self.commit: str | None = status.get("git_commit_hash")
        self._lines: dict[Path, list[str]] = {}
        self._descriptions: dict[str, str] = {}
        self._tests: list[Path] | None = None

    # ── names and paths ─────────────────────────────────────────────────

    def short(self, component_id: str) -> str:
        """Readable name: Class.method, without the space prefix and module hash."""
        local = component_id.split(SPACE_SEP, 1)[-1]
        return local.split(".", 1)[1] if "." in local else local

    def path(self, component: Component) -> Path:
        path = Path(component.file_path)
        if not path.is_absolute() and self.source_root is not None:
            path = self.source_root / path
        return path

    def rel(self, path: Path) -> str:
        if self.source_root is not None:
            try:
                return path.relative_to(self.source_root).as_posix()
            except ValueError:
                pass
        return path.name

    def lines(self, path: Path) -> list[str]:
        if path not in self._lines:
            try:
                self._lines[path] = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                self._lines[path] = []
        return self._lines[path]

    def source(self, component: Component) -> str:
        return "\n".join(self.lines(self.path(component))[component.line_number - 1 : component.end_line_number])

    def signature(self, component: Component) -> str:
        text = self.lines(self.path(component))
        if 0 < component.line_number <= len(text):
            return text[component.line_number - 1].strip()
        return self.short(component.id)

    # ── lookups ─────────────────────────────────────────────────────────

    def ground(self, names: list[str]) -> tuple[list[dict], list[str], list[str], int]:
        """Match names from a request against the repository.

        Returns (found, missing, files, most callers of any found function).
        """
        found: list[dict] = []
        missing: list[str] = []
        files: list[str] = []
        most_callers = 0
        for name in names:
            matches = self.find(name)
            if matches:
                found.append({"name": name, "components": [c.id for c in matches[:5]]})
                for component in matches[:5]:
                    rel = self.rel(self.path(component))
                    if rel not in files:
                        files.append(rel)
                    most_callers = max(most_callers, len(self.in_edges.get(component.id, [])))
            else:
                missing.append(name)
        return found, missing, files, most_callers

    def find(self, name: str) -> list[Component]:
        """Functions matching a name written as `method`, `Class.method`, `Class` or a file path."""
        cleaned = name.strip().rstrip("()")
        if "/" in cleaned or re.search(r"\.[a-z]{1,4}$", cleaned):
            hits = [c for c in self.callables if self.rel(self.path(c)).endswith(cleaned)]
            if hits:
                return sorted(hits, key=lambda c: -self.relevance.get(c.id, 0.5))
        parts = cleaned.split(".")
        candidates = self.by_name.get(parts[-1].lower(), [])
        if len(parts) > 1:
            owner = parts[-2].lower()
            narrowed = [c for c in candidates if (c.parent_component or "").split(".")[-1].lower() == owner]
            candidates = narrowed or candidates
        exact = [c for c in candidates if c.get_simple_name() == parts[-1]]
        if exact or candidates:
            return exact or candidates
        # A class name: the request is about its methods.
        members = [
            c for c in self.callables
            if (c.parent_component or "").split(".")[-1].lower() == parts[-1].lower()
        ]
        return sorted(members, key=lambda c: -self.relevance.get(c.id, 0.5))

    def descriptions(self, component_ids: list[str]) -> dict[str, str]:
        wanted = [cid for cid in component_ids if cid not in self._descriptions]
        if wanted:
            try:
                from ..vector.s3_vectors_client import S3VectorsClient

                self._descriptions.update(S3VectorsClient().get_descriptions(wanted))
            except Exception as e:
                logger.debug(f"riaf: descriptions unavailable: {e}")
            for cid in wanted:
                self._descriptions.setdefault(cid, "")
        return {cid: self._descriptions.get(cid, "") for cid in component_ids}

    def siblings(self, component: Component) -> list[Component]:
        path = self.path(component)
        if component.parent_component:
            group = [c for c in self.callables if c.parent_component == component.parent_component]
        else:
            group = [c for c in self.callables if self.path(c) == path and not c.parent_component]
        return [c for c in group if c.id != component.id]

    # ── tests, overview, history ────────────────────────────────────────

    def test_files(self) -> list[Path]:
        """Test files in the source tree. The index leaves tests out, so read them from disk."""
        if self._tests is None:
            found: list[Path] = []
            if self.source_root and self.source_root.is_dir():
                stack = [self.source_root]
                while stack and len(found) < _MAX_TEST_FILES:
                    folder = stack.pop()
                    try:
                        entries = sorted(folder.iterdir())
                    except OSError:
                        continue
                    for entry in entries:
                        if entry.is_dir():
                            if entry.name not in _SKIP_DIRS and not entry.is_symlink():
                                stack.append(entry)
                        elif _TEST_PATH.search(self.rel(entry)):
                            try:
                                if entry.stat().st_size <= _MAX_FILE_BYTES:
                                    found.append(entry)
                            except OSError:
                                pass
            self._tests = found
        return self._tests

    def tests_mentioning(self, name: str, limit: int = 3) -> list[dict]:
        """Excerpts of test files around the first mention of ``name``."""
        pattern = re.compile(rf"\b{re.escape(name)}\b")
        out: list[dict] = []
        for path in self.test_files():
            lines = self.lines(path)
            for index, line in enumerate(lines):
                if pattern.search(line):
                    start = index
                    while start > 0 and index - start < 25 and not re.match(
                        r"\s*(def |async def |it\(|test\(|describe\(|func |fn |public |@Test)", lines[start]
                    ):
                        start -= 1
                    end = min(len(lines), index + 20)
                    out.append(
                        {
                            "path": path,
                            "start": start + 1,
                            "end": end,
                            "text": "\n".join(lines[start:end]),
                        }
                    )
                    break
            if len(out) >= limit:
                break
        return out

    def overview(self) -> list[dict]:
        docs: list[dict] = []
        for key, title in (("business_overview", "Business overview"), ("application_architecture", "Application architecture")):
            try:
                text = self.service.get_space_overview_document(self.space_id, key)
                if text and "Demo output" not in text[:200]:
                    docs.append({"title": title, "origin": f"generated overview: {key}", "text": "\n".join(text.splitlines()[:70])})
            except Exception:
                pass
        if self.source_root:
            for name in ("README.md", "README.rst", "README.txt", "README"):
                readme = self.source_root / name
                if readme.is_file():
                    docs.append({"title": "README", "origin": name, "text": "\n".join(self.lines(readme)[:60])})
                    break
        return docs

    def history(self, rel_path: str, limit: int = 5) -> str:
        """Recent commits for a file. Only for spaces added from a folder on this machine."""
        if not self.git_url or not self.git_url.lower().startswith("file://"):
            return ""
        repo = Path(unquote(urlparse(self.git_url).path))
        try:
            result = subprocess.run(
                ["git", "-C", str(repo), "log", f"-n{limit}", "--date=short", "--format=%h %ad %s", self.commit or "HEAD", "--", rel_path],
                capture_output=True, timeout=20,
            )
            return result.stdout.decode("utf-8", "replace").strip() if result.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            return ""
