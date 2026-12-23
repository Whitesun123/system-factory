"""M2.1 remediation: requests and spend (review H4, H5, H6, H7).

Offline only: scripted Ollama-compatible fixtures and synthetic reviewer adapters. No model is loaded, no provider is
called, no fee is incurred. Each test uses its own disposable data directory."""
from __future__ import annotations

import threading
import time

import pytest

from systemfactory import ledger as ledger_mod
from systemfactory import loop, reviewers
from systemfactory.ledger import BudgetRefused, Ledger, LedgerConflict
from systemfactory.llm import OllamaClient, ProviderUnavailable, Recorder
from systemfactory.sandbox import Cancelled, StepTimeout
from systemfactory.statemachine import WF

from ..conftest import run_all, submit_sample
from .fake_ollama import MODEL, FakeOllama

SMALL = {"num_ctx": 8, "num_predict": 8}  # a 16-token bound per call


def _leased(orch, budget: dict | None = None):
    wf_id = submit_sample(orch, "shipping", budget=budget or {})
    return wf_id, orch.store.claim_next_lease("w")


# ---------------------------------------------------------------- H5: one reservation, one request
def test_two_recorders_of_one_attempt_never_share_a_reservation(orch):
    """Review H5: two recorders of the same attempt both allocated counter 1, shared one 16-token reservation and
    both sent a request against a 20-token limit. Each request now needs its own reservation."""
    wf_id, lease = _leased(orch, {"max_llm_tokens": 20})
    outcomes: dict[str, object] = {}
    with FakeOllama([{"content": "{}", "prompt_eval_count": 8, "eval_count": 8, "delay": 0.3}] * 2) as fake:
        client = OllamaClient(base_url=fake.url, timeout=30)

        def call(name: str, start: float) -> None:
            time.sleep(start)
            with orch.store.bound(lease):
                rec = Recorder(orch.store, wf_id, None, "coding", "coding", attempt=1)
                try:
                    outcomes[name] = rec.chat(client, MODEL, [{"role": "user", "content": name}], options=SMALL)[1]
                except BudgetRefused as e:
                    outcomes[name] = e
        threads = [threading.Thread(target=call, args=(n, s)) for n, s in (("first", 0.0), ("second", 0.1))]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        sent = len(fake.chat_requests)
    assert isinstance(outcomes["second"], BudgetRefused)
    assert sent == 1
    entries = Ledger(orch.store).entries(wf_id)
    assert len(entries) == 1 and Ledger(orch.store).committed(wf_id).tokens == 16


def test_only_one_caller_gets_the_right_to_send_a_reserved_call(orch):
    wf_id, lease = _leased(orch)
    ledger = Ledger(orch.store)
    with orch.store.bound(lease):
        first = ledger.reserve("call-1", wf_id, input_tokens=4, output_tokens=4, microusd=0, rate_version=None,
                               request_sha256="r1")
        again = ledger.reserve("call-1", wf_id, input_tokens=4, output_tokens=4, microusd=0, rate_version=None,
                               request_sha256="r1")  # observing the same reservation is idempotent
        assert again["call_id"] == first["call_id"] and len(ledger.entries(wf_id)) == 1
        with pytest.raises(LedgerConflict, match="different request"):
            ledger.reserve("call-1", wf_id, input_tokens=4, output_tokens=4, microusd=0, rate_version=None,
                           request_sha256="r2")
        ledger.dispatch("call-1")
        with pytest.raises(ledger_mod.AlreadyDispatched):
            ledger.dispatch("call-1")
        with pytest.raises(ledger_mod.AlreadyDispatched):
            ledger.reserve("call-1", wf_id, input_tokens=4, output_tokens=4, microusd=0, rate_version=None,
                           request_sha256="r1")


# ---------------------------------------------------------------- H4: the whole request is cancellable
def test_cancellation_during_discovery_sends_nothing(orch, monkeypatch):
    """Review H4: a 100 ms metadata lookup and a cancellation requested meanwhile still dispatched the request."""
    wf_id, lease = _leased(orch)
    cancel = threading.Event()

    def should_stop() -> None:
        if cancel.is_set():
            raise Cancelled("cancellation requested")
    with FakeOllama([{"content": "{}", "prompt_eval_count": 1, "eval_count": 1}]) as fake:
        client = OllamaClient(base_url=fake.url, timeout=30)
        real_info = client.model_info

        def slow_info(model, *args, **kw):
            time.sleep(0.1)
            cancel.set()
            return real_info(model, *args, **kw)
        monkeypatch.setattr(client, "model_info", slow_info)
        with orch.store.bound(lease):
            rec = Recorder(orch.store, wf_id, None, "coding", "coding", attempt=1, should_stop=should_stop)
            with pytest.raises(Cancelled):
                rec.chat(client, MODEL, [{"role": "user", "content": "x"}], options=SMALL)
        assert fake.chat_requests == []
    (entry,) = Ledger(orch.store).entries(wf_id)
    assert entry["status"] == "unsent"


def test_a_deadline_passing_during_discovery_sends_nothing(orch, monkeypatch):
    wf_id, lease = _leased(orch)
    with FakeOllama([{"content": "{}", "prompt_eval_count": 1, "eval_count": 1}]) as fake:
        client = OllamaClient(base_url=fake.url, timeout=30)
        real_info = client.model_info

        def slow_info(model, *args, **kw):
            time.sleep(0.1)
            return real_info(model, *args, **kw)
        monkeypatch.setattr(client, "model_info", slow_info)
        with orch.store.bound(lease):
            rec = Recorder(orch.store, wf_id, None, "coding", "coding", attempt=1, deadline=time.time() + 0.05)
            with pytest.raises(StepTimeout):
                rec.chat(client, MODEL, [{"role": "user", "content": "x"}], options=SMALL)
        assert fake.chat_requests == []
    assert [e["status"] for e in Ledger(orch.store).entries(wf_id)] == ["unsent"]


def test_a_reply_arriving_after_cancellation_is_recorded_but_not_used(orch):
    wf_id, lease = _leased(orch)
    cancel = threading.Event()

    def should_stop() -> None:
        if cancel.is_set():
            raise Cancelled("cancellation requested")
    with FakeOllama([{"content": '{"ok": 1}', "prompt_eval_count": 5, "eval_count": 3}]) as fake:
        client = OllamaClient(base_url=fake.url, timeout=30)
        real_chat = client.chat

        def chat_then_cancel(*args, **kw):
            out = real_chat(*args, **kw)
            cancel.set()  # the cancellation lands while the reply is on its way back
            return out
        client.chat = chat_then_cancel  # type: ignore[method-assign]
        with orch.store.bound(lease):
            rec = Recorder(orch.store, wf_id, None, "coding", "coding", attempt=1, should_stop=should_stop)
            with pytest.raises(Cancelled):
                rec.chat(client, MODEL, [{"role": "user", "content": "x"}], options=SMALL)
    (entry,) = Ledger(orch.store).entries(wf_id)
    assert (entry["status"], entry["input_tokens"], entry["output_tokens"]) == ("settled", 5, 3)  # usage kept
    assert [c["status"] for c in orch.store.get_llm_calls(wf_id)] == ["ok"]


def test_the_reserved_output_bound_is_sent_on_the_wire(orch):
    """Review H7: the reservation assumed an output cap the request never carried."""
    wf_id, lease = _leased(orch)
    with FakeOllama([{"content": "{}", "prompt_eval_count": 1, "eval_count": 1}]) as fake:
        with orch.store.bound(lease):
            Recorder(orch.store, wf_id, None, "coding", "coding", attempt=1).chat(
                OllamaClient(base_url=fake.url, timeout=30), MODEL, [{"role": "user", "content": "x"}],
                options={"num_ctx": 64})
        (body,) = fake.chat_requests
    (entry,) = Ledger(orch.store).entries(wf_id)
    assert body["options"]["num_predict"] == 64 == entry["reserved_output_tokens"]
    assert entry["reserved_input_tokens"] == 64 and entry["reserved_tokens"] == 128


def test_the_transport_ends_a_request_at_its_deadline_and_disconnects(orch):
    """Review H4: the per-call deadline covers the whole request, and the server observes the disconnect."""
    wf_id, lease = _leased(orch)
    with FakeOllama([{"content": "{}", "prompt_eval_count": 1, "eval_count": 1, "delay": 30}]) as fake:
        with orch.store.bound(lease):
            rec = Recorder(orch.store, wf_id, None, "coding", "coding", attempt=1, deadline=time.time() + 1.0)
            t0 = time.monotonic()
            with pytest.raises(Exception, match="did not finish"):
                rec.chat(OllamaClient(base_url=fake.url, timeout=30), MODEL, [{"role": "user", "content": "x"}],
                         options=SMALL)
            assert time.monotonic() - t0 < 5
        deadline = time.monotonic() + 5
        while fake.disconnects == 0 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert fake.disconnects == 1
    assert [e["status"] for e in Ledger(orch.store).entries(wf_id)] == ["uncertain"]


# ---------------------------------------------------------------- H6: ambiguous paid work is never replayed
class _Bounded:
    """A synthetic adapter that declares a paid bound and calls nothing. Labelled simulated."""
    provider, model, simulated, technique, rate_version = "synthetic", "bounded-v1", True, "synthetic", "synthetic-1"
    calls: dict[str, int] = {}
    script: dict[str, list] = {}

    def __init__(self, name: str):
        self.name = name

    def available(self):
        return True, "synthetic"

    def bound(self, bundle):
        return 1000, 100

    def review(self, bundle, tools):
        _Bounded.calls[self.name] = _Bounded.calls.get(self.name, 0) + 1
        outcome = _Bounded.script[self.name].pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


APPROVE = {"verdict": "approve", "summary": "ok", "findings": [], "input_tokens": 10, "output_tokens": 5,
           "cost_usd": 0.000010}


@pytest.fixture
def bounded(monkeypatch):
    _Bounded.calls, _Bounded.script = {}, {}
    for name in ("bounded-a", "bounded-b"):
        monkeypatch.setitem(reviewers.FACTORIES, name, lambda name=name: _Bounded(name))
    return _Bounded


def test_ambiguous_paid_reviews_are_not_repeated_automatically(orch, bounded):
    """Review H6: two bounded reviewers timing out without usage were each invoked twice (four uncertain holds)."""
    bounded.script = {"bounded-a": [TimeoutError("no reply")] * 2, "bounded-b": [TimeoutError("no reply")] * 2}
    wf_id = submit_sample(orch, "shipping", options={"reviewers": ["bounded-a", "bounded-b"],
                                                     "allow_simulated_reviewers": False})
    run_all(orch)
    uncertain = [e for e in Ledger(orch.store).entries(wf_id) if e["status"] == "uncertain"]
    assert len(uncertain) == 2 and bounded.calls == {"bounded-a": 1, "bounded-b": 1}
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.BLOCKED and "may have been billed" in wf["error"]


def test_a_completed_partner_review_is_reused_not_rerun(orch, bounded):
    refused = ProviderUnavailable("connection refused", sent=False)  # provably never sent: free to retry
    bounded.script = {"bounded-a": [dict(APPROVE)], "bounded-b": [refused, dict(APPROVE)]}
    wf_id = submit_sample(orch, "shipping", options={"reviewers": ["bounded-a", "bounded-b"],
                                                     "allow_simulated_reviewers": False})
    run_all(orch)  # synthetic approvals do no observable inspection, so the loop escalates later: that is not tested here
    review = [a for a in orch.store.get_attempts(wf_id) if a["step"] == "review"]
    assert [a["status"] for a in review] == ["failed", "succeeded"]
    assert bounded.calls == {"bounded-a": 1, "bounded-b": 2}
    by_role = {r: [e["status"] for e in Ledger(orch.store).entries(wf_id) if e["role"] == r] for r in bounded.calls}
    assert by_role == {"bounded-a": ["settled"], "bounded-b": ["unsent", "settled"]}  # a charged once, b's refusal free


def test_an_operator_resolution_is_audited_version_checked_and_unblocks(orch, bounded):
    bounded.script = {"bounded-a": [TimeoutError("no reply"), dict(APPROVE)], "bounded-b": [dict(APPROVE)] * 2}
    wf_id = submit_sample(orch, "shipping", options={"reviewers": ["bounded-a", "bounded-b"],
                                                     "allow_simulated_reviewers": False})
    run_all(orch)
    assert orch.store.workflow(wf_id)["state"] == WF.BLOCKED
    ledger = Ledger(orch.store)
    (held,) = [e for e in ledger.entries(wf_id) if e["status"] == "uncertain"]
    with pytest.raises(ValueError):
        ledger.resolve(held["call_id"], actor="dana", reason="", evidence="", outcome="unsent")
    first = ledger.resolve(held["call_id"], actor="dana", reason="provider console shows no request",
                           evidence="ticket-42", outcome="unsent")
    assert ledger.resolve(held["call_id"], actor="dana", reason="provider console shows no request",
                          evidence="ticket-42", outcome="unsent")["id"] == first["id"]  # idempotent
    with pytest.raises(LedgerConflict, match="not uncertain"):
        ledger.resolve(held["call_id"], actor="eve", reason="other", evidence="x", outcome="settled",
                       input_tokens=1, output_tokens=1, cost_microusd=1)
    (row,) = ledger.resolutions(wf_id)
    assert row["actor"] == "dana" and '"uncertain"' in row["before"] and '"unsent"' in row["after"]
    assert ledger.entry(held["call_id"])["reserved_microusd"] == 100  # the original reservation is kept
    assert ledger.unresolved_paid(wf_id, step="review", role="bounded-a") == []
    orch.retry(wf_id, "dana")  # the loop restarts at coding (existing retry contract); the hold no longer blocks it
    run_all(orch)
    assert "may have been billed" not in (orch.store.workflow(wf_id)["error"] or "")


# ---------------------------------------------------------------- H7: one view of committed spend
def test_a_known_component_is_never_counted_below_its_value(orch):
    wf_id, lease = _leased(orch, {"max_llm_tokens": 100})
    ledger = Ledger(orch.store)
    with orch.store.bound(lease):
        ledger.reserve("c1", wf_id, tokens=50, microusd=0, rate_version=None)
        ledger.settle("c1", "settled", input_tokens=90, output_tokens=None)
        assert ledger.committed(wf_id).tokens >= 90
        with pytest.raises(BudgetRefused):
            ledger.reserve("c2", wf_id, tokens=50, microusd=0, rate_version=None)


def test_unknown_cost_keeps_its_bound(orch):
    from types import SimpleNamespace

    from systemfactory import review_spend
    wf_id, lease = _leased(orch)
    adapter = SimpleNamespace(name="bounded-a", provider="synthetic", recorder=None, bound=lambda b: (100, 100))
    ctx = SimpleNamespace(store=orch.store, wf_id=wf_id, step="review", attempt=1)
    with orch.store.bound(lease):
        key = review_spend.reserve(ctx, adapter, {}, 1)
        review_spend.settle(ctx, adapter, key, {"verdict": "approve", "input_tokens": 10, "output_tokens": 5,
                                                "cost_usd": None}, 1)
    entry = Ledger(orch.store).entry(key)
    assert entry["status"] == "settled" and entry["cost_microusd"] is None
    assert Ledger(orch.store).committed(wf_id).microusd == 100


@pytest.mark.parametrize(("usd", "limit", "debit"), [("0.0000009999999", 0, 1), ("0.0000010000001", 1, 2),
                                                     ("0.000001", 1, 1), ("0.1", 100000, 100000)])
def test_money_is_converted_exactly_once(usd, limit, debit):
    assert ledger_mod.limit_microusd(usd) == limit and ledger_mod.debit_microusd(usd) == debit
    assert ledger_mod.limit_microusd(float(usd)) == limit and ledger_mod.debit_microusd(float(usd)) == debit
    for bad in ("nan", "inf", "-1"):
        with pytest.raises(ValueError):
            ledger_mod.debit_microusd(bad)


def test_a_green_iteration_after_a_hard_overrun_is_not_a_pass():
    decision, reason = loop.assess_progress([], {"n": 1, "fingerprint": "x", "failure_signature": None,
                                                 "blocking_count": 0}, {}, {}, None,
                                            overruns=["llm_tokens: 120 committed > 100"])
    assert decision == "exhausted" and "120 committed" in reason


def test_a_zero_cost_workflow_with_a_revision_completes_under_a_zero_limit(orch):
    """Review H7: `>=` comparisons blocked free work at a 0/0 limit, including the revision."""
    wf_id = submit_sample(orch, "bulk", budget={"max_cost_usd": 0})
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.AWAITING_APPROVAL and len(orch.store.get_iterations(wf_id)) == 2


# ---------------------------------------------------------------- second independent review of the remediation
def test_a_dispatched_call_cannot_be_resolved_by_hand_and_its_reply_still_counts(orch):
    wf_id, lease = _leased(orch)
    ledger = Ledger(orch.store)
    with orch.store.bound(lease):
        entry = ledger.reserve(None, wf_id, input_tokens=10, output_tokens=10, microusd=50, rate_version="t",
                               request_sha256="r" * 64, prefix=f"wf{wf_id}:test", step="review", role="x")
        ledger.dispatch(entry["call_id"])
    with pytest.raises(LedgerConflict, match="not uncertain"):
        ledger.resolve(entry["call_id"], actor="dana", reason="looks stuck", evidence="none", outcome="unsent")
    with orch.store.bound(lease):
        ledger.settle(entry["call_id"], "settled", input_tokens=7, output_tokens=3, cost_microusd=40)
    assert ledger.entry(entry["call_id"])["status"] == "settled" and ledger.committed(wf_id).microusd == 40


def _review_ctx(orch, wf_id: int):
    from systemfactory.context import StepContext
    return StepContext(orch.settings, orch.store, orch.git, wf_id, "review", "review-panel", 1, time.time() + 60)


class _Command:
    """A no-bound adapter as an operator's command would be: real external unless declared a test double."""
    provider, model, simulated, technique, name = "command", "cmd", False, "external", "command:x"


@pytest.mark.parametrize("reported", [{"input_tokens": -500000, "output_tokens": 5, "cost_usd": -1.0}, {}])
def test_reported_usage_of_a_no_bound_reviewer_is_validated_and_unknown_stays_unknown(orch, reported):
    from systemfactory import review_spend
    wf_id, lease = _leased(orch)
    ledger = Ledger(orch.store)
    with orch.store.bound(lease):
        ledger.record_external("earlier", wf_id, input_tokens=100, output_tokens=0, cost_microusd=10, step="review",
                               role="other", note="t")
        before = ledger.committed(wf_id)
        ctx = _review_ctx(orch, wf_id)
        review_spend.settle(ctx, _Command(), None, {"verdict": "approve", "model": "cmd", **reported}, 1)
    (entry,) = [e for e in ledger.entries(wf_id) if e["role"] == "command:x"]
    assert entry["input_tokens"] is None and entry["cost_microusd"] is None  # never negative, never zero by default
    assert ledger.committed(wf_id).tokens >= before.tokens and ledger.committed(wf_id).microusd >= before.microusd


def test_an_operator_command_reviewer_is_real_unless_declared_a_double():
    assert reviewers.CommandReviewer("x", env={"SF_REVIEWER_CMD_X": "run"}).simulated is False
    assert reviewers.execution_of("command:nobody-declared") == "real-external"


def test_a_bounded_review_ended_by_its_deadline_is_held_and_not_repeated(orch, bounded):
    bounded.script = {"bounded-a": [StepTimeout("attempt deadline"), dict(APPROVE)], "bounded-b": [dict(APPROVE)] * 2}
    wf_id = submit_sample(orch, "shipping", options={"reviewers": ["bounded-a", "bounded-b"],
                                                     "allow_simulated_reviewers": False})
    run_all(orch)
    held = [e for e in Ledger(orch.store).entries(wf_id) if e["role"] == "bounded-a"]
    assert [e["status"] for e in held] == ["uncertain"] and bounded.calls["bounded-a"] == 1
    assert orch.store.workflow(wf_id)["state"] == WF.BLOCKED


def test_a_review_reserved_but_never_sent_is_released_after_a_crash(orch, bounded):
    from systemfactory import review_spend
    wf_id, lease = _leased(orch)
    with orch.store.bound(lease):
        ctx = _review_ctx(orch, wf_id)
        key = review_spend.reserve(ctx, _Bounded("bounded-a"), {"iteration": 1}, 1)
    assert Ledger(orch.store).entry(key)["request_sha256"]
    orch.store.update_workflow(wf_id, lease_expires_at=time.time() - 1)
    orch.store.recover_stale()
    assert Ledger(orch.store).entry(key)["status"] == "unsent"  # provably never left: not a billing question


def test_the_cloud_reviewer_sends_once_and_prices_only_listed_models(monkeypatch):
    import sys
    import types
    made: list[dict] = []
    served = {"model": "claude-unlisted-9"}

    class FakeAnthropic:
        def __init__(self, **kwargs):
            made.append(kwargs)
            self.beta = types.SimpleNamespace(messages=types.SimpleNamespace(create=self.create))

        def create(self, **kwargs):
            return types.SimpleNamespace(
                content=[types.SimpleNamespace(type="text", text='{"verdict": "approve", "summary": "", "findings": []}')],
                usage=types.SimpleNamespace(input_tokens=10, output_tokens=5), stop_reason="end_turn",
                model=served["model"])
    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=FakeAnthropic))
    out = reviewers.ClaudeReviewer().review({"iteration": 1, "issue": {"title": "t", "body": "b"}, "prd": {},
                                             "plan": {}, "diff": "", "tests": {}, "previous_iterations": [],
                                             "files_after": {}}, None)
    assert made == [{"max_retries": 0}]  # one reservation covers exactly one request: no SDK retries
    assert out["cost_usd"] is None and out["input_tokens"] == 10  # an unlisted served model has an unknown price
