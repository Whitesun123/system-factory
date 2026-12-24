"""M5.3: blind reviews of one candidate, a receipt for every check, and the three outcomes a person must be able to
trust: a real revision, a stalled loop and unresolved evidence. Models are scripted; the code runs in Docker."""
from __future__ import annotations

import pytest

from systemfactory import evidence, loop, projects, receipts, review_panel, reviewers
from systemfactory.context import BlockedError, PermanentError
from systemfactory.gate import quality_gate
from systemfactory.orchestrator import Orchestrator
from systemfactory.roles import ROLES, coding
from systemfactory.statemachine import IT, WF

from ..conftest import needs_docker, run_all, submit_sample
from . import m5
from .fake_ollama import FakeOllama
from .m3 import context


@pytest.fixture
def ready(settings):
    projects.create_all(settings)
    return Orchestrator(settings)


def scripted(orch, key, replies, *roles, **limits):
    with FakeOllama([m5.reply(r) for r in replies]) as fake:
        wf = m5.submit(orch, key, config=m5.with_roles(fake.url, *roles, limits=limits))
        run_all(orch)
    return orch.store.workflow(wf), fake


# ---- receipts and inputs, on the deterministic pipeline
def test_every_check_has_a_receipt_that_names_its_execution(ready):
    wf = m5.submit(ready, "breaks")
    run_all(ready)
    docs = evidence.collect(ready, wf)
    rows = {r["id"]: r for r in docs["test-results.json"]}
    found = docs["check-receipts.json"]
    assert {r["step"] for r in found} == {"feedback", "testing", "quality_gate"}
    for r in found:
        assert r["test_run_ids"] and all(rows[i]["commit_sha"] == r["commit"] for i in r["test_run_ids"])
        assert (r["backend"], r["image"]) == tuple(rows[r["test_run_ids"][-1]][k] for k in ("backend", "image"))
    confirmed = {r["check_id"] for r in found if r["step"] == "feedback" and r["state"] == "confirmed"}
    replayed = {r["check_id"]: r["state"] for r in found if r["step"] in ("testing", "quality_gate")}
    assert confirmed and confirmed == set(replayed) and set(replayed.values()) == {"passed"}


def test_both_reviewers_judge_one_identical_input(ready):
    wf = submit_sample(ready, "shipping")
    run_all(ready)
    docs = evidence.collect(ready, wf)
    for it in docs["iterations.json"]:
        given = [r["input"] for r in docs["review-findings.json"] if r["iteration"] == it["n"]]
        assert len(given) == 2 and given[0] == given[1] and given[0]["commit"] == it["commit"]
    assert docs["quality-gate.json"]["gate"]["checks"]["reviews_same_candidate"]["ok"]


@pytest.mark.parametrize("inputs, ok, note", [
    ({}, True, "legacy"), ({1: ("c", "x")}, False, "no recorded input"),
    ({1: ("c", "x"), 2: ("old", "x")}, False, "another commit"), ({1: ("c", "x"), 2: ("c", "y")}, False, "different input"),
    ({1: ("c", "x"), 2: ("c", "x")}, True, "identical input")])
def test_the_gate_compares_what_the_reviewers_were_given(inputs, ok, note):
    given = {k: {"commit": c, "input_sha256": s} for k, (c, s) in inputs.items()}
    result = receipts.same_input([{"id": 1}, {"id": 2}], given, "c")
    assert result[0] is ok and note in result[1]


def test_a_review_of_other_input_is_neither_reused_nor_enough_for_the_gate(ready, monkeypatch):
    wf = m5.submit(ready, "overlap")
    run_all(ready)
    ctx = context(ready, wf)
    n = ready.store.get_iterations(wf)[-1]["n"]
    ids = [r["id"] for r in ready.store.get_reviews(wf, n)]
    given = receipts.review_inputs(ready.store, wf)[ids[0]]
    assert set(review_panel._completed_reviews(ctx, n, given)) == {"simulated-spec", "simulated-diff"}
    assert review_panel._completed_reviews(ctx, n, {**given, "input_sha256": "0" * 64}) == {}
    with monkeypatch.context() as before_m5:  # recorded without an input: run again, never mixed with a new one
        before_m5.setattr(receipts, "review_inputs", lambda store, w: {})
        assert review_panel._completed_reviews(ctx, n, given) == {}
    real = receipts.review_inputs
    monkeypatch.setattr(receipts, "review_inputs", lambda store, w: {
        k: {**v, "input_sha256": str(k)} for k, v in real(store, w).items()})
    with pytest.raises(PermanentError, match="reviews_same_candidate"):
        quality_gate(context(ready, wf, "quality_gate", "quality-gate"))


def test_a_reviewer_cannot_change_what_the_next_one_sees(ready, monkeypatch):
    seen = []
    for cls in (reviewers.SpecConformanceReviewer, reviewers.DiffRiskReviewer):
        original = cls.review

        def review(self, bundle, tools, original=original):
            seen.append(receipts.input_digest(bundle))
            out = original(self, bundle, tools)
            bundle.clear()
            return out
        monkeypatch.setattr(cls, "review", review)
    wf = m5.submit(ready, "overlap")
    run_all(ready)
    assert ready.store.workflow(wf)["state"] == WF.AWAITING_APPROVAL
    assert len(seen) == 2 and len(set(seen)) == 1


def test_a_check_refused_before_running_has_a_receipt_without_an_execution():
    r = receipts.refused("feedback", "unknown function", call="f(1)", expected="2", iteration=1, source="reviewer-a",
                         review_id=1, state="invalid", requirement_ref=None)
    assert r.test_run_ids == () and r.exit_code is None and r.image is None and r.check_id.startswith("X-")


# ---- the tester's checks, without a model or a container
def proposed(call, expected, **extra):
    probe = f">>> from timesheet.breaks import break_minutes\n>>> {call}\n{expected}\n"
    return {"function": "break_minutes", "call": call, "expected": expected, "rule": m5.RULE, "requirement_ref": "README",
            "probe": probe, "file": m5.BREAKS, **extra}


def test_the_testers_checks_steer_the_loop_and_the_gate_runs_them_again(ready, monkeypatch):
    prepare = ROLES["reproduce"]
    monkeypatch.setitem(ROLES, "reproduce", lambda ctx: {**prepare(ctx), "qa": {
        "checks": [proposed("break_minutes(540)", "45"), proposed("break_minutes(361)", "30")]}})
    wf = m5.submit(ready, "breaks")
    run_all(ready)
    row = ready.store.workflow(wf)
    first = ready.store.get_iterations(wf)[0]
    assert row["state"] == WF.AWAITING_APPROVAL and "qa" in first["feedback"]["items"][0]["sources"]
    assert "qa" not in first["feedback"]["inspected_reviews"]
    assert row["data"]["quality_gate"]["checks"]["proposed_checks"] == {"ok": True, "note": "1/1 further checks of the tester pass"}
    changed = {**row["data"]["reproduce"], "qa": {"checks": [proposed("break_minutes(361)", "31")]}}
    ready.store.merge_data(wf, "reproduce", changed)
    with pytest.raises(PermanentError, match="proposed_checks"):
        quality_gate(context(ready, wf, "quality_gate", "quality-gate"))


def test_a_testers_check_that_can_no_longer_run_is_a_defect_and_a_reviewer_cannot_claim_a_reference():
    green = {"repro_passed": True, "suite_passed": True}
    error = "Exception raised:\n    Traceback (most recent call last):\n      File \"<doctest probe[1]>\", line 1, in <module>\n    TypeError: missing argument\n"
    assert loop.classify_probe(False, error) == "probe-error"
    checks = [proposed("break_minutes(540)", "45")]
    tester = loop.aggregate([{"reviewer": "qa", "verdict": "checks", "inspects": False, "checks": checks}], green,
                            lambda s: (False, error), requirements=[])
    reviewer = loop.aggregate([{"reviewer": "reviewer-a", "verdict": "approve", "checks": checks}], green,
                              lambda s: (False, error), requirements=[])
    assert tester["blocking_count"] == 1 and tester["inspected_reviews"] == {}
    assert reviewer["blocking_count"] == 0 and reviewer["checks"][0]["requirement_ref"] is None


# ---- demonstrations with scripted models
OK = m5.review(("break_minutes(361)", "30", m5.SIX_RULE))
FOUND = m5.review(("break_minutes(540)", "45", m5.RULE), verdict="request_changes")


@needs_docker
def test_revision_planner_and_tester_propose_reviewers_find_and_the_fix_is_verified(ready):
    checks = {"checks": [m5.NINE, {**m5.SIX, "requirement": "C9"}]}
    row, fake = scripted(ready, "breaks", [m5.PLAN, checks, m5.FIX_SIX, OK, FOUND, m5.FIX_NINE, OK, FOUND],
                         "planner", "qa")
    assert row["state"] == WF.AWAITING_APPROVAL, row["error"]
    first, second = ready.store.get_iterations(row["id"])
    assert (first["decision"], second["decision"]) == ("revise", "pass")
    assert row["data"]["plan"]["criteria"] == ["E1"] and row["data"]["plan"]["target_files"] == [m5.BREAKS]
    qa = row["data"]["reproduce"]["qa"]
    assert [c["on_base"] for c in qa["checks"]] == ["mismatch"] and "unknown requirement" in qa["refused"][0]
    prompts = [r["messages"][-1]["content"] for r in fake.chat_requests]
    assert "break_minutes(540)" not in prompts[2].split("# Reproduction test")[1]  # the coder is not shown the check
    assert "break_minutes(540)" in prompts[5]  # until it has failed on the coder's own patch
    found = receipts.stored(ready.store, row["id"])
    nine = [r for r in found if r["step"] == "feedback" and r["call"] == "break_minutes(540)"]
    assert [(r["iteration"], r["source"], r["state"]) for r in nine] == [
        (1, "reviewer-b", "confirmed"), (1, "qa", "confirmed"), (2, "reviewer-b", "passed"), (2, "qa", "passed")]
    assert all(r["requirement_ref"] and r["image"].startswith(projects.SANDBOX_IMAGE) for r in found)
    assert set(first["feedback"]["inspected_reviews"]) == {"reviewer-a", "reviewer-b"}  # the tester never counts


@needs_docker
def test_stall_a_coder_that_repeats_a_refused_edit_is_stopped(ready):
    row, fake = scripted(ready, "breaks", [m5.edit("no such text", "x")] * 6)
    (it,) = ready.store.get_iterations(row["id"])
    assert row["state"] == WF.BLOCKED and it["status"] == IT.STALLED and "3 times" in row["error"]
    assert len(fake.chat_requests) == 3 and "repeated the same refused action" in row["data"]["escalation"]["reason"]


@needs_docker
def test_unresolved_two_reviewers_who_disagree_leave_the_decision_to_a_person(ready):
    other = m5.review(("break_minutes(540)", "30", m5.SIX_RULE))
    row, _ = scripted(ready, "breaks", [m5.FIX_SIX, FOUND, other])
    (it,) = ready.store.get_iterations(row["id"])
    states = {r["source"]: r["state"] for r in receipts.stored(ready.store, row["id"])}
    assert row["state"] == WF.BLOCKED and it["status"] == IT.UNRESOLVED, (row["error"], states)


@needs_docker
def test_unresolved_an_expectation_nobody_documented_does_not_block_or_pass(ready):
    guess = m5.review(("break_minutes(0)", "5", "Every employee gets a short pause."))
    row, _ = scripted(ready, "breaks", [
        m5.edit("worked > 540", "worked >= 540"), m5.FIX_SIX, OK, guess])
    (it,) = ready.store.get_iterations(row["id"])
    found = [r for r in receipts.stored(ready.store, row["id"]) if r["call"] == "break_minutes(0)"]
    assert row["state"] == WF.BLOCKED and it["status"] == IT.UNRESOLVED, row["error"]
    assert [(r["state"], r["requirement_ref"]) for r in found] == [("unsupported", None)]


@needs_docker
def test_a_tester_without_a_usable_check_blocks_instead_of_being_skipped(ready):
    row, _ = scripted(ready, "breaks", [{"checks": [{**m5.NINE, "requirement": "C9"}]}] * 3, "qa")
    assert row["state"] == WF.BLOCKED and "repeated a refused proposal" in row["error"]
    assert ready.store.get_iterations(row["id"]) == []


def test_a_feature_without_a_baseline_is_never_coded(ready):
    wf = ready.submit("Add weekly totals", "Please add a new feature that sums the week.", project="timesheet")
    ready.store.merge_data(wf, "triage", {})
    ready.store.update_workflow(wf, kind="feature")
    with pytest.raises(BlockedError, match="no acceptance baseline"):
        coding(context(ready, wf, "coding", "coding"))
