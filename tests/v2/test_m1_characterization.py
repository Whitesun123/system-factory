"""M1.1 characterization of v1 effective runtime and isolation behaviour, captured before M1.2 changed it.

Each test pins what the v1 entry points (CLI, HTTP API, direct Python) actually did at baseline 458d50b.
Behaviour that M1.2 intentionally changes is recorded in PROGRESS.md with the pre-change observation; the
assertions here were flipped to the new behaviour in the same change and say so in their names.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from systemfactory import cli, reviewers
from systemfactory.api import create_app
from systemfactory.config import Settings
from systemfactory.demo import SAMPLES
from systemfactory.statemachine import WF

from ..conftest import run_all, submit_sample

DEAD = "http://127.0.0.1:9"


def _cli(monkeypatch, settings: Settings, *argv: str) -> None:
    monkeypatch.setenv("SF_DATA_DIR", str(settings.data_dir))
    cli.main(list(argv))


def test_python_sample_defaults_to_simulation_on_trusted_local_backend(orch):
    wf_id = submit_sample(orch, "shipping")
    opts = orch.store.workflow(wf_id)["options"]
    assert opts["runtime"] == "simulated"
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.AWAITING_APPROVAL
    backends = {t["backend"] for t in orch.store.get_test_runs(wf_id)}
    assert backends == {"local (process)"}  # built-in fixture: host execution is the documented trusted path
    assert {r["simulated"] for r in orch.store.get_reviews(wf_id)} == {True}


def test_cli_submit_records_ablation_options(settings, orch, monkeypatch, capsys):
    _cli(monkeypatch, settings, "submit", "--sample", "bulk", "--coder", "simulated-stubborn", "--no-coder-feedback")
    wf = orch.store.list_workflows()[0]
    opts = orch.store.workflow(wf["id"])["options"]
    assert opts["coder"] == "simulated-stubborn" and opts["coder_feedback"] is False
    assert opts["runtime"] == "simulated"
    assert "submitted workflow" in capsys.readouterr().out


def test_api_sample_and_issue_options(settings):
    app = create_app(settings, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        s = client.post("/api/samples/bulk", json={"coder": "simulated-stubborn", "coder_feedback": False})
        assert s.status_code == 201
        i = client.post("/api/issues", json={"title": "Totals wrong", "body": "x"})
        assert i.status_code == 201
        store = app.state.orch.store
        sample_opts = store.workflow(s.json()["workflow_id"])["options"]
        issue_opts = store.workflow(i.json()["workflow_id"])["options"]
    assert sample_opts["coder"] == "simulated-stubborn" and sample_opts["coder_feedback"] is False
    assert issue_opts["runtime"] == "simulated"


def test_simulated_reviewer_top_up_replaces_an_unavailable_reviewer():
    # v1: resolve() tops up with simulations whenever allowed. M1.2 keeps this only for all-simulated panels.
    chosen, notes = reviewers.resolve(["ollama-a", "ollama-b"], 2, {"ollama_url": DEAD}, allow_simulated=True)
    assert [r.name for r in chosen] == ["simulated-spec", "simulated-diff"]
    assert any("substituted simulated reviewer" in n for n in notes)


def test_duplicate_reviewer_names_resolve_to_two_instances():
    chosen, _ = reviewers.resolve(["simulated-spec", "simulated-spec"], 2, {}, allow_simulated=True)
    assert [r.name for r in chosen] == ["simulated-spec", "simulated-spec"]


def test_builtin_sample_bodies_are_stable_fixtures():
    # The trusted-fixture exception keys on these exact bodies; a change here changes what runs on the host.
    assert {"shipping", "pagination", "bulk", "checkout", "not_reproducible", "feature", "support"} <= set(SAMPLES)


# ---- behaviour M1.2 changed. Each docstring records the baseline observation (verified green on 458d50b + tests).
def test_m12_unknown_coder_is_rejected_before_work_is_created(orch):
    """Baseline: coder 'gpt-9' was accepted and silently ran the simulated repair to awaiting_approval."""
    with pytest.raises(ValueError, match="unknown coder 'gpt-9'"):
        submit_sample(orch, "shipping", options={"coder": "gpt-9"})
    assert orch.store.list_workflows() == []


def test_m12_simulated_runtime_cannot_dispatch_the_real_coder(orch):
    """Baseline: runtime stayed 'simulated' while coding made real-local Ollama calls."""
    with pytest.raises(ValueError, match="performs real inference but the runtime is simulated"):
        submit_sample(orch, "shipping", options={"coder": "ollama", "ollama_url": DEAD})
    assert orch.store.list_workflows() == []


def test_m12_real_runtime_refuses_local_execution_override(orch):
    """Baseline: runtime=ollama accepted execution=local, require_isolation=False and simulated top-up."""
    with pytest.raises(ValueError, match="top-up is only permitted"):
        submit_sample(orch, "bulk", runtime="ollama", options={"allow_simulated_reviewers": True})
    with pytest.raises(ValueError, match="untrusted execution requires the docker backend"):
        submit_sample(orch, "bulk", runtime="ollama", options={"execution": "local", "require_isolation": False})
    assert orch.store.list_workflows() == []


def test_m12_custom_issue_requires_isolation_and_blocks_before_python_runs(orch, monkeypatch):
    """Baseline: a non-sample issue example executed on the host ('local (process)')."""
    from systemfactory import execution
    monkeypatch.setattr(execution.DockerExecutionBackend, "available", lambda self: (False, "daemon not running"))
    ran = []
    monkeypatch.setattr(execution.LocalExecutionBackend, "run_python", lambda self, *a, **k: ran.append(a))
    body = SAMPLES["shipping"]["body"].replace("customers complain", "a customer reported it")
    wf_id = orch.submit("Shipping at $50", body, source="cli")
    opts = orch.store.workflow(wf_id)["options"]
    assert opts["execution"] == "docker" and opts["require_isolation"] is True
    assert opts["policy"]["trust"] == "untrusted"
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.BLOCKED and "container isolation required but unavailable" in wf["error"]
    assert ran == [] and orch.store.get_test_runs(wf_id) == []


def test_m12_cli_reports_policy_errors_without_a_traceback(settings, orch, monkeypatch):
    with pytest.raises(SystemExit, match="not submitted: unknown reviewer adapter 'nope'"):
        _cli(monkeypatch, settings, "submit", "--sample", "shipping", "--reviewers", "simulated-spec,nope")
    assert orch.store.list_workflows() == []


def test_m12_api_returns_400_for_policy_errors(settings, monkeypatch):
    monkeypatch.setattr(Settings, "runtime_options", lambda self, rt: {"runtime": rt, "coder": "gpt-9"})
    app = create_app(settings, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        r = client.post("/api/samples/shipping", json={})
    assert r.status_code == 400 and "unknown coder" in r.json()["detail"]
