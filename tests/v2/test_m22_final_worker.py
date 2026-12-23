"""Cross-restore fencing, worker handoff and durable retry allowance."""
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from systemfactory import gitops, migrations
from systemfactory.ledger import Ledger
from systemfactory.statemachine import WF
from systemfactory.store import LeaseLost, Store
from tests.conftest import run_all, submit_sample


def test_reused_id_and_owner_do_not_recreate_old_lease(tmp_path):
    db = tmp_path / "reuse.db"
    s = Store(db)
    empty = migrations.backup(db)
    prior = []
    for _ in range(3):
        if prior:
            migrations.restore(empty, db, force=True)
        assert s.create_workflow("title", "", "repo") == 1
        lease = s.claim_next_lease("same")
        assert lease == s.lease_of(1) and s.renew(lease)
        for old in prior:
            assert not s.renew(old) and not s.lease_current(old)
            with s.bound(old), pytest.raises(LeaseLost):
                s.request_cancel(1)
        prior.append(lease)


def test_renewal_waiting_on_sqlite_cannot_revive_expired_owner(tmp_path):
    s = Store(tmp_path / "busy.db")
    s.create_workflow("title", "", "repo")
    lease = s.claim_next_lease("slow", ttl=0.5)
    with ThreadPoolExecutor(1) as pool:
        with s.tx():
            waiting = pool.submit(s.renew, lease)
            time.sleep(0.8)
            assert not waiting.done()
        assert not waiting.result(timeout=5)
    assert s.recover_stale() == [1]
    assert s.claim_next_lease("next") and not s.renew(lease)


def test_bound_worker_cannot_write_another_workflow(tmp_path):
    s = Store(tmp_path / "scope.db")
    for title in ("a", "b"):
        s.create_workflow(title, "", "repo", steps=[("example", "role")])
    a, b = s.claim_next_lease("a"), s.claim_next_lease("b")
    step = s.step(2, "example")
    att = s.start_attempt(2, step["id"], 1)
    ledger = Ledger(s)
    ledger.reserve("b", 2, tokens=10, microusd=5, rate_version="v")
    ledger.dispatch("b")
    with s.bound(a):
        for write in (lambda: ledger.settle("b", "settled"), lambda: ledger.mark_malformed("b", "bad"),
                      lambda: ledger.abandon("b", "bad"), lambda: s.cancel(2, "user"),
                      lambda: s.finish_attempt(att, "failed"), lambda: s.await_decision(2, {}, "", "gate"),
                      lambda: s.recover(2, "human", force=True), lambda: s.request_cancel(2),
                      lambda: s.heartbeat(2)):
            with pytest.raises(LeaseLost):
                write()
    assert s.lease_current(b) and not s.cancel_requested(2)
    assert ledger.entry("b")["status"] == "dispatched" and not ledger.entry("b")["malformed"]
    assert s.get_attempts(2)[0]["status"] == "running"
    assert s.cancel(2, "user") == WF.RUNNING


@pytest.mark.parametrize("handoff", ["drain", "timeout", "legacy"])
def test_cancellation_at_handoff_finishes_once(orch, monkeypatch, handoff):
    wf = submit_sample(orch, "support")
    s, other = orch.store, Store(orch.store.path)
    lease = s.claim_next_lease("worker")
    s.start_attempt(wf, s.get_steps(wf)[0]["id"], 1)
    ledger = Ledger(s)
    ledger.reserve("open", wf, tokens=10, microusd=5, rate_version="v", lease_generation=lease.generation)
    ledger.dispatch("open")
    release = s.release

    def cancel(*args):
        other.cancel(wf, "human")
        if handoff == "timeout":
            raise gitops.LockTimeout("test")
        return release(*args)

    if handoff == "legacy":
        s.request_cancel(wf)
        s.update_workflow(wf, state=WF.QUEUED)
        assert s.recover_stale() == [wf]
    else:
        if handoff == "drain":
            orch.stopping.set()
            monkeypatch.setattr(s, "release", cancel)
        else:
            monkeypatch.setattr(orch, "_reconcile", cancel)
        assert orch.run_workflow(wf, lease) == WF.CANCELLED
    assert s.recover_stale() == s.recover_stale() == []
    assert s.workflow(wf)["state"] == WF.CANCELLED
    assert all(a["finished_at"] for a in s.get_attempts(wf))
    assert ledger.entry("open")["status"] == "uncertain" and ledger.committed(wf).tokens == 10
    assert sum((e["data"] or {}).get("to") == WF.CANCELLED for e in s.get_events(wf)) == 1


@pytest.mark.parametrize("after", [1, 2])
def test_retry_limit_survives_interruption_and_human_can_retry(orch, monkeypatch, after):
    class Crash(BaseException):
        pass

    s = orch.store
    wf = submit_sample(orch, "support", options={"faults": {"answer_review": 2}})
    method = "finish_attempt" if after == 1 else "finish_step"
    finish = getattr(s, method)

    def interrupt(*args, **kwargs):
        finish(*args, **kwargs)
        if s.step(wf, "answer_review")["attempts"] == after:
            raise Crash()

    with monkeypatch.context() as patch:
        patch.setattr(s, method, interrupt)
        with pytest.raises(Crash):
            run_all(orch)
    orch.recover(wf, "operator", force=True)
    run_all(orch)
    run_all(orch)
    assert s.workflow(wf)["state"] == WF.FAILED
    assert [a["n"] for a in s.get_attempts(wf) if a["step"] == "answer_review"] == [1, 2]
    orch.retry(wf)
    run_all(orch)
    assert s.workflow(wf)["state"] == WF.AWAITING_APPROVAL
