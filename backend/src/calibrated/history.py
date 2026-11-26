"""Calibrate the decision points against the repository's own Git history.

Git history is a free answer key. Each past commit is a small exam: the commit
message is the question a developer had, and the functions the commit changed
are the answer. Replaying those exams tells us two things:

relevance   How often were functions with a given set of signals actually
            changed? A logistic model is fitted on the older half of the
            history and scored on the newer half, next to the fixed formula.
match       When a commit message is used as a search query, do the functions
            it changed appear in the top results? That gives a hit rate for the
            fixed and the calibrated ordering, and labels to fit the match
            probability.

Limits worth knowing. Signals are read from the code as it is now, not as it
was at each commit. "Changed in history" stands in for "a task needed it",
which favours code that churns. Descriptions were written from current code, so
they already reflect the changes being searched for. Small histories give noisy
numbers; the report states the counts so they can be judged.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

import numpy as np

from ..core.models import ComponentType, resolve_id_scheme
from . import relevance as relevance_point
from . import search as search_point
from .mathutil import auc, brier, fit_logistic, predict_logistic, reliability
from .store import get_store

logger = logging.getLogger(__name__)

MIN_COMMITS = 30
MIN_POSITIVES = 15
MIN_QUERIES = 30
MAX_QUERIES = 80
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
_PREFIX = re.compile(r"^(?:\w+(?:\([^)]*\))?!?:\s*|\[[^\]]+\]\s*)")
_PR_SUFFIX = re.compile(r"\s*\(#\d+\)\s*$")
_running: set[str] = set()
_running_lock = threading.Lock()


class CalibrationError(Exception):
    pass


def _git(repo: Path, *args: str, timeout: int = 120, env: dict | None = None) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        timeout=timeout,
        env=env,
    )
    if result.returncode != 0:
        raise CalibrationError(result.stderr.decode("utf-8", "replace").strip()[:400])
    return result.stdout.decode("utf-8", "replace")


def _history_repo(codekb_service: Any, space_id: str, actor_sub: str | None) -> tuple[Path, str | None]:
    """A repository with full history for the space, and the commit the space indexed."""
    from ..local import data_dir
    from ..local.repos import is_local_repo_url
    from ..service.codekb_service import build_git_env

    status = codekb_service._read_status(space_id) or {}
    git_url = status.get("git_url")
    head = status.get("git_commit_hash")
    if not git_url:
        raise CalibrationError(
            "This space was created from a zip, so it has no Git history. "
            "Add the repository by URL or folder path to calibrate."
        )
    if is_local_repo_url(git_url):
        return Path(unquote(urlparse(git_url).path)), head

    target = data_dir() / "history" / f"{space_id}.git"
    env = build_git_env(git_url, actor_sub)
    if target.exists():
        _git(target, "fetch", "--quiet", "origin", "+refs/heads/*:refs/heads/*", timeout=600, env=env)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(
            ["git", "clone", "--quiet", "--bare", "--", git_url, str(target)],
            capture_output=True,
            timeout=900,
            env=env,
        )
        if result.returncode != 0:
            shutil.rmtree(target, ignore_errors=True)
            raise CalibrationError("Could not fetch the repository history.")
    return target, head


def mine_commits(
    repo: Path,
    head: str | None,
    space_id: str,
    id_scheme: Any,
    known_ids: set[str],
    extensions: set[str],
    max_commits: int,
    progress: Any = None,
) -> list[dict[str, Any]]:
    """For each recent commit: its subject, time and the current functions it changed."""
    from ..analysis.code_analyzer import CodeAnalyzer
    from ..catalog.component_catalog import ComponentCatalog

    try:
        _git(repo, "cat-file", "-e", f"{head}^{{commit}}") if head else None
    except CalibrationError:
        head = None
    log = _git(
        repo,
        "log",
        "--no-merges",
        "-n",
        str(max_commits),
        "--format=%H%x1f%ct%x1f%s%x1e",
        head or "HEAD",
    )
    commits = []
    for record in log.split("\x1e"):
        parts = record.strip().split("\x1f")
        if len(parts) == 3:
            commits.append({"sha": parts[0], "ts": int(parts[1]), "subject": parts[2]})

    analyzer = CodeAnalyzer(ComponentCatalog(None))
    out = []
    for index, commit in enumerate(commits):
        if progress and index % 20 == 0:
            progress(index, len(commits))
        try:
            patch = _git(repo, "show", "--no-color", "--format=", "-U0", "-M", commit["sha"])
        except CalibrationError:
            continue
        changed: dict[str, list[tuple[int, int]]] = {}
        current: str | None = None
        for line in patch.split("\n"):
            if line.startswith("+++ "):
                path = line[4:].strip()
                current = path[2:] if path.startswith("b/") else None
                if current and Path(current).suffix.lower() not in extensions:
                    current = None
            elif current and line.startswith("@@"):
                match = _HUNK.match(line)
                if match:
                    start = int(match.group(1))
                    length = int(match.group(2)) if match.group(2) is not None else 1
                    changed.setdefault(current, []).append((start, start + max(length, 1) - 1))
        touched: set[str] = set()
        if changed:
            workdir = Path(tempfile.mkdtemp(prefix="codekb-history-"))
            try:
                for path in changed:
                    blob = subprocess.run(
                        ["git", "-C", str(repo), "show", f"{commit['sha']}:{path}"],
                        capture_output=True,
                        timeout=60,
                    )
                    if blob.returncode != 0:
                        continue
                    target = workdir / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(blob.stdout)
                try:
                    kb = analyzer.analyze_directory(workdir, space_id, id_scheme=id_scheme)
                    for component in kb.components:
                        if component.type not in (ComponentType.FUNCTION, ComponentType.METHOD):
                            continue
                        if component.id not in known_ids:
                            continue
                        try:
                            rel = Path(component.file_path).relative_to(workdir).as_posix()
                        except ValueError:
                            rel = str(component.file_path)
                        for start, end in changed.get(rel, ()):
                            if start <= component.end_line_number and end >= component.line_number:
                                touched.add(component.id)
                                break
                except Exception as e:  # one unparseable old file must not stop the run
                    logger.debug(f"calibrated: could not parse commit {commit['sha'][:8]}: {e}")
            finally:
                shutil.rmtree(workdir, ignore_errors=True)
        out.append({**commit, "touched": sorted(touched)})
    out.reverse()  # oldest first
    return out


def _clean_subject(subject: str) -> str:
    return _PR_SUFFIX.sub("", _PREFIX.sub("", subject)).strip()


def _metrics(p: np.ndarray, y: np.ndarray) -> dict[str, Any]:
    table, ece = reliability(p, y)
    area = auc(p, y)
    return {
        "brier": round(brier(p, y), 4),
        "calibration_error": round(ece, 4),
        "ranking_auc": round(area, 3) if area is not None else None,
        "reliability": table,
    }


def calibrate(codekb_service: Any, space_id: str, max_commits: int, actor_sub: str | None, progress: Any) -> dict[str, Any]:
    from .service import ensure_computed

    store = get_store()
    store.delete_models(space_id)  # start from the prior so stored probabilities are the prior's
    ensure_computed(codekb_service, space_id, force=True, log=False)
    ctx = codekb_service._load_context(space_id)
    rows = store.relevance(space_id)
    if not rows:
        raise CalibrationError("This space has no functions to calibrate.")
    known_ids = {row["component_id"] for row in rows}
    extensions = {
        Path(str(c.file_path)).suffix.lower()
        for c in ctx.knowledge_base.components
        if c.id in known_ids
    }

    progress({"step": "fetching history"})
    repo, head = _history_repo(codekb_service, space_id, actor_sub)
    progress({"step": "reading commits"})
    commits = mine_commits(
        repo,
        head,
        space_id,
        resolve_id_scheme(getattr(ctx.knowledge_base, "id_scheme", "")),
        known_ids,
        extensions,
        max_commits,
        lambda done, total: progress({"step": f"reading commits ({done} of {total})"}),
    )

    bulk_limit = max(40, int(0.25 * len(known_ids)))
    usable = [c for c in commits if 0 < len(c["touched"]) <= bulk_limit]
    report: dict[str, Any] = {
        "step": "done",
        "commits_read": len(commits),
        "commits_used": len(usable),
        "commits_without_function_changes": sum(1 for c in commits if not c["touched"]),
        "bulk_commits_excluded": sum(1 for c in commits if len(c["touched"]) > bulk_limit),
        "functions": len(known_ids),
        "history_days": round((commits[-1]["ts"] - commits[0]["ts"]) / 86400, 1) if len(commits) > 1 else 0,
    }

    names = relevance_point.feature_names()
    ids = [row["component_id"] for row in rows]
    x = np.array([[row["features"].get(name, 0.0) for name in names] for row in rows])
    prior_p = np.array([row["probability"] for row in rows])  # no model is stored at this point

    half = len(usable) // 2
    older, newer = usable[:half], usable[half:]

    def labels(group: list[dict[str, Any]]) -> np.ndarray:
        touched = {cid for commit in group for cid in commit["touched"]}
        return np.array([1.0 if cid in touched else 0.0 for cid in ids])

    learned_p = prior_p
    if len(usable) < MIN_COMMITS:
        report["relevance"] = {
            "status": "not_enough_history",
            "note": f"Needs at least {MIN_COMMITS} commits that change indexed functions; found {len(usable)}. The prior stays in use.",
        }
    else:
        y_old, y_new = labels(older), labels(newer)
        if y_old.sum() < MIN_POSITIVES or y_new.sum() < MIN_POSITIVES:
            report["relevance"] = {
                "status": "not_enough_history",
                "note": f"Too few changed functions in one half of the history ({int(y_old.sum())} and {int(y_new.sum())}; needs {MIN_POSITIVES} each). The prior stays in use.",
            }
        else:
            # Two candidates, both fitted on the older half only.
            logit = np.array([[row["features"].get("prior_logit", 0.0)] for row in rows])
            rescaled = fit_logistic(logit, y_old, l2=0.1)
            rescaled.update({"features": ["prior_logit"], "kind": "rescaled"})
            full = fit_logistic(x, y_old)
            full.update({"features": names, "kind": "full"})
            candidates = {
                "rescaled": (rescaled, predict_logistic(rescaled, logit)),
                "full": (full, predict_logistic(full, x)),
            }
            prior_metrics = _metrics(prior_p, y_new)
            scored = {name: _metrics(p, y_new) for name, (_, p) in candidates.items()}
            best = min(scored, key=lambda name: scored[name]["brier"])
            # Use a fitted model only if it beats the prior by a clear margin.
            better = scored[best]["brier"] < prior_metrics["brier"] * 0.99
            if better:
                learned_p = candidates[best][1]
                store.save_model(space_id, "relevance", candidates[best][0])

            fixed_low = np.array([row["fixed_tier"] == "low" for row in rows])

            def audit(mask: np.ndarray) -> dict[str, Any]:
                count = int(mask.sum())
                return {
                    "would_skip": count,
                    "later_changed": int(y_new[mask].sum()) if count else 0,
                    "later_changed_share": round(float(y_new[mask].mean()), 3) if count else None,
                }

            report["relevance"] = {
                "status": "calibrated" if better else "no_improvement",
                "target": "the function is changed at least once in a stretch of history as long as the newer half",
                "fitted_on": {
                    "commits": len(older),
                    "changed_functions": int(y_old.sum()),
                    "base_rate": round(float(y_old.mean()), 3),
                },
                "scored_on": {
                    "commits": len(newer),
                    "changed_functions": int(y_new.sum()),
                    "base_rate": round(float(y_new.mean()), 3),
                },
                "fixed_formula_as_probability": prior_metrics,
                "rescaled_prior": scored["rescaled"],
                "full_model": scored["full"],
                "chosen": best if better else "prior",
                "skip_audit": {
                    "fixed_rule": audit(fixed_low),
                    "prior": audit(prior_p <= relevance_point.SKIP_AT_OR_BELOW),
                    "chosen": audit(learned_p <= relevance_point.SKIP_AT_OR_BELOW),
                },
                "weights": sorted(
                    (
                        {
                            "feature": name,
                            "label": relevance_point._LABELS.get(name, name),
                            "weight": round(float(weight), 3),
                        }
                        for name, weight in zip(names, full["w"])
                    ),
                    key=lambda item: -abs(item["weight"]),
                ),
                "model_saved": better,
                "note": (
                    f"The {best} model scored better than the prior on the newer half and is now in use."
                    if better
                    else "Neither fitted model clearly beat the prior on the newer half, so the prior stays in use."
                ),
            }

    guards: dict[str, Any] = {}
    skip_audit = (report.get("relevance") or {}).get("skip_audit")
    if skip_audit:
        chosen = skip_audit["chosen"]
        share = chosen["later_changed_share"]
        tolerance = relevance_point.SKIP_AT_OR_BELOW + 0.05
        trusted = share is None or share <= tolerance
        guards["skip"] = {
            "trusted": trusted,
            "would_skip": chosen["would_skip"],
            "later_changed_share": share,
            "claim": relevance_point.SKIP_AT_OR_BELOW,
        }
        report["relevance"]["skipping"] = (
            "Skipping stays available: the functions it would skip were rarely changed afterwards."
            if trusted
            else f"Skipping is switched off for this space. The rule claims a function it skips is needed "
            f"20% of the time or less, but {round(share * 100)}% of them were changed afterwards. "
            "Every function will be described until a rule does better."
        )

    report["search"] = _evaluate_search(space_id, newer if len(usable) >= MIN_COMMITS else usable, dict(zip(ids, (float(v) for v in learned_p))), progress)
    search_report = report["search"]
    if search_report.get("status") == "evaluated":
        fixed_total = sum(search_report["hit_rate_fixed"].values())
        calibrated_total = sum(search_report["hit_rate_calibrated"].values())
        trusted = calibrated_total > fixed_total
        guards["rerank"] = {"trusted": trusted}
        search_report["reordering"] = (
            "Reordering found the answer more often than the fixed order, so it stays in use."
            if trusted
            else "Reordering did not find the answer more often than the fixed order on this history, "
            "so search keeps the fixed order for this space."
        )
    if guards:
        store.save_model(space_id, "guards", guards)
    ensure_computed(codekb_service, space_id, force=True)
    return report


def _evaluate_search(space_id: str, commits: list[dict[str, Any]], relevance: dict[str, float], progress: Any) -> dict[str, Any]:
    from ..vector.s3_vectors_client import S3VectorsClient

    store = get_store()
    queries = [
        (subject, set(commit["touched"]))
        for commit in commits
        if len((subject := _clean_subject(commit["subject"])).split()) >= 3
    ][-MAX_QUERIES:]
    if not queries:
        return {"status": "no_queries", "note": "No commit messages long enough to use as questions."}
    client = S3VectorsClient()
    try:
        if not client.retrieve_with_metadata_filter("test", {"space_id": space_id}, top_k=1):
            return {"status": "no_descriptions", "note": "This space has no stored descriptions to search. Create it with descriptions on."}
    except Exception as e:
        return {"status": "search_unavailable", "note": str(e)[:200]}

    def hits(results: list[dict[str, Any]], truth: set[str]) -> dict[int, int]:
        keys = [r.get("key") for r in results]
        return {k: int(any(key in truth for key in keys[:k])) for k in (1, 5, 10)}

    totals = {"fixed": {1: 0, 5: 0, 10: 0}, "calibrated": {1: 0, 5: 0, 10: 0}}
    feature_rows, labels, prior_probs = [], [], []
    names = ["top_similarity", "standout", "gap_to_second"]
    for index, (query, truth) in enumerate(queries):
        if index % 10 == 0:
            progress({"step": f"replaying commit messages as searches ({index} of {len(queries)})"})
        pool = client.retrieve_with_metadata_filter(query, {"space_id": space_id}, top_k=search_point.POOL_SIZE)
        fixed = hits(pool, truth)
        calibrated = hits(search_point.rerank(pool, relevance, 10), truth)
        for k in (1, 5, 10):
            totals["fixed"][k] += fixed[k]
            totals["calibrated"][k] += calibrated[k]
        decision = search_point.match_decision(pool, None)
        if decision["probability"] is not None:
            feature_rows.append([decision["features"][name] for name in names])
            labels.append(fixed[5])
            prior_probs.append(decision["probability"])

    n = len(queries)
    result: dict[str, Any] = {
        "status": "evaluated",
        "questions": n,
        "hit_rate_fixed": {f"top_{k}": round(totals["fixed"][k] / n, 3) for k in (1, 5, 10)},
        "hit_rate_calibrated": {f"top_{k}": round(totals["calibrated"][k] / n, 3) for k in (1, 5, 10)},
    }
    y = np.array(labels, dtype=np.float64)
    if len(y) >= MIN_QUERIES and 0 < y.sum() < len(y):
        x = np.array(feature_rows)
        even, odd = np.arange(len(y)) % 2 == 0, np.arange(len(y)) % 2 == 1
        if 0 < y[even].sum() < even.sum() and 0 < y[odd].sum() < odd.sum():
            trial = fit_logistic(x[even], y[even], l2=3.0)
            learned_odd = predict_logistic(trial, x[odd])
            prior_odd = np.array(prior_probs)[odd]
            result["match"] = {
                "status": "calibrated",
                "target": "one of the changed functions is in the top 5 results",
                "scored_on_questions": int(odd.sum()),
                "prior": {"brier": round(brier(prior_odd, y[odd]), 4), "calibration_error": round(reliability(prior_odd, y[odd])[1], 4)},
                "learned": {"brier": round(brier(learned_odd, y[odd]), 4), "calibration_error": round(reliability(learned_odd, y[odd])[1], 4)},
            }
            if result["match"]["learned"]["brier"] < result["match"]["prior"]["brier"]:
                final = fit_logistic(x, y, l2=3.0)
                final["features"] = names
                store.save_model(space_id, "match", final)
                result["match"]["model_saved"] = True
            else:
                result["match"]["model_saved"] = False
            return result
    result["match"] = {
        "status": "not_enough_questions",
        "note": f"Needs at least {MIN_QUERIES} questions with both hits and misses; had {len(y)} with {int(y.sum())} hits. The prior stays in use.",
    }
    return result


def start(codekb_service: Any, space_id: str, max_commits: int = 300, actor_sub: str | None = None) -> dict[str, Any]:
    """Run calibration in the background. Returns at once with the run's status."""
    store = get_store()
    with _running_lock:
        if space_id in _running:
            return {"status": "running"}
        _running.add(space_id)
    run_id = store.start_run(space_id)

    def work() -> None:
        try:
            report = calibrate(
                codekb_service,
                space_id,
                max_commits,
                actor_sub,
                lambda info: store.update_run(run_id, "running", info),
            )
            store.update_run(run_id, "completed", report)
        except CalibrationError as e:
            store.update_run(run_id, "failed", {"step": "failed", "error": str(e)})
        except Exception as e:
            logger.error(f"calibrated: calibration failed for '{space_id}': {e}", exc_info=True)
            store.update_run(run_id, "failed", {"step": "failed", "error": f"Unexpected error: {e}"})
        finally:
            with _running_lock:
                _running.discard(space_id)

    # Background jobs go through the shared pipeline pool, which caps how many run at once.
    from ..service.pipeline_pool import pipeline_pool

    try:
        with pipeline_pool().reserve("calibration", space_id) as slot:
            slot.submit(work)
    except Exception as e:
        with _running_lock:
            _running.discard(space_id)
        store.update_run(run_id, "failed", {"step": "failed", "error": f"Could not start: {e}"})
        return {"status": "failed", "error": str(e)}
    return {"status": "running"}
