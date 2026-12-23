"""An approval, its display and its export must identify the same proposal."""
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from systemfactory import evidence, roles, worktrees
from systemfactory.api import create_app
from systemfactory.context import BlockedError
from systemfactory.statemachine import WF
from systemfactory.store import StaleDecision
from tests.conftest import run_all, submit_sample


@pytest.mark.parametrize("change", ["delete", "verdict", "text", "draft", "record"])
def test_decision_rechecks_stored_proposal_and_checklist(orch, monkeypatch, change):
    s = orch.store
    wf = submit_sample(orch, "support")
    run_all(orch)
    art = s.workflow(wf)["data"]["artifact"]
    gate_id = int(art["gate_ref"].split(":")[1])
    real = s.decide

    def change_then_decide(*args, **kwargs):
        if change == "draft":
            s.merge_data(wf, "support", {"answer": "different", "source": "other"})
        elif change == "record":
            s.merge_data(wf, "artifact", {**art, "gate_ref": "evidence:999"})
        else:
            with s.tx(wf) as c:
                if change == "delete":
                    c.execute("DELETE FROM evidence WHERE id=?", (gate_id,))
                elif change == "verdict":
                    c.execute("UPDATE evidence SET data=? WHERE id=?", ('{"verdict":"changes_requested"}', gate_id))
                else:
                    c.execute("UPDATE evidence SET content='changed' WHERE id=?", (gate_id,))
        real(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(s, "decide", change_then_decide)
        with pytest.raises(StaleDecision):
            orch.approve(wf, "human", artifact_sha256=art["sha256"], require_binding=True)
    assert s.get_approvals(wf) == []
    docs = evidence.collect(orch, wf)
    assert docs["run-manifest.json"]["evidence_problems"]
    if change != "draft":
        assert docs["quality-gate.json"]["gate_report"] is None
    orch.reject(wf, "human")
    assert s.workflow(wf)["state"] == WF.REJECTED


def test_branch_switch_and_newer_unrelated_reports(orch):
    wf = submit_sample(orch, "shipping")
    run_all(orch)
    s = orch.store
    row = s.workflow(wf)
    art = row["data"]["artifact"]
    before = evidence.collect(orch, wf)
    s.add_evidence(wf, "quality_gate", "quality_gate", "other", "unrelated")
    s.add_evidence(wf, "quality_gate", "diff", "other", "wrong patch")
    client = TestClient(create_app(orch.settings, start_worker=False), base_url="http://127.0.0.1:8765")
    view = client.get(f"/api/workflows/{wf}").json()["review_view"]
    assert view["content"] == before["patch.diff"] and view["content"]
    assert view["gate"] == before["quality-gate.json"]["gate_report"] and view["gate"]
    assert not view["problems"]
    orch.git.run(row["worktree"], "checkout", "-q", "-b", "other")
    with pytest.raises(StaleDecision, match="branch"):
        orch.approve(wf, "human", artifact_sha256=art["sha256"])
    docs = evidence.collect(orch, wf)
    assert docs["quality-gate.json"]["gate_report"] == view["gate"]
    manifest = docs["run-manifest.json"]
    assert manifest["workflow"]["final_commit"] == art["candidate_commit"]
    assert any("branch" in problem for problem in manifest["evidence_problems"])
    orch.git.run(row["worktree"], "checkout", "-q", row["branch"])
    orch.approve(wf, "human", artifact_sha256=art["sha256"])
    assert len(s.get_approvals(wf)) == 1


def test_base_is_checked_before_first_reset_or_adoption(orch):
    wf = submit_sample(orch, "shipping")
    s = orch.store
    repo = Path(s.workflow(wf)["repo"])
    branch = f"sf/wf-{wf}"
    path = orch.settings.worktrees_dir / f"wf-{wf}"
    base = orch.git.out(repo, "rev-parse", "HEAD")
    s.update_workflow(wf, branch=branch, worktree=str(path), base_commit=base)
    ctx = SimpleNamespace(wf_id=wf, store=s, wf=s.workflow(wf), worktree=path, git=orch.git,
                          settings=orch.settings, log=lambda *a, **k: None)
    owner = roles.worktree_owner(ctx)
    records = []
    worktrees.ensure(orch.git, repo, path, branch, base, owner, None, records.append)
    orch.git.run(path, "commit", "-q", "--allow-empty", "-m", "outside")
    moved = orch.git.out(path, "rev-parse", "HEAD")
    with pytest.raises(BlockedError, match="preserved"):
        roles.reset_worktree(ctx, base)
    with pytest.raises(worktrees.OwnershipError, match="preserved"):
        worktrees.ensure(orch.git, repo, path, branch, base, owner, records[-1], records.append)
    marker = worktrees._admin_dir(path, owner) / worktrees.MARKER
    marker.unlink()
    with pytest.raises(BlockedError, match="preserved"):
        roles.reset_worktree(ctx, base)
    assert not marker.exists() and orch.git.out(path, "rev-parse", "HEAD") == moved
