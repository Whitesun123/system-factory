"""M1.5: reset and cleanup only touch worktrees this installation provably created for the workflow."""
from __future__ import annotations

import shutil
import time
from pathlib import Path

import pytest

from systemfactory import roles, worktrees
from systemfactory.config import Settings
from systemfactory.context import BlockedError, StepContext
from systemfactory.demo import SAMPLES, init_demo_repo
from systemfactory.orchestrator import Orchestrator
from systemfactory.statemachine import WF

from ..conftest import run_all, submit_sample


def _foreign_branch(orch: Orchestrator, repo: Path, branch: str) -> str:
    git = orch.git
    git.run(repo, "checkout", "-q", "-b", branch)
    (repo / "foreign.txt").write_text("someone else's work\n", encoding="utf-8")
    git.run(repo, "add", "foreign.txt")
    git.run(repo, "commit", "-q", "-m", "foreign work")
    tip = git.out(repo, "rev-parse", "HEAD")
    git.run(repo, "checkout", "-q", "main")
    return tip


def test_colliding_branch_is_left_untouched(orch, settings):
    tip = _foreign_branch(orch, settings.demo_repo, "sf/wf-1")
    wf_id = submit_sample(orch, "shipping")
    assert wf_id == 1
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.BLOCKED and "already exists" in wf["error"] and "Nothing was reset" in wf["error"]
    assert orch.git.out(settings.demo_repo, "rev-parse", "sf/wf-1") == tip
    assert not (settings.worktrees_dir / "wf-1").exists()


def test_foreign_tree_at_the_worktree_path_is_left_untouched(orch, settings):
    foreign = settings.worktrees_dir / "wf-1"
    foreign.mkdir(parents=True)
    orch.git.run(foreign, "init", "-q", "-b", "main")
    (foreign / "notes.txt").write_text("committed\n", encoding="utf-8")
    orch.git.run(foreign, "add", "-A")
    orch.git.run(foreign, "commit", "-q", "-m", "mine")
    (foreign / "notes.txt").write_text("uncommitted edit\n", encoding="utf-8")
    (foreign / "scratch.txt").write_text("untracked\n", encoding="utf-8")
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.BLOCKED and "is a repository, not a managed worktree" in wf["error"]
    assert (foreign / "notes.txt").read_text(encoding="utf-8") == "uncommitted edit\n"
    assert (foreign / "scratch.txt").exists()


def test_unmarked_worktree_of_the_same_repository_is_not_adopted(orch, settings):
    path = settings.worktrees_dir / "wf-1"
    orch.git.run(settings.demo_repo, "worktree", "add", "-q", "-b", "manual", str(path), "main")
    (path / "wip.txt").write_text("manual work in progress\n", encoding="utf-8")
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.BLOCKED and "not owned by workflow 1" in wf["error"]
    assert (path / "wip.txt").exists()


def test_second_installation_cannot_take_over_the_first_ones_branch(orch, settings, tmp_path):
    first = submit_sample(orch, "shipping")
    run_all(orch)
    assert orch.store.workflow(first)["state"] == WF.AWAITING_APPROVAL
    tip = orch.git.out(settings.demo_repo, "rev-parse", "sf/wf-1")
    other = Orchestrator(Settings(data_dir=tmp_path / "other-data"))
    init_demo_repo(other.settings)
    assert other.settings.installation_id != settings.installation_id
    sample = SAMPLES["shipping"]
    wf_id = other.submit(sample["title"], sample["body"], repo=settings.demo_repo, trust="trusted-fixture")
    assert wf_id == 1
    run_all(other)
    wf = other.store.workflow(wf_id)
    assert wf["state"] == WF.BLOCKED and "already exists" in wf["error"], wf["error"]
    assert orch.git.out(settings.demo_repo, "rev-parse", "sf/wf-1") == tip


def _owner(settings: Settings, repo: Path) -> worktrees.Owner:
    return worktrees.Owner(settings.installation_id, 1, "sf/wf-1", str(repo.resolve()))


def test_reuse_and_recreation_after_the_directory_disappears(orch, settings):
    repo, path = settings.demo_repo, settings.worktrees_dir / "wf-1"
    base = orch.git.out(repo, "rev-parse", "HEAD")
    owner, records = _owner(settings, repo), []
    assert worktrees.ensure(orch.git, repo, path, "sf/wf-1", base, owner, None, records.append) == "created"
    assert [r["status"] for r in records] == ["intent", "owned"] and records[-1]["created_branch"] is True
    assert worktrees.ensure(orch.git, repo, path, "sf/wf-1", base, owner, records[-1], records.append) == "reused"
    (path / "work.txt").write_text("x\n", encoding="utf-8")
    orch.git.run(path, "add", "work.txt")
    orch.git.run(path, "commit", "-q", "-m", "own commit")
    tip = orch.git.out(path, "rev-parse", "HEAD")
    shutil.rmtree(path)
    with pytest.raises(worktrees.OwnershipError, match="preserved"):  # unrecorded commits are not assumed to be ours
        worktrees.ensure(orch.git, repo, path, "sf/wf-1", base, owner, records[-1], records.append)
    assert worktrees.ensure(orch.git, repo, path, "sf/wf-1", base, owner, records[-1], records.append,
                            tip=tip) == "created"  # the tip the workflow recorded for its own commit (H2)
    assert orch.git.out(path, "rev-parse", "HEAD") == tip  # own branch checked out again, never reset by -B


def test_interrupted_creation_is_adopted_only_with_a_matching_intent(orch, settings, monkeypatch):
    repo, path = settings.demo_repo, settings.worktrees_dir / "wf-1"
    base = orch.git.out(repo, "rev-parse", "HEAD")
    owner, records = _owner(settings, repo), []

    def crash(*_a):
        raise OSError("power loss")
    monkeypatch.setattr(worktrees, "_write_owner", crash)
    with pytest.raises(OSError):
        worktrees.ensure(orch.git, repo, path, "sf/wf-1", base, owner, None, records.append)
    monkeypatch.undo()
    intent = records[-1]
    assert intent["status"] == "intent"
    with pytest.raises(worktrees.OwnershipError):  # without the persisted intent it looks foreign
        worktrees.ensure(orch.git, repo, path, "sf/wf-1", base, owner, None, records.append)
    stranger = worktrees.Owner("another-installation", 1, "sf/wf-1", owner.repo)
    with pytest.raises(worktrees.OwnershipError):
        worktrees.ensure(orch.git, repo, path, "sf/wf-1", base, stranger, intent, records.append)
    assert worktrees.ensure(orch.git, repo, path, "sf/wf-1", base, owner, intent, records.append) == "adopted"
    worktrees.verify(path, owner)


def test_reset_refuses_unowned_trees_including_the_main_repository(orch, settings):
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    ctx = StepContext(settings, orch.store, orch.git, wf_id, "coding", "coding", 1, time.time() + 60)
    roles.reset_worktree(ctx, wf["base_commit"])  # owned: allowed
    keep = settings.demo_repo / "operator-notes.txt"
    keep.write_text("do not delete\n", encoding="utf-8")
    orch.store.update_workflow(wf_id, worktree=str(settings.demo_repo))
    with pytest.raises(BlockedError, match="is a repository, not a managed worktree"):
        roles.reset_worktree(ctx, wf["base_commit"])
    assert keep.exists()
    orch.store.update_workflow(wf_id, worktree=wf["worktree"])
    marker = worktrees.git_dir(Path(wf["worktree"])) / worktrees.MARKER
    marker.write_text('{"installation": "forged"}', encoding="utf-8")
    with pytest.raises(BlockedError, match="not owned by workflow"):
        roles.reset_worktree(ctx, wf["base_commit"])


def test_installation_identity_is_stable_per_data_directory(tmp_path):
    a = Settings(data_dir=tmp_path / "a")
    a.ensure_dirs()
    first = a.installation_id
    a.ensure_dirs()
    assert a.installation_id == first and len(first) == 32
    b = Settings(data_dir=tmp_path / "b")
    b.ensure_dirs()
    assert b.installation_id != first
