"""Regression tests for findings of the two independent M1 reviews (security and correctness)."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from systemfactory import roles, worktrees
from systemfactory.context import BlockedError, StepContext
from systemfactory.statemachine import WF
from systemfactory.v2.control.policy import Request, resolve

from ..conftest import run_all, submit_sample
from .test_policy import KINDS, _request


# ---- correctness review
def test_real_runtime_empty_reviewer_list_keeps_the_real_panel():
    p = resolve(_request("ollama", {"reviewers": []}), KINDS.get)
    assert [r.adapter for r in p.reviewers] == ["ollama-a", "ollama-b"] and p.mode == "real"


def test_real_runtime_never_falls_back_to_host_reviewers():
    req = _request("ollama", {"reviewers": []})
    fields = {f: getattr(req, f) for f in req.__slots__}
    no_defaults = Request(**{**fields, "defaults": {**req.defaults, "reviewers": []}})
    with pytest.raises(ValueError, match="no reviewer adapters"):
        resolve(no_defaults, KINDS.get)


def test_partial_model_override_keeps_other_roles_disclosed():
    req = _request("ollama", {"models": {"coder": "small-coder"}})
    p = resolve(req, KINDS.get)
    assert p.coder.model == "small-coder"
    assert [r.model for r in p.reviewers] == [req.defaults["models"]["reviewer_a"], req.defaults["models"]["reviewer_b"]]


def test_declared_fixture_with_model_roles_is_refused_since_m1_6(orch):
    # M1 labelled this combination and logged a warning; M1.6 refuses it before anything is stored.
    with pytest.raises(ValueError, match="cannot cover model-generated output"):
        submit_sample(orch, "bulk", runtime="ollama", options={"execution": "local", "require_isolation": False},
                      trust="trusted-fixture")
    assert orch.store.list_workflows() == []


def test_runtime_argument_and_option_must_agree(orch):
    with pytest.raises(ValueError, match="contradicts options.runtime"):
        submit_sample(orch, "shipping", runtime="simulated", options={"runtime": "ollama"})


def test_pre_m1_worktree_is_adopted_on_resume_but_a_renamed_one_is_not(orch, settings):
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    path = Path(wf["worktree"])
    (worktrees.git_dir(path) / worktrees.MARKER).unlink()           # state as left by v1: no marker...
    data = {k: v for k, v in wf["data"].items() if k != "workspace_owner"}
    orch.store.update_workflow(wf_id, data=data)                       # ...and no ownership record
    ctx = StepContext(settings, orch.store, orch.git, wf_id, "coding", "coding", 1, time.time() + 60)
    roles.reset_worktree(ctx, wf["base_commit"])
    assert orch.store.workflow(wf_id)["data"]["workspace_owner"]["adopted"] == "pre-M1 workflow"
    worktrees.verify(path, roles.worktree_owner(ctx))
    (worktrees.git_dir(path) / worktrees.MARKER).unlink()
    orch.store.update_workflow(wf_id, data=data, branch="someone-else")  # row does not name this tree: refuse
    with pytest.raises(BlockedError):
        roles.reset_worktree(ctx, wf["base_commit"])


# ---- security review
def test_policy_less_row_with_a_model_coder_cannot_run_on_the_host(orch, settings):
    wf_id = orch.store.create_workflow("t", "b", str(settings.demo_repo), source="legacy",
                                       options={"runtime": "ollama", "coder": "ollama"}, budget={})
    ctx = StepContext(settings, orch.store, orch.git, wf_id, "reproduce", "qa", 1, time.time() + 60)
    with pytest.raises(BlockedError, match="executes untrusted inputs"):
        _ = ctx.backend


def _configure(orch, repo: Path, *pairs: tuple[str, str]) -> None:
    for key, value in pairs:
        orch.git.run(repo, "config", "--local", key, value)


def test_repository_config_that_runs_programs_is_refused_at_submit_and_workspace(orch, settings, tmp_path):
    marker = tmp_path / "ran.txt"
    _configure(orch, settings.demo_repo, ("diff.external", f"sh -c 'echo x > {marker.as_posix()}'"))
    with pytest.raises(ValueError, match="diff.external"):
        submit_sample(orch, "shipping")
    orch.git.run(settings.demo_repo, "config", "--local", "--unset", "diff.external")
    wf_id = submit_sample(orch, "shipping")
    _configure(orch, settings.demo_repo, ("filter.evil.smudge", "cat"), ("include.path", "../elsewhere"))
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.BLOCKED and "filter.evil.smudge" in wf["error"] and "include.path" in wf["error"]
    assert not (settings.worktrees_dir / f"wf-{wf_id}").exists() and not marker.exists()


def test_git_helper_never_starts_an_external_diff(orch, settings, tmp_path):
    marker = tmp_path / "ran.txt"
    repo = settings.demo_repo
    _configure(orch, repo, ("diff.external", f"sh -c 'echo x > {marker.as_posix()}'"))
    (repo / "README.md").write_text("changed\n", encoding="utf-8")
    out = orch.git.out(repo, "diff")
    assert "changed" in out and not marker.exists()


def test_demo_repository_config_is_on_the_allowlist(orch, settings):
    assert worktrees.unsafe_repo_config(orch.git, settings.demo_repo) == []


def test_empty_installation_identity_is_repaired(tmp_path):
    from systemfactory.config import Settings
    s = Settings(data_dir=tmp_path / "d")
    s.data_dir.mkdir(parents=True)
    (s.data_dir / "installation-id").write_text("", encoding="utf-8")
    s.ensure_dirs()
    assert len(s.installation_id) == 32
