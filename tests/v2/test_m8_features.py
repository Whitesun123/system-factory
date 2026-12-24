"""M8.2: a feature is accepted by checks that a person wrote and no agent saw. Scripted replies; no model runs."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from systemfactory import feature
from systemfactory.api import create_app
from systemfactory.execution import LocalExecutionBackend
from systemfactory.oracle import OracleResult
from systemfactory.sandbox import Cancelled, CommandResult
from systemfactory.statemachine import LOOP_STEPS, PIPELINES, WF

from ..conftest import needs_docker, run_all
from .fake_ollama import FakeOllama
from .m3 import loaded
from .test_m23_accounting import _reply

TITLE = "Add a price label for shopcart/cart.py"
RULE = "price_label returns the amount with a dollar sign and exactly two decimals."
BODY = f"""{RULE}

```python
>>> from shopcart.cart import price_label
>>> price_label(3)
'$3.00'
```
"""
HELD_BACK = """>>> from shopcart.cart import price_label
>>> price_label(12.5)
'$12.50'
>>> price_label(0)
'$0.00'
"""
HEAD = "FLAT_SHIPPING = 4.99\n"
GOOD = "def price_label(amount: float) -> str:\n    return f'${amount:.2f}'\n"
OVERFITTED = "def price_label(amount: float) -> str:\n    return '$3.00'\n"


def fix(code: str) -> str:
    return json.dumps({"action": "submit", "summary": "adds the label", "edits": [
        {"file": "shopcart/cart.py", "search": HEAD, "replace": f"{HEAD}\n\n{code}"}]})


REVIEW = json.dumps({"analysis": "", "verdict": "approve", "summary": "ok", "findings": [], "checks": [
    {"function": "price_label", "call": "price_label(3)", "expected": "'$3.00'", "rule": RULE}]})


def start(orch, url: str = "http://127.0.0.1:9", held_back: str = HELD_BACK, body: str = BODY) -> int:
    return orch.submit(TITLE, body, config=loaded(url), held_back=held_back)


# ---- what a person may write
def test_checks_are_calls_of_imported_functions_with_plain_values():
    first, second = feature.parse(f"```\n{HELD_BACK}```")
    assert (first.call, first.expected, second.call) == ("price_label(12.5)", "'$12.50'", "price_label(0)")
    assert "from shopcart.cart import price_label" in second.oracle()
    assert feature.from_records([first.to_record()]) == (first,)


@pytest.mark.parametrize("text, match", [
    ("", "at least one"), ("only prose", "at least one"), (">>> price_label(3)\n'$3.00'", "imported above"),
    (">>> from shopcart.cart import *\n>>> f(1)\n1", "imported above"),
    (">>> from shopcart.cart import Cart\n>>> cart = Cart()\n", "one call"),
    (">>> from shopcart.cart import f\n>>> f(open('x'))\n1", "plain values"),
    (">>> from shopcart.cart import f\n>>> f(1)", "expected result"),
    (">>> from shopcart.cart import f\n>>> f(1)\n<object>", "expected result"),
    (">>> from shopcart.cart import f\n>>> f(\n1", "valid"),
    (">>> from shopcart.cart import f\n" + ">>> f(1)\n1\n" * 13, "at most 12"), ("x" * 8001, "longer than"),
])
def test_unusable_checks_are_explained(text, match):
    with pytest.raises(feature.InvalidChecks, match=match):
        feature.parse(text)


def test_a_feature_is_refused_before_it_starts_when_it_cannot_be_judged(orch):
    with pytest.raises(ValueError, match="acceptance examples"):
        start(orch, body="only words")
    with pytest.raises(ValueError, match="at least one held-back"):
        start(orch, held_back="none")
    with pytest.raises(ValueError, match="shopcart.carts.price_label"):
        start(orch, held_back=HELD_BACK.replace("shopcart.cart ", "shopcart.carts "))
    with pytest.raises(ValueError, match="needs a coding model"):
        orch.submit(TITLE, BODY, runtime="simulated", held_back=HELD_BACK)
    assert orch.store.list_workflows() == []


# ---- absent, or broken?
def failure(example: str, error: str) -> CommandResult:
    return CommandResult([], "", 1, "\n".join([
        "E   AssertionError: " + "*" * 70, 'E     File "issue #7", line 1, in issue_7', "E     Failed example:", f"E         {example}",
        "E     Exception raised:", "E         Traceback (most recent call last):",
        'E           File "<doctest issue_7[0]>", line 1, in <module>', f"E             {example}", f"E         {error}",
        "FAILED tests/test_issue_7.py::test_issue_7_reproduction", "1 failed in 0.01s"]), 0.1)


@pytest.mark.parametrize("line, error, base, status", [
    ("from shop.cart import label", "ImportError: cannot import name 'label'", {"shop/cart.py": "x = 1"}, "reproduced"),
    ("from shop import label", "ImportError: cannot import name 'label'", {"shop/__init__.py": ""}, "reproduced"),
    # the name is there, so something else is wrong with the import
    ("from shop.cart import label", "ImportError: libx is missing", {"shop/cart.py": "def label(): ..."}, "inconclusive"),
    ("from other.cart import label", "ImportError: cannot import name", {"shop/cart.py": "x = 1"}, "inconclusive"),
    ("from shop.new import label", "ModuleNotFoundError: No module named 'shop.new'", {"shop/cart.py": ""}, "inconclusive"),
    ("cart.label()", "AttributeError: 'Cart' object has no attribute 'label'", {}, "reproduced"),
    ("total(1, tax=2)", "TypeError: total() got an unexpected keyword argument 'tax'", {}, "reproduced"),
    ("total('3' + 1)", "TypeError: can only concatenate str", {}, "inconclusive"),
    ("[].label()", "AttributeError: 'list' object has no attribute 'label'", {}, "inconclusive"),
])
def test_only_missing_behaviour_unlocks_a_feature(line, error, base, status):
    example = f">>> from shop.cart import Cart, total\n>>> cart = Cart()\n>>> {line}\n1\n"
    assert feature.classify(failure(line, error), "tests/test_issue_7.py", 7, example, base).status == status


@pytest.mark.parametrize("expected, returned, passes", [
    ("10", "10", True), ("10", "10.0", False), ("True", "1", False), ("[1, (2,)]", "[1, (2,)]", True),
    ("[1]", "[True]", False), ("{'a': [1.5]}", "{'a': [1.5]}", True), ("{'a': 1}", "{'a': 1, 'b': 2}", False)])
def test_values_are_compared_as_strictly_as_the_examples(expected, returned, passes, tmp_path):
    (tmp_path / "shop.py").write_text(f"def f():\n    return {returned}\n", encoding="utf-8")
    checks = feature.parse(f">>> from shop import f\n>>> f()\n{expected}")
    (result,) = feature.run(checks, tmp_path, LocalExecutionBackend(), require_container=False, check_stop=lambda: None)
    assert result["passed"] is passes, result


def test_held_back_checks_obey_cancellation_and_stop_after_a_timeout(tmp_path, monkeypatch):
    checks, asked = feature.parse(HELD_BACK), []

    def endless(code, worktree, backend, **kw):
        asked.append(kw["should_stop"])
        return OracleResult(None, "oracle timed out", "test", 1, True)
    monkeypatch.setattr(feature, "run_oracle", endless)
    results = feature.run(checks, tmp_path, LocalExecutionBackend(), require_container=False, check_stop=lambda: None)
    assert len(asked) == 1 and [r["passed"] for r in results] == [None, None]

    def stop():
        raise Cancelled("stopped")
    with pytest.raises(Cancelled):
        feature.run(checks, tmp_path, LocalExecutionBackend(), require_container=False, check_stop=stop)
    assert len(asked) == 1


# ---- the whole way
@needs_docker
def test_a_general_solution_reaches_the_person_and_no_agent_saw_the_held_back_checks(orch):
    with FakeOllama([_reply(fix(GOOD)), _reply(REVIEW), _reply(REVIEW)]) as fake:
        wf = start(orch, fake.url)
        run_all(orch)
        asked = json.dumps(fake.chat_requests)
    row = orch.store.workflow(wf)
    assert row["state"] == WF.AWAITING_APPROVAL, row["error"]
    assert row["kind"] == "feature" and row["data"]["reproduce"]["held_back"] == {"checks": 2, "failing_on_base": 2}
    gate = row["data"]["quality_gate"]
    assert gate["checks"]["held_back"] == {"ok": True, "note": "2/2 checks that no agent was shown pass"}
    assert all(c["ok"] for c in gate["criteria"]) and len(gate["criteria"]) == 7
    assert "12.5" not in asked and "price_label(0)" not in asked, "held-back checks are shown to no agent"
    assert "adds NEW behaviour" in asked and "adds a new feature" in asked
    assert "does not exist on the base commit" in row["data"]["reproduce"]["reproduction"]["reason"]


@needs_docker
def test_a_solution_that_only_fits_the_examples_is_stopped_although_both_reviewers_approve(orch):
    with FakeOllama([_reply(fix(OVERFITTED)), _reply(REVIEW), _reply(REVIEW)]) as fake:
        wf = start(orch, fake.url)
        run_all(orch)
        requests = len(fake.chat_requests)
    row = orch.store.workflow(wf)
    assert row["state"] == WF.FAILED and "held_back" in row["error"] and requests == 3
    shown = [e["content"] for e in orch.store.get_evidence(wf) if e["title"].startswith("Held-back checks on the final")]
    assert len(shown) == 1 and "[FAIL] H1 price_label(12.5)" in shown[0]


@needs_docker
@pytest.mark.parametrize("held_back, body, error", [
    (">>> from shopcart.cart import bulk_discount_percent\n>>> bulk_discount_percent(9)\n0.0",
     BODY.replace("import price_label", "import bulk_discount_percent, price_label"), "already passes"),
    (HELD_BACK.replace("price_label", "bulk_discount_percent"), BODY.replace("price_label(3)\n'$3.00'", "bulk_discount_percent(9)\n0.0").replace(
        "import price_label", "import bulk_discount_percent"), "nothing to add")])
def test_checks_that_prove_nothing_stop_the_work_before_any_model_is_asked(orch, held_back, body, error):
    with FakeOllama([]) as fake:
        wf = start(orch, fake.url, held_back, body)
        run_all(orch)
        assert fake.chat_requests == []
    row = orch.store.workflow(wf)
    assert row["state"] == WF.BLOCKED and error in row["error"]


def test_the_dashboard_starts_a_feature_and_explains_a_refusal(settings):
    with TestClient(create_app(settings, start_worker=False, config=loaded()), base_url="http://127.0.0.1:8765") as c:
        ask = {"mode": "configured", "title": TITLE, "body": BODY, "held_back": HELD_BACK}
        made = c.post("/api/v2/runs", json=ask)
        assert made.status_code == 201, made.text
        refused = c.post("/api/v2/runs", json={**ask, "held_back": "words"})
        assert refused.status_code == 400 and "at least one held-back" in refused.json()["detail"]
        assert c.post("/api/v2/runs", json={**ask, "mode": "simulated"}).status_code == 400


def test_a_feature_stored_before_there_was_a_baseline_keeps_its_steps_and_blocks_at_coding(orch):
    wf = orch.submit("Add CSV export", "I would like to export the cart (shopcart/cart.py).")
    old = [s for s in PIPELINES["feature"] if s[0] != "reproduce"]
    with pytest.MonkeyPatch.context() as m:
        m.setitem(PIPELINES, "feature", old)
        orch.store.reconcile_pipeline(wf, PIPELINES, LOOP_STEPS)
        with orch.store.tx(wf) as c:
            orch.store._add_steps(c, wf, old[1:])
            c.execute("UPDATE workflows SET kind = 'feature' WHERE id = ?", (wf,))
            c.execute("UPDATE steps SET status = 'succeeded', output = '{}' WHERE workflow_id = ? AND name = 'triage'", (wf,))
    assert orch.store.reconcile_pipeline(wf, PIPELINES, LOOP_STEPS) in ([], ["workflow data restored from step outputs: triage"])
    assert [s["name"] for s in orch.store.get_steps(wf)] == [n for n, _ in old]
