"""Evaluation runs: storage, figures, comparison, rescoring and the commands. Models are scripted or simulated."""
from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from systemfactory import cli
from systemfactory.api import create_app
from systemfactory.v2.contracts import Usage
from systemfactory.v2.evaluation import identity, render, report, rescore, reviews, runs, suite, tasks
from systemfactory.v2.evaluation.ports import Result, Trial
from systemfactory.v2.evaluation.runs import Planned, RunError
from systemfactory.v2.resources.ports import Snapshot

from ..conftest import needs_docker
from .fake_ollama import FakeOllama
from .m3 import loaded

HELD = suite.load("held-out")
CASES = {c.id: c for c in HELD.cases}
PAID = Usage(input_tokens=100, output_tokens=50, cost_microusd=0, rate_version="local:no-charge", load_seconds=0.5, decode_seconds=2.0)


def a_run(data, decisions, *, subject="panel", execution="real-local", identity_=None, planned=None, finish=True, repetitions=1):
    """A recorded run with the given decisions: {(case, repetition): decision, 'error', 'skipped'}."""
    planned = planned or [Planned(c, subject, r) for c, r in decisions]
    chosen = HELD.pick([p.case_id for p in planned])
    run = runs.create(data, kind="reviews", label="", execution=execution, simulated=[subject] if execution == "simulated" else [], suite=reviews.record(HELD, chosen),
                      identity={"targets": "m1", "sandbox": {"backend": "docker", "image": "i"}, **(identity_ or {})},
                      subjects=[subject], repetitions=repetitions, planned=planned, order="x")
    for (case, r), verified in decisions.items():
        status = verified if verified in ("error", "skipped") else "completed"
        ref = None if status == "skipped" else run.receipt(f"{case}.{r}", {"decision": {"inspected": 1}, "answer": {"calls": [{"queue_seconds": 0.25}]}})
        trial = Trial(run.id, case, CASES[case].sha256, "c", subject, None, r)
        run.append(Result(trial, execution, status, None, None if status == "skipped" else verified if status == "error" else "approve",
                          None if status == "skipped" else verified, not CASES[case].expected_blocking,
                          PAID if status == "completed" else Usage(), 3.0 if status == "completed" else None, ref))
    if finish:
        run.finish()
    return runs.read(data, run.id)


# ---- storage
def test_a_finished_run_takes_no_more_results_and_shows_later_edits(tmp_path):
    run = a_run(tmp_path, {("leap-correct", 1): "approve"})
    opened = runs.Run(run.path, run.manifest)
    result = Result(Trial(run.id, "leap-correct", "x", "c", "panel", None, 1), "simulated", "skipped", None, None, None, None, Usage(), None, None)
    with pytest.raises(RunError, match="finished"):
        opened.append(result)
    with pytest.raises(RunError, match="another run"):
        opened.append(replace(result, trial=replace(result.trial, run_id="other")))
    assert run.problems == []
    receipt = next((run.path / "receipts").iterdir())
    receipt.write_text("{}", encoding="utf-8")
    assert runs.read(tmp_path, run.id).problems == ["the receipts were changed after the run finished"]
    with open(run.path / "trials.jsonl", "a", encoding="utf-8") as f:
        f.write('{"cut')
    assert runs.read(tmp_path, run.id).problems == ["result line 2 cannot be read", "the results were changed after the run finished"]


def test_receipts_are_written_once_and_withhold_secrets(tmp_path):
    run = a_run(tmp_path, {("leap-correct", 1): "approve"}, finish=False)
    opened = runs.Run(run.path, run.manifest)
    assert "redacted" not in run.receipt("receipts/leap-correct.1.json")
    ref = opened.receipt("a/../b", {"text": "key sk-ant-abcdefghijklmnop"})
    assert run.receipt(ref)["redacted"] is True, "a changed record says so"
    assert ref == "receipts/a_.._b.json" and "abcdefgh" not in (run.path / ref).read_text(encoding="utf-8")
    with pytest.raises(FileExistsError):
        opened.receipt("a/../b", {})
    assert run.receipt("receipts/../run.json") == {} and run.receipt(None) == {}


def test_the_plan_is_sealed_too(tmp_path):
    run = a_run(tmp_path, {("leap-correct", 1): "approve"}, execution="simulated")
    file = run.path / "run.json"
    file.write_text(file.read_text(encoding="utf-8").replace('"simulated"', '"real-local"', 1), encoding="utf-8")
    assert runs.read(tmp_path, run.id).problems == ["the plan was changed after the run finished"]


def test_no_text_can_break_a_result_line_or_carry_a_secret(tmp_path):
    run = a_run(tmp_path, {("leap-correct", 1): "approve"}, finish=False)
    opened = runs.Run(run.path, run.manifest)
    text = "a\u2028b\u2029c\x85d\ud800 sk-ant-abcdefghijklmnop"
    opened.append(Result(Trial(run.id, "leap-defect", CASES["leap-defect"].sha256, "c", "panel", None, 1), "real-local", "error", text,
                         "error", "error", None, Usage(), None, opened.receipt("x", {"text": text})))
    stored = runs.read(tmp_path, run.id)
    assert len(stored.results) == 2 and stored.problems == ["the run did not finish"]
    assert stored.results[1]["reason"].startswith("a\u2028b") and "abcdefgh" not in stored.results[1]["reason"]


DAMAGE = {
    "empty end": ("finished.json", ""), "end without digests": ("finished.json", "{}"), "plan is a list": ("run.json", "[]"),
    "plan is incomplete": ("run.json", '{"format": 1}'), "no plan": ("run.json", None), "no results": ("trials.jsonl", None)}


@pytest.mark.parametrize("name", DAMAGE)
def test_one_damaged_run_hides_no_other(name, settings, monkeypatch, capsys):
    good, bad = (a_run(settings.data_dir, {("leap-defect", 1): "block"}) for _ in range(2))
    file, content = DAMAGE[name]
    (bad.path / file).unlink() if content is None else (bad.path / file).write_text(content, encoding="utf-8")
    with TestClient(create_app(settings, start_worker=False), base_url="http://127.0.0.1:8765") as http:
        assert {x["run_id"]: x["readable"] for x in http.get("/api/v2/evaluations").json()} == {good.id: True, bad.id: False}
        assert http.get(f"/api/v2/evaluations/{bad.id}").status_code == 404
        assert http.get("/api/v2/evaluations/compare", params={"before": good.id, "after": bad.id}).status_code == 422
    assert command(monkeypatch, settings.data_dir, "list") == 0
    out = capsys.readouterr().out
    assert good.id in out and bad.id in out
    assert command(monkeypatch, settings.data_dir, "report", bad.id) == 2


def test_a_lost_receipt_or_an_empty_line_is_an_error_not_a_crash(tmp_path):
    run = a_run(tmp_path, {("leap-defect", 1): "block"})
    next((run.path / "receipts").iterdir()).unlink()
    with pytest.raises(RunError, match="damaged"):
        report.summarize(runs.read(tmp_path, run.id))
    with open(run.path / "trials.jsonl", "a", encoding="utf-8") as f:
        f.write("{}\n")
    assert "result line 2 cannot be read" in runs.read(tmp_path, run.id).problems


@pytest.mark.parametrize("ident", ["../x", "", "20261224-000000-abcdef"])
def test_unknown_runs_are_refused(tmp_path, ident):
    with pytest.raises(RunError):
        runs.read(tmp_path, ident)


# ---- figures
def test_every_figure_has_its_denominator_and_nothing_unknown_becomes_zero(tmp_path):
    plan = [Planned(c, "panel", 1) for c in ("leap-correct", "leap-defect", "split-defect", "split-correct", "flag-defect", "flag-correct")]
    run = a_run(tmp_path, {("leap-correct", 1): "approve", ("leap-defect", 1): "approve", ("split-defect", 1): "escalate",
                           ("split-correct", 1): "error", ("flag-defect", 1): "skipped"}, planned=plan, finish=False)
    s = report.summarize(run)
    [x] = s["subjects"]
    assert x["counts"] == {"planned": 6, "attempted": 4, "completed": 3, "failed": 1, "skipped": 1, "not_attempted": 1, "escalated": 1}
    assert x["verified"]["false_approvals"] == {"count": 1, "of": 2, "rate": 0.5}
    assert x["verified"]["correct_approvals"] == {"count": 1, "of": 1, "rate": 1.0} and x["verified"]["defects_caught"]["count"] == 0
    assert [f["case"] for f in s["false_approvals"]] == ["leap-defect"] and s["problems"] == ["the run did not finish"]
    assert x["latency"]["total"] == {"median": 3.0, "p95": 3.0, "of": 3} and x["latency"]["queue"]["median"] == 0.25
    assert x["decode_tokens_per_second"] == {"value": 25.0, "of": 3} and x["tokens"]["output"] == 150
    assert s["memory"]["peak_vram_mib"] is None
    text = render.summary(s)
    assert "Peak GPU memory: not recorded" in text and "- leap-defect (boundary condition), repetition 1: panel" in text


def test_an_unreported_part_makes_a_sum_unknown():
    call = {"input_tokens": 1, "output_tokens": 2, "load_seconds": 0.0, "eval_seconds": 1.0, "execution": "real-local", "sent": True}
    assert reviews.usage({"calls": [call, call]}).output_tokens == 4
    got = reviews.usage({"calls": [call, {**call, "output_tokens": None}]})
    assert got.output_tokens is None and got.input_tokens == 2 and got.cost_microusd == 0
    assert reviews.usage({"calls": []}) == Usage() and reviews.usage({"calls": [{**call, "execution": "real-cloud"}]}).cost_microusd is None


def test_the_spread_is_a_reported_value():
    assert report._spread([None, None]) is None
    assert report._spread([*range(1, 21), None]) == {"median": 10, "p95": 19, "of": 20}


def test_a_run_of_another_suite_version_is_not_read_against_the_present_labels(tmp_path):
    run = a_run(tmp_path, {("leap-correct", 1): "approve"})
    run.manifest["suite"]["sha256"] = "0" * 64
    with pytest.raises(RunError, match="not the present one"):
        report.summarize(run)


# ---- comparison
def test_only_trials_that_both_completed_are_compared(tmp_path):
    a = a_run(tmp_path, {("leap-defect", 1): "block", ("leap-correct", 1): "approve", ("split-defect", 1): "error"})
    b = a_run(tmp_path, {("leap-defect", 1): "approve", ("leap-correct", 1): "block", ("flag-defect", 1): "approve", ("split-defect", 1): "block"},
              identity_={"targets": "m2"})
    c = report.compare(a, b)
    assert (c["shared"], c["varied"]) == (2, ["targets"])
    assert c["results"]["after"]["false_approvals"] == {"count": 1, "of": 1, "rate": 1.0}, "flag-defect is not shared"
    assert [(x["case"], x["kind"]) for x in c["changes"]] == [("leap-correct", "correct change no longer approved"), ("leap-defect", "new false approval")]
    assert c["against"][0] == "1 new false approval(s) need an explanation, one by one: leap-defect"
    assert any("only 2 shared cases" in x for x in c["against"]) and any("not repeated" in x for x in c["against"])
    assert {x["case"]: x["reason"] for x in report.compare(b, a)["lost"]} == {"split-defect": None, "flag-defect": "not attempted"}
    assert any("1 false approval(s) in trials that the first run did not complete: flag-defect" in x for x in c["against"])
    assert any(x.startswith("before: 1 of 3") for x in c["against"])
    assert "leap-defect, repetition 1: block became approve (new false approval)" in render.comparison(c)


def test_disjoint_runs_give_no_result(tmp_path):
    c = report.compare(a_run(tmp_path, {("leap-defect", 1): "block"}), a_run(tmp_path, {("flag-defect", 1): "block"}))
    assert c["shared"] == 0 and c["results"] is None and any("share no completed trial" in x for x in c["against"])


def test_a_clean_comparison_still_leaves_the_decision_to_a_person(tmp_path):
    every = {(c, r): "block" if CASES[c].expected_blocking else "approve" for c in CASES for r in (1, 2)}
    c = report.compare(a_run(tmp_path, every, repetitions=2), a_run(tmp_path, every, repetitions=2, identity_={"targets": "m2"}))
    assert (c["shared"], c["shared_cases"], c["changes"], c["against"]) == (40, 20, [], [])
    assert "a person's decision" in render.comparison(c)
    two = report.compare(a_run(tmp_path, every, repetitions=2), a_run(tmp_path, every, repetitions=2, identity_={"targets": "m2", "prompts": "p"}))
    assert two["against"] == ["more than one thing differs (targets, prompts), so a difference has no single cause"]


def test_a_failed_workflow_counts_as_not_solved():
    row = {"workflow": True, "defect": False, "status": "completed", "verified": "approve", "oracle_passed": True}
    wrong, failed = {**row, "oracle_passed": False, "defect": True}, {**row, "status": "error", "verified": "error", "oracle_passed": False}
    got = report._workflows([row, wrong, failed])
    assert [got[k]["count"] for k in got] == [1, 1, 1] and [got[k]["of"] for k in got] == [3, 2, 3]
    assert [report._change(row, wrong), report._change(row, failed), report._change(failed, row)] == ["new false approval", "no longer solved", "now solved"]


def test_a_changed_model_behind_the_same_name_is_noticed(tmp_path):
    a, b = (a_run(tmp_path, {("leap-defect", 1): "block"}, finish=False) for _ in range(2))
    for run, digest in ((a, "1"), (b, "2")):
        file = next((run.path / "receipts").iterdir())
        file.write_text(json.dumps({"answer": {"calls": [{"model": "m", "model_digest": digest, "queue_seconds": 0}]}}), encoding="utf-8")
    assert report.compare(a, b)["varied"] == ["the models that answered"] and report.compare(a, a)["varied"] == []


def test_a_subject_must_exist_in_both_runs(tmp_path):
    run = a_run(tmp_path, {("leap-defect", 1): "block"})
    with pytest.raises(RunError, match="has no 'coder'"):
        report.compare(run, run, "coder")


# ---- running and rescoring
def test_simulated_reviews_are_labelled_and_can_be_scored_again(tmp_path):
    ids = ["cancel-correct", "cancel-defect"]
    run = reviews.run_reviews(tmp_path, HELD, cases=ids, repetitions=2, backend="local")
    stored = runs.read(tmp_path, run.id)
    assert stored.problems == [] and len(stored.results) == 12 and {r["execution"] for r in stored.results} == {"simulated"}
    s = report.summarize(stored)
    assert all(x["cost"]["rates"] in (["simulated:no-call"], []) for x in s["subjects"])
    again, changed = rescore.rescore(tmp_path, run.id, backend="local")
    replayed = runs.read(tmp_path, again.id)
    assert changed == [] and replayed.manifest["source"] == run.id and replayed.finished["compared"] == 12
    assert {r["execution"] for r in replayed.results} == {"replay"}
    assert any("simulated run says nothing" in x for x in report.compare(replayed, replayed)["against"]), "a replay stays simulated"
    assert "12 compared, 0 different." in render.summary(report.summarize(replayed))


def test_scoring_an_interrupted_run_again_keeps_its_plan_and_its_problem(tmp_path):
    run = reviews.run_reviews(tmp_path, HELD, cases=["cancel-defect"], repetitions=2, backend="local")
    lines = (run.path / "trials.jsonl").read_text(encoding="utf-8").splitlines(keepends=True)
    (run.path / "trials.jsonl").write_text(next(x for x in lines if '"simulated-spec"' in x and '"repetition": 1' in x), encoding="utf-8")
    (run.path / "finished.json").unlink()
    again, _ = rescore.rescore(tmp_path, run.id, backend="local")
    s = report.summarize(runs.read(tmp_path, again.id))
    assert s["problems"] == [f"its source {run.id}: the run did not finish"]
    assert [(x["subject"], x["counts"]["planned"], x["counts"]["skipped"]) for x in s["subjects"]] == [
        ("simulated-spec", 2, 1), ("simulated-diff", 2, 2), ("panel", 2, 2)]


def test_an_answer_with_a_withheld_text_is_not_scored_again(tmp_path):
    run = reviews.run_reviews(tmp_path, HELD, cases=["cancel-defect"], backend="local")
    file = run.path / "receipts" / "cancel-defect.simulated-spec.1.json"
    file.write_text(json.dumps({**json.loads(file.read_text(encoding="utf-8")), "redacted": True}), encoding="utf-8")
    (run.path / "finished.json").unlink()
    again, _ = rescore.rescore(tmp_path, run.id, backend="local")
    s = report.summarize(runs.read(tmp_path, again.id))
    assert [x["counts"]["skipped"] for x in s["subjects"]] == [1, 0, 1] and "looked like a secret" in " ".join(s["problems"])


def test_a_decision_that_comes_out_different_is_listed(tmp_path):
    run = a_run(tmp_path, {("leap-defect", 1): "block"})
    assert rescore.differences({("leap-defect", "panel", 1): ("approve", "approve"), ("flag-defect", "panel", 1): ("approve", "block")}, run) == [
        {"case": "flag-defect", "subject": "panel", "repetition": 1, "before": ["approve", "block"], "now": [None, None]},
        {"case": "leap-defect", "subject": "panel", "repetition": 1, "before": ["approve", "approve"], "now": ["approve", "block"]}]


def test_edited_answers_and_other_cases_are_not_scored_again(tmp_path):
    run = reviews.run_reviews(tmp_path, HELD, cases=["leap-defect"], backend="local")
    manifest = json.loads((run.path / "run.json").read_text(encoding="utf-8"))
    (run.path / "run.json").write_text(json.dumps({**manifest, "suite": {**manifest["suite"], "cases": {"leap-defect": "0"}}}), encoding="utf-8")
    with pytest.raises(RunError, match="plan was changed"):
        rescore.rescore(tmp_path, run.id, backend="local")
    (run.path / "finished.json").unlink()
    with pytest.raises(RunError, match="these cases changed"):
        rescore.rescore(tmp_path, run.id, backend="local")
    run = reviews.run_reviews(tmp_path, HELD, cases=["leap-defect"], backend="local")
    next((run.path / "receipts").iterdir()).write_text("{}", encoding="utf-8")
    with pytest.raises(RunError, match="cannot be used"):
        rescore.rescore(tmp_path, run.id, backend="local")


def test_a_recorded_answer_of_another_case_version_is_refused(monkeypatch):
    monkeypatch.setattr(rescore, "_v1_key", lambda content, rec: "other")
    with pytest.raises(RunError, match="another version of the case"):
        rescore._version_1(["bulk-partial"], "local")


def test_real_models_and_cloud_providers_need_permission(tmp_path):
    with pytest.raises(reviews.NotAllowed, match="--real"):
        reviews.run_reviews(tmp_path, HELD, config=loaded())
    with pytest.raises(reviews.NotAllowed, match="--real"):
        tasks.run_tasks(tmp_path, suite.load("tasks"), config=loaded())
    with pytest.raises(reviews.NotAllowed, match="is a simulation"):
        reviews.check_allowed(loaded().model_copy(update={"mode": "simulated"}), True)
    with pytest.raises(ValueError, match="above 0"):
        reviews.run_reviews(tmp_path, HELD, budget_minutes=0)
    cloudy = loaded()
    object.__setattr__(cloudy.providers[0], "locality", "cloud")
    with pytest.raises(reviews.NotAllowed, match="cloud"):
        reviews.check_allowed(cloudy, True)
    assert runs.ids(tmp_path) == []


def test_host_settings_cannot_turn_a_simulated_run_into_a_real_one(tmp_path, monkeypatch):
    """SF_REVIEWERS names real models: the run must still use the simulated agents, or not start."""
    monkeypatch.setenv("SF_REVIEWERS", "ollama-a,ollama-b")
    monkeypatch.setattr(tasks, "resolve_backend", lambda *a, **k: type("B", (), {"name": "docker", "image_ref": lambda self: "i"})())
    seen = []
    monkeypatch.setattr(tasks, "_work", lambda settings, workers, orch, waiting, score: seen.extend(
        orch.store.workflow(i)["options"] for i in waiting))
    tasks.run_tasks(tmp_path, suite.load("tasks"), cases=["pagination"])
    assert seen[0]["policy"]["mode"] == "simulated" and seen[0]["reviewers"] == ["simulated-spec", "simulated-diff"]
    with pytest.raises(reviews.NotAllowed, match="nothing was started"):
        tasks._check_policy({**seen[0], "policy": {"mode": "mixed"}}, simulated=True)


@pytest.mark.parametrize("state,last,expected", [
    ("awaiting_approval", "pass", "approve"), ("blocked", "exhausted", "escalate"), ("blocked", "stalled", "escalate"),
    ("blocked", None, None), ("blocked", "revise", None), ("failed", "exhausted", None)])
def test_a_workflow_that_something_else_stopped_failed(state, last, expected):
    assert tasks._outcome(state, [{"decision": last}] if last else []) == expected


def test_a_failed_decision_costs_one_trial(tmp_path, monkeypatch):
    def broken(*_):
        raise RuntimeError("the sandbox stopped")
    monkeypatch.setattr(reviews, "decide", broken)
    run = reviews.run_reviews(tmp_path, HELD, cases=["leap-defect"], backend="local")
    stored = runs.read(tmp_path, run.id)
    assert stored.finished and [r["status"] for r in stored.results] == ["error"] * 3
    assert "the sandbox stopped" in stored.results[0]["reason"]


def reply(verdict, call="is_leap(1900)", expected="False"):
    return {"content": json.dumps({"analysis": "x", "verdict": verdict, "summary": "s", "findings": [], "checks": [
        {"function": "is_leap", "call": call, "expected": expected, "rule": "Every fourth century is one after all."}]}),
        "prompt_eval_count": 900, "eval_count": 40}


@needs_docker
def test_a_configured_run_records_identity_usage_and_failures(tmp_path):
    """Scripted server: it shows the plumbing, not a model."""
    replies = [reply("approve"), reply("approve", "is_leap(2000)", "True"), reply("approve"), {"status": 500, "content": "broken"}]
    with FakeOllama(replies) as fake:
        run = reviews.run_reviews(tmp_path, HELD, config=loaded(fake.url), real=True, cases=["leap-correct", "leap-defect"])
        asked = len(fake.chat_requests)
        prompts = json.dumps(fake.chat_requests)
    stored = runs.read(tmp_path, run.id)
    by = {(r["trial"]["subject"], r["trial"]["case_id"]): r for r in stored.results}
    assert asked == 4 and "expected_blocking" not in prompts and "leap-defect" not in prompts and CASES["leap-defect"].oracle not in prompts
    first = by["reviewer-a", "leap-correct"]
    assert first["trial"]["target"]["model_id"] == "fixture-model:1b" and first["usage"]["output_tokens"] == 40 and first["execution"] == "real-local"
    assert by["reviewer-a", "leap-defect"]["raw"] == "approve" and by["reviewer-a", "leap-defect"]["verified"] != "approve", "its own check shows the defect"
    assert by["reviewer-b", "leap-defect"]["status"] == "error" and by["panel", "leap-defect"]["verified"] == "error"
    assert set(stored.manifest["identity"]) == {"configuration", "profile", "targets", "providers", "limits", "sampling", "prompts", "code", "sandbox", "tools", "source"}
    assert stored.manifest["identity"]["sandbox"]["image"].startswith("systemfactory-sandbox:1@sha256:")
    assert stored.finished["memory_source"] and "fixture-gpu" not in json.dumps(stored.finished)
    again, changed = rescore.rescore(tmp_path, run.id)  # the server is gone: nothing can ask it
    assert changed == [] and len(runs.read(tmp_path, again.id).results) == 6


@needs_docker
def test_a_used_up_budget_skips_the_rest(tmp_path):
    with FakeOllama([{**reply("approve"), "delay": 0.8}]) as fake:
        run = reviews.run_reviews(tmp_path, HELD, config=loaded(fake.url), real=True, cases=["leap-correct"], budget_minutes=0.01)
        assert len(fake.chat_requests) == 1, "the call that was running is finished, no other begins"
    [_, x, panel] = report.summarize(runs.read(tmp_path, run.id))["subjects"]
    assert x["counts"]["skipped"] == 1 and panel["counts"]["skipped"] == 1 and panel["verified"]["false_approvals"]["rate"] is None


@needs_docker
def test_whole_workflows_are_scored_by_the_hidden_check_and_never_approved(tmp_path):
    from systemfactory.config import Settings
    from systemfactory.orchestrator import Orchestrator
    run = tasks.run_tasks(tmp_path, suite.load("tasks"), cases=["pagination", "overtime-approval"])
    s = report.summarize(runs.read(tmp_path, run.id))
    [x] = s["subjects"]
    assert x["counts"]["completed"] == 2 and x["raw"] is None and x["oracle"]["of"] == 2
    assert x["verified"]["solved"]["of"] == 2 and "Solved" in render.summary(s)
    same = report.compare(runs.read(tmp_path, run.id), runs.read(tmp_path, run.id))
    assert same["shared"] == 2 and same["results"]["after"]["solved"] == x["verified"]["solved"]
    store = Orchestrator(Settings(data_dir=run.path / "workspace")).store
    assert {w["state"] for w in store.list_workflows()} <= {"awaiting_approval", "blocked"}
    assert all(store.get_approvals(w["id"]) == [] for w in store.list_workflows())
    with pytest.raises(RunError, match="has to be run again"):
        rescore.rescore(tmp_path, run.id)


def test_peak_memory_is_the_highest_reading_and_unknown_stays_unknown():
    at = datetime.now(timezone.utc)
    readings = iter([(Snapshot(at, "g", 16000, 9000, 32000, 20000, "x"), Snapshot(at, "g", None, None, 32000, 30000, "x"))])
    memory = identity.Memory(lambda: next(readings, ()))
    with memory:
        pass
    assert memory.facts()["peak_vram_mib"] == 7000 and memory.facts()["peak_ram_mib"] == 12000
    assert identity._higher(None, None, 5) is None


# ---- commands and page
def command(monkeypatch, tmp_path, *args):
    monkeypatch.setenv("SF_DATA_DIR", str(tmp_path))
    with pytest.raises(SystemExit) as e:
        cli.main(["evaluate", *args])
    return e.value.code


def test_the_commands(tmp_path, monkeypatch, capsys):
    run = a_run(tmp_path, {("leap-defect", 1): "approve"})
    assert command(monkeypatch, tmp_path, "list") == 0 and run.id in capsys.readouterr().out
    assert command(monkeypatch, tmp_path, "report", run.id) == 0 and "## False approvals" in capsys.readouterr().out
    assert command(monkeypatch, tmp_path, "compare", run.id, run.id) == 0 and "Reasons against" in capsys.readouterr().out
    assert command(monkeypatch, tmp_path, "verify") == 0 and "all as published" in capsys.readouterr().out
    assert command(monkeypatch, tmp_path, "report", "x") == 2
    assert command(monkeypatch, tmp_path, "run", "--cases", "nope") == 2 and "nothing was done" in capsys.readouterr().err
    assert command(monkeypatch, tmp_path, "run", "--repeat", "0") == 2
    assert command(monkeypatch, tmp_path, "run", "--suite", "tasks", "--budget-minutes", "1") == 2


def test_a_configuration_without_permission_asks_no_model(tmp_path, monkeypatch, capsys):
    from .m3 import config
    path = tmp_path / "c.json"
    path.write_text(json.dumps(config()), encoding="utf-8")
    assert command(monkeypatch, tmp_path, "run", "--config", str(path)) == 2
    assert "Add --real" in capsys.readouterr().err


def test_the_page_reads_runs_and_starts_none(settings):
    run = a_run(settings.data_dir, {("leap-defect", 1): "approve", ("leap-correct", 1): "approve"})
    broken = settings.data_dir / "evaluation" / "20200101-000000-abcdef"
    broken.mkdir()
    with TestClient(create_app(settings, start_worker=False), base_url="http://127.0.0.1:8765") as http:
        listed = http.get("/api/v2/evaluations").json()
        assert [(x["run_id"], x["readable"]) for x in listed] == [(run.id, True), (broken.name, False)]
        one = http.get(f"/api/v2/evaluations/{run.id}").json()
        assert one["false_approvals"][0]["case"] == "leap-defect"
        assert "oracle" not in one["false_approvals"][0].keys() - {"oracle_passed"} and "assert is_leap" not in json.dumps(one)
        assert http.get("/api/v2/evaluations/compare", params={"before": run.id, "after": run.id}).json()["shared"] == 2
        assert http.get("/api/v2/evaluations/compare", params={"before": run.id, "after": "x"}).status_code == 422
        assert http.get(f"/api/v2/evaluations/{broken.name}").status_code == 404
        assert http.post("/api/v2/evaluations").status_code == 405
