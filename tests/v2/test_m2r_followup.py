"""M2.1 remediation, second pass: defects found by the independent correctness and security reviews of the first
remediation. Offline only: disposable data directories, temporary Git repositories, a local fake Ollama server and
synthetic secrets ("sk-" style markers built at runtime). No model, provider or network service is contacted."""
from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from systemfactory import artifact, cli, evidence, execution, gitops, migrations, reproduction, roles
from systemfactory.context import BlockedError, PermanentError, StepContext, role_snapshot
from systemfactory.ledger import Ledger
from systemfactory.llm import OllamaClient, Recorder
from systemfactory.orchestrator import Worker
from systemfactory.redaction import redact, redact_obj
from systemfactory.sandbox import CommandResult
from systemfactory.statemachine import WF

from ..conftest import run_all, submit_sample
from .fake_ollama import MODEL, FakeOllama

SECRETS = {
    "DB_PASSWORD=hunter2-plain": "hunter2-plain",
    "CLIENT_SECRET=cs-plain-value": "cs-plain-value",
    "GITHUB_TOKEN=gt-plain-value": "gt-plain-value",
    "github_pat_" + "A1" * 15: "A1A1A1A1A1",
    "see https://alice:pw-in-url@example.invalid/x": "pw-in-url",
    "-----BEGIN RSA PRIVATE KEY-----\nMIIEtruncated": "MIIEtruncated",
    "password: correct horse battery": "horse battery",
}


# ---------------------------------------------------------------- security H2 / LOW: redaction
@pytest.mark.parametrize("text, secret", list(SECRETS.items()))
def test_common_secret_forms_are_redacted(text, secret):
    assert secret not in redact(text)


def test_prefixed_secret_fields_and_credential_keys_are_redacted():
    out = redact_obj({"anthropic_api_key": "a", "db_password": "b", "github_token": "c", "secret_key": "d",
                      "input_tokens": 5, "https://u:key-in-url@host": {"model": "m"}})
    assert out["input_tokens"] == 5 and all(out[k] == "<redacted>" for k in
                                            ("anthropic_api_key", "db_password", "github_token", "secret_key"))
    assert "key-in-url" not in str(out)


def test_a_secret_in_a_title_reaches_neither_the_cli_nor_either_export_form(orch, capsys, tmp_path):
    wf_id = orch.submit("Checkout fails: DB_PASSWORD=hunter2-plain", ">>> 1\n1\n", source="test")
    cli.print_detail(orch, wf_id)
    cli.print_status(orch)
    assert "hunter2-plain" not in capsys.readouterr().out
    directory = evidence.export(orch, wf_id, str(tmp_path / "out"))
    text = "".join(p.read_text(encoding="utf-8", errors="replace") for p in Path(directory).rglob("*") if p.is_file())
    assert "hunter2-plain" not in text


def test_output_is_redacted_before_it_is_truncated(orch):
    wf_id = submit_sample(orch, "shipping")
    ctx = StepContext(orch.settings, orch.store, orch.git, wf_id, "testing", "coding", 1, time.time() + 60)
    key = "sk-" + "Q" * 40
    output = "x" * 3000 + key[:2] + key[2:] + "\n" + "y" * 1990  # the 2000-character tail would cut the key
    ctx.receipt(CommandResult([], "", 1, output, 0.1), purpose="probe:t", command="probe", image=None)
    (row,) = orch.store.get_test_runs(wf_id)
    assert "Q" * 20 not in row["output_tail"]


# ---------------------------------------------------------------- correctness: approval, gate and roles
def test_a_stored_gate_success_with_one_distinct_reviewer_is_not_approvable():
    wf = {"kind": "bug", "data": {"quality_gate": {"status": "SUCCESS"}}}
    steps = [{"name": "quality_gate", "role": "quality-gate", "status": "succeeded"}]
    twice = [{"reviewer": "a", "verdict": "approve"}, {"reviewer": "a", "verdict": "approve"},
             {"reviewer": "b", "verdict": "error"}]
    assert any("independent review" in p for p in artifact.prerequisites(wf, steps, twice, 2))
    assert artifact.prerequisites(wf, steps, twice + [{"reviewer": "b", "verdict": "approve"}], 2) == []


def test_the_gate_applies_the_loop_time_limit(orch):
    from systemfactory import gate
    wf_id = submit_sample(orch, "shipping", budget={"max_loop_seconds": 60})
    run_all(orch)
    con = migrations.connect(orch.store.path)
    con.execute("UPDATE iterations SET started_at = started_at - 3600 WHERE workflow_id = ? AND n = 1", (wf_id,))
    con.close()
    ctx = StepContext(orch.settings, orch.store, orch.git, wf_id, "quality_gate", "quality-gate", 1, time.time() + 600)
    with pytest.raises(PermanentError, match="quality gate failed: budget"):
        gate.quality_gate(ctx)
    (report,) = [e for e in orch.store.get_evidence(wf_id) if e["kind"] == "quality_gate"][-1:]
    assert "loop time" in report["content"]


def test_a_legacy_row_with_ollama_reviewers_never_takes_the_hosts_models():
    wf = {"options": {"runtime": "ollama", "coder": "ollama", "models": {"coder": "c"},
                      "reviewers": ["ollama-a", "ollama-b"]}}
    with pytest.raises(BlockedError, match="ollama-a"):
        role_snapshot(wf)
    wf["options"]["policy"] = {"reviewers": [{"adapter": "ollama-a", "model": "ra"},
                                             {"adapter": "ollama-b", "model": "rb"}]}
    models = role_snapshot(wf).options(wf["options"])["models"]
    assert models["reviewer_a"] == "ra" and models["reviewer_b"] == "rb" and models["coder"] == "c"


def test_a_variable_handed_to_the_target_counts_as_derived_from_it():
    example = ">>> from shop import add_item\n>>> items = []\n>>> add_item(items, 1)\n>>> len(items)\n1\n"
    assert reproduction._uses_target("len(items)", example)
    assert not reproduction._uses_target("len([])", example)


# ---------------------------------------------------------------- correctness: Git effects and recovery
def _git_ctx(orch, wf_id: int) -> SimpleNamespace:
    wf = orch.store.workflow(wf_id)
    return SimpleNamespace(store=orch.store, wf_id=wf_id, worktree=Path(wf["worktree"]), git=orch.git,
                           settings=orch.settings, wf=wf, log=lambda *a, **k: None)


def test_a_reset_whose_cleanup_fails_still_records_where_it_left_the_branch(orch, monkeypatch):
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    ctx = _git_ctx(orch, wf_id)
    owner = roles.worktree_owner(ctx)
    target = ctx.wf["base_commit"]
    real = orch.git.run

    def failing_clean(path, *args, **kw):
        if args[:1] == ("clean",):
            raise RuntimeError("file in use")
        return real(path, *args, **kw)
    monkeypatch.setattr(orch.git, "run", failing_clean)
    with pytest.raises(RuntimeError, match="in use"):
        gitops.reset(ctx, owner, target)
    monkeypatch.setattr(orch.git, "run", real)
    assert orch.store.workflow(wf_id)["data"]["workspace_tip"]["commit"] == target  # its own reset, not a foreign one
    ctx = _git_ctx(orch, wf_id)
    gitops.reset(ctx, owner, target)  # the next attempt is not blocked by the workflow's own earlier work


def test_a_lock_wait_during_reconciliation_hands_the_workflow_back(orch, monkeypatch):
    wf_id = submit_sample(orch, "shipping")
    lease = orch.store.claim_next_lease("w")

    def busy(*a, **k):
        raise gitops.LockTimeout("the worktree lock is still held by the previous owner")
    monkeypatch.setattr(orch, "_reconcile", busy)
    assert orch.run_workflow(wf_id, lease) == WF.QUEUED
    assert orch.store.workflow(wf_id)["state"] == WF.QUEUED  # retried later, never failed for waiting


def test_a_stopped_worker_can_be_started_again(orch):
    worker = Worker(orch, concurrency=1)
    worker.start()
    assert worker.stop(drain_seconds=10)
    wf_id = submit_sample(orch, "shipping")
    worker.start()
    try:
        deadline = time.monotonic() + 120
        while orch.store.workflow(wf_id)["state"] != WF.AWAITING_APPROVAL and time.monotonic() < deadline:
            time.sleep(0.2)
        assert orch.store.workflow(wf_id)["state"] == WF.AWAITING_APPROVAL
    finally:
        worker.stop(drain_seconds=30)


# ---------------------------------------------------------------- correctness: replies and isolation
def test_a_reply_without_text_content_is_settled_not_left_dispatched(orch):
    wf_id = submit_sample(orch, "shipping")
    lease = orch.store.claim_next_lease("w")
    with FakeOllama([{"content": None, "prompt_eval_count": 3, "eval_count": 2}]) as fake:
        with orch.store.bound(lease):
            res, rec = Recorder(orch.store, wf_id, None, "coding", "coding", attempt=1).chat(
                OllamaClient(base_url=fake.url, timeout=30), MODEL, [{"role": "user", "content": "x"}],
                options={"num_ctx": 64})
    (entry,) = Ledger(orch.store).entries(wf_id)
    assert res.content == "" and entry["status"] == "settled" and entry["input_tokens"] == 3


def test_a_container_never_runs_by_a_mutable_tag(monkeypatch, tmp_path):
    backend = execution.DockerExecutionBackend(image="sandbox:tag", docker="docker")
    monkeypatch.setattr(backend, "image_id", lambda: None)
    with pytest.raises(execution.IsolationUnavailable, match="mutable tag"):
        backend.run_python(["-c", "1"], workdir=tmp_path, ro_dirs={}, timeout=5, should_stop=None)
