"""M2.1 remediation: receipts and effective reviews (M3), redaction and reporting (M4), worker lifecycle (M5).

Synthetic secrets only ("sk-" markers built at runtime); disposable data directories; no provider contact."""
from __future__ import annotations

import io
import json
import sqlite3
import time
import zipfile

import pytest

from systemfactory import cli, evidence, execution, migrations
from systemfactory.orchestrator import Worker
from systemfactory.statemachine import STEP, WF

from ..conftest import run_all, submit_sample

FAKE_KEY = "sk-" + "Z" * 32  # a synthetic marker, never a real credential


def _writer(path):
    return migrations.connect(path) if hasattr(migrations, "connect") else sqlite3.connect(path)


# ---------------------------------------------------------------- M4: one safe projection everywhere
def test_a_secret_in_the_title_never_reaches_cli_detail(orch, capsys):
    wf_id = orch.submit(f"Checkout fails with key {FAKE_KEY}", ">>> 1\n1\n", source="test")
    cli.print_detail(orch, wf_id)
    cli.print_status(orch)
    out = capsys.readouterr().out
    assert FAKE_KEY not in out and "<redacted" in out
    assert FAKE_KEY in orch.store.workflow(wf_id)["issue_title"]  # the stored original stays byte-exact


def test_structured_secret_fields_and_actors_are_redacted_on_write(orch):
    wf_id = submit_sample(orch, "shipping")
    orch.store.log(wf_id, "config loaded", actor=f"human:{FAKE_KEY}", data={"api_key": "plain-value-123",
                                                                             "nested": {"password": "hunter2"}})
    event = orch.store.get_events(wf_id)[-1]
    assert FAKE_KEY not in event["actor"]
    assert event["data"]["api_key"] == "<redacted>" and event["data"]["nested"]["password"] == "<redacted>"


def test_review_errors_are_redacted_and_exports_are_clean(orch):
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    orch.store.add_review(wf_id, 1, {"reviewer": "r", "adapter": "r", "provider": "p", "model": "m",
                                     "simulated": True, "verdict": "error", "error": f"401 for key {FAKE_KEY}"})
    assert FAKE_KEY not in json.dumps(orch.store.get_reviews(wf_id))
    orch.store.log(wf_id, "x", data={"token": "plain-token-value"})
    with zipfile.ZipFile(io.BytesIO(evidence.export_zip(orch, wf_id))) as z:
        text = "".join(z.read(n).decode("utf-8") for n in z.namelist())
    assert FAKE_KEY not in text and "plain-token-value" not in text


# ---------------------------------------------------------------- M3: immutable image, receipts, effective reviews
def test_containers_run_the_pinned_image_id_the_receipt_names(monkeypatch):
    backend = execution.DockerExecutionBackend(image="sandbox:tag", docker="docker")
    monkeypatch.setattr(backend, "available", lambda: (True, "stub"))
    monkeypatch.setitem(execution._IMAGE_IDS, "docker|sandbox:tag", "sha256:" + "a" * 64)
    ref = backend.image_ref()
    monkeypatch.setitem(execution._IMAGE_IDS, "docker|sandbox:tag", "sha256:" + "b" * 64)  # the tag moved
    argv = backend.argv(["-c", "1"], workdir=execution.Path("."), ro_dirs={}, name="n")
    assert ref == "sandbox:tag@sha256:" + "a" * 64 and "sha256:" + "a" * 64 in argv and "sandbox:tag" not in argv


def test_every_probe_execution_has_its_own_receipt(orch):
    wf_id = submit_sample(orch, "bulk")  # the revision re-runs review probes
    run_all(orch)
    probes = [r for r in orch.store.get_test_runs(wf_id) if r["purpose"].startswith("probe:")]
    missing = [(r["step"], k) for r in probes for k in ("backend", "attempt_row", "role", "commit_sha") if not r[k]]
    missing += [(r["step"], "image") for r in probes if r["backend"].startswith("docker") and not r["image"]]
    assert probes and not missing, missing


def test_repeated_review_rows_of_one_reviewer_count_once_at_the_gate(orch):
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    final = orch.store.get_iterations(wf_id)[-1]["n"]
    reviews = orch.store.get_reviews(wf_id, final)
    con = _writer(orch.store.path)
    con.execute("UPDATE reviews SET verdict = 'error', error = 'timeout' WHERE id = ?", (reviews[1]["id"],))
    con.execute("INSERT INTO reviews(workflow_id, iteration, reviewer, adapter, provider, model, simulated, verdict,"
                " summary, findings, input_tokens, output_tokens, cost_usd, seconds, error, created_at, execution,"
                " checks, analysis) SELECT workflow_id, iteration, reviewer, adapter, provider, model, simulated,"
                " verdict, summary, findings, input_tokens, output_tokens, cost_usd, seconds, error, created_at,"
                " execution, checks, analysis FROM reviews WHERE id = ?", (reviews[0]["id"],))
    con.execute("UPDATE steps SET status = ?, attempts = 0 WHERE workflow_id = ? AND name IN ('quality_gate',"
                " 'approval')", (STEP.PENDING, wf_id))
    con.execute("UPDATE workflows SET state = ?, lease_owner = 'gone', lease_expires_at = 1, heartbeat_at = 1"
                " WHERE id = ?", (WF.RUNNING, wf_id))
    con.commit()
    con.close()
    orch.store.recover_stale()
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    gate = wf["data"].get("quality_gate") or {}
    assert wf["state"] != WF.AWAITING_APPROVAL
    assert gate.get("checks", {}).get("independent_reviews", {}).get("passed") is False or wf["state"] == WF.FAILED


# ---------------------------------------------------------------- M5: worker lifecycle
def test_the_worker_survives_store_errors_and_reports_its_health(orch, monkeypatch):
    wf_id = submit_sample(orch, "shipping")
    real = orch.store.claim_next_lease
    failures = {"n": 0}

    def flaky(owner, *a, **k):
        if failures["n"] < 2:
            failures["n"] += 1
            raise sqlite3.OperationalError("database is locked")
        return real(owner, *a, **k)
    monkeypatch.setattr(orch.store, "claim_next_lease", flaky)
    worker = Worker(orch, concurrency=1)
    worker.start()
    try:
        deadline = time.monotonic() + 120
        while orch.store.workflow(wf_id)["state"] != WF.AWAITING_APPROVAL and time.monotonic() < deadline:
            time.sleep(0.2)
        health = worker.health()
        assert orch.store.workflow(wf_id)["state"] == WF.AWAITING_APPROVAL
        assert health["thread_alive"] and health["running"] and "database is locked" in health["last_error"]
    finally:
        assert worker.stop(drain_seconds=30)
    assert not worker.health()["thread_alive"]


@pytest.mark.parametrize("start_worker", [False])
def test_the_api_reports_observed_worker_health(settings, start_worker):
    from fastapi.testclient import TestClient

    from systemfactory.api import create_app
    client = TestClient(create_app(settings, start_worker=start_worker), base_url="http://127.0.0.1:8765")
    worker = client.get("/api/health").json()["worker"]
    assert worker["requested"] is False and worker["thread_alive"] is False and worker["running"] is False
