"""Tests for the calibrated decision layer."""

import subprocess
from pathlib import Path

import numpy as np
import pytest

from src.analysis.code_analyzer import CodeAnalyzer
from src.calibrated import edges, history, mathutil, relevance, search
from src.calibrated.store import Store
from src.catalog.component_catalog import ComponentCatalog
from src.core.models import DEFAULT_SCHEME, ComponentType
from src.flow.flow_analyzer import FlowAnalyzer

SHOP = {
    "api/checkout_controller.py": (
        "from services.order_service import OrderService\n\n"
        "orders = OrderService()\n\n\n"
        "def checkout(request):\n"
        "    cart = request['cart']\n"
        "    return orders.place_order(cart)\n"
    ),
    "services/order_service.py": (
        "from utils.money import format_money\n\n\n"
        "class OrderService:\n"
        "    def place_order(self, cart):\n"
        "        self.validate_cart(cart)\n"
        "        total = sum(i['price'] for i in cart['items'])\n"
        "        if total > 100:\n"
        "            total = total - 5\n"
        "        return format_money(total)\n\n"
        "    def validate_cart(self, cart):\n"
        "        if not cart['items']:\n"
        "            raise ValueError('empty')\n"
        "        return True\n"
    ),
    "utils/money.py": "def format_money(amount):\n    return f'Rs {amount}'\n",
    "utils/tasks.py": (
        "CARTS = []\n\n\n"
        "def expire_carts(now):\n"
        "    old = [c for c in CARTS if now - c['created'] > 1800]\n"
        "    for cart in old:\n"
        "        CARTS.remove(cart)\n"
        "    return len(old)\n"
    ),
}


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


@pytest.fixture
def shop(tmp_path):
    root = tmp_path / "shop"
    _write(root, SHOP)
    catalog = ComponentCatalog(None)
    kb = CodeAnalyzer(catalog).analyze_directory(root, "shop")
    flow = FlowAnalyzer(catalog)
    flow.build_call_graph(kb.components)
    return root, kb.components, flow._call_graph


def _by_name(rows, name, key="component_id"):
    return next(r for r in rows if r[key].endswith(name))


# ── numeric helpers ─────────────────────────────────────────────────────


def test_logistic_fit_recovers_a_simple_rule():
    rng = np.random.default_rng(0)
    x = rng.normal(size=(600, 2))
    y = (rng.random(600) < mathutil.sigmoid(2.0 * x[:, 0] - 1.0)).astype(float)
    model = mathutil.fit_logistic(x, y)
    p = mathutil.predict_logistic(model, x)
    assert model["w"][0] > 1.0 and abs(model["w"][1]) < 0.4
    assert mathutil.auc(p, y) > 0.8
    assert mathutil.brier(p, y) < mathutil.brier(np.full(600, y.mean()), y)


def test_reliability_is_zero_for_perfect_calibration_and_large_when_off():
    y = np.array([0, 0, 0, 1] * 50, dtype=float)
    table, error = mathutil.reliability(np.full(200, 0.25), y)
    assert error == pytest.approx(0.0, abs=1e-9)
    assert [b for b in table if b["count"]][0]["observed"] == 0.25
    assert mathutil.reliability(np.full(200, 0.9), y)[1] == pytest.approx(0.65)


def test_auc_handles_ties_and_single_class():
    assert mathutil.auc(np.array([0.5, 0.5]), np.array([1, 0])) == 0.5
    assert mathutil.auc(np.array([0.9, 0.1]), np.array([1, 0])) == 1.0
    assert mathutil.auc(np.array([0.9, 0.1]), np.array([1, 1])) is None


# ── edges ───────────────────────────────────────────────────────────────


def test_probable_edge_found_for_module_level_instance(shop):
    root, components, graph = shop
    found = edges.compute(components, graph, root)
    probable = [e for e in found if e["kind"] == "probable"]
    edge = next(e for e in probable if e["caller"].endswith(".checkout"))
    assert edge["callee"].endswith("OrderService.place_order")
    assert edge["confidence"] == 0.9
    assert "OrderService" in edge["reason"]
    # The upstream analyzer left this call unresolved.
    assert not [c for c in graph.get(edge["caller"], []) if c[0] == edge["callee"]]


def test_resolved_edges_keep_high_confidence_and_are_not_duplicated(shop):
    root, components, graph = shop
    found = edges.compute(components, graph, root)
    resolved = [e for e in found if e["kind"] == "resolved"]
    assert resolved and all(e["confidence"] == edges.RESOLVED for e in resolved)
    pairs = [(e["caller"], e["callee"]) for e in found]
    assert len(pairs) == len(set(pairs))


def test_receiver_type_patterns():
    assert edges._receiver_type("orders", "orders = OrderService()") == "OrderService"
    assert edges._receiver_type("svc", "private final PaymentService svc;") == "PaymentService"
    assert edges._receiver_type("repo", "const repo: UserRepo = make()") == "UserRepo"
    assert edges._receiver_type("x", "x = compute()") is None


# ── relevance ───────────────────────────────────────────────────────────


def _relevance(shop, model=None):
    root, components, graph = shop
    found = edges.compute(components, graph, root)
    callers, links = {}, {}
    for e in found:
        if e["kind"] == "probable":
            callers[e["callee"]] = callers.get(e["callee"], 0) + e["confidence"]
            for end in (e["caller"], e["callee"]):
                links[end] = links.get(end, 0) + e["confidence"]
    return relevance.compute(components, graph, None, root, callers, links, model)


def test_orphan_with_weak_evidence_is_uncertain_not_skipped(shop):
    rows = _relevance(shop)
    expire = _by_name(rows, ".expire_carts")
    assert expire["fixed_tier"] == "low"  # the fixed rule would skip it
    assert expire["features"]["orphan"] == 1.0
    assert expire["band"] == "uncertain"
    assert expire["probability"] > relevance.SKIP_AT_OR_BELOW


def test_probable_edge_counts_as_evidence(shop):
    rows = _relevance(shop)
    assert _by_name(rows, ".checkout")["features"]["orphan"] == 0.0
    assert _by_name(rows, "OrderService.place_order")["features"]["probable_callers"] == 0.9


def test_connected_utility_is_confidently_irrelevant(shop):
    money = _by_name(_relevance(shop), ".format_money")
    assert money["band"] == "likely_irrelevant"
    assert money["probability"] <= relevance.SKIP_AT_OR_BELOW


def test_bands():
    assert relevance.band_for(0.85) == "likely_relevant"
    assert relevance.band_for(0.5) == "uncertain"
    assert relevance.band_for(0.2) == "likely_irrelevant"


def test_rescaled_model_keeps_order_and_changes_confidence(shop):
    prior = _relevance(shop)
    model = {"features": ["prior_logit"], "kind": "rescaled", "mean": [0.0], "std": [1.0], "w": [0.2], "b": -0.5}
    fitted = _relevance(shop, model)
    order = lambda rows: [r["component_id"] for r in sorted(rows, key=lambda r: r["probability"])]
    assert order(prior) == order(fitted)
    spread = lambda rows: max(r["probability"] for r in rows) - min(r["probability"] for r in rows)
    assert spread(fitted) < spread(prior)


# ── search ──────────────────────────────────────────────────────────────


def _hit(key, distance):
    return {"key": key, "distance": distance, "metadata": {"space_id": "s"}}


def test_rerank_lets_relevance_break_near_ties():
    results = [_hit("util", 0.50), _hit("core", 0.52), _hit("far", 0.9)]
    ranked = search.rerank(results, {"util": 0.05, "core": 0.95}, 3)
    assert [r["key"] for r in ranked] == ["core", "util", "far"]
    assert ranked[0]["metadata"]["similarity_rank"] == 2
    assert ranked[0]["metadata"]["calibrated_relevance"] == 0.95


def test_rerank_does_not_override_a_clearly_closer_result():
    results = [_hit("close", 0.2), _hit("vague", 0.7)]
    ranked = search.rerank(results, {"close": 0.1, "vague": 0.9}, 2)
    assert ranked[0]["key"] == "close"


def test_match_decision_strong_when_one_result_stands_out_and_weak_when_flat():
    standout = [_hit("a", 0.2)] + [_hit(f"b{i}", 0.80 + i * 0.01) for i in range(8)]
    flat = [_hit(f"c{i}", 0.70 + i * 0.01) for i in range(9)]
    assert search.match_decision(standout, None)["label"] == "strong"
    assert search.match_decision(flat, None)["label"] == "weak"
    assert search.match_decision([_hit("a", 0.2)], None)["label"] == "unknown"


# ── store ───────────────────────────────────────────────────────────────


def test_store_round_trip(tmp_path):
    store = Store(tmp_path / "c.sqlite")
    assert store.get_setting("mode") is None
    store.set_setting("mode", "on")
    assert store.get_setting("mode") == "on"
    store.replace_space(
        "s", "v1", "prior",
        [{"component_id": "s::f", "probability": 0.3, "band": "uncertain", "fixed_score": 0.0,
          "fixed_tier": "low", "features": {"orphan": 1.0}, "reasons": ["weak"]}],
        [{"caller": "s::a", "callee": "s::f", "confidence": 0.9, "kind": "probable", "call_name": "x.f", "reason": "r"}],
    )
    assert store.state("s")["version"] == "v1"
    assert store.relevance_map("s") == {"s::f": 0.3}
    assert store.edges("s", "probable")[0]["confidence"] == 0.9
    store.log_decisions([{"space_id": "s", "point": "relevance", "subject": "s::f", "value": "describe", "probability": 0.3, "fixed_value": "skip"}])
    assert store.decisions("s")[0]["fixed_value"] == "skip"
    assert store.decision_counts("s") == {"relevance": 1}
    store.save_model("s", "relevance", {"w": [1.0]})
    assert store.get_model("s", "relevance") == {"w": [1.0]}
    run = store.start_run("s")
    store.update_run(run, "completed", {"step": "done"})
    assert store.latest_run("s")["status"] == "completed"


# ── history ─────────────────────────────────────────────────────────────


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True, capture_output=True,
    )


def test_mine_commits_maps_changed_lines_to_current_functions(tmp_path):
    repo = tmp_path / "repo"
    _write(repo, SHOP)
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "initial import")
    money = repo / "utils/money.py"
    money.write_text("def format_money(amount):\n    return f'INR {amount:,.2f}'\n")
    _git(repo, "commit", "-qam", "fix: show two decimals in money (#12)")
    orders = repo / "services/order_service.py"
    orders.write_text(orders.read_text().replace("raise ValueError('empty')", "raise ValueError('Cart is empty')"))
    (repo / "README.md").write_text("docs only\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "clearer empty cart error")

    kb = CodeAnalyzer(ComponentCatalog(None)).analyze_directory(repo, "shop")
    known = {c.id for c in kb.components if c.type in (ComponentType.FUNCTION, ComponentType.METHOD)}
    commits = history.mine_commits(repo, None, "shop", DEFAULT_SCHEME, known, {".py"}, 50)

    assert [c["subject"] for c in commits][0] == "initial import"  # oldest first
    by_subject = {c["subject"]: c["touched"] for c in commits}
    assert [t.split(".")[-1] for t in by_subject["fix: show two decimals in money (#12)"]] == ["format_money"]
    assert [t.split(".")[-1] for t in by_subject["clearer empty cart error"]] == ["validate_cart"]
    assert len(by_subject["initial import"]) == len(known)


def test_clean_subject_strips_prefix_and_pr_number():
    assert history._clean_subject("fix(auth): reject expired tokens (#123)") == "reject expired tokens"
    assert history._clean_subject("Add retry to card charge") == "Add retry to card charge"


# ── modes and hooks ─────────────────────────────────────────────────────


def test_hooks_are_inert_when_off(monkeypatch, tmp_path):
    from src.calibrated import hooks, store as store_module

    monkeypatch.setenv("CODEKB_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CODEKB_CALIBRATED", "off")
    store_module.reset_store()
    try:
        results = [_hit("a", 0.1)]
        assert hooks.summarizer_skip(object(), "s", ["a"]) is None
        assert hooks.search_pool_size(7) == 7
        assert hooks.search_results("q", results, 5, 20) is results
        assert hooks.dependencies(object(), "s", "a", {"x": 1}) == {"x": 1}
    finally:
        store_module.reset_store()


def test_search_hook_reorders_only_when_on(monkeypatch, tmp_path):
    from src import calibrated
    from src.calibrated import hooks, store as store_module

    monkeypatch.setenv("CODEKB_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CODEKB_CALIBRATED", "observe")
    store_module.reset_store()
    try:
        store = store_module.get_store()
        store.replace_space("s", "v", "prior", [
            {"component_id": k, "probability": p, "band": "uncertain", "fixed_score": 0.0,
             "fixed_tier": "low", "features": {}, "reasons": []}
            for k, p in (("util", 0.05), ("core", 0.95))
        ], [])
        results = [_hit("util", 0.50), _hit("core", 0.52)] + [_hit(f"x{i}", 0.9) for i in range(5)]
        observed = hooks.search_results("where is it", results, 3, 20)
        assert [r["key"] for r in observed[:2]] == ["util", "core"]  # unchanged
        assert store.decisions("s", "match")[0]["mode"] == "observe"

        calibrated.set_mode("on")
        assert hooks.search_pool_size(3) == search.POOL_SIZE
        ranked = hooks.search_results("where is it", results, 3, 20)
        assert [r["key"] for r in ranked] == ["core", "util", "x0"]
        assert ranked[0]["metadata"]["match_label"] in ("strong", "moderate", "weak")
    finally:
        store_module.reset_store()


def test_calls_inside_a_nested_function_are_not_charged_to_the_outer_one(tmp_path):
    root = tmp_path / "nested"
    _write(root, {
        "app.py": (
            "def helper():\n    return 1\n\n\n"
            "def other():\n    return 2\n\n\n"
            "def outer():\n"
            "    def inner():\n"
            "        return other()\n"
            "    return helper()\n"
        ),
    })
    catalog = ComponentCatalog(None)
    kb = CodeAnalyzer(catalog).analyze_directory(root, "n")
    flow = FlowAnalyzer(catalog)
    flow.build_call_graph(kb.components)
    found = edges.compute(kb.components, {}, root)  # empty graph: everything is unresolved
    outer = {e["callee"].split(".")[-1] for e in found if e["caller"].endswith(".outer")}
    assert "helper" in outer and "other" not in outer


def test_definitions_special_methods_and_other_classes_methods_are_not_bare_calls(tmp_path):
    root = tmp_path / "defs"
    _write(root, {
        "models.py": (
            "class A:\n"
            "    def __repr__(self):\n        return 'A'\n\n"
            "    def save(self):\n        return store(self)\n\n\n"
            "class B:\n"
            "    def __repr__(self):\n        return 'B'\n\n"
            "    def save(self):\n        return 2\n\n\n"
            "def store(item):\n    return item\n"
        ),
    })
    catalog = ComponentCatalog(None)
    kb = CodeAnalyzer(catalog).analyze_directory(root, "d")
    found = edges.compute(kb.components, {}, root)
    pairs = {(e["caller"].split("::")[-1].split(".", 1)[1], e["callee"].split("::")[-1].split(".", 1)[1]) for e in found}
    assert ("A.save", "store") in pairs
    # A method's own definition line is not a call to the same-named method of another class.
    assert not [p for p in pairs if p[1].endswith("__repr__")]
    assert ("A.save", "B.save") not in pairs and ("B.save", "A.save") not in pairs


def test_guards_switch_off_decisions_that_history_did_not_support(monkeypatch, tmp_path):
    from src import calibrated
    from src.calibrated import hooks, service, store as store_module

    monkeypatch.setenv("CODEKB_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("CODEKB_CALIBRATED", "on")
    store_module.reset_store()
    try:
        store = store_module.get_store()
        store.replace_space("s", "v", "prior", [
            {"component_id": k, "probability": p, "band": "uncertain", "fixed_score": 0.0,
             "fixed_tier": "low", "features": {}, "reasons": []}
            for k, p in (("util", 0.05), ("core", 0.95))
        ], [])
        results = [_hit("util", 0.50), _hit("core", 0.52)] + [_hit(f"x{i}", 0.9) for i in range(5)]
        assert service.skip_allowed("s") and service.rerank_allowed("s")  # before calibration
        assert [r["key"] for r in hooks.search_results("q", results, 2, 20)] == ["core", "util"]

        store.save_model("s", "guards", {"skip": {"trusted": False}, "rerank": {"trusted": False}})
        assert not service.skip_allowed("s")
        assert service._skip_value(0.05, service.skip_allowed("s")) == "describe"
        assert [r["key"] for r in hooks.search_results("q", results, 2, 20)] == ["util", "core"]
        assert calibrated.get_mode() == "on"
    finally:
        store_module.reset_store()
