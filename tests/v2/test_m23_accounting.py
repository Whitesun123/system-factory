"""M2.3: reservation before dispatch, idempotent settlement, nullable usage, deadlines, cancellation, malformed replies.

Model traffic goes to a scripted local HTTP stand-in (tests/v2/fake_ollama.py): no model is loaded and no inference
runs. Workflow-level cases execute coder output, so they need the Docker sandbox (M1.6)."""
from __future__ import annotations

import json
import threading
import time

import pytest

from systemfactory import reviewers
from systemfactory.ledger import BudgetRefused, Ledger, LedgerConflict, debit_microusd, limit_microusd
from systemfactory.llm import InferenceTimeout, InvalidModelOutput, OllamaClient, ProviderError, \
    ProviderUnavailable, Recorder
from systemfactory.sandbox import Cancelled, StepTimeout
from systemfactory.statemachine import WF
from systemfactory.store import LeaseLost

from ..conftest import needs_docker, run_all, submit_sample
from .fake_ollama import MODEL, FakeOllama

BOUND = 2 * 12288  # default reservation: context window plus an output bound of the same size
DEAD = "http://127.0.0.1:9"
BUNDLE = {"issue": {"title": "t", "body": "b"}, "prd": {}, "plan": {}, "iteration": 1, "diff": "", "tests": {},
          "previous_iterations": [], "files_after": {}, "files_before": {}, "requirements": []}


def _workflow(orch, **budget) -> int:
    return orch.store.create_workflow("t", "b", "/r", options={}, budget={"max_llm_tokens": 600_000,
                                                                         "max_cost_usd": 1.0, **budget})


def _reply(content: str = '{"action": "list_files"}', pin: int | None = 120, pout: int | None = 30, **kw) -> dict:
    return {"content": content, "prompt_eval_count": pin, "eval_count": pout, **kw}


def _chat(orch, wf_id: int, url: str, **recorder_kw):
    rec = Recorder(orch.store, wf_id, 1, "coding", "coding", attempt=1, **recorder_kw)
    return rec, rec.chat(OllamaClient(base_url=url, timeout=30), MODEL, [{"role": "user", "content": "x"}])


# ---- ledger rules -------------------------------------------------------------------------------------------------
def test_reservation_is_refused_before_anything_is_recorded(orch):
    wf_id = _workflow(orch, max_llm_tokens=1000)
    ledger = Ledger(orch.store)
    with pytest.raises(BudgetRefused, match="nothing was sent"):
        ledger.reserve("c1", wf_id, tokens=1001, microusd=0, rate_version=None)
    assert ledger.entries(wf_id) == []
    first = ledger.reserve("c2", wf_id, tokens=600, microusd=0, rate_version=None)
    assert ledger.reserve("c2", wf_id, tokens=600, microusd=0, rate_version=None) == first  # idempotent by call id
    with pytest.raises(BudgetRefused):
        ledger.reserve("c3", wf_id, tokens=401, microusd=0, rate_version=None)  # 600 is held by c2


def test_settlement_is_exactly_once(orch):
    wf_id = _workflow(orch)
    ledger = Ledger(orch.store)
    ledger.reserve("c", wf_id, tokens=5000, microusd=0, rate_version=None)
    for _ in range(3):  # a retry or a restart settles again
        ledger.settle("c", "settled", input_tokens=100, output_tokens=20, cost_microusd=0)
    usage = orch.store.workflow(wf_id)["usage"]
    assert usage["llm_tokens"] == 120 and ledger.committed(wf_id).tokens == 120
    with pytest.raises(LedgerConflict):
        ledger.settle("c", "settled", input_tokens=1, output_tokens=1, cost_microusd=0)
    ledger.settle("c", "uncertain")  # a late "uncertain" cannot reopen a settled call
    assert ledger.entry("c")["status"] == "settled"


def test_unsent_releases_uncertain_holds_and_unreported_counts_the_bound(orch):
    wf_id = _workflow(orch)
    ledger = Ledger(orch.store)
    for call in ("unsent", "uncertain", "unreported"):
        ledger.reserve(call, wf_id, tokens=1000, microusd=0, rate_version=None)
    ledger.settle("unsent", "unsent")
    ledger.settle("uncertain", "uncertain", note="timed out")
    ledger.settle("unreported", "settled", input_tokens=None, output_tokens=None, cost_microusd=0)
    committed = ledger.committed(wf_id)
    assert (committed.tokens, committed.reserved_tokens) == (2000, 2000)
    usage = orch.store.workflow(wf_id)["usage"]
    assert usage["llm_tokens"] == 0 and usage["unreported_calls"] == 1 and usage["uncertain_calls"] == 1
    ledger.settle("uncertain", "settled", input_tokens=10, output_tokens=5, cost_microusd=0)  # learned later
    assert ledger.committed(wf_id).tokens == 1015 and orch.store.workflow(wf_id)["usage"]["uncertain_calls"] == 0


def test_money_is_integer_micro_usd_rounded_against_the_spender():
    assert limit_microusd(1.0000009) == 1_000_000 and limit_microusd(0.0000019) == 1
    assert debit_microusd(0.0000011) == 2 and debit_microusd(0.5) == 500_000 and debit_microusd(None) is None


def test_legacy_counters_are_the_opening_balance(orch):
    wf_id = _workflow(orch, max_llm_tokens=10_000)
    wf = orch.store.workflow(wf_id)
    orch.store.update_workflow(wf_id, usage={**wf["usage"], "llm_tokens": 9_500,
                                             "opening_balance": {"llm_tokens": 9_500, "cost_usd": 0.0}})
    with pytest.raises(BudgetRefused):
        Ledger(orch.store).reserve("c", wf_id, tokens=501, microusd=0, rate_version=None)


# ---- the recorded call path ---------------------------------------------------------------------------------------
def test_reported_usage_is_settled_and_linked(orch):
    wf_id = _workflow(orch)
    with FakeOllama([_reply(pin=120, pout=30)]) as fake:
        _, (res, rec) = _chat(orch, wf_id, fake.url)
    entry = Ledger(orch.store).entry(rec["call_id"])
    assert (entry["status"], entry["input_tokens"], entry["output_tokens"], entry["reserved_tokens"]) == (
        "settled", 120, 30, BOUND)
    (row,) = orch.store.get_llm_calls(wf_id)
    assert row["call_id"] == rec["call_id"] and row["id"] == entry["llm_call_id"] and row["input_tokens"] == 120
    assert orch.store.workflow(wf_id)["usage"]["llm_tokens"] == 150


def test_usage_the_provider_did_not_report_stays_unknown(orch):
    wf_id = _workflow(orch)
    with FakeOllama([_reply(pin=None, pout=None)]) as fake:
        _, (res, rec) = _chat(orch, wf_id, fake.url)
    assert res.input_tokens is None and res.output_tokens is None
    (row,) = orch.store.get_llm_calls(wf_id)
    assert row["input_tokens"] is None and row["output_tokens"] is None
    usage = orch.store.workflow(wf_id)["usage"]
    assert usage["llm_tokens"] == 0 and usage["unreported_calls"] == 1
    assert Ledger(orch.store).committed(wf_id).tokens == BOUND  # budgeted at the reservation, not at zero


def test_unreachable_provider_is_unsent_and_releases_its_reservation(orch):
    wf_id = _workflow(orch)
    with pytest.raises(ProviderUnavailable):
        _chat(orch, wf_id, DEAD)
    (entry,) = Ledger(orch.store).entries(wf_id)
    assert entry["status"] == "unsent" and Ledger(orch.store).committed(wf_id).tokens == 0
    assert orch.store.get_llm_calls(wf_id)[0]["status"] == "unavailable"


def test_provider_error_after_dispatch_keeps_the_reservation(orch):
    wf_id = _workflow(orch)
    with FakeOllama([{"status": 500, "content": "out of memory"}]) as fake:
        with pytest.raises(ProviderError):
            _chat(orch, wf_id, fake.url)
    (entry,) = Ledger(orch.store).entries(wf_id)
    assert entry["status"] == "uncertain" and Ledger(orch.store).committed(wf_id).tokens == BOUND


def test_budget_refusal_sends_nothing(orch):
    wf_id = _workflow(orch, max_llm_tokens=BOUND - 1)
    with FakeOllama([_reply()]) as fake:
        with pytest.raises(BudgetRefused):
            _chat(orch, wf_id, fake.url)
        assert fake.chat_requests == []
    assert orch.store.get_llm_calls(wf_id) == [] and Ledger(orch.store).entries(wf_id) == []


def test_a_passed_deadline_sends_nothing(orch):
    wf_id = _workflow(orch)
    with FakeOllama([_reply()]) as fake:
        with pytest.raises(StepTimeout, match="nothing was sent"):
            _chat(orch, wf_id, fake.url, deadline=time.time() - 1)
        assert fake.chat_requests == []
    assert Ledger(orch.store).entries(wf_id) == []


def test_the_call_ends_at_the_step_deadline_and_is_uncertain(orch):
    wf_id = _workflow(orch)
    with FakeOllama([_reply(delay=20)]) as fake:
        t0 = time.time()
        with pytest.raises(InferenceTimeout):
            _chat(orch, wf_id, fake.url, deadline=time.time() + 1.5)
        assert time.time() - t0 < 6
    assert Ledger(orch.store).entries(wf_id)[0]["status"] == "uncertain"


def test_cancellation_interrupts_generation_and_disconnects(orch):
    wf_id = _workflow(orch)
    cancel = threading.Event()

    def should_stop() -> None:
        if cancel.is_set():
            raise Cancelled("cancellation requested")
    with FakeOllama([_reply(delay=30)]) as fake:
        threading.Timer(1.0, cancel.set).start()
        t0 = time.time()
        with pytest.raises(Cancelled):
            _chat(orch, wf_id, fake.url, should_stop=should_stop)
        elapsed = time.time() - t0
        deadline = time.time() + 5
        while not fake.disconnects and time.time() < deadline:
            time.sleep(0.05)
        assert fake.disconnects == 1  # the server saw its client go away and stopped "generating"
    assert elapsed < 4
    (entry,) = Ledger(orch.store).entries(wf_id)
    assert entry["status"] == "uncertain" and orch.store.get_llm_calls(wf_id)[0]["status"] == "cancelled"


def test_lease_lost_during_generation_leaves_the_spend_for_recovery(orch):
    wf_id = submit_sample(orch, "shipping")
    stale = orch.store.claim_next_lease("worker-a")
    lost = threading.Event()

    def should_stop() -> None:
        if lost.is_set():
            raise LeaseLost("taken over")
    with FakeOllama([_reply(delay=30)]) as fake:
        def take_over() -> None:
            orch.store.update_workflow(wf_id, lease_expires_at=time.time() - 1)
            orch.store.recover_stale()
            lost.set()
        with orch.store.bound(stale):
            rec = Recorder(orch.store, wf_id, 1, "coding", "coding", attempt=1, should_stop=should_stop)
            threading.Timer(1.0, take_over).start()
            with pytest.raises(LeaseLost):
                rec.chat(OllamaClient(base_url=fake.url, timeout=30), MODEL, [{"role": "user", "content": "x"}])
    (entry,) = Ledger(orch.store).entries(wf_id)
    # recovery ran while the call was in flight: the stale worker could record nothing, the spend is still held
    assert entry["status"] == "uncertain" and orch.store.get_llm_calls(wf_id) == []


def test_malformed_reviewer_reply_is_charged_and_counted(orch):
    wf_id = _workflow(orch)
    with FakeOllama([_reply("this is not json", pin=900, pout=40)]) as fake:
        adapter = reviewers.OllamaReviewer("ollama-a", MODEL, base_url=fake.url)
        adapter.recorder = Recorder(orch.store, wf_id, 1, "review", "ollama-a", attempt=1)
        with pytest.raises(InvalidModelOutput):
            adapter.review(BUNDLE, None)
    (entry,) = Ledger(orch.store).entries(wf_id)
    assert (entry["status"], entry["input_tokens"], entry["output_tokens"], entry["malformed"]) == (
        "settled", 900, 40, 1)
    usage = orch.store.workflow(wf_id)["usage"]
    assert usage["llm_tokens"] == 940 and usage["malformed_responses"] == 1


def test_cloud_reviewer_failure_still_reports_its_spend():
    class Usage:
        input_tokens, output_tokens = 1000, 200

    class Response:
        model, usage, stop_reason, content = reviewers.CLAUDE_MODEL, Usage(), "refusal", []

    class Messages:
        def create(self, **kw):
            return Response()

    class Client:
        beta = type("Beta", (), {"messages": Messages()})()
    adapter = reviewers.ClaudeReviewer()
    adapter._client = Client()
    with pytest.raises(reviewers.ReviewerError) as err:
        adapter.review(BUNDLE, None)
    assert err.value.usage["input_tokens"] == 1000 and err.value.usage["cost_usd"] > 0


def test_adapter_reported_spend_is_recorded_once(orch):
    wf_id = _workflow(orch)
    ledger = Ledger(orch.store)
    for _ in range(2):
        ledger.record_external("ext-1", wf_id, input_tokens=100, output_tokens=10, cost_microusd=12_300, step="review",
                               role="claude", note="reported after the call")
    usage = orch.store.workflow(wf_id)["usage"]
    assert usage["llm_tokens"] == 110 and usage["cost_usd"] == pytest.approx(0.0123)
    assert ledger.committed(wf_id).microusd == 12_300


# ---- workflow level (model output executes: Docker sandbox) ---------------------------------------------------------
FIX = {"action": "submit", "summary": "real fix", "edits": [
    {"file": "shopcart/cart.py", "search": "if self.subtotal() > FREE_SHIPPING_THRESHOLD:",
     "replace": "if self.subtotal() >= FREE_SHIPPING_THRESHOLD:"}]}


def _submit_with_model(orch, url: str, **budget):
    return submit_sample(orch, "shipping", runtime="ollama", budget=budget or None,
                         options={"ollama_url": url, "models": {"coder": MODEL},
                                  "reviewers": ["simulated-spec", "simulated-diff"]})


@needs_docker
def test_malformed_coder_replies_are_charged_counted_and_not_double_charged(orch):
    replies = [_reply("not json at all", pin=200, pout=20), _reply('{"action": "dance"}', pin=210, pout=5),
               _reply(json.dumps(FIX), pin=220, pout=60)]
    with FakeOllama(replies) as fake:
        wf_id = _submit_with_model(orch, fake.url)
        run_all(orch)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.AWAITING_APPROVAL, wf["error"]
    entries = Ledger(orch.store).entries(wf_id)
    assert [e["status"] for e in entries] == ["settled"] * 3 and sum(e["malformed"] for e in entries) == 2
    assert wf["usage"]["llm_tokens"] == 200 + 20 + 210 + 5 + 220 + 60 and wf["usage"]["malformed_responses"] == 2
    assert Ledger(orch.store).committed(wf_id).tokens == wf["usage"]["llm_tokens"]


@needs_docker
def test_budget_exhaustion_escalates_and_a_retry_resets_nothing(orch):
    with FakeOllama([_reply(json.dumps(FIX))] * 3) as fake:
        wf_id = _submit_with_model(orch, fake.url, max_llm_tokens=BOUND - 1)
        run_all(orch)
        wf = orch.store.workflow(wf_id)
        assert wf["state"] == WF.BLOCKED and "Escalated" in wf["error"] and fake.chat_requests == []
        usage = wf["usage"]
        record = orch.retry(wf_id, "operator")
        assert record["limits"]["max_llm_tokens"] == BOUND - 1 and "max_llm_tokens" not in record["budget_delta"]
        assert record["committed"]["tokens"] == 0
        run_all(orch)
        assert orch.store.workflow(wf_id)["state"] == WF.BLOCKED and fake.chat_requests == []
    assert orch.store.workflow(wf_id)["usage"] == usage and Ledger(orch.store).entries(wf_id) == []
