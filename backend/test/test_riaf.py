"""Tests for the RIAF pipeline: intent router, policy composer, pack compiler, Claude Code runner."""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.analysis.code_analyzer import CodeAnalyzer
from src.catalog.component_catalog import ComponentCatalog
from src.flow.flow_analyzer import FlowAnalyzer
from src.local.embeddings import lexical_embedding
from src.riaf import INTENTS, compiler, intent, policies, render, runner
from src.riaf import store as riaf_store

SHOP = {
    "README.md": "# tiny-shop\nA small online shop.\n",
    "api/checkout_controller.py": (
        "from services.order_service import OrderService\n\norders = OrderService()\n\n\n"
        "def checkout(request):\n    cart = request['cart']\n    return orders.place_order(cart)\n"
    ),
    "services/order_service.py": (
        "from services.payment_service import PaymentService\n\n\n"
        "class OrderService:\n"
        "    def __init__(self):\n        self.payments = PaymentService()\n\n"
        "    def place_order(self, cart):\n"
        "        self.validate_cart(cart)\n"
        "        total = sum(i['price'] for i in cart['items'])\n"
        "        return self.payments.charge_card(cart['customer'], total)\n\n"
        "    def validate_cart(self, cart):\n"
        "        if not cart['items']:\n            raise ValueError('empty')\n        return True\n"
    ),
    "services/payment_service.py": (
        "class PaymentService:\n"
        "    def charge_card(self, customer, amount):\n"
        "        if amount <= 0:\n            return {'status': 'declined'}\n"
        "        return {'status': 'paid', 'amount': amount}\n"
    ),
    "tests/test_payments.py": (
        "from services.payment_service import PaymentService\n\n\n"
        "def test_charge_card_declines_zero():\n"
        "    assert PaymentService().charge_card({}, 0)['status'] == 'declined'\n"
    ),
}
DESCRIPTIONS = {
    "checkout": "Entry point when a shopper pays for the cart.",
    "place_order": "Runs the order workflow: validates the cart and takes payment.",
    "validate_cart": "Checks a cart has items before an order is placed.",
    "charge_card": "Collects payment for an order from the customer's card.",
}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True, capture_output=True,
    ).stdout.decode()


@pytest.fixture
def shop(tmp_path, monkeypatch):
    """An analysed shop repository behind a stand-in for the app's service."""
    from src.calibrated import store as calibrated_store
    from src.vector import s3_vectors_client

    monkeypatch.setenv("CODEKB_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CODEKB_CALIBRATED", "observe")
    monkeypatch.setenv("CODEKB_LLM_PROVIDER", "demo")
    calibrated_store.reset_store()
    riaf_store.reset_store()

    root = tmp_path / "shop"
    for name, text in SHOP.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "initial")
    commit = _git(root, "rev-parse", "HEAD").strip()

    catalog = ComponentCatalog(None)
    kb = CodeAnalyzer(catalog).analyze_directory(root, "shop")
    flow = FlowAnalyzer(catalog)
    flow.build_call_graph(kb.components)
    described = {c.id: DESCRIPTIONS[c.get_simple_name()] for c in kb.components if c.get_simple_name() in DESCRIPTIONS and c.type.value in ("function", "method")}

    class FakeVectors:
        def retrieve_with_metadata_filter(self, query, flt, top_k=20):
            q = lexical_embedding(query)
            hits = []
            for key, text in described.items():
                v = lexical_embedding(text)
                hits.append({"key": key, "distance": 1 - sum(a * b for a, b in zip(q, v)), "metadata": {"space_id": "shop", "description": text}})
            return sorted(hits, key=lambda h: h["distance"])[:top_k]

        def get_descriptions(self, keys):
            return {k: described[k] for k in keys if k in described}

    monkeypatch.setattr(s3_vectors_client, "S3VectorsClient", FakeVectors)

    def no_overview(space_id, key):
        raise KeyError(key)

    service = SimpleNamespace(
        _load_context=lambda space_id: SimpleNamespace(knowledge_base=kb, flow_analyzer=flow, etag="v1"),
        source_provider=SimpleNamespace(source_root=lambda space_id: root),
        _read_status=lambda space_id: {"git_url": root.as_uri(), "git_commit_hash": commit},
        get_space_overview_document=no_overview,
    )
    yield SimpleNamespace(service=service, root=root, commit=commit)
    calibrated_store.reset_store()
    riaf_store.reset_store()


# ── intent router ───────────────────────────────────────────────────────


def test_a_settled_reading_does_not_flicker_when_one_more_character_arrives():
    first = intent.route("Fix the null pointer in TollSession.close", use_model=False)
    nxt = intent.route("Fix the null pointer in TollSession.close()", use_model=False, prior=first["probabilities"])
    assert nxt["top"] == "bug_fix" and nxt["smoothed"] is True
    assert nxt["method"] == "partial-utterance cascade"


def test_delete_finished_jobs_leaves_a_running_one(tmp_path):
    from src.riaf.store import RiafStore

    store = RiafStore(tmp_path / "riaf.sqlite")
    store.save_run("done", "p", "space", "completed", {"request": "done"})
    store.save_run("bad", "p", "space", "failed", {"request": "bad"})
    store.save_run("now", "p", "space", "running", {"request": "now"})
    removed = store.delete_matching("space", {"completed", "failed"})
    assert {item["id"] for item in removed} == {"done", "bad"}
    assert store.get_run("done") is None
    assert store.get_run("now")["status"] == "running"
    assert store.delete_run("now")["id"] == "now"
    assert store.get_run("now") is None


def test_clear_request_takes_the_single_branch():
    routed = intent.route("Fix the null pointer in TollSession.close()", use_model=False)
    assert routed["top"] == "bug_fix" and routed["branch"] == "single"
    assert routed["confidence"] == "high" and routed["question"] is None
    assert routed["anchors"]["missing"] == ["TollSession.close"]


def test_mixed_request_is_split_into_units_and_blended():
    routed = intent.route(
        "Fix the null check in TollSession.close() and add a config flag so ops can disable it", use_model=False
    )
    assert [u["top"] for u in routed["units"]] == ["bug_fix", "feature"]
    assert routed["branch"] in ("blended", "probe")
    top_two = {r["intent"] for r in routed["ranked"][:2]}
    assert top_two == {"bug_fix", "feature"}
    assert abs(sum(routed["probabilities"].values()) - 1.0) < 0.01


def test_vague_request_asks_one_question():
    routed = intent.route("This module feels fragile", use_model=False)
    assert routed["branch"] == "clarify" and routed["confidence"] == "low"
    assert routed["question"].startswith("I can read this two ways")
    assert "something else" not in routed["question"]


def test_order_words_record_a_dependency():
    routed = intent.route("First refactor place_order to extract the payment step, then add tests for charge_card", use_model=False)
    assert len(routed["units"]) == 2
    assert routed["units"][1]["depends_on"] == 0
    assert [u["top"] for u in routed["units"]] == ["refactor", "test"]


def test_probe_shifts_weight_toward_what_the_repository_supports():
    flat = {i: 1 / len(INTENTS) for i in INTENTS}
    with_names = intent._probe(flat, grounded=2, ungrounded=0, has_error_text=False)
    assert with_names["bug_fix"] > with_names["feature"] > 0
    new_names = intent._probe(flat, grounded=0, ungrounded=1, has_error_text=False)
    assert max(new_names, key=new_names.get) == "feature"


def test_entropy_bounds():
    assert intent.entropy({i: (1.0 if i == "bug_fix" else 0.0) for i in INTENTS}) == 0
    assert intent.entropy({i: 1 / len(INTENTS) for i in INTENTS}) == pytest.approx(1.0)


def test_anchor_extraction():
    names = intent.extract_anchors("Rename `charge_card` in services/payment_service.py and update OrderService.place_order")
    assert names == ["charge_card", "services/payment_service.py", "OrderService.place_order"]


def test_risk_and_scope_words():
    assert intent.route("Fix the password reset token expiry", use_model=False)["risk"] == "high"
    assert intent.route("Rename get_user across the entire codebase", use_model=False)["scope"] == "repo_wide"


# ── policy composer ─────────────────────────────────────────────────────


def test_single_branch_uses_one_policy_unchanged():
    routed = intent.route("Fix the crash in parse_header", use_model=False)
    composed = policies.compose(routed)
    assert composed["weights"] == {"bug_fix": 1.0}
    assert composed["shares"] == {k: round(v, 3) for k, v in policies.POLICIES["bug_fix"].items()}
    assert composed["margin"] == 0.0 and composed["callee_source"] is True


def test_blend_mixes_shares_by_probability_and_adds_margin():
    routed = intent.route("Refactor place_order and add tests for it", use_model=False)
    composed = policies.compose(routed)
    assert set(composed["weights"]) >= {"refactor", "test"}
    assert abs(sum(composed["shares"].values()) - 1.0) < 0.01
    low = min(policies.POLICIES["refactor"]["tests"], policies.POLICIES["test"]["tests"])
    high = max(policies.POLICIES["refactor"]["tests"], policies.POLICIES["test"]["tests"])
    assert low < composed["shares"]["tests"] < high
    assert composed["margin"] == policies.MEDIUM_MARGIN


def test_unclear_request_leans_on_the_general_policy():
    composed = policies.compose(intent.route("payments", use_model=False))
    assert composed["weights"]["other"] >= 0.5


# ── pack compiler ───────────────────────────────────────────────────────


def test_pack_for_a_named_function(shop):
    pack = compiler.compile_pack(shop.service, "shop", "Fix charge_card so a zero amount raises an error", 4000, use_model=False)
    by_kind = {}
    for item in pack["items"]:
        by_kind.setdefault(item["kind"], []).append(item)

    anchor = by_kind["anchor"][0]
    assert anchor["title"] == "PaymentService.charge_card" and anchor["tier"] == 1
    assert "def charge_card" in anchor["text"] and anchor["origin"] == "named in the request"
    assert anchor["file"] == "services/payment_service.py" and anchor["start"] == 2 and len(anchor["hash"]) == 12

    # The caller is reached through a call edge and shown with its call site.
    callers = [i["title"] for i in by_kind.get("callers", [])] + [i["title"] for i in by_kind["anchor"]]
    assert "OrderService.place_order" in callers
    # Tests are not indexed, so they are read from disk.
    assert by_kind["tests"][0]["file"] == "tests/test_payments.py"
    assert "test_charge_card_declines_zero" in by_kind["tests"][0]["text"]

    assert pack["sufficiency"]["value"] == "sufficient"
    assert pack["budget"]["used"] <= pack["budget"]["total"]
    assert pack["provenance"]["commit"] == shop.commit
    assert "services/payment_service.py" in pack["provenance"]["files"]
    assert riaf_store.get_store().get_pack(pack["id"])["request"] == pack["request"]


def test_probable_edge_is_used_and_labelled(shop):
    pack = compiler.compile_pack(shop.service, "shop", "Explain what happens in place_order", 6000, use_model=False)
    callers = [i for i in pack["items"] if i["title"] == "checkout"]
    assert callers, "checkout reaches place_order only through a probable edge"
    assert "probable call edge" in callers[0]["origin"] and "OrderService" in callers[0]["origin"]


def test_tight_budget_summarises_then_drops():
    def candidate(key, kind, rank, full_lines):
        full = "\n".join(f"line {i} of {key}" for i in range(full_lines))
        return {"key": key, "kind": kind, "component_id": key, "title": key, "file": f"{key}.py", "start": 1, "end": full_lines,
                "rank": rank, "why": "w", "origin": "o", "confidence": 1.0, "language": "python",
                "full": full, "summary": f"def {key}(): summary"}

    shares = {k: 0.0 for k in policies.KINDS}
    shares.update({"anchor": 0.6, "callees": 0.4})
    candidates = [
        candidate("small", "anchor", 1.0, 20),      # fits as source
        candidate("large", "anchor", 0.9, 400),     # too big: kept as a summary
        candidate("huge", "callees", 0.8, 4000),    # summary fits its kind
        candidate("extra", "tests", 0.7, 4000),     # no share and no spare room for source
    ]
    items, dropped, by_kind = compiler._fill(candidates, shares, 700)
    tiers = {i["title"]: i["tier"] for i in items}
    assert tiers["small"] == 1 and tiers["large"] == 2 and tiers["huge"] == 2
    assert "summary" in next(i for i in items if i["title"] == "large")["note"]
    assert tiers.get("extra") == 2  # its summary is paid for from budget other kinds left unused
    assert sum(i["tokens"] for i in items) <= 700 - compiler.HEADER_TOKENS
    assert all(i["tokens"] == compiler.tokens(i["text"]) for i in items)

    items, dropped, _ = compiler._fill(candidates, shares, compiler.HEADER_TOKENS + 60)
    assert [d["title"] for d in dropped] and all(d["reason"] == "did not fit in the budget" for d in dropped)


def test_unknown_names_become_open_lookups(shop):
    pack = compiler.compile_pack(shop.service, "shop", "Add a refund_order method to OrderService", 4000, use_model=False)
    assert any("refund_order" in point for point in pack["open_lookups"])
    assert pack["route"]["anchors"]["missing"] == ["refund_order"]


def test_decisions_are_logged(shop):
    from src.calibrated.store import get_store

    pack = compiler.compile_pack(shop.service, "shop", "Fix charge_card", 4000, use_model=False)
    points = {d["point"]: d for d in get_store().decisions("shop") if d["detail"].get("pack") == pack["id"]}
    assert set(points) == {"intent", "budget", "sufficiency"}
    assert points["intent"]["value"] == "bug_fix"
    assert abs(sum(points["budget"]["detail"]["shares"].values()) - 1.0) < 0.01


def test_rendered_prompt_has_task_reading_context_and_agreement(shop):
    pack = compiler.compile_pack(shop.service, "shop", "Fix charge_card and add a test for it", 4000, use_model=False)
    text = render.markdown(pack)
    for heading in ("# Task", "# How this context was chosen", "# Context", "## Code this task is about", "# Working agreement"):
        assert heading in text
    assert "services/payment_service.py:2-5" in text and "```python" in text
    assert "Work through it in this order" in text
    assert "# Working agreement" not in render.markdown(pack, for_agent=False)


def test_empty_request_is_rejected(shop):
    with pytest.raises(ValueError):
        compiler.compile_pack(shop.service, "shop", "   ", 4000)


# ── Claude Code runner ──────────────────────────────────────────────────

FAKE_CLAUDE = """import json, pathlib, sys
prompt = sys.stdin.read()
args = sys.argv[1:]
pathlib.Path("claude_args.json").write_text(json.dumps({"args": args, "has_task": "# Task" in prompt}))
target = pathlib.Path("services/payment_service.py")
target.write_text(target.read_text().replace("return {'status': 'declined'}", "raise ValueError('nothing to pay')"))
pathlib.Path("notes.txt").write_text("extra file\\n")
print(json.dumps({"result": "Changed charge_card to raise on a zero amount.", "is_error": False, "num_turns": 3, "total_cost_usd": 0.01}))
"""


@pytest.fixture
def fake_claude(tmp_path, monkeypatch):
    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE_CLAUDE)
    binary = tmp_path / "fake-claude"
    # A shebang cannot name an interpreter whose path contains a space.
    binary.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{script}' \"$@\"\n")
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("CODEKB_CLAUDE_BIN", str(binary))
    monkeypatch.setenv("CODEKB_LOCAL_MODE", "true")
    return binary


def test_run_works_on_an_isolated_branch_and_reports_what_changed(shop, fake_claude):
    pack = compiler.compile_pack(shop.service, "shop", "Fix charge_card so a zero amount raises an error", 4000, use_model=False)
    assert runner.status()["available"] is True
    runner.execute(shop.service, pack, "run000000001")
    run = riaf_store.get_store().get_run("run000000001")
    detail = run["detail"]
    assert run["status"] == "completed", detail
    assert detail["branch"].startswith("riaf/fix-charge-card") and detail["summary"].startswith("Changed charge_card")
    assert sorted(detail["changed_files"]) == ["claude_args.json", "notes.txt", "services/payment_service.py"]
    assert detail["pack_coverage"]["in_pack"] == 1 and "notes.txt" in detail["pack_coverage"]["outside_pack"]
    assert "payment_service.py" in detail["diff_stat"]

    # The developer's own checkout is untouched; the change is on the new branch only.
    assert "declined" in (shop.root / "services/payment_service.py").read_text()
    assert _git(shop.root, "status", "--porcelain").strip() == ""
    assert "nothing to pay" in _git(shop.root, "show", f"{detail['branch']}:services/payment_service.py")

    # Claude Code was launched headless, edit-only, with the pack as its prompt.
    launched = json.loads((Path(detail["worktree"]) / "claude_args.json").read_text())
    assert launched["has_task"] is True
    args = launched["args"]
    assert "-p" in args and args[args.index("--permission-mode") + 1] == "acceptEdits"
    assert args[args.index("--tools") + 1] == runner.TOOLS and "Bash" not in runner.TOOLS
    assert args[args.index("--output-format") + 1] == "stream-json"
    console = "\n".join(line["text"] for line in detail["console"])
    assert "Changed charge_card" in console and "nothing to pay" in console


def test_run_from_a_zip_upload_copies_the_source_into_a_fresh_repository(shop, fake_claude):
    shop.service._read_status = lambda space_id: {"git_url": "", "git_commit_hash": None}
    pack = compiler.compile_pack(shop.service, "shop", "Fix charge_card so a zero amount raises an error", 4000, use_model=False)
    runner.execute(shop.service, pack, "run000000002")
    run = riaf_store.get_store().get_run("run000000002")
    detail = run["detail"]
    assert run["status"] == "completed", detail
    assert detail["repository"] is None
    assert "indexed..." in detail["review"]
    assert "declined" in (shop.root / "services/payment_service.py").read_text()
    assert "nothing to pay" in (Path(detail["worktree"]) / "services/payment_service.py").read_text()


def test_a_finished_run_without_a_live_log_replays_its_diff(shop, fake_claude):
    pack = compiler.compile_pack(shop.service, "shop", "Fix charge_card so a zero amount raises an error", 4000, use_model=False)
    runner.execute(shop.service, pack, "run000000003")
    detail = dict(riaf_store.get_store().get_run("run000000003")["detail"])
    detail.pop("console", None)
    text = "\n".join(line["text"] for line in runner.playback(detail))
    assert "Changed charge_card" in text and "nothing to pay" in text


def test_run_fails_cleanly_without_claude_code(shop, monkeypatch, tmp_path):
    monkeypatch.setenv("CODEKB_CLAUDE_BIN", str(tmp_path / "missing"))
    monkeypatch.setenv("CODEKB_LOCAL_MODE", "true")
    assert runner.status()["available"] is False
    pack = compiler.compile_pack(shop.service, "shop", "Fix charge_card", 4000, use_model=False)
    with pytest.raises(runner.RunError):
        runner.start(shop.service, pack["id"])
