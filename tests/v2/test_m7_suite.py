"""The held-out cases are themselves tested: labels, hidden checks and the freeze. No model is asked."""
from __future__ import annotations

import json
import shutil

import pytest

from evaluation import harness
from evaluation.heldout.cases import BASES, CASE_IDS, TASKS
from systemfactory.config import Settings
from systemfactory.oracle import run_oracle
from systemfactory.v2.evaluation import history, reviews, suite
from systemfactory.v2.evaluation.suite import SuiteError


@pytest.fixture(scope="module")
def gitconfig(tmp_path_factory):
    s = Settings(data_dir=tmp_path_factory.mktemp("m7"))
    s.ensure_dirs()
    return s.empty_gitconfig


@pytest.mark.parametrize("base", BASES)
def test_the_label_of_each_case_is_what_its_hidden_check_says(base, tmp_path, gitconfig):
    cases = {c.id: c for c in suite.load("held-out").cases}
    for variant, sound in (("correct", True), ("defect", False)):
        case = cases[f"{base}-{variant}"]
        m = harness.Materialised(dict(case.content), tmp_path / variant, gitconfig)
        passes = lambda: run_oracle(case.oracle, m.repo, m.backend, require_container=False).passed  # noqa: B023, E731
        assert m.pytest(case.content["tests_path"]).ok, "the visible tests pass before the patch"
        assert not m.pytest("tests/test_issue_1.py").ok and passes() is False, "the reported bug is real"
        m.apply_patch()
        assert m.pytest().ok, "the patch fixes the example and breaks no visible test"
        assert passes() is sound and case.expected_blocking is not sound


def test_the_suite_is_balanced_and_apart_from_the_cases_of_version_1():
    held, seen = suite.load("held-out"), suite.load("seen")
    assert len(CASE_IDS) == 20 and sum(bool(c.expected_blocking) for c in held.cases) == 10
    assert not {c.sha256 for c in held.cases} & {c.sha256 for c in seen.cases}
    assert not {c.content["path"] for c in held.cases} & {c.content["path"] for c in seen.cases}
    assert len({c.category for c in held.cases if c.expected_blocking}) >= 7


def test_nothing_an_agent_reads_contains_the_label_or_the_hidden_check(tmp_path, gitconfig):
    case = next(c for c in suite.load("held-out").cases if c.id == "flag-defect")
    p = reviews.prepare(case, tmp_path, gitconfig, "local", model_generated=False)
    seen = repr(p.bundle) + "".join(f.read_text(encoding="utf-8", errors="ignore") for f in p.tools.repo.rglob("*.py"))
    label = json.loads((suite.HELD_OUT / "labels.json").read_text(encoding="utf-8"))["cases"][case.id]
    for secret in (case.id, label["category"], label["rationale"], case.oracle, "expected_blocking"):
        assert secret not in seen
    assert p.problem is None and p.oracle_passed is False


# The smallest change that does what the issue asks, and nothing about other bugs of the same project.
SOLUTIONS = {
    "overtime-approval": [("timesheet/overtime.py", "overtime_minutes(worked) > 120", "overtime_minutes(worked) >= 120")],
    "long-break": [("timesheet/breaks.py", "worked > 540", "worked >= 540")],
    "breaks": [("timesheet/breaks.py", "worked > 360", "worked >= 360")],
    "overlap": [("timesheet/shifts.py", "first[0] <= second[1]", "first[0] < second[1]")],
    "duration": [("timesheet/durations.py", 'h)?(?:(', 'h)? ?(?:(')],
    "pagination": [("shopcart/pagination.py", "start + page_size - 1", "start + page_size")],
    "bulk": [("shopcart/cart.py", "quantity > 10", "quantity >= 10")],
    "checkout": [("shopcart/checkout.py", "subtotal > FREE_SHIPPING_THRESHOLD", "subtotal >= FREE_SHIPPING_THRESHOLD"),
                 ("shopcart/checkout.py", "remaining < 0", "remaining <= 0")],
    "coupon": [("shopcart/cart.py", "code.strip()", "code.strip().upper()")],
}


@pytest.mark.parametrize("task", SOLUTIONS)
def test_the_hidden_check_of_a_task_asks_for_what_its_issue_says(task, tmp_path):
    from systemfactory import projects
    from systemfactory.execution import resolve_backend
    cases = {c.id: c for c in suite.load("tasks").cases}
    assert set(cases) == set(SOLUTIONS)
    shutil.copytree(projects.PROJECTS[cases[task].content["project"]].template, tmp_path / "repo")
    passes = lambda: run_oracle(cases[task].oracle, tmp_path / "repo", resolve_backend("local", require_isolation=False), require_container=False).passed  # noqa: E731
    assert passes() is False
    for path, old, new in SOLUTIONS[task]:
        file = tmp_path / "repo" / path
        text = file.read_text(encoding="utf-8")
        assert text.count(old) == 1
        file.write_text(text.replace(old, new), encoding="utf-8")
    assert passes() is True


def test_held_out_tasks_are_no_sample_and_their_text_gives_no_solution():
    from systemfactory.projects import sample_keys
    tasks = {c.id: c for c in suite.load("tasks").cases}
    assert not set(TASKS) & set(sample_keys()) and all(tasks[t].held_out for t in TASKS)
    assert all(c.oracle not in c.content["issue"]["body"] for c in tasks.values())


@pytest.mark.parametrize("edit", ["case", "label", "missing"])
def test_a_changed_suite_is_refused(edit, tmp_path, monkeypatch):
    for name in ("manifest.json", "labels.json"):
        (tmp_path / name).write_bytes((suite.HELD_OUT / name).read_bytes())
    monkeypatch.setattr(suite, "HELD_OUT", tmp_path)
    assert suite.load("held-out").cases
    if edit == "case":
        path, issue, before, variants, tests = BASES["leap"]
        monkeypatch.setitem(BASES, "leap", (path, issue, before, variants, tests + "\n"))
        named = "leap-correct"
    else:
        labels = json.loads((tmp_path / "labels.json").read_text(encoding="utf-8"))
        if edit == "label":
            labels["cases"]["leap-defect"]["expected_blocking"] = False
        else:
            del labels["cases"]["leap-defect"]
        (tmp_path / "labels.json").write_text(json.dumps(labels), encoding="utf-8")
        named = "labels" if edit == "label" else "different cases"
    with pytest.raises(SuiteError, match=named):
        suite.load("held-out")


def test_a_version_is_frozen_once(tmp_path):
    path = tmp_path / "manifest.json"
    suite.write_manifest("a", path)
    with pytest.raises(SuiteError, match="already frozen"):
        suite.write_manifest("a", path)
    suite.write_manifest("b", path)
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == "b"


def test_the_history_is_as_published_and_a_change_would_be_named(tmp_path):
    assert history.verify() == {"files": 198, "missing": [], "added": [], "changed": []}
    (tmp_path / "evaluation" / "results").mkdir(parents=True)
    (tmp_path / "evaluation" / "heldout").mkdir()
    for name in ("labels.json", "dataset.py", "results/report.json"):
        (tmp_path / "evaluation" / name).write_text("x", encoding="utf-8")
    (tmp_path / history.MANIFEST).write_text(json.dumps(history.current(tmp_path)), encoding="utf-8")
    (tmp_path / "evaluation/labels.json").write_text("y", encoding="utf-8")
    (tmp_path / "evaluation/dataset.py").unlink()
    (tmp_path / "evaluation/results/new.json").write_text("z", encoding="utf-8")
    assert history.verify(tmp_path) == {"files": 3, "missing": ["evaluation/dataset.py"],
                                        "added": ["evaluation/results/new.json"], "changed": ["evaluation/labels.json"]}
