"""M5.1: a second registered project with a pinned base and a reviewed sandbox image. No model runs."""
from __future__ import annotations

import hashlib
from dataclasses import replace

import pytest

from systemfactory import cli, projects
from systemfactory.config import PROJECT_ROOT
from systemfactory.execution import DockerExecutionBackend, resolve_backend
from systemfactory.orchestrator import Orchestrator
from systemfactory.sandbox import CommandResult, Git
from systemfactory.statemachine import WF

from ..conftest import needs_docker, run_all, submit_sample
from .m3 import context


@pytest.fixture
def both(settings):
    projects.create_all(settings)
    return Orchestrator(settings)


def submit(orch, key, **kw):
    project, s = projects.sample(key)
    return orch.submit(s["title"], s["body"], project=project.id, source=f"sample:{key}", **kw)


def test_every_template_yields_exactly_its_pinned_commit(both):
    for p in projects.PROJECTS.values():
        assert both.git.out(p.repo(both.settings), "rev-parse", "main") == p.base_commit


def test_the_sandbox_recipe_is_the_reviewed_one():
    for path, reviewed in projects.IMAGE_RECIPE.items():
        content = (PROJECT_ROOT / path).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(content).hexdigest() == reviewed, f"{path} changed: review it, then record its new hash"


def test_sample_names_are_unique():
    assert len(projects.sample_keys()) == len(set(projects.sample_keys()))


def test_the_second_project_revises_after_review_like_the_first(both):
    wf = submit(both, "breaks")
    run_all(both)
    row = both.store.workflow(wf)
    first, second = both.store.get_iterations(wf)
    assert row["state"] == WF.AWAITING_APPROVAL and (first["decision"], second["decision"]) == ("revise", "pass")
    assert row["data"]["project"] == projects.TIMESHEET.record() and row["base_commit"] == projects.TIMESHEET.base_commit
    assert "break_minutes(540)" in str(first["feedback"]["probes"])
    assert row["data"]["plan"]["target_files"] == ["timesheet/breaks.py"]


def test_work_starts_from_the_pinned_base_wherever_the_branch_moved(both):
    repo = projects.TIMESHEET.repo(both.settings)
    (repo / "timesheet" / "shifts.py").write_text("raise RuntimeError('unreviewed')\n", encoding="utf-8")
    (repo / "timesheet" / "extra.py").write_text("X = 1\n", encoding="utf-8")
    both.git.run(repo, "add", "-A")
    both.git.run(repo, "commit", "-q", "-m", "moved on")
    wf = submit(both, "overlap")
    run_all(both)
    row = both.store.workflow(wf)
    assert row["state"] == WF.AWAITING_APPROVAL and row["base_commit"] == projects.TIMESHEET.base_commit
    assert both.git.out(repo, "log", "--format=%s", "-1") == "moved on"  # the operator's own branch is untouched


def test_a_repository_without_the_pinned_base_is_refused(both):
    projects_with_other_base = replace(projects.TIMESHEET, base_commit="0" * 40)
    assert "does not contain its reviewed base" in (projects.problem(
        both.git, projects.TIMESHEET.repo(both.settings), projects_with_other_base) or "")


@pytest.mark.parametrize("change", [{"project": "elsewhere"}, {"project": "timesheet", "repo": "somewhere"}])
def test_unknown_or_ambiguous_projects_create_nothing(both, change):
    with pytest.raises(ValueError):
        both.submit("t", "b", **change)
    assert both.store.list_workflows() == []


def test_only_a_projects_own_samples_are_trusted_fixtures(both):
    body = projects.TIMESHEET.samples["overlap"]["body"]
    options = {i: both.store.workflow(both.submit("t", body, project=i))["options"] for i in projects.PROJECTS}
    assert options["timesheet"]["policy"]["trust"] == "trusted-fixture"
    assert options["shopcart"]["policy"]["trust"] == "untrusted" and options["shopcart"]["execution"] == "docker"


def test_recreating_one_project_leaves_the_other_and_its_worktrees_alone(both):
    first, second = submit_sample(both, "shipping"), submit(both, "overlap")
    run_all(both)
    trees = [both.settings.worktrees_dir / f"wf-{w}" for w in (first, second)]
    assert all(t.exists() for t in trees)
    projects.create(both.settings, projects.TIMESHEET, force=True)
    assert trees[0].exists() and not trees[1].exists()
    assert Git(both.settings.empty_gitconfig).out(projects.TIMESHEET.repo(both.settings), "rev-parse",
                                                  "HEAD") == projects.TIMESHEET.base_commit


def test_the_image_of_the_project_is_the_one_that_runs(monkeypatch):
    monkeypatch.setattr(DockerExecutionBackend, "available", lambda self: (True, "test"))
    assert resolve_backend("docker", True, "other-image:2").image == "other-image:2"
    assert resolve_backend("docker", True).image == projects.SANDBOX_IMAGE


def test_a_workflow_uses_the_command_and_image_it_recorded(both, monkeypatch):
    wf = submit(both, "overlap")
    monkeypatch.setattr(DockerExecutionBackend, "available", lambda self: (True, "test"))
    record = {**projects.TIMESHEET.record(), "image": "other-image:2", "test_command": ["-m", "pytest", "-x"]}
    both.store.merge_data(wf, "project", record)
    both.store.update_workflow(wf, options={**both.store.workflow(wf)["options"], "execution": "docker"})
    ctx = context(both, wf)
    assert ctx.backend.image == "other-image:2"
    ran = []
    monkeypatch.setattr(ctx, "run_python", lambda *a, **k: ran.append(a) or CommandResult([], "", 0, "", 0.0))
    monkeypatch.setattr(ctx.backend, "image_ref", lambda: "x")
    monkeypatch.setattr(ctx, "receipt", lambda *a, **k: 1)
    ctx.run_pytest("tests/a.py")
    assert ran == [("-m", "pytest", "-x", "tests/a.py")]


def test_replaced_git_objects_do_not_change_the_pinned_base(both):
    repo, base = projects.TIMESHEET.repo(both.settings), projects.TIMESHEET.base_commit
    clean = both.git.out(repo, "show", f"{base}:timesheet/shifts.py")
    (repo / "timesheet" / "shifts.py").write_text("raise RuntimeError\n", encoding="utf-8")
    both.git.run(repo, "commit", "-qam", "other")
    both.git.run(repo, "update-ref", f"refs/replace/{base}", "HEAD")
    assert both.git.out(repo, "show", f"{base}:timesheet/shifts.py") == clean


def test_command_line_names_projects(both, monkeypatch, capsys):
    monkeypatch.setenv("SF_DATA_DIR", str(both.settings.data_dir))
    cli.main(["projects"])
    cli.main(["submit", "--sample", "overlap"])
    out = capsys.readouterr().out
    assert "timesheet" in out and projects.TIMESHEET.base_commit[:10] in out
    assert both.store.workflow(1)["data"]["project"]["id"] == "timesheet"
    with pytest.raises(SystemExit):
        cli.main(["submit", "--sample", "overlap", "--project", "shopcart"])


@needs_docker
def test_the_second_project_runs_in_the_reviewed_image(both):
    wf = submit(both, "overlap", options={"execution": "docker"})
    run_all(both)
    runs = both.store.get_test_runs(wf)
    assert both.store.workflow(wf)["state"] == WF.AWAITING_APPROVAL and runs
    assert all(r["backend"].startswith("docker") and r["image"].startswith(f"{projects.SANDBOX_IMAGE}@sha256:")
               for r in runs)


def test_the_other_samples_end_as_their_labels_say(both):
    beyond = submit(both, "duration")
    stuck = submit(both, "breaks", options={"coder": "simulated-stubborn"})
    run_all(both)
    assert both.store.workflow(beyond)["state"] == WF.FAILED
    row = both.store.workflow(stuck)
    assert row["state"] == WF.BLOCKED and "Repeated solution" in row["error"]
