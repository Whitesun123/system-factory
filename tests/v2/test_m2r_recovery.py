"""M2.1 remediation: crash recovery, lease ownership and the approval gate (review C2, H1, H9).

Every test builds its own disposable data directory. A "crash" is modelled as process death: after the k-th committed
transaction every further write raises, and nothing the dead worker still holds in memory is persisted."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

import pytest

from systemfactory import artifact as artifact_mod
from systemfactory import migrations, roles
from systemfactory.context import PermanentError
from systemfactory.ledger import Ledger
from systemfactory.orchestrator import Orchestrator, Worker
from systemfactory.statemachine import STEP, WF
from systemfactory.store import LeaseLost, StaleDecision, Store

from ..conftest import run_all, submit_sample

MAIN = threading.main_thread()


class Crash(BaseException):
    """The worker process died: no handler of the orchestrator may observe this."""


@contextmanager
def crash_after(monkeypatch, k: int):
    """Let k transactions commit, then kill every later write (main thread: Crash; other threads: an error)."""
    real_tx = Store.tx
    state = {"n": 0, "dead": False}

    @contextmanager
    def tx(self, *args, **kw):
        if state["dead"]:
            if threading.current_thread() is MAIN:
                raise Crash()
            raise sqlite3.OperationalError("the worker process is gone")
        with real_tx(self, *args, **kw) as c:
            yield c
        state["n"] += 1
        if state["n"] >= k:
            state["dead"] = True
            raise Crash()
    monkeypatch.setattr(Store, "tx", tx)
    try:
        yield state
    finally:
        monkeypatch.setattr(Store, "tx", real_tx)


def _writer(path):
    """A raw writer for building damaged states (a current writer passes the barrier; the baseline has none)."""
    return migrations.connect(path) if hasattr(migrations, "connect") else sqlite3.connect(path)


def _force_recover(orch, wf_id: int) -> None:
    """Operator recovery of a dead worker's live lease (the baseline only had the stale sweep)."""
    if hasattr(orch, "recover"):
        orch.recover(wf_id, "operator", force=True)
    else:
        orch.store.recover_stale(stale_seconds=-1)


def outcome(orch, wf_id: int) -> dict:
    """What a completed run decided, independent of timings and commit identities."""
    wf = orch.store.workflow(wf_id)
    art = wf["data"].get("artifact") or {}
    return {"state": wf["state"], "kind": wf["kind"],
            "steps": [(s["name"], s["status"]) for s in orch.store.get_steps(wf_id)],
            "iterations": [(i["n"], i["status"], i["decision"]) for i in orch.store.get_iterations(wf_id)],
            "diff_sha256": art.get("diff_sha256"), "gate": wf["data"].get("quality_gate", {}).get("status")}


def invariants(orch, wf_id: int) -> None:
    """Pipeline order is never violated: nothing after an unfinished step has succeeded in the current pass."""
    steps = orch.store.get_steps(wf_id)
    first_open = next((i for i, s in enumerate(steps) if s["status"] != STEP.SUCCEEDED), len(steps))
    assert all(s["status"] != STEP.SUCCEEDED for s in steps[first_open + 1:]), steps
    if orch.store.workflow(wf_id)["state"] == WF.AWAITING_APPROVAL:
        assert all(s["status"] == STEP.SUCCEEDED for s in steps if s["role"] != "human")


def _count_commits(orch, monkeypatch) -> tuple[int, dict]:
    wf_id = submit_sample(orch, "shipping")
    real_tx = Store.tx
    n = {"commits": 0}

    @contextmanager
    def counting(self, *args, **kw):
        with real_tx(self, *args, **kw) as c:
            yield c
        n["commits"] += 1
    monkeypatch.setattr(Store, "tx", counting)
    run_all(orch)
    monkeypatch.setattr(Store, "tx", real_tx)
    return n["commits"], outcome(orch, wf_id)


def _crash_run(orch, monkeypatch, wf_id: int, k: int) -> bool:
    """Claim and run until the k-th commit kills the worker. True when the crash happened."""
    lease = orch.store.claim_next_lease("doomed-worker")
    if lease is None:
        return False
    with crash_after(monkeypatch, k) as state:
        try:
            orch.run_workflow(wf_id, lease)
        except Crash:
            pass
    return state["dead"]


# ---------------------------------------------------------------- C2: crash at commit boundaries
def test_a_crash_after_sampled_commits_recovers_to_the_uninterrupted_result(tmp_path, monkeypatch):
    """Review C2: kill the worker after the k-th commit (twice), recover, finish: the decision is the same.

    Routine runs sample 11 evenly spaced commits; SF_CRASH_EVERY_COMMIT=1 crashes after every one of them."""
    from systemfactory.config import Settings
    from systemfactory.demo import init_demo_repo

    def fresh(name: str) -> Orchestrator:
        s = Settings(data_dir=tmp_path / name)
        init_demo_repo(s)
        return Orchestrator(s)
    total, reference = _count_commits(fresh("reference"), monkeypatch)
    assert reference["state"] == WF.AWAITING_APPROVAL and total > 20
    points = (list(range(1, total + 1)) if os.environ.get("SF_CRASH_EVERY_COMMIT") == "1"
              else sorted({max(1, total * i // 12) for i in range(1, 12)}))
    for k in points:
        orch = fresh(f"crash-{k}")
        wf_id = submit_sample(orch, "shipping")
        crashed = _crash_run(orch, monkeypatch, wf_id, k)
        for _ in range(2):  # the first recovery run dies as well, a few commits in
            if orch.store.workflow(wf_id)["state"] == WF.RUNNING:
                _force_recover(orch, wf_id)  # the dead worker's lease has not expired yet
            invariants(orch, wf_id)
            if crashed:
                crashed = _crash_run(orch, monkeypatch, wf_id, 7)
        if orch.store.workflow(wf_id)["state"] == WF.RUNNING:
            _force_recover(orch, wf_id)
        run_all(orch)
        invariants(orch, wf_id)
        assert outcome(orch, wf_id) == reference, f"crash after commit {k} of {total}"


@pytest.mark.parametrize("failing", ["reproduce", "review"])
def test_a_failed_step_committed_before_a_crash_never_advances(orch, monkeypatch, failing):
    """Review C2: a step committed FAILED by a worker that died before its workflow transition (the state every
    pre-remediation database can hold) must end the workflow, not let a later step run, and never reach approval."""
    wf_id = submit_sample(orch, "shipping")

    def broken(ctx):
        raise PermanentError(f"{failing} failed for this test")
    monkeypatch.setitem(roles.ROLES, failing, broken)
    run_all(orch)
    assert orch.store.workflow(wf_id)["state"] == WF.FAILED
    con = _writer(orch.store.path)  # rebuild the partial state the old two-commit sequence left
    con.execute("UPDATE workflows SET state = ?, finished_at = NULL, lease_owner = 'dead', lease_expires_at = 1,"
                " heartbeat_at = 1, error = NULL WHERE id = ?", (WF.RUNNING, wf_id))
    con.commit()
    con.close()
    monkeypatch.undo()
    assert orch.store.recover_stale() == [wf_id]  # the dead worker's lease is swept explicitly (H1 is tested apart)
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.FAILED and f"{failing} failed" in (wf["error"] or "")
    assert "artifact" not in wf["data"] and orch.store.step(wf_id, "approval")["status"] == STEP.PENDING
    invariants(orch, wf_id)


def test_a_failed_review_cannot_reach_approval_after_recovery(orch, monkeypatch):
    """Ensure failed reviews cannot advance to approval: the review step FAILED, the workflow left RUNNING with the
    later steps already re-armed or succeeded from an earlier pass. Recovery must stop at the review."""
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    assert orch.store.workflow(wf_id)["state"] == WF.AWAITING_APPROVAL
    con = _writer(orch.store.path)
    con.execute("UPDATE steps SET status = ?, error = 'reviewer B refused' WHERE workflow_id = ? AND name = 'review'",
                (STEP.FAILED, wf_id))
    con.execute("UPDATE workflows SET state = ?, lease_owner = 'dead', lease_expires_at = 1, heartbeat_at = 1"
                " WHERE id = ?", (WF.RUNNING, wf_id))
    con.commit()
    con.close()
    assert orch.store.recover_stale() == [wf_id]
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.FAILED and "reviewer B refused" in wf["error"]


def test_a_support_answer_that_fails_its_checklist_is_blocked(orch, monkeypatch):
    """Review H9: a failing support checklist used to succeed its step and reach the gate as approvable."""
    wf_id = submit_sample(orch, "support")
    real = roles.ROLES["support"]

    def weak(ctx):
        out = real(ctx)
        return {**out, "confidence": 0.0}
    monkeypatch.setitem(roles.ROLES, "support", weak)
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.BLOCKED and "checklist failed" in wf["error"]
    assert orch.store.step(wf_id, "answer_review")["status"] == STEP.BLOCKED and "artifact" not in wf["data"]


# ---------------------------------------------------------------- H1: ownership, expiry, recovery
def test_an_expired_lease_cannot_write_even_before_anyone_recovers_it(orch):
    wf_id = submit_sample(orch, "shipping")
    lease = orch.store.claim_next_lease("worker-a", ttl=0.2)
    time.sleep(0.4)
    with orch.store.bound(lease), pytest.raises(LeaseLost):
        orch.store.log(wf_id, "written after the lease expired")
    assert orch.store.renew(lease) is False  # an expired lease cannot be revived; the keeper stops


def test_a_cancel_requested_before_a_crash_is_finished_by_recovery(orch):
    wf_id = submit_sample(orch, "shipping")
    lease = orch.store.claim_next_lease("worker-a", ttl=0.2)
    with orch.store.bound(lease):
        Ledger(orch.store).reserve("in-flight", wf_id, tokens=10, microusd=0, rate_version=None,
                                   lease_generation=lease.generation)
    orch.cancel(wf_id, "dana")
    time.sleep(0.4)  # the worker died without observing the flag
    assert orch.store.recover_stale() == [wf_id]
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.CANCELLED and wf["lease_owner"] is None
    assert Ledger(orch.store).entry("in-flight")["status"] == "uncertain"  # spend kept, not forgotten


def test_run_until_idle_recovers_expired_work_first(orch):
    wf_id = submit_sample(orch, "shipping")
    orch.store.claim_next_lease("crashed-cli", ttl=0.2)
    time.sleep(0.4)
    assert Worker(orch, concurrency=1).run_until_idle() == [wf_id]
    assert orch.store.workflow(wf_id)["state"] == WF.AWAITING_APPROVAL


def test_a_lease_cannot_write_rows_of_another_workflow(orch):
    mine, other = submit_sample(orch, "shipping"), submit_sample(orch, "pagination")
    lease = orch.store.claim_next_lease("worker-a")
    assert lease.workflow_id == mine
    their_step = orch.store.get_steps(other)[0]["id"]
    with orch.store.bound(lease), pytest.raises(LeaseLost):
        orch.store.update_step(their_step, error="written through another workflow's lease")
    with orch.store.bound(lease), pytest.raises(LeaseLost):
        orch.store.log(other, "an event on another workflow")
    assert orch.store.get_steps(other)[0]["error"] is None


def test_a_draining_worker_releases_between_steps_and_another_resumes(orch, monkeypatch):
    """Review M5: stop() lets the running step finish, then hands the workflow back instead of abandoning it."""
    wf_id = submit_sample(orch, "shipping")
    real = roles.ROLES["triage"]
    entered = threading.Event()

    def slow(ctx):
        entered.set()
        time.sleep(1.0)
        return real(ctx)
    monkeypatch.setitem(roles.ROLES, "triage", slow)
    worker = Worker(orch, concurrency=1)
    worker.start()
    assert entered.wait(30)
    assert worker.stop(drain_seconds=60)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.QUEUED and wf["lease_owner"] is None
    assert orch.store.step(wf_id, "triage")["status"] == STEP.SUCCEEDED  # the finished step was kept
    orch.stopping.clear()
    run_all(orch)
    assert orch.store.workflow(wf_id)["state"] == WF.AWAITING_APPROVAL
    health = worker.health()
    assert health["stopping"] and not health["running"] and health["active_workflows"] == []


# ---------------------------------------------------------------- H9: approval identity
def test_an_unreadable_diff_blocks_instead_of_freezing_an_empty_identity(orch, monkeypatch):
    wf_id = submit_sample(orch, "shipping")
    real_run = orch.git.run

    def run(path, *args, **kw):
        if args[:1] == ("diff",) and threading.current_thread() is MAIN and orch.store.step(
                wf_id, "quality_gate")["status"] == STEP.SUCCEEDED:
            return type("R", (), {"ok": False, "output": "", "exit_code": 128})()
        return real_run(path, *args, **kw)
    monkeypatch.setattr(orch.git, "run", run)
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.BLOCKED and "diff could not be read" in wf["error"] and "artifact" not in wf["data"]


def test_a_policy_change_after_freezing_refuses_approval(orch):
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    art = orch.store.workflow(wf_id)["data"]["artifact"]
    con = _writer(orch.store.path)
    opts = json.loads(con.execute("SELECT options FROM workflows WHERE id = ?", (wf_id,)).fetchone()[0])
    opts["policy"]["trust"] = "trusted"
    con.execute("UPDATE workflows SET options = ? WHERE id = ?", (json.dumps(opts), wf_id))
    con.commit()
    con.close()
    with pytest.raises(StaleDecision, match="policy changed"):
        orch.approve(wf_id, "dana", artifact_sha256=art["sha256"])
    assert orch.store.get_approvals(wf_id) == []


def test_a_bound_approval_of_a_pre_m2_proposal_requires_reviewing_it_first(orch):
    """Review H9: a proposal without a frozen artifact used to be approvable through the binding paths (CLI, API)
    without naming any digest. It is now frozen as a new decision version and must be decided by that digest."""
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    con = _writer(orch.store.path)
    data = json.loads(con.execute("SELECT data FROM workflows WHERE id = ?", (wf_id,)).fetchone()[0])
    data.pop("artifact")
    con.execute("UPDATE workflows SET data = ?, decision_version = 0 WHERE id = ?", (json.dumps(data), wf_id))
    con.commit()
    con.close()
    with pytest.raises(StaleDecision, match="before decisions were bound"):
        orch.approve(wf_id, "dana", require_binding=True)
    assert orch.store.get_approvals(wf_id) == []
    art = orch.store.workflow(wf_id)["data"]["artifact"]
    assert art["frozen_at"] == "decision" and art["decision_version"] == 1
    orch.approve(wf_id, "dana", artifact_sha256=art["sha256"], require_binding=True)
    (row,) = orch.store.get_approvals(wf_id)
    assert row["decision_version"] == 1 and json.loads(row["artifact"])["sha256"] == art["sha256"]


def test_a_changed_preserved_diff_refuses_approval_inside_the_decision(orch):
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    art = orch.store.workflow(wf_id)["data"]["artifact"]
    con = _writer(orch.store.path)
    con.execute("UPDATE evidence SET content = content || 'x' WHERE id = ?", (art["evidence_id"],))
    con.commit()
    con.close()
    with pytest.raises(StaleDecision, match="preserved reviewed content"):
        orch.approve(wf_id, "dana", artifact_sha256=art["sha256"])
    assert artifact_mod.digest(art) == art["sha256"]  # the record itself was intact: the content check caught it
