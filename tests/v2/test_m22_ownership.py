"""M2.2: fenced leases, renewal during blocking work, and reconciliation of interrupted effects after restart."""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

import pytest

from systemfactory import migrations, roles
from systemfactory.config import Settings
from systemfactory.demo import init_demo_repo
from systemfactory.ledger import Ledger
from systemfactory.orchestrator import LeaseKeeper, Orchestrator, Worker
from systemfactory.statemachine import STEP, WF
from systemfactory.store import Lease, LeaseLost

from ..conftest import needs_docker, run_all, submit_sample
from .legacy import load_legacy_db


def _expire(orch, wf_id: int) -> None:
    """What a crash looks like from the database: the lease runs out and nobody renews it."""
    con = migrations.connect(orch.store.path)  # a current writer (passes the barrier)
    con.execute("UPDATE workflows SET lease_expires_at = ? WHERE id = ?", (time.time() - 1, wf_id))
    con.commit()
    con.close()


def _steal(orch, wf_id: int, owner: str = "worker-b") -> Lease:
    """Another worker recovers and claims the workflow, on its own thread (no lease of ours bound there)."""
    box: dict = {}

    def run() -> None:
        _expire(orch, wf_id)
        assert orch.store.recover_stale() == [wf_id]
        box["lease"] = orch.store.claim_next_lease(owner)
    t = threading.Thread(target=run)
    t.start()
    t.join()
    return box["lease"]


def test_each_claim_gets_a_new_generation(orch):
    wf_id = submit_sample(orch, "shipping")
    first = orch.store.claim_next_lease("worker-a")
    assert first == Lease(wf_id, "worker-a", 1)
    second = _steal(orch, wf_id)
    assert second == Lease(wf_id, "worker-b", 2)


def test_a_fenced_out_worker_can_write_nothing(orch):
    wf_id = submit_sample(orch, "shipping")
    stale = orch.store.claim_next_lease("worker-a")
    _steal(orch, wf_id)
    events = len(orch.store.get_events(wf_id))
    writes = [lambda: orch.store.log(wf_id, "late"), lambda: orch.store.merge_data(wf_id, "x", 1),
              lambda: orch.store.transition(wf_id, WF.FAILED), lambda: orch.store.add_evidence(wf_id, "s", "k", "t", "c"),
              lambda: orch.store.add_test_run(wf_id, {"step": "s", "purpose": "p", "command": "c", "exit_code": 0,
                                                      "seconds": 0}),
              lambda: orch.store.begin_effect(wf_id, "git.commit", {}),
              lambda: Ledger(orch.store).reserve("late-call", wf_id, tokens=1, microusd=0, rate_version=None)]
    with orch.store.bound(stale):
        for write in writes:
            with pytest.raises(LeaseLost):
                write()
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.RUNNING and wf["lease_owner"] == "worker-b" and "x" not in wf["data"]
    assert len(orch.store.get_events(wf_id)) == events and Ledger(orch.store).entries(wf_id) == []


def test_stale_worker_finishing_a_step_persists_nothing_and_the_new_owner_completes(orch, monkeypatch):
    wf_id = submit_sample(orch, "shipping")
    stale = orch.store.claim_next_lease("worker-a")
    real_triage = roles.ROLES["triage"]
    thief: dict = {}

    def slow_triage(ctx):
        out = real_triage(ctx)
        thief["lease"] = _steal(orch, wf_id)  # the lease is taken over while this step is still running
        return out
    monkeypatch.setitem(roles.ROLES, "triage", slow_triage)
    orch.run_workflow(wf_id, stale)
    triage = orch.store.step(wf_id, "triage")
    # the classification is committed only with its step (C2): a fenced-out worker leaves no partial result
    assert triage["status"] == STEP.PENDING and orch.store.workflow(wf_id)["kind"] is None
    assert [a["status"] for a in orch.store.get_attempts(wf_id)] == ["interrupted"]  # recorded by the recovery
    monkeypatch.setitem(roles.ROLES, "triage", real_triage)
    assert orch.run_workflow(wf_id, thief["lease"]) == WF.AWAITING_APPROVAL


def test_losing_the_lease_stops_a_long_command(orch, monkeypatch, tmp_path):
    wf_id = submit_sample(orch, "shipping")
    lease = orch.store.claim_next_lease("worker-a")
    finished: list[bool] = []

    def long_triage(ctx):
        threading.Timer(1.0, lambda: _steal(orch, wf_id)).start()
        ctx.backend.run_python(["-c", "import time; time.sleep(60)"], workdir=tmp_path, ro_dirs={}, timeout=90,
                               should_stop=ctx.check_stop)
        finished.append(True)
        return {}
    monkeypatch.setitem(roles.ROLES, "triage", long_triage)
    t0 = time.time()
    orch.run_workflow(wf_id, lease)
    assert time.time() - t0 < 15 and finished == []
    wf = orch.store.workflow(wf_id)
    assert wf["lease_owner"] == "worker-b" and orch.store.step(wf_id, "triage")["status"] == STEP.PENDING


def test_keeper_renews_while_the_worker_is_blocked(orch):
    wf_id = submit_sample(orch, "shipping")
    ttl = 3.0  # renewals every 1 s: generous against scheduler delays on a loaded host
    lease = orch.store.claim_next_lease("worker-a", ttl=ttl)
    keeper = LeaseKeeper(orch.store, lease, ttl=ttl)
    keeper.start()
    try:
        for _ in range(9):  # 9 s of "blocking I/O": three times the TTL
            time.sleep(1.0)
            assert orch.store.recover_stale() == []
    finally:
        keeper.stop()
    time.sleep(ttl + 0.5)
    assert orch.store.recover_stale() == [wf_id]  # without renewal it expires


def test_keeper_reports_a_lost_lease(orch):
    wf_id = submit_sample(orch, "shipping")
    lease = orch.store.claim_next_lease("worker-a", ttl=0.3)
    _steal(orch, wf_id)
    keeper = LeaseKeeper(orch.store, lease, ttl=0.3)
    keeper.start()
    assert keeper.lost.wait(2)
    keeper.stop()


def _git_repo(orch, path: Path) -> tuple[str, str]:
    path.mkdir()
    orch.git.run(path, "init", "-q", "-b", "main")
    (path / "a.txt").write_text("a", encoding="utf-8")
    orch.git.run(path, "add", "-A")
    orch.git.run(path, "commit", "-q", "-m", "base")
    base = orch.git.out(path, "rev-parse", "HEAD")
    (path / "a.txt").write_text("b", encoding="utf-8")
    orch.git.run(path, "commit", "-q", "-am", "fix: made before the crash")
    return base, orch.git.out(path, "rev-parse", "HEAD")


def test_interrupted_effects_and_requests_are_reconciled_before_resuming(orch, tmp_path):
    wf_id = submit_sample(orch, "shipping")
    first = orch.store.claim_next_lease("worker-a")
    base, made = _git_repo(orch, tmp_path / "wt")
    with orch.store.bound(first):  # the crashed worker's last durable writes
        done = orch.store.begin_effect(wf_id, "git.commit", {"worktree": str(tmp_path / "wt"), "head_before": base,
                                                             "message": "fix: made before the crash"})
        lost = orch.store.begin_effect(wf_id, "git.commit", {"worktree": str(tmp_path / "wt"), "head_before": made,
                                                             "message": "never committed"})
        reset = orch.store.begin_effect(wf_id, "git.reset", {"worktree": str(tmp_path / "gone"), "target": base})
        Ledger(orch.store).reserve("in-flight", wf_id, tokens=500, microusd=0, rate_version=None,
                                   lease_generation=first.generation)
    second = _steal(orch, wf_id)
    assert Ledger(orch.store).entry("in-flight")["status"] == "uncertain"  # recovery kept the spend
    with orch.store.bound(second):
        orch._reconcile(wf_id, second)
    status = {e["id"]: e["status"] for e in _effects(orch, wf_id)}
    assert status == {done: "done", lost: "abandoned", reset: "abandoned"}
    note = [e for e in orch.store.get_events(wf_id) if e["message"].startswith("Reconciled interrupted work")]
    assert len(note) == 1 and "git.commit" in note[0]["message"]
    assert Ledger(orch.store).committed(wf_id).tokens == 500
    assert orch.store.workflow(wf_id)["usage"]["uncertain_calls"] == 1


def _effects(orch, wf_id: int) -> list[dict]:
    con = migrations.connect(orch.store.path)  # a current writer (passes the barrier)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute("SELECT * FROM effects WHERE workflow_id = ?", (wf_id,))]
    con.close()
    return rows


def test_git_effects_are_recorded_with_intent_and_outcome(orch):
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    effects = _effects(orch, wf_id)
    assert effects and all(e["status"] == "done" and e["outcome"] for e in effects)
    assert {e["kind"] for e in effects} == {"git.reset", "git.commit"}


@needs_docker
def test_legacy_workflow_left_running_by_a_crashed_v1_worker_is_recovered_and_completes(tmp_path):
    # a v1 row records no policy, so it is treated as executing untrusted input and runs in the container (D36)
    settings = Settings(data_dir=tmp_path / "data", execution="docker")
    load_legacy_db(settings.db_path, settings.data_dir)
    init_demo_repo(settings)  # the legacy repository path, recreated
    orch = Orchestrator(settings)
    assert orch.store.workflow(5)["state"] == WF.RUNNING and orch.store.workflow(5)["lease_expires_at"] is None
    assert orch.store.recover_stale(stale_seconds=60) == [5]  # v1 heartbeat is hours old
    Worker(orch, concurrency=1).run_until_idle()
    wf = orch.store.workflow(5)
    # the outage counts against the original wall-clock budget (v1 semantics); v1 could not escape this by retry
    assert wf["state"] == WF.FAILED and wf["error"] == "wall-clock budget exhausted" and wf["lease_generation"] == 1
    record = orch.retry(5, "operator")
    change = record["budget_delta"]["max_wall_seconds"]
    assert change["before"] == 900 and change["after"] > 900 + (time.time() - wf["started_at"]) - 5
    assert list(record["budget_delta"]) == ["max_wall_seconds"]  # token and cost limits untouched
    Worker(orch, concurrency=1).run_until_idle()
    wf = orch.store.workflow(5)
    assert wf["state"] == WF.AWAITING_APPROVAL and wf["lease_generation"] == 2
    assert "policy" not in wf["options"]  # recorded options are kept as they were
