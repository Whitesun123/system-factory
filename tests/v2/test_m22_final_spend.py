"""One charge per review, exact monetary admission and HTTP send boundaries."""
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from systemfactory import evidence, llm, review_panel, review_spend, reviewers
from systemfactory.context import BlockedError, StepContext, TransientError
from systemfactory.ledger import Ledger
from systemfactory.sandbox import Cancelled, StepTimeout
from systemfactory.store import Store
from tests.conftest import run_all, submit_sample
from tests.v2.test_m2r_spend import APPROVE, _Bounded


class LocalDouble(llm.OllamaClient):
    def model_info(self, *args, **kwargs):
        return {}

    def chat(self, *args, **kwargs):
        return llm.ChatResult("action", "fixture", 10, 5, 0, 0, 0)


@pytest.mark.parametrize("mode", ["bounded", "reported", "recorded"])
def test_crash_after_first_committed_review(orch, monkeypatch, mode):
    class Crash(BaseException):
        pass

    class Reported(_Bounded):
        bound = None

    class Recorded(_Bounded):
        recorder = None

        def review(self, bundle, tools):
            result = super().review(bundle, tools)
            _, call = self.recorder.chat(LocalDouble(), "fixture", [])
            return {**result, "llm_call_id": call["id"], "cost_usd": 0}

    adapter = {"bounded": _Bounded, "reported": Reported, "recorded": Recorded}[mode]
    names = ["panel-a", "panel-b"]
    monkeypatch.setattr(_Bounded, "calls", {})
    monkeypatch.setattr(_Bounded, "script", {name: [dict(APPROVE)] for name in names})
    for name in names:
        monkeypatch.setitem(reviewers.FACTORIES, name, lambda name=name: adapter(name))
    wf = submit_sample(orch, "shipping", options={"reviewers": names, "allow_simulated_reviewers": False})
    s = orch.store
    real = s.add_review

    def stop(*args, **kwargs):
        real(*args, **kwargs)
        raise Crash()

    with monkeypatch.context() as patch:
        patch.setattr(s, "add_review", stop)
        with pytest.raises(Crash):
            run_all(orch)
    assert len(s.get_reviews(wf)) == 1 and Ledger(s).committed(wf).tokens == 15
    orch.recover(wf, "operator", force=True)
    run_all(orch)
    run_all(orch)
    assert _Bounded.calls == {name: 1 for name in names}
    entries = Ledger(s).entries(wf)
    assert len(entries) == 2 and all(e["status"] == "settled" for e in entries)
    links = [e["data"] for e in s.get_evidence(wf) if e["step"] == "review" and e["kind"] == "review"]
    assert {e["review_id"] for e in links} == {r["id"] for r in s.get_reviews(wf)}
    assert {e["call_id"] for e in links} == {e["call_id"] for e in entries}
    docs = evidence.collect(orch, wf)
    assert {r["call_id"] for r in docs["review-findings.json"]} == {e["call_id"] for e in entries}
    totals = docs["run-manifest.json"]["accounting"]
    usage = s.workflow(wf)["usage"]
    assert totals["committed_tokens"] == usage["llm_tokens"] == 30
    assert totals["committed_microusd"] == round(usage.get("cost_usd", 0) * 1e6) == (0 if mode == "recorded" else 20)


@pytest.mark.parametrize("timeout", [True, False])
def test_panel_timeout_or_concurrent_observer(orch, monkeypatch, timeout):
    s = orch.store
    wf = s.create_workflow("title", "", "repo", options={"reviewers": ["one"]})
    lease = s.claim_next_lease("worker")
    sent, done, both = threading.Event(), threading.Event(), threading.Barrier(2)
    real = review_spend.dispatch

    class Adapter(_Bounded):
        def bound(self, bundle):
            return 10, 30

        def review(self, bundle, tools):
            if timeout:
                raise TimeoutError("no response")
            sent.set()
            assert done.wait(10)
            return {**APPROVE, "input_tokens": 7, "output_tokens": 2, "cost_usd": 0.000015}

    def dispatch(ctx, key):
        both.wait(10)
        if ctx.role == "observer":
            assert sent.wait(10)
        real(ctx, key)

    def invoke(role):
        ctx = StepContext(SimpleNamespace(min_reviewers=1), s, None, wf, "review", role, 1, time.time() + 30)
        ctx.set_phase = lambda phase: {"n": 1}
        with s.bound(lease):
            return review_panel.review_panel(ctx)

    monkeypatch.setitem(reviewers.FACTORIES, "one", lambda: Adapter("one"))
    monkeypatch.setattr(review_panel, "review_bundle", lambda *args: {"files_after": {}})
    ledger = Ledger(s)
    if timeout:
        with pytest.raises(TransientError):
            invoke("timeout")
        assert ledger.entries(wf)[0]["status"] == "uncertain"
        exported = evidence.collect(orch, wf)["review-findings.json"]
        for row in (s.get_reviews(wf)[0], exported[0]):
            assert all(row[k] is None for k in ("input_tokens", "output_tokens", "cost_usd"))
        return
    monkeypatch.setattr(review_spend, "dispatch", dispatch)
    with ThreadPoolExecutor(2) as pool:
        winner = pool.submit(invoke, "winner")
        try:
            with pytest.raises(BlockedError, match="already dispatched"):
                pool.submit(invoke, "observer").result(timeout=12)
            assert ledger.entries(wf)[0]["status"] == "dispatched"
            assert ledger.committed(wf).reserved_tokens == 10
        finally:
            done.set()
        winner.result(timeout=12)
    assert ledger.committed(wf).tokens == 9 and ledger.committed(wf).microusd == 15
    assert len(s.get_reviews(wf)) == 1


def test_evidence_failure_rolls_back_review_charge_and_counters(tmp_path):
    s = Store(tmp_path / "atomic.db")
    wf = s.create_workflow("title", "", "repo")
    with s.tx(wf) as c:
        c.execute("CREATE TRIGGER stop_review BEFORE INSERT ON evidence WHEN NEW.kind = 'review' "
                  "BEGIN SELECT RAISE(ABORT, 'evidence failure'); END")
    ctx = StepContext(None, s, None, wf, "review", "review", 1, time.time() + 10)
    adapter = _Bounded("one")
    rec = {**APPROVE, "reviewer": "one", "adapter": "one", "provider": "synthetic",
           "model": "fixture", "simulated": True}
    with pytest.raises(sqlite3.IntegrityError, match="evidence failure"):
        review_panel._record_review(ctx, adapter, 1, rec, None, True)
    assert not s.get_reviews(wf) and not s.get_evidence(wf)
    assert not Ledger(s).entries(wf) and s.workflow(wf)["usage"]["llm_tokens"] == 0


def test_http_timeout_during_connect_never_starts_post(monkeypatch):
    conn = MagicMock()
    monkeypatch.setattr(llm.http.client, "HTTPConnection", lambda *args, **kwargs: conn)
    clock = SimpleNamespace(now=0)
    monkeypatch.setattr(llm, "time", SimpleNamespace(monotonic=lambda: clock.now))

    def slow_connect():
        clock.now = 2

    conn.connect.side_effect = slow_connect
    with pytest.raises(llm.InferenceTimeout) as err:
        llm._post("http://127.0.0.1:9/chat", {}, timeout=1)
    assert not err.value.sent
    conn.request.assert_not_called()
    conn.close.assert_called_once()


def test_exact_cost_limit_allows_test_charge(tmp_path):
    s = Store(tmp_path / "cost.db")
    wf = s.create_workflow("title", "", "repo", budget={"max_cost_usd": 0.3})
    for micro in (100000, 200000):
        Ledger(s).record_external(str(micro), wf, input_tokens=0, output_tokens=0, cost_microusd=micro,
                                  step="review", role="one", note="fixture")
    StepContext(None, s, None, wf, "gate", "gate", 1, time.time() + 5).charge(test_runs=1)
    assert Ledger(s).committed(wf).microusd == 300000


@pytest.mark.parametrize("phase", ["connect", "sender", "dispatch"])
@pytest.mark.parametrize("stop", ["cancel", "expire"])
def test_no_post_after_cancel_or_expiry(tmp_path, monkeypatch, phase, stop):
    s = Store(tmp_path / "send.db")
    wf = s.create_workflow("title", "", "repo")
    lease = s.claim_next_lease("worker")
    client = llm.OllamaClient(base_url="http://127.0.0.1:9", timeout=10)
    monkeypatch.setattr(client, "model_info", lambda *args, **kwargs: {})
    conn = MagicMock()
    monkeypatch.setattr(llm.http.client, "HTTPConnection", lambda *args, **kwargs: conn)
    ctx = StepContext(None, s, None, wf, "coding", "coder", 1, time.time() + 10)
    rec = ctx.recorder(1, "coder")

    def interrupt():
        if stop == "cancel":
            s.request_cancel(wf)
        else:
            rec.deadline = ctx.deadline = time.time() - 1

    if phase == "connect":
        conn.connect.side_effect = interrupt
    elif phase == "dispatch":
        real = rec.ledger.dispatch

        def dispatch(key):
            real(key)
            interrupt()

        monkeypatch.setattr(rec.ledger, "dispatch", dispatch)
    else:
        def check():
            if threading.current_thread().name == "sf-inference":
                interrupt()
            ctx.check_stop()

        rec.should_stop = check
    with s.bound(lease), pytest.raises(Cancelled if stop == "cancel" else StepTimeout):
        rec.chat(client, "fixture", [])
    conn.request.assert_not_called()
    if phase != "dispatch":
        conn.close.assert_called_once()
    assert Ledger(s).entries(wf)[0]["status"] == "unsent"


@pytest.mark.parametrize("limit", ["max_wall_seconds", "max_loop_seconds"])
def test_late_response_charged_but_never_returned(tmp_path, limit, monkeypatch):
    s = Store(tmp_path / "late.db")
    wf = s.create_workflow("title", "", "repo", budget={limit: 60})
    lease = s.claim_next_lease("worker")
    s.open_iteration(wf)
    now = time.time()
    ctx = StepContext(None, s, None, wf, "coding", "coder", 1, now + 600)
    # Advance only the recorder clock once the reply exists, independent of host load.
    monkeypatch.setattr(llm, "time", SimpleNamespace(time=lambda: now))

    class Late(LocalDouble):
        def chat(self, *args, **kwargs):
            nonlocal now
            now += 61
            return super().chat(*args, **kwargs)

    with s.bound(lease), pytest.raises(StepTimeout, match="reply"):
        ctx.recorder(1, "coder").chat(Late(), "fixture", [])
    assert Ledger(s).committed(wf).tokens == 15 and len(s.get_llm_calls(wf)) == 1
