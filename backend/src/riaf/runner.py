"""Hand a context pack to Claude Code and let it make the change.

The run is kept away from your working copy. A new branch is created in a
separate Git worktree at the commit the index was built from, Claude Code works
there, and the result is committed on that branch. A space created from a zip
has no repository, so the indexed files are copied into a fresh one first.
Nothing is pushed and your own checkout is not touched. You review the branch
and merge it, or delete it.

Claude Code runs non-interactively and may read, search, edit and create files
in that worktree. It is not given a shell, so it cannot run commands.
"""

from __future__ import annotations

import json
import logging
import os
import re
import select
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from . import render
from .store import get_store

logger = logging.getLogger(__name__)

TOOLS = "Read,Edit,Write,Glob,Grep"
TIMEOUT_S = 30 * 60
MAX_TURNS = 40


class RunError(Exception):
    pass


def claude_binary() -> str | None:
    configured = (os.environ.get("CODEKB_CLAUDE_BIN") or "").strip()
    if configured:
        return configured if Path(configured).is_file() else None
    return shutil.which("claude")


def status() -> dict[str, Any]:
    """Whether Claude Code can be launched from here."""
    from ..local import is_local

    binary = claude_binary()
    version = None
    if binary:
        try:
            out = subprocess.run([binary, "--version"], capture_output=True, timeout=20)
            version = out.stdout.decode("utf-8", "replace").strip()[:80] or None
        except (OSError, subprocess.SubprocessError):
            version = None
    enabled = is_local() and (os.environ.get("CODEKB_CLAUDE_CODE_ENABLED", "true").strip().lower() not in ("0", "false", "no"))
    return {
        "available": bool(binary) and enabled,
        "installed": bool(binary),
        "enabled": enabled,
        "version": version,
        "tools": TOOLS.split(","),
        "hint": None if binary else "Claude Code is not installed on this machine. Install it, or copy the prompt into any coding agent.",
    }


def _git(cwd: Path, *args: str, timeout: int = 120, env: dict | None = None) -> str:
    result = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, timeout=timeout, env=env)
    if result.returncode != 0:
        raise RunError(result.stderr.decode("utf-8", "replace").strip()[:400] or f"git {' '.join(args[:2])} failed")
    return result.stdout.decode("utf-8", "replace")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:32] or "task"


def _prepare_worktree(codekb_service: Any, pack: dict[str, Any], run_id: str) -> tuple[Path, str, Path | None]:
    """Create the isolated checkout. Returns (worktree, branch, source repository or None)."""
    from ..local import data_dir
    from ..local.repos import is_local_repo_url
    from ..service.codekb_service import build_git_env

    info = codekb_service._read_status(pack["space_id"]) or {}
    git_url = (info.get("git_url") or "").strip()
    commit = info.get("git_commit_hash")
    branch = f"riaf/{_slug(pack['request'])}-{run_id[:6]}"
    worktree = data_dir() / "worktrees" / run_id
    worktree.parent.mkdir(parents=True, exist_ok=True)
    if not git_url:
        return _prepare_upload_worktree(codekb_service, pack, branch, worktree)
    if is_local_repo_url(git_url):
        repo = Path(unquote(urlparse(git_url).path))
        _git(repo, "worktree", "add", "-b", branch, str(worktree), commit or "HEAD")
        return worktree, branch, repo
    env = build_git_env(git_url, None)
    result = subprocess.run(["git", "clone", "--quiet", "--", git_url, str(worktree)], capture_output=True, timeout=900, env=env)
    if result.returncode != 0:
        raise RunError("Could not clone the repository for the run.")
    _git(worktree, "checkout", "-q", "-b", branch, commit or "HEAD")
    return worktree, branch, None


def _prepare_upload_worktree(codekb_service: Any, pack: dict[str, Any], branch: str, worktree: Path) -> tuple[Path, str, Path | None]:
    """Copy an uploaded space into a new repository so Claude Code has a branch to commit on.

    The cache copy of the upload is left as it was. The baseline commit is named
    ``indexed``; the agent's edits land on ``branch``.
    """
    try:
        source = Path(codekb_service.source_provider.source_root(pack["space_id"]))
    except Exception as e:
        raise RunError("The uploaded source for this space is not available. Create the space again, or add it by folder path.") from e
    if not source.is_dir() or not any(source.iterdir()):
        raise RunError("The uploaded source for this space is empty. Create the space again, or add it by folder path.")
    shutil.copytree(source, worktree, symlinks=True, ignore=shutil.ignore_patterns(".git"))
    _git(worktree, "init", "-q", "-b", "indexed")
    _git(worktree, "add", "-A")
    _git(worktree, "-c", "user.name=RIAF_v2", "-c", "user.email=riaf@localhost", "commit", "-q", "-m", "Indexed upload")
    _git(worktree, "checkout", "-q", "-b", branch)
    return worktree, branch, None


def _claude_env() -> dict[str, str]:
    """Environment for Claude Code: its own sign-in, or the Anthropic key saved in Settings."""
    from ..local import llm_provider

    env = dict(os.environ)
    if llm_provider() == "anthropic" and os.environ.get("CODEKB_LLM_API_KEY"):
        env.setdefault("ANTHROPIC_API_KEY", os.environ["CODEKB_LLM_API_KEY"])
        if os.environ.get("CODEKB_LLM_BASE_URL"):
            env.setdefault("ANTHROPIC_BASE_URL", os.environ["CODEKB_LLM_BASE_URL"])
    return env


def _note(console: list[dict[str, str]], kind: str, text: str) -> None:
    text = text.strip()
    if not text:
        return
    console.append({"kind": kind, "text": text[:4000]})
    if len(console) > 400:
        del console[: len(console) - 400]


def _relative_path(worktree: Path, raw: str) -> str:
    if not raw:
        return ""
    try:
        return Path(raw).resolve().relative_to(worktree.resolve()).as_posix()
    except (OSError, ValueError):
        return Path(raw).name


def _tool_preview(name: str, data: dict[str, Any]) -> str:
    """A short diff of a write or edit, so the console shows the change as it happens."""
    if name == "Write":
        return "\n".join("+" + line for line in str(data.get("content") or "").splitlines()[:80])
    if name == "Edit":
        removed = ["-" + line for line in str(data.get("old_string") or "").splitlines()[:40]]
        added = ["+" + line for line in str(data.get("new_string") or "").splitlines()[:40]]
        return "\n".join(removed + added)
    if name == "MultiEdit":
        chunks = []
        for edit in (data.get("edits") or [])[:6]:
            if isinstance(edit, dict):
                chunks.append(_tool_preview("Edit", edit))
        return "\n".join(chunk for chunk in chunks if chunk)
    return ""


def _append_event(console: list[dict[str, str]], event: dict[str, Any], worktree: Path) -> None:
    kind = event.get("type")
    if kind == "assistant":
        content = (event.get("message") or {}).get("content")
        blocks = content if isinstance(content, list) else [{"type": "text", "text": content}]
        for block in blocks:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                _note(console, "text", str(block.get("text") or ""))
            elif block.get("type") == "tool_use":
                name = str(block.get("name") or "tool")
                data = block.get("input") if isinstance(block.get("input"), dict) else {}
                path = _relative_path(worktree, str(data.get("file_path") or data.get("path") or ""))
                _note(console, "tool", f"{name}  {path}".rstrip())
                _note(console, "diff", _tool_preview(name, data))
    elif kind == "system":
        _note(console, "status", str(event.get("subtype") or "session"))
    elif kind == "result" or (kind is None and event.get("result")):
        _note(console, "result", str(event.get("result") or ""))


def _stream_claude(binary: str, prompt: str, worktree: Path, detail: dict[str, Any], save) -> tuple[str, Any, Any, bool]:
    """Run Claude Code and append each message to the console as it arrives."""
    command = [binary, "-p", "--verbose", "--output-format", "stream-json", "--permission-mode", "acceptEdits",
               "--tools", TOOLS, "--max-turns", str(MAX_TURNS)]
    proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            cwd=str(worktree), env=_claude_env())
    assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
    stderr_parts: list[bytes] = []

    def write_prompt() -> None:
        try:
            proc.stdin.write(prompt.encode("utf-8"))
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass

    def drain_stderr() -> None:
        stderr_parts.append(proc.stderr.read())

    threading.Thread(target=write_prompt, daemon=True).start()
    threading.Thread(target=drain_stderr, daemon=True).start()

    console: list[dict[str, str]] = detail.setdefault("console", [])
    _note(console, "status", "Claude Code started")
    save("running")
    summary, cost, turns, failed, saw_result = "", None, None, False, False
    deadline = time.monotonic() + TIMEOUT_S
    last_save = time.monotonic()
    while True:
        if time.monotonic() > deadline:
            proc.kill()
            raise RunError(f"Claude Code did not finish within {TIMEOUT_S // 60} minutes.")
        ready, _, _ = select.select([proc.stdout], [], [], 0.4)
        if time.monotonic() - last_save > 0.8:
            save("running")
            last_save = time.monotonic()
        if not ready:
            if proc.poll() is not None:
                break
            continue
        raw = proc.stdout.readline()
        if not raw:
            break
        text = raw.decode("utf-8", "replace").strip()
        if not text:
            continue
        try:
            event = json.loads(text)
        except ValueError:
            _note(console, "text", text)
            continue
        if isinstance(event, dict):
            _append_event(console, event, worktree)
            if event.get("type") == "result" or ("result" in event and "type" not in event):
                summary = str(event.get("result") or "").strip()
                cost, turns = event.get("total_cost_usd"), event.get("num_turns")
                failed = bool(event.get("is_error"))
                saw_result = True
        save("running")
        last_save = time.monotonic()
    code = proc.wait(timeout=30)
    stderr = b"".join(stderr_parts).decode("utf-8", "replace").strip()
    if not saw_result:
        failed = code != 0
        summary = stderr[:1500] or "Claude Code exited with an error."
    elif code != 0:
        failed = True
        if not summary:
            summary = stderr[:1500] or "Claude Code exited with an error."
    return summary, cost, turns, failed


def discard(detail: dict[str, Any]) -> None:
    """Remove a finished job's working copy. Never touches anything outside the worktree folder."""
    from ..local import data_dir

    raw = detail.get("worktree")
    if not raw:
        return
    path = Path(str(raw)).resolve()
    root = (data_dir() / "worktrees").resolve()
    try:
        path.relative_to(root)
    except ValueError:
        logger.warning("Refusing to delete a job folder outside the worktree directory")
        return
    repo = detail.get("repository")
    if repo and Path(str(repo)).is_dir():
        subprocess.run(
            ["git", "-C", str(repo), "worktree", "remove", "--force", str(path)],
            capture_output=True,
            timeout=60,
        )
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)


def playback(detail: dict[str, Any]) -> list[dict[str, str]]:
    """Console lines for a run. A finished run with no live log is replayed from its diff."""
    stored = detail.get("console")
    if isinstance(stored, list) and stored:
        return stored
    lines: list[dict[str, str]] = []
    summary = str(detail.get("summary") or "").strip()
    if summary:
        lines.append({"kind": "result", "text": summary[:6000]})
    error = str(detail.get("error") or "").strip()
    if error:
        lines.append({"kind": "status", "text": error[:2000]})
    worktree = detail.get("worktree")
    if worktree and Path(str(worktree)).is_dir():
        try:
            diff = _git(Path(str(worktree)), "show", "--format=", "HEAD").strip()
        except RunError:
            diff = ""
        if diff:
            lines.append({"kind": "diff", "text": diff[:20000]})
    return lines


def execute(codekb_service: Any, pack: dict[str, Any], run_id: str) -> None:
    """Run Claude Code on a pack. Records progress and the outcome in the store."""
    store = get_store()
    detail: dict[str, Any] = {"request": pack["request"], "step": "preparing an isolated branch", "started": time.time()}

    def save(state: str) -> None:
        store.save_run(run_id, pack["id"], pack["space_id"], state, detail)

    save("running")
    try:
        binary = claude_binary()
        if not binary:
            raise RunError("Claude Code is not installed on this machine.")
        worktree, branch, repo = _prepare_worktree(codekb_service, pack, run_id)
        detail.update({"branch": branch, "worktree": str(worktree), "repository": str(repo) if repo else None,
                       "step": "Claude Code is working"})
        save("running")

        prompt = render.markdown(pack, for_agent=True)
        summary, cost, turns, failed = _stream_claude(binary, prompt, worktree, detail, save)
        detail.update({"summary": summary[:6000], "cost_usd": cost, "turns": turns})

        changed = [
            line[3:].strip().strip('"')
            for line in _git(worktree, "status", "--porcelain").splitlines()
            if line.strip()
        ]
        detail["changed_files"] = changed
        if changed:
            _git(worktree, "add", "-A")
            _git(worktree, "-c", "user.name=RIAF_v2", "-c", "user.email=riaf@localhost", "commit", "-q", "-m",
                 f"RIAF_v2: {pack['request'][:68]}")
            detail["diff_stat"] = _git(worktree, "show", "--stat", "--format=", "HEAD").strip()[-3000:]
            detail["commit"] = _git(worktree, "rev-parse", "--short", "HEAD").strip()
            _note(detail.setdefault("console", []), "diff", _git(worktree, "show", "--format=", "HEAD"))
        pack_files = set(pack["provenance"]["files"])
        covered = [f for f in changed if f in pack_files]
        detail["pack_coverage"] = {
            "changed": len(changed),
            "in_pack": len(covered),
            "outside_pack": [f for f in changed if f not in pack_files][:20],
        }
        _record_outcome(pack, changed, covered)
        detail["step"] = "done"
        if changed and repo:
            base = pack["provenance"].get("commit") or "HEAD"
            detail["review"] = f"git -C {repo} diff {base}...{branch}"
        elif changed:
            detail["review"] = f"git -C {worktree} diff indexed...{branch}"
        else:
            detail["review"] = "Claude Code made no file changes."
        save("failed" if failed else "completed")
    except RunError as e:
        detail.update({"step": "failed", "error": str(e)})
        save("failed")
    except Exception as e:
        logger.error(f"riaf: Claude Code run failed: {e}", exc_info=True)
        detail.update({"step": "failed", "error": f"Unexpected error: {e}"})
        save("failed")


def _record_outcome(pack: dict[str, Any], changed: list[str], covered: list[str]) -> None:
    """Attach what the agent actually edited to the pack's sufficiency decision."""
    try:
        from ..calibrated import get_mode
        from ..calibrated.store import get_store as calibrated_store

        share = (len(covered) / len(changed)) if changed else 0.0
        calibrated_store().log_decisions(
            [
                {
                    "space_id": pack["space_id"], "point": "sufficiency_outcome", "subject": pack["request"][:200],
                    "value": "covered" if changed and share >= 0.999 else ("partly covered" if covered else "not covered"),
                    "probability": share, "fixed_value": pack["sufficiency"]["value"], "backend": "claude code run",
                    "mode": get_mode(), "detail": {"pack": pack["id"], "changed": changed[:30], "in_pack": covered[:30]},
                }
            ]
        )
    except Exception as e:
        logger.warning(f"riaf: could not record the run outcome: {e}")


def start(codekb_service: Any, pack_id: str) -> dict[str, Any]:
    """Start a run in the background. Returns its id at once."""
    from ..service.pipeline_pool import pipeline_pool

    info = status()
    if not info["available"]:
        raise RunError(info["hint"] or "Running Claude Code from here is switched off.")
    pack = get_store().get_pack(pack_id)
    if not pack:
        raise RunError("That context pack is no longer available. Compile it again.")
    run_id = uuid.uuid4().hex[:12]
    get_store().save_run(run_id, pack_id, pack["space_id"], "running", {"request": pack["request"], "step": "queued"})
    with pipeline_pool().reserve("claude_code", pack["space_id"]) as slot:
        slot.submit(execute, codekb_service, pack, run_id)
    return {"run_id": run_id, "status": "running"}
