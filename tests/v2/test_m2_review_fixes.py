"""Regression tests for the independent M2 correctness and architecture reviews."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from systemfactory import artifact as artifact_mod
from systemfactory import cli, migrations, review_spend, reviewers, roles, worktrees
from systemfactory.api import create_app
from systemfactory.ledger import BudgetRefused, Ledger, LedgerConflict
from systemfactory.llm import OllamaClient, Recorder
from systemfactory.redaction import redact
from systemfactory.statemachine import STEP, WF, IllegalTransition
from systemfactory.store import LeaseLost, StaleDecision

from ..conftest import run_all, submit_sample
from .fake_ollama import MODEL, FakeOllama

BASE = "http://127.0.0.1:8765"


def _workflow(orch, **budget) -> int:
    return orch.store.create_workflow("t", "b", "/r", options={}, budget={"max_llm_tokens": 600_000,
                                                                         "max_cost_usd": 1.0, **budget})


# ---- redaction (correctness HIGH 1) -----------------------------------------------------------------------------------
@pytest.mark.parametrize("text, secret", [
    ("Authorization: Bearer abcdef1234567890SECRET", "abcdef1234567890SECRET"),
    ('{"authorization": "Bearer tok123456"}', "tok123456"),
    ("export KEY=sk-proj-abcDEF_123-456ghiJKL789mnoPQR", "abcDEF_123-456ghiJKL789mnoPQR"),
    ("curl -H 'Authorization: Basic dXNlcjpwYXNzd29yZA=='", "dXNlcjpwYXNzd29yZA"),
    ('{"api_key": "AbC123xyz789"}', "AbC123xyz789"),
    ("x-api-key=sk-ant-api03-zzzzzzzzzzzzzzzz", "zzzzzzzzzzzzzzzz"),
    ("password = hunter2secret", "hunter2secret"),
    ("token bearer qwertyuiopasdfgh1234", "qwertyuiopasdfgh1234"),
])
def test_secret_shapes_are_redacted(text, secret):
    assert secret not in redact(text)


def test_ordinary_text_is_untouched():
    for text in ("free shipping when subtotal >= 50", "def total(self): return sum(self.items)", "see README"):
        assert redact(text) == text


# ---- recorded calls: atomic close, reservation leaks, counters (correctness 2, 7, 8) -----------------------------------
def test_call_row_and_settlement_commit_together(orch, monkeypatch):
    wf_id = submit_sample(orch, "shipping")
    lease = orch.store.claim_next_lease("w")

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr("systemfactory.ledger.settle_in", broken)
    with FakeOllama([{"content": "{}", "prompt_eval_count": 5, "eval_count": 5}]) as fake:
        with orch.store.bound(lease):
            rec = Recorder(orch.store, wf_id, None, "coding", "coding", attempt=1)
            with pytest.raises(sqlite3.OperationalError):
                rec.chat(OllamaClient(base_url=fake.url, timeout=30), MODEL, [{"role": "user", "content": "x"}])
    assert orch.store.get_llm_calls(wf_id) == []  # no orphan call row without its settlement
    (entry,) = Ledger(orch.store).entries(wf_id)
    assert entry["status"] == "dispatched" and entry["dispatched_at"]  # it was sent: the hold must stay uncertain
    with orch.store.bound(lease):
        orch.store.transition(wf_id, WF.FAILED, error="x", lease_owner=None)
    # leaving RUNNING keeps what is still open as uncertain spend: no reservation stays open forever
    assert Ledger(orch.store).entry(entry["call_id"])["status"] == "uncertain"
    assert orch.store.workflow(wf_id)["usage"]["uncertain_calls"] == 1


def test_uncertain_resolved_as_unsent_clears_the_counter(orch):
    wf_id = _workflow(orch)
    ledger = Ledger(orch.store)
    ledger.reserve("c", wf_id, tokens=100, microusd=0, rate_version=None)
    ledger.settle("c", "uncertain")
    assert orch.store.workflow(wf_id)["usage"]["uncertain_calls"] == 1
    ledger.settle("c", "unsent")
    assert orch.store.workflow(wf_id)["usage"]["uncertain_calls"] == 0 and ledger.committed(wf_id).tokens == 0


def test_a_finished_call_id_is_never_reserved_again(orch):
    wf_id = _workflow(orch)
    ledger = Ledger(orch.store)
    ledger.reserve("c", wf_id, tokens=100, microusd=0, rate_version=None)
    ledger.settle("c", "settled", input_tokens=1, output_tokens=1, cost_microusd=0)
    with pytest.raises(LedgerConflict, match="refusing to dispatch"):
        ledger.reserve("c", wf_id, tokens=100, microusd=0, rate_version=None)


def test_unreported_review_usage_is_stored_as_null(orch):
    wf_id = _workflow(orch)
    orch.store.add_review(wf_id, 1, {"reviewer": "ollama-a", "adapter": "ollama-a", "provider": "ollama",
                                     "model": MODEL, "simulated": False, "verdict": "approve",
                                     "input_tokens": None, "output_tokens": None, "cost_usd": None})
    (row,) = orch.store.get_reviews(wf_id)
    assert row["input_tokens"] is None and row["output_tokens"] is None and row["cost_usd"] is None


# ---- paid reviewers reserve before dispatch (architecture H4) ----------------------------------------------------------
class _Usage:
    input_tokens, output_tokens = 1200, 300


class _Client:
    def __init__(self):
        self.calls = 0
        outer = self

        class Messages:
            def create(self, **kw):
                outer.calls += 1
                return SimpleNamespace(model=reviewers.CLAUDE_MODEL, usage=_Usage(), stop_reason="end_turn",
                                       content=[SimpleNamespace(type="text", text=json.dumps(
                                           {"verdict": "approve", "summary": "ok", "findings": []}))])
        self.beta = SimpleNamespace(messages=Messages())


BUNDLE = {"issue": {"title": "t", "body": "b"}, "prd": {}, "plan": {}, "iteration": 1, "diff": "", "tests": {},
          "previous_iterations": [], "files_after": {}, "files_before": {}, "requirements": []}


def _ctx(orch, wf_id):
    return SimpleNamespace(wf_id=wf_id, step="review", attempt=1, store=orch.store)


def test_cloud_reviewer_is_refused_before_sending_when_the_bound_does_not_fit(orch):
    adapter = reviewers.ClaudeReviewer()
    adapter._client = client = _Client()
    tokens, micro = adapter.bound(BUNDLE)
    wf_id = _workflow(orch, max_cost_usd=(micro - 1) / 1_000_000)
    with pytest.raises(BudgetRefused):
        review_spend.reserve(_ctx(orch, wf_id), adapter, BUNDLE, 1)
    assert client.calls == 0 and Ledger(orch.store).entries(wf_id) == []


def test_cloud_reviewer_reservation_settles_at_reported_spend(orch):
    adapter = reviewers.ClaudeReviewer()
    adapter._client = _Client()
    wf_id = _workflow(orch)
    ctx = _ctx(orch, wf_id)
    key = review_spend.reserve(ctx, adapter, BUNDLE, 1)
    assert Ledger(orch.store).entry(key)["status"] == "reserved"
    res = adapter.review(BUNDLE, None)
    review_spend.settle(ctx, adapter, key, {**res, "verdict": res["verdict"]}, 1)
    entry = Ledger(orch.store).entry(key)
    assert (entry["status"], entry["input_tokens"], entry["output_tokens"]) == ("settled", 1200, 300)
    assert entry["cost_microusd"] >= round(res["cost_usd"] * 1_000_000) > 0
    review_spend.settle(ctx, adapter, key, {**res, "verdict": res["verdict"]}, 1)  # a repeat charges nothing
    assert orch.store.workflow(wf_id)["usage"]["llm_tokens"] == 1500


# ---- ownership (correctness 3, 5; architecture M3) --------------------------------------------------------------------
def test_a_lease_less_run_never_takes_over_and_recovery_is_explicit(orch):
    """Review H1: running without a lease used to re-claim silently. Now only explicit recovery fences an owner."""
    wf_id = submit_sample(orch, "shipping")
    first = orch.store.claim_next_lease("worker-a")
    assert orch.run_workflow(wf_id) == WF.RUNNING  # someone else's live lease: nothing runs, nothing is taken over
    assert orch.store.workflow(wf_id)["lease_owner"] == "worker-a"
    with pytest.raises(IllegalTransition, match="until its lease expires"):
        orch.recover(wf_id, "dana")
    assert orch.recover(wf_id, "dana", force=True) == WF.QUEUED
    with orch.store.bound(first), pytest.raises(LeaseLost):
        orch.store.log(wf_id, "the earlier runner can no longer write")
    second = orch.store.claim_next_lease("worker-b")
    assert second.generation == first.generation + 1
    assert orch.run_workflow(wf_id, second) == WF.AWAITING_APPROVAL


def test_git_mutation_is_refused_after_losing_the_lease(orch, tmp_path):
    wf_id = submit_sample(orch, "shipping")
    stale = orch.store.claim_next_lease("worker-a")
    repo = tmp_path / "repo"
    repo.mkdir()
    orch.git.run(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("a", encoding="utf-8")
    orch.git.run(repo, "add", "-A")
    orch.git.run(repo, "commit", "-q", "-m", "base")
    head = orch.git.out(repo, "rev-parse", "HEAD")
    ctx = SimpleNamespace(store=orch.store, wf_id=wf_id, worktree=tmp_path / "wt", git=orch.git,
                          settings=orch.settings, wf={"repo": str(repo), "data": {}, "base_commit": head})
    owner = roles.worktree_owner(ctx)
    worktrees.ensure(orch.git, repo, ctx.worktree, owner.branch, head, owner, None, lambda rec: None)
    (ctx.worktree / "a.txt").write_text("b", encoding="utf-8")
    real_begin = orch.store.begin_effect

    def begin_then_lose(*args, **kwargs):
        effect = real_begin(*args, **kwargs)
        threading.Thread(target=lambda: orch.store.recover(wf_id, "human:dana", force=True)).start()
        time.sleep(0.5)
        return effect
    orch.store.begin_effect = begin_then_lose
    with orch.store.bound(stale), pytest.raises(LeaseLost):
        roles.commit_all(ctx, ["a.txt"], "late commit")
    assert orch.git.out(ctx.worktree, "rev-parse", "HEAD") == head  # nothing was committed


def test_keeper_stops_renewing_after_the_attempt_deadline(orch):
    from systemfactory.orchestrator import LeaseKeeper
    wf_id = submit_sample(orch, "shipping")
    lease = orch.store.claim_next_lease("worker-a", ttl=1.5)
    keeper = LeaseKeeper(orch.store, lease, ttl=1.5)
    keeper.until = time.time() - 1  # the attempt already overran
    keeper.start()
    time.sleep(2.5)
    keeper.stop()
    assert orch.store.recover_stale() == [wf_id]


# ---- cancellation and decisions (correctness 4, 6; architecture H2) ---------------------------------------------------
def test_cancel_and_decision_never_both_apply(orch):
    for first in ("cancel", "approve"):
        wf_id = submit_sample(orch, "shipping")
        run_all(orch)
        sha = orch.store.workflow(wf_id)["data"]["artifact"]["sha256"]
        actions = {"cancel": lambda w=wf_id: orch.cancel(w, "ops"),
                   "approve": lambda w=wf_id, s=sha: orch.approve(w, "dana", artifact_sha256=s)}
        second = "approve" if first == "cancel" else "cancel"
        actions[first]()
        with pytest.raises(IllegalTransition):
            actions[second]()
        wf = orch.store.workflow(wf_id)
        approval = orch.store.step(wf_id, "approval")["status"]
        expected = {"cancel": (WF.CANCELLED, STEP.CANCELLED), "approve": (WF.APPROVED, STEP.SUCCEEDED)}[first]
        assert (wf["state"], approval) == expected


def test_cancel_arriving_just_before_the_gate_is_honoured(orch, monkeypatch):
    wf_id = submit_sample(orch, "shipping")
    real = artifact_mod.freeze

    def freeze_after_cancel(*args, **kwargs):
        orch.cancel(wf_id, "ops")  # the worker's last cancel check has already passed
        return real(*args, **kwargs)
    monkeypatch.setattr(artifact_mod, "freeze", freeze_after_cancel)
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.CANCELLED and "artifact" not in wf["data"]
    assert orch.store.step(wf_id, "approval")["status"] == STEP.CANCELLED


def test_retry_is_refused_if_the_workflow_changed_meanwhile(orch):
    wf_id = submit_sample(orch, "shipping", budget={"max_iterations": 1})
    orch.store.update_workflow(wf_id, state=WF.FAILED)
    wf = orch.store.workflow(wf_id)
    with pytest.raises(IllegalTransition, match="changed while the retry was prepared"):
        orch.store.requeue_for_retry(wf_id, "human:x", expected_budget={**wf["budget"], "max_iterations": 99},
                                     budget=wf["budget"], loop_steps=set(), loop_restart=False, message="m", record={})
    assert orch.store.workflow(wf_id)["state"] == WF.FAILED


# ---- approval binding at the human surfaces (architecture H1) ---------------------------------------------------------
def test_api_and_cli_approval_must_name_the_reviewed_artifact(settings, orch, monkeypatch, capsys):
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    sha = orch.store.workflow(wf_id)["data"]["artifact"]["sha256"]
    client = TestClient(create_app(settings, start_worker=False), base_url=BASE)
    assert client.post(f"/api/workflows/{wf_id}/approve", json={"actor": "d"}).status_code == 409
    monkeypatch.setenv("SF_DATA_DIR", str(settings.data_dir))
    with pytest.raises(StaleDecision, match="requires the digest"):
        cli.main(["approve", str(wf_id), "--by", "d"])
    with pytest.raises(StaleDecision, match="not the current proposal"):
        cli.main(["approve", str(wf_id), "--by", "d", "--artifact", sha[:8]])  # too short to bind
    cli.main(["approve", str(wf_id), "--by", "d", "--artifact", sha[:12]])
    (row,) = orch.store.get_approvals(wf_id)
    assert json.loads(row["artifact"])["bound"] is True and orch.store.workflow(wf_id)["state"] == WF.APPROVED


def test_digest_carries_no_machine_path(orch):
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    art = orch.store.workflow(wf_id)["data"]["artifact"]
    moved = {**art, "repo": "/somewhere/else"}
    assert artifact_mod.digest(moved) == art["sha256"]


# ---- migrations and restore (correctness 12; architecture M5) ----------------------------------------------------------
def test_too_new_database_is_not_written_at_all(tmp_path):
    db = tmp_path / "new.db"
    con = sqlite3.connect(db)
    con.execute(f"PRAGMA user_version = {migrations.LATEST + 1}")
    con.commit()
    con.close()
    before = db.read_bytes()
    with pytest.raises(migrations.SchemaTooNew):
        migrations.migrate(db)
    assert db.read_bytes() == before and not Path(str(db) + "-wal").exists()


def test_restore_fences_leases_from_the_past(orch, tmp_path):
    wf_id = submit_sample(orch, "shipping")
    lease = orch.store.claim_next_lease("worker-a", ttl=0.3)
    snapshot = migrations.backup(orch.store.path, label="test")  # the snapshot still names worker-a's lease
    time.sleep(0.5)
    assert orch.store.recover_stale() == [wf_id]  # the live database has no live lease any more
    migrations.restore(snapshot, orch.store.path)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.RUNNING and wf["lease_generation"] == lease.generation + 1
    with orch.store.bound(lease), pytest.raises(LeaseLost):
        orch.store.log(wf_id, "a worker from before the restore")
    assert orch.store.recover_stale() == [wf_id]
