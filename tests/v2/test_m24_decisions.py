"""M2.4: a human decision is bound to the exact frozen artifact, recorded atomically, and only one decision wins."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from systemfactory import artifact, migrations
from systemfactory.api import create_app
from systemfactory.config import Settings
from systemfactory.demo import init_demo_repo
from systemfactory.orchestrator import Orchestrator
from systemfactory.statemachine import WF, IllegalTransition
from systemfactory.store import StaleDecision

from ..conftest import run_all, submit_sample
from .legacy import load_legacy_db

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def awaiting(orch):
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.AWAITING_APPROVAL, wf["error"]
    return wf_id


def test_the_gated_artifact_is_frozen_with_its_identity(orch, awaiting):
    wf = orch.store.workflow(awaiting)
    art = wf["data"]["artifact"]
    head = orch.git.out(wf["worktree"], "rev-parse", "HEAD")
    diff = orch.git.out(wf["worktree"], "diff", f"{wf['base_commit']}..{head}")
    assert art["candidate_commit"] == head == art["gate_commit"] and art["base_commit"] == wf["base_commit"]
    assert art["clean"] and art["gate_status"] == "SUCCESS" and art["gate_ref"].startswith("evidence:")
    raw = subprocess.run(["git", "diff", f"{wf['base_commit']}..{head}"], cwd=wf["worktree"], capture_output=True,
                         text=True, encoding="utf-8", check=True).stdout
    assert art["diff_sha256"] == artifact.sha256_text(raw) and diff == raw.strip()
    assert art["policy_sha256"] == artifact.sha256_text(artifact.canonical(wf["options"]["policy"]))
    assert art["sha256"] == artifact.digest(art) and art["decision_version"] == wf["decision_version"] == 1
    stored = next(e for e in orch.store.get_evidence(awaiting) if e["kind"] == "artifact")
    assert stored["id"] == art["evidence_id"] and artifact.sha256_text(stored["content"]) == art["diff_sha256"]
    assert "shopcart/cart.py" in stored["content"]


def test_approval_records_artifact_step_state_and_version_together(orch, awaiting):
    art = orch.store.workflow(awaiting)["data"]["artifact"]
    orch.approve(awaiting, "dana", "looks right", artifact_sha256=art["sha256"])
    (row,) = orch.store.get_approvals(awaiting)
    recorded = json.loads(row["artifact"])
    assert (row["decision"], row["actor"], row["comment"], row["step"], row["from_state"]) == (
        "approved", "dana", "looks right", "approval", WF.AWAITING_APPROVAL)
    assert row["gate_ref"] == art["gate_ref"] and row["decision_version"] == 1
    # the frozen record is stored exactly as digested; the decision-time inspection is kept beside it (H10)
    assert recorded == {k: v for k, v in art.items()} | {"bound": True} and artifact.digest(recorded) == art["sha256"]
    assert json.loads(row["inspection"]) == []
    wf = orch.store.workflow(awaiting)
    assert wf["state"] == WF.APPROVED and wf["decision_version"] == 2
    assert orch.store.step(awaiting, "approval")["output"]["artifact"] == art["sha256"]


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_a_decision_on_another_artifact_is_refused(orch, awaiting, decision):
    with pytest.raises(StaleDecision, match="not the current proposal"):
        getattr(orch, decision)(awaiting, "dana", artifact_sha256="0" * 64)
    assert orch.store.workflow(awaiting)["state"] == WF.AWAITING_APPROVAL and orch.store.get_approvals(awaiting) == []


def _git(wf: dict, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=wf["worktree"],
                   check=True, capture_output=True)


@pytest.mark.parametrize("change", ["dirty", "moved_head", "edited_tracked"])
def test_a_changed_worktree_can_be_rejected_but_not_approved(orch, awaiting, change):
    wf = orch.store.workflow(awaiting)
    cart = Path(wf["worktree"]) / "shopcart" / "cart.py"
    if change == "dirty":
        (Path(wf["worktree"]) / "untracked.py").write_text("x = 1\n", encoding="utf-8")
    elif change == "moved_head":
        cart.write_text(cart.read_text(encoding="utf-8") + "\n# later change\n", encoding="utf-8")
        _git(wf, "commit", "-qam", "unreviewed change")
    else:
        cart.write_text(cart.read_text(encoding="utf-8") + "\n# uncommitted edit\n", encoding="utf-8")
    with pytest.raises(StaleDecision, match="cannot be approved"):
        orch.approve(awaiting, "dana")
    refused = [e for e in orch.store.get_events(awaiting) if "Approval by dana refused" in e["message"]]
    assert len(refused) == 1 and orch.store.get_approvals(awaiting) == []
    orch.reject(awaiting, "dana", "changed after review")
    (row,) = orch.store.get_approvals(awaiting)
    assert row["decision"] == "rejected" and json.loads(row["inspection"])  # kept beside the frozen record (H10)


def test_concurrent_decisions_one_wins(orch, awaiting):
    barrier, results = threading.Barrier(8), []

    def decide(i: int) -> None:
        barrier.wait()
        try:
            (orch.approve if i % 2 else orch.reject)(awaiting, f"human-{i}")
            results.append("ok")
        except Exception as e:  # noqa: BLE001  every outcome is recorded and checked below
            results.append(type(e).__name__)
    threads = [threading.Thread(target=decide, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count("ok") == 1 and len(results) == 8
    assert set(results) - {"ok"} <= {"IllegalTransition", "StaleDecision"}, results
    (row,) = orch.store.get_approvals(awaiting)
    assert orch.store.workflow(awaiting)["state"] == (WF.APPROVED if row["decision"] == "approved" else WF.REJECTED)


def test_cli_and_api_race_records_exactly_one_decision(settings, orch, awaiting):
    client = TestClient(create_app(settings, start_worker=False), base_url="http://127.0.0.1:8765")
    env = {**os.environ, "SF_DATA_DIR": str(settings.data_dir)}
    cli = subprocess.Popen([sys.executable, "-m", "systemfactory.cli", "reject", str(awaiting), "--by", "cli-human"],
                           cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    sha = orch.store.workflow(awaiting)["data"]["artifact"]["sha256"]
    api = client.post(f"/api/workflows/{awaiting}/approve", json={"actor": "api-human", "artifact_sha256": sha})
    out, err = cli.communicate(timeout=120)
    assert sorted([api.status_code == 200, cli.returncode == 0]) == [False, True], (api.json(), out, err)
    assert len(orch.store.get_approvals(awaiting)) == 1


def test_a_failure_inside_the_decision_leaves_nothing_half_recorded(orch, awaiting, monkeypatch):
    con = migrations.connect(orch.store.path)  # a current writer (passes the barrier)
    con.execute("UPDATE steps SET name = 'approval-renamed' WHERE workflow_id = ? AND name = 'approval'", (awaiting,))
    con.commit()
    con.close()
    with pytest.raises(IllegalTransition, match="no approval step"):
        orch.approve(awaiting, "dana")
    wf = orch.store.workflow(awaiting)
    assert wf["state"] == WF.AWAITING_APPROVAL and wf["decision_version"] == 1 and orch.store.get_approvals(awaiting) == []


def test_a_decided_proposal_cannot_be_decided_again(orch, awaiting):
    old = orch.store.workflow(awaiting)["data"]["artifact"]
    orch.reject(awaiting, "dana", "no")
    assert orch.store.workflow(awaiting)["decision_version"] == 2
    with pytest.raises(IllegalTransition):
        orch.approve(awaiting, "dana", artifact_sha256=old["sha256"])
    assert len(orch.store.get_approvals(awaiting)) == 1


def test_a_version_change_between_read_and_write_is_refused(orch, awaiting):
    wf = orch.store.workflow(awaiting)
    with pytest.raises(StaleDecision, match="changed while the decision was being made"):
        orch.store.decide(awaiting, "approved", "dana", "", version=wf["decision_version"] - 1,
                          artifact=wf["data"]["artifact"], inspection=[])
    assert orch.store.get_approvals(awaiting) == []


def test_support_draft_is_reviewed_and_bound(orch):
    wf_id = submit_sample(orch, "support")
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.AWAITING_APPROVAL and orch.store.step(wf_id, "answer_review")["status"] == "succeeded"
    art = wf["data"]["artifact"]
    assert art["kind"] == "support" and art["draft_sha256"] and art["gate_ref"].startswith("evidence:")
    orch.store.merge_data(wf_id, "support", {**wf["data"]["support"], "answer": "edited after review"})
    with pytest.raises(StaleDecision, match="drafted answer changed"):
        orch.approve(wf_id, "dana", artifact_sha256=art["sha256"])
    orch.reject(wf_id, "dana")


def test_legacy_awaiting_workflow_is_frozen_at_decision(tmp_path):
    settings = Settings(data_dir=tmp_path / "data")
    load_legacy_db(settings.db_path, settings.data_dir)
    init_demo_repo(settings)
    orch = Orchestrator(settings)
    wf = orch.store.workflow(2)
    assert wf["state"] == WF.AWAITING_APPROVAL and "artifact" not in wf["data"] and wf["decision_version"] == 0
    with pytest.raises(StaleDecision, match="worktree is missing"):  # v1 worktree did not survive: not verifiable
        orch.approve(2, "dana")
    orch.reject(2, "dana", "cannot verify after the upgrade")
    (row,) = [a for a in orch.store.get_approvals(2)]
    recorded = json.loads(row["artifact"])
    # materialising the pre-M2 proposal versions it (H9): the decision is bound to that version, not to version 0
    assert recorded["frozen_at"] == "decision" and recorded["incomplete"] and json.loads(row["inspection"])
    assert row["decision_version"] == 1 and orch.store.workflow(2)["decision_version"] == 2
    assert [a["decision"] for a in orch.store.get_approvals(1)] == ["approved"]  # v1 audit rows are untouched
    assert json.loads(orch.store.get_approvals(1)[0]["artifact"] or "null") is None


def test_api_exposes_and_checks_the_artifact(settings, orch, awaiting):
    client = TestClient(create_app(settings, start_worker=False), base_url="http://127.0.0.1:8765")
    sha = client.get(f"/api/workflows/{awaiting}").json()["workflow"]["data"]["artifact"]["sha256"]
    assert client.post(f"/api/workflows/{awaiting}/approve", json={"actor": "d", "artifact_sha256": "a" * 64}
                       ).status_code == 409
    assert client.post(f"/api/workflows/{awaiting}/approve", json={"actor": "d", "artifact_sha256": "nothex"}
                       ).status_code == 422
    r = client.post(f"/api/workflows/{awaiting}/approve", json={"actor": "d", "artifact_sha256": sha})
    assert r.status_code == 200 and r.json()["state"] == WF.APPROVED
