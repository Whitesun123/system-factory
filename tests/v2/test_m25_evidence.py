"""M2.5: versioned exports from the store alone, the gated diff without worktree or provider, per-check backend and
image, recorded provider identity, and secret redaction across API, logs, CLI and exports."""
from __future__ import annotations

import io
import json
import shutil
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from systemfactory import artifact, cli, evidence
from systemfactory.api import create_app
from systemfactory.execution import DockerExecutionBackend
from systemfactory.llm import OllamaClient, ProviderError, Recorder
from systemfactory.oracle import run_oracle
from systemfactory.statemachine import WF

from ..conftest import needs_docker, run_all, submit_sample
from .fake_ollama import DIGEST, MODEL, FakeOllama

SECRET = "sk-ant-api03-" + "Q" * 40
BASE = "http://127.0.0.1:8765"


@pytest.fixture
def no_provider(monkeypatch):
    """Exports must never contact a model provider."""
    def refuse(*args, **kwargs):
        raise AssertionError("an export contacted the model provider")
    monkeypatch.setattr(OllamaClient, "status", refuse)
    monkeypatch.setattr(OllamaClient, "chat", refuse)
    monkeypatch.setattr(OllamaClient, "model_info", refuse)


def _approved(orch) -> int:
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    art = orch.store.workflow(wf_id)["data"]["artifact"]
    orch.approve(wf_id, "dana", artifact_sha256=art["sha256"])
    return wf_id


def test_export_is_versioned_and_carries_the_decision(orch, no_provider):
    wf_id = _approved(orch)
    docs = evidence.collect(orch, wf_id)
    manifest = docs["run-manifest.json"]
    assert manifest["export_format"] == evidence.EXPORT_FORMAT == {"name": "system-factory-evidence", "version": 3}
    art = orch.store.workflow(wf_id)["data"]["artifact"]
    assert manifest["artifact"]["sha256"] == art["sha256"] and manifest["patch_source"].startswith("frozen artifact")
    (decision,) = manifest["decisions"]
    assert decision["artifact_sha256"] == art["sha256"] and decision["decision"] == "approved"
    approval = docs["quality-gate.json"]["approvals"][0]  # inspection beside the digested record (H10)
    assert approval["inspection"] == [] and "inspection" not in approval["artifact"]
    assert approval["artifact_digest_verified"] and manifest["artifact_digest_verified"]
    assert manifest["environment"]["provider"]["contacted_at_export"] is False
    assert docs["ledger.json"] == [] and manifest["accounting"]["committed_tokens"] == 0


def test_gated_diff_survives_a_removed_worktree(orch, no_provider):
    wf_id = _approved(orch)
    wf = orch.store.workflow(wf_id)
    gated = evidence.collect(orch, wf_id)["patch.diff"]
    shutil.rmtree(wf["worktree"])
    after = evidence.collect(orch, wf_id)["patch.diff"]
    assert after == gated and artifact.sha256_text(after) == wf["data"]["artifact"]["diff_sha256"]
    assert "shopcart/cart.py" in after


def test_pre_m2_workflow_still_exports(orch, no_provider):
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    orch.store.update_workflow(wf_id, data={k: v for k, v in wf["data"].items() if k != "artifact"})
    docs = evidence.collect(orch, wf_id)
    assert docs["run-manifest.json"]["artifact"] is None and docs["patch.diff"]
    assert docs["run-manifest.json"]["patch_source"] == "worktree at export time (not a reviewed artifact)"


def test_local_checks_record_their_backend_and_no_image(orch):
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    runs = orch.store.get_test_runs(wf_id)
    assert runs and {(r["backend"], r["image"]) for r in runs} == {("local (process)", None)}


@needs_docker
def test_container_checks_record_the_exact_image(orch):
    wf_id = submit_sample(orch, "shipping", options={"execution": "docker", "require_isolation": True})
    run_all(orch)
    assert orch.store.workflow(wf_id)["state"] == WF.AWAITING_APPROVAL
    images = {r["image"] for r in orch.store.get_test_runs(wf_id)}
    (image,) = images
    assert image.startswith("systemfactory-sandbox:") and "@sha256:" in image
    manifest = evidence.collect(orch, wf_id)["run-manifest.json"]
    assert manifest["execution_backends"] == [f"docker (container) [{image}]"]


@needs_docker
def test_oracle_result_names_the_image(worktree):
    (worktree / "m.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    res = run_oracle("from m import f\nassert f() == 1\n", worktree, DockerExecutionBackend(), require_container=True)
    assert res.passed is True and res.image and "@sha256:" in res.image


def test_provider_identity_is_what_the_calls_recorded(orch):
    wf_id = submit_sample(orch, "shipping")
    with FakeOllama([{"content": '{"action": "list_files"}', "prompt_eval_count": 10, "eval_count": 2}]) as fake:
        Recorder(orch.store, wf_id, None, "coding", "coding", attempt=1).chat(
            OllamaClient(base_url=fake.url, timeout=30), MODEL, [{"role": "user", "content": "x"}])
        url = fake.url
    (model,) = evidence.collect(orch, wf_id)["run-manifest.json"]["models"].values()  # keyed by provider+endpoint
    assert model["model"] == MODEL
    assert model["served_models"] == [MODEL] and model["digests"] == [DIGEST] and model["base_urls"] == [url]
    assert model["unreported_calls"] == 0 and model["input_tokens"] == 10


def test_secrets_are_redacted_in_api_logs_cli_and_exports(settings, orch, capsys):
    wf_id = orch.submit("Leaked key", f"The config has {SECRET} in it", source="sample:shipping")
    with FakeOllama([{"status": 500, "content": f"bad key {SECRET}"},
                     {"content": f'{{"action": "read_file", "path": "{SECRET}"}}', "prompt_eval_count": 1,
                      "eval_count": 1}]) as fake:
        rec = Recorder(orch.store, wf_id, None, "coding", "coding", attempt=1)
        client = OllamaClient(base_url=fake.url, timeout=30)
        with pytest.raises(ProviderError) as err:
            rec.chat(client, MODEL, [{"role": "user", "content": SECRET}])
        rec.chat(client, MODEL, [{"role": "user", "content": SECRET}])
    orch.store.log(wf_id, f"provider said: {err.value}", level="error", data={"error": str(err.value)})
    orch.store.update_workflow(wf_id, error=f"failed with {SECRET}")
    assert SECRET in str(err.value)  # the raw exception carried it; nothing persisted or served may

    api = TestClient(create_app(settings, start_worker=False), base_url=BASE)
    served = api.get(f"/api/workflows/{wf_id}").text + api.get("/api/workflows").text
    for call in orch.store.get_llm_calls(wf_id):
        served += api.get(f"/api/llm_calls/{call['id']}").text
    exported = zipfile.ZipFile(io.BytesIO(api.get(f"/api/workflows/{wf_id}/export").content))
    served += "".join(exported.read(n).decode("utf-8") for n in exported.namelist())
    events = json.dumps(orch.store.get_events(wf_id)) + json.dumps(orch.store.get_llm_calls(wf_id, with_text=True))
    cli.print_detail(orch, wf_id)
    shown = capsys.readouterr().out
    for text in (served, events, shown):
        assert SECRET not in text and "QQQQQQQQQQ" not in text
    assert "<redacted:anthropic-key>" in served and "<redacted:anthropic-key>" in shown


def test_exported_files_rewrite_local_paths(orch, tmp_path, no_provider):
    wf_id = _approved(orch)
    out = evidence.export(orch, wf_id, tmp_path / "ev")
    text = "".join(p.read_text(encoding="utf-8") for p in Path(out).iterdir())
    for variant in evidence._path_variants(orch.settings.data_dir):
        assert variant.lower() not in text.lower()
    assert json.loads((Path(out) / "run-manifest.json").read_text(encoding="utf-8"))["export_format"]["version"] == 3
