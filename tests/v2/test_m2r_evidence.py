"""M2.1 remediation: evidence exports (review H10). Offline only; disposable data directories."""
from __future__ import annotations

import io
import json
import threading
import zipfile

import pytest

from systemfactory import artifact as artifact_mod
from systemfactory import evidence, migrations
from systemfactory.statemachine import WF

from ..conftest import run_all, submit_sample


@pytest.fixture
def awaiting(orch):
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    assert orch.store.workflow(wf_id)["state"] == WF.AWAITING_APPROVAL
    return wf_id


def _writer(path):
    return migrations.connect(path) if hasattr(migrations, "connect") else __import__("sqlite3").connect(path)


def _decide_during_collection(orch, wf_id, monkeypatch):
    """Commit an approval from another connection after the export has read the workflow row."""
    sha = orch.store.workflow(wf_id)["data"]["artifact"]["sha256"]
    real = orch.store.get_iterations
    done = []

    def hooked(*args, **kw):
        if not done:
            done.append(True)  # before the approval runs: approving reads iterations too and must not re-enter
            t = threading.Thread(target=lambda: orch.approve(wf_id, "dana", artifact_sha256=sha))
            t.start()
            t.join(60)
        return real(*args, **kw)
    monkeypatch.setattr(orch.store, "get_iterations", hooked)


@pytest.mark.parametrize("form", ["collect", "zip"])
def test_a_decision_during_export_is_entirely_in_or_out(orch, awaiting, monkeypatch, form):
    """Review H10: one manifest contained awaiting_approval together with an approved decision."""
    _decide_during_collection(orch, awaiting, monkeypatch)
    if form == "zip":
        with zipfile.ZipFile(io.BytesIO(evidence.export_zip(orch, awaiting))) as z:
            manifest = json.loads(z.read(f"wf-{awaiting}/run-manifest.json"))
            gate = json.loads(z.read(f"wf-{awaiting}/quality-gate.json"))
    else:
        docs = evidence.collect(orch, awaiting)
        manifest, gate = docs["run-manifest.json"], docs["quality-gate.json"]
    assert orch.store.workflow(awaiting)["state"] == WF.APPROVED  # the decision did commit
    state, decided = manifest["workflow"]["state"], [d["decision"] for d in manifest["decisions"]]
    assert (state, decided) in ((WF.AWAITING_APPROVAL, []), (WF.APPROVED, ["approved"]))
    assert gate["final_state"] == state and len(gate["approvals"]) == len(decided)


def test_a_support_export_shows_the_frozen_draft_and_its_checklist(orch):
    wf_id = submit_sample(orch, "support")
    run_all(orch)
    art = orch.store.workflow(wf_id)["data"]["artifact"]
    orch.approve(wf_id, "dana", artifact_sha256=art["sha256"])
    docs = evidence.collect(orch, wf_id)
    manifest, gate = docs["run-manifest.json"], docs["quality-gate.json"]
    assert "quality gate SUCCESS" not in manifest["termination_reason"]
    assert gate["status"] == "PASSED" and gate["checklist"]["verdict"] == "recommend_approve"
    assert artifact_mod.sha256_text(docs["answer.md"]) == art["draft_sha256"]
    (decision,) = gate["approvals"]
    assert artifact_mod.digest(decision["artifact"]) == decision["artifact"]["sha256"]  # inspection kept outside


def test_the_reviewed_commit_is_exported_and_live_head_is_labelled(orch, awaiting):
    wf = orch.store.workflow(awaiting)
    reviewed = wf["data"]["artifact"]["candidate_commit"]
    orch.git.run(wf["worktree"], "commit", "-q", "--allow-empty", "-m", "after the freeze")
    manifest = evidence.collect(orch, awaiting)["run-manifest.json"]
    assert manifest["workflow"]["final_commit"] == reviewed == manifest["target_repository"]["final_commit"]
    assert manifest["target_repository"]["live_head_at_export"] != reviewed


def test_missing_frozen_content_is_reported_not_replaced(orch, awaiting):
    art = orch.store.workflow(awaiting)["data"]["artifact"]
    con = _writer(orch.store.path)
    con.execute("UPDATE evidence SET content = 'something else' WHERE id = ?", (art["evidence_id"],))
    con.commit()
    con.close()
    docs = evidence.collect(orch, awaiting)
    manifest = docs["run-manifest.json"]
    assert docs["patch.diff"] == "" and manifest["patch_source"].startswith("MISSING")
    assert any("does not match" in p for p in manifest["evidence_problems"])


def test_models_are_keyed_by_provider_and_endpoint_and_partial_usage_is_unreported(orch):
    wf_id = submit_sample(orch, "shipping")
    for url, ins, outs in (("http://a.invalid", 10, None), ("http://b.invalid", 7, 3)):
        orch.store.add_llm_call({"workflow_id": wf_id, "iteration": None, "step": "coding", "role": "coding",
                                 "provider": "ollama", "execution": "local", "model": "same-alias", "base_url": url,
                                 "status": "ok", "started_at": 1.0, "finished_at": 2.0, "input_tokens": ins,
                                 "output_tokens": outs})
    manifest = evidence.collect(orch, wf_id)["run-manifest.json"]
    entries = sorted(manifest["models"].values(), key=lambda m: m["base_urls"])
    assert [m["base_urls"] for m in entries] == [["http://a.invalid"], ["http://b.invalid"]]
    assert [m["unreported_calls"] for m in entries] == [1, 0]
    assert manifest["totals"]["calls_without_reported_usage"] == 1
