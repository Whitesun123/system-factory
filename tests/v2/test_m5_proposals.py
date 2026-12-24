"""M5.2: proposals are data checked by rules; refused ones go back, repeated ones go to a person. No model runs."""
from __future__ import annotations

import json

import pytest

from systemfactory import coders, projects, proposals
from systemfactory.config import PROJECT_ROOT
from systemfactory.context import BlockedError, TransientError
from systemfactory.orchestrator import Orchestrator
from systemfactory.requirements_index import index, reference
from systemfactory.roles import ROLES
from systemfactory.sandbox import CommandResult
from systemfactory.statemachine import IT
from systemfactory.v2.activation import activate, load_allowance

from . import m5
from .fake_ollama import MODEL, FakeOllama
from .m3 import context

SOURCE = (PROJECT_ROOT / "demo/timesheet_template/timesheet/breaks.py").read_text(encoding="utf-8")
README = (PROJECT_ROOT / "demo/timesheet_template/README.md").read_text(encoding="utf-8")
FILES = {m5.BREAKS: SOURCE}
PRD = {"acceptance_criteria": ["The suite passes"], "expected_behavior": [{"call": "break_minutes(360)", "expected": "30"}]}
KNOWN = index("No break", "It should be 30.", PRD, FILES, README)
TRACKED = [m5.BREAKS, "timesheet/shifts.py", "tests/test_breaks.py", "conftest.py", "setup.py"]


# ---- requirements
def test_every_requirement_has_a_reference():
    refs = [ref for ref, _ in KNOWN]
    assert {"issue", "C1", "E1", f"doc:{m5.BREAKS}", f"doc:{m5.BREAKS}::break_minutes", "README"} <= set(refs)
    assert reference(m5.RULE, KNOWN) == "README" and reference("Nobody said this.", KNOWN) is None
    assert reference(None, KNOWN) is None and index("t", "b", {}, {"x.py": "def ("}, None)[-1] == ("issue", "b")


# ---- plans
def test_a_plan_names_source_files_and_known_requirements():
    plan = proposals.check_plan(m5.PLAN, TRACKED, KNOWN)
    assert plan.problems == () and plan.accepted and plan.accepted.targets == (m5.BREAKS,)


@pytest.mark.parametrize("change, problem", [
    ({"targets": []}, "non-empty"), ({"targets": "x"}, "non-empty"), ({"targets": [1]}, "non-empty"),
    ({"targets": [m5.BREAKS] * 2}, "twice"), ({"targets": ["a.py", "b.py", "c.py", "d.py"]}, "at most 3"),
    ({"targets": ["tests/test_breaks.py"]}, "not a source file"), ({"targets": ["conftest.py"]}, "not a source file"),
    ({"targets": ["../outside.py"]}, "not a source file"), ({"targets": ["README.md"]}, "not a source file"),
    ({"criteria": []}, "at least one"), ({"criteria": ["C9"]}, "unknown requirement")])
def test_a_plan_outside_the_rules_is_refused(change, problem):
    verdict = proposals.check_plan({**m5.PLAN, **change}, TRACKED, KNOWN)
    assert verdict.accepted is None and any(problem in p for p in verdict.problems), verdict.problems


# ---- checks
def check(*items, examples=()):
    return proposals.check_checks({"checks": list(items)}, FILES, KNOWN, examples)


def test_a_check_is_bound_to_the_requirement_that_supports_it():
    verdict = check(m5.NINE)
    assert verdict.problems == () and verdict.accepted
    (one,) = verdict.accepted
    assert one.check.requirement_ref == "README" and one.file == m5.BREAKS
    assert one.probe.startswith(">>> from timesheet.breaks import break_minutes\n>>> break_minutes(540)")


@pytest.mark.parametrize("change, problem", [
    ({"requirement": "C7"}, "unknown requirement"), ({"rule": "Breaks are always an hour long everywhere."}, "word for word"),
    ({"requirement": "C1"}, "word for word"),
    ({"rule": "A shift of 9 hours or more includes no unpaid break at all.", "expected": "0"}, "word for word"),
    ({"rule": "of"}, "word for word"), ({"call": "__import__('os').system('x')"}, ""),
    ({"call": "break_minutes(open('x'))"}, ""), ({"function": "nowhere", "call": "nowhere(1)"}, ""),
    ({"expected": 45}, "as text")])
def test_a_check_outside_the_rules_is_refused(change, problem):
    verdict = check({**m5.NINE, **change})
    assert verdict.accepted is None and len(verdict.problems) == 1 and problem in verdict.problems[0]


def test_accepted_checks_survive_beside_refused_ones():
    verdict = check(m5.NINE, "text", m5.NINE, m5.SIX)
    assert verdict.accepted and [c.check.call for c in verdict.accepted] == ["break_minutes(540)", "break_minutes(361)"]
    assert len(verdict.problems) == 2 and "repeats" in verdict.problems[1]


def test_checks_that_contradict_each_other_or_the_issue_are_refused():
    assert check(m5.NINE, {**m5.NINE, "expected": "30"}).accepted is None
    against = check({**m5.SIX, "call": "break_minutes(360)", "expected": "0"}, examples=PRD["expected_behavior"])
    assert against.accepted is None and "contradicts the issue" in against.problems[0]


def test_an_example_is_recognised_whatever_its_spelling():
    files = {"timesheet/durations.py": "def parse_duration(text):\n    \"\"\"Durations are read as minutes.\"\"\"\n"}
    known = index("t", "b", {}, files, None)
    item = {"requirement": "doc:timesheet/durations.py::parse_duration", "rule": "Durations are read as minutes.",
            "function": "parse_duration", "call": "parse_duration('1h 30m')", "expected": "60"}
    example = [{"call": 'parse_duration("1h 30m")', "expected": "90"}]
    ask_for = lambda **change: proposals.check_checks({"checks": [{**item, **change}]}, files, known, example)  # noqa: E731
    assert "contradicts" in ask_for().problems[0] and ask_for(expected="90").accepted
    assert ask_for(call="parse_duration('1h30m')").accepted  # another call: spaces inside a string count


def test_a_malformed_result_is_compared_as_text_and_never_crashes():
    verdict = check({**m5.NINE, "expected": "{[]: 1}"})
    assert verdict.accepted and verdict.accepted[0].probe.endswith("'{[]: 1}'\n")


def test_only_the_first_checks_are_considered():
    many = [{**m5.SIX, "call": f"break_minutes({n})"} for n in range(361, 361 + proposals.MAX_CHECKS + 3)]
    verdict = check(*many)
    assert verdict.accepted and len(verdict.accepted) == proposals.MAX_CHECKS and "only the first" in verdict.problems[0]
    assert check().accepted is None


# ---- asking a model
@pytest.fixture
def ready(settings):
    projects.create_all(settings)
    return Orchestrator(settings)


def ask(orch, url, role="planner"):
    wf = m5.submit(orch, "breaks", config=m5.with_roles(url, role))
    ctx = context(orch, wf, "plan", "architecture")
    return ctx, lambda: proposals.ask(ctx, role, "system", "brief", proposals.PLAN_SCHEMA,
                                      lambda data: proposals.check_plan(data, TRACKED, KNOWN))


def test_a_refused_proposal_goes_back_with_the_reason(ready):
    bad = {**m5.PLAN, "targets": ["tests/test_breaks.py"]}
    with FakeOllama([m5.reply(bad), m5.reply("no json"), m5.reply(m5.PLAN)]) as fake:
        ctx, run = ask(ready, fake.url)
        plan, source = run()
    assert plan.targets == (m5.BREAKS,) and source["turns"] == 3 and source["provider"]
    assert "not a source file" in fake.chat_requests[1]["messages"][-1]["content"]
    assert [t["ok"] for t in ready.store.get_tool_calls(ctx.wf_id)] == [False, False, True]


def test_the_same_refused_proposal_twice_stops_at_once(ready):
    bad = {**m5.PLAN, "criteria": ["C9"]}
    with FakeOllama([m5.reply(bad)] * 3) as fake:
        _, run = ask(ready, fake.url)
        with pytest.raises(BlockedError, match="repeated a refused proposal"):
            run()
    assert len(fake.chat_requests) == 2


def test_no_acceptable_proposal_is_handed_to_a_person(ready):
    with FakeOllama([m5.reply({**m5.PLAN, "criteria": [f"C{n}"]}) for n in (7, 8, 9)]) as fake:
        _, run = ask(ready, fake.url)
        with pytest.raises(BlockedError, match="no acceptable proposal in 3 attempts"):
            run()


def test_a_failing_provider_is_retried_and_never_replaced(ready):
    with FakeOllama([{"status": 500, "content": "down"}]) as fake:
        _, run = ask(ready, fake.url)
        with pytest.raises(TransientError, match="planner model call failed"):
            run()


def test_roles_without_a_model_stay_deterministic(ready):
    wf = m5.submit(ready, "breaks", config=m5.with_roles("http://127.0.0.1:9"))
    ctx = context(ready, wf, "plan", "architecture")
    assert not proposals.assigned(ctx, "planner") and not proposals.assigned(ctx, "qa")
    assert not proposals.assigned(context(ready, m5.submit(ready, "breaks"), "plan", "architecture"), "qa")


def test_a_role_admitted_as_inactive_stays_inactive_and_new_ones_are_disclosed(ready):
    wf = m5.submit(ready, "breaks", config=m5.with_roles("http://127.0.0.1:9", "planner", "qa"))
    options = ready.store.workflow(wf)["options"]
    assert {f"planner:{MODEL}", f"qa:{MODEL}"} <= set(options["policy"]["labels"])
    assert proposals.assigned(context(ready, wf, "plan", "architecture"), "planner")
    ready.store.update_workflow(wf, options={**options, "policy": {**options["policy"], "labels": ["inactive:planner-model"]}})
    assert not proposals.assigned(context(ready, wf, "plan", "architecture"), "planner")


def test_planner_and_tester_are_active_when_assigned():
    chosen = activate(m5.with_roles("http://127.0.0.1:9", "planner", "qa"), {})
    assert not any("planner" in i or "qa" in i for i in chosen.inactive)
    assert load_allowance(chosen.defaults, "plan") == load_allowance(chosen.defaults, "reproduce") == 240
    assert load_allowance(chosen.defaults, "workspace") == 0
    without = activate(m5.with_roles("http://127.0.0.1:9"), {}).defaults
    assert load_allowance(without, "plan") == load_allowance(without, "reproduce") == 0


# ---- limits of the coder
@pytest.fixture
def coding(ready, monkeypatch):
    """A coding step of the prepared `breaks` task with a scripted coder. The patch is not executed: results are scripted."""
    def start(url, **option):
        wf = m5.submit(ready, "breaks")  # the trusted fixture is prepared by the simulated pipeline
        for step in ("triage", "requirements", "plan", "workspace", "reproduce"):
            ready.store.merge_data(wf, step, ROLES[step](context(ready, wf, step, step)))
            if step == "triage":
                ready.store.update_workflow(wf, kind="bug")
        model = ready.store.workflow(m5.submit(ready, "breaks", config=m5.with_roles(url)))["options"]
        ready.store.update_workflow(wf, options={**model, **option})
        ready.store.open_iteration(wf)
        ctx = context(ready, wf, "coding", "coding")
        monkeypatch.setattr(ctx, "run_pytest", lambda *a, **k: CommandResult([], "", 0, "", 0.0))
        checkpoint = ctx.data["reproduce"]["commit"]
        return ctx, lambda: coders.run(ctx, n=1, prev=None, fb={}, strategy="fresh", base=checkpoint, probes=[],
                                       rejected=set(), checkpoint=checkpoint)
    return start


def test_the_third_identical_refused_action_stalls_the_iteration(coding, ready):
    bad = m5.edit("not in the file", "x")
    with FakeOllama([m5.reply(bad)] * 6) as fake:
        ctx, run = coding(fake.url)
        with pytest.raises(BlockedError, match="repeated the same refused action 3 times"):
            run()
    assert len(fake.chat_requests) == 3
    assert ctx.deferred_iteration and ctx.deferred_iteration[1] == IT.STALLED


def test_repeats_are_counted_across_attempts(coding, ready):
    bad = m5.edit("not in the file", "x")
    with FakeOllama([m5.reply(bad)] * 4) as fake:
        ctx, run = coding(fake.url, coder_max_turns=2)
        with pytest.raises(TransientError):
            run()
        with pytest.raises(BlockedError, match="3 times"):
            run()
    assert len(fake.chat_requests) == 3


def test_test_runs_and_edits_are_limited(coding, ready):
    huge = {"action": "submit", "edits": [m5.FIX_SIX["edits"][0]] * (coders.MAX_EDITS + 1)}
    with FakeOllama([m5.reply({"action": "run_tests"})] * 3 + [m5.reply(huge), m5.reply(m5.FIX_SIX)]) as fake:
        ctx, run = coding(fake.url)
        assert run()["self_check"] == {"repro": 0, "suite": 0}
    calls = ready.store.get_tool_calls(ctx.wf_id)
    assert [(c["tool"], c["ok"]) for c in calls] == [("run_tests", True), ("run_tests", True), ("run_tests", False),
                                                     ("submit", False), ("submit", True)]
    assert "limit of 2" in calls[2]["result"] and "at most 20 edits" in calls[3]["result"]


def test_records_hold_no_model_text(coding, ready):
    with FakeOllama([m5.reply(m5.edit("not in the file", "SECRET TEXT")), m5.reply(m5.FIX_SIX)]) as fake:
        ctx, run = coding(fake.url)
        run()
    assert "SECRET TEXT" not in json.dumps([t["args"] for t in ready.store.get_tool_calls(ctx.wf_id)])
