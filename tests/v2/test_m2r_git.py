"""M2.1 remediation: worker ownership during Git mutations (review H2).

Disposable repositories and worktrees only; nothing outside the test's temporary directory is touched."""
from __future__ import annotations

import subprocess
import sys
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from systemfactory import roles
from systemfactory.context import BlockedError
from systemfactory.statemachine import WF

from ..conftest import run_all, submit_sample


def _ctx(orch, wf_id: int) -> SimpleNamespace:
    wf = orch.store.workflow(wf_id)
    return SimpleNamespace(store=orch.store, wf_id=wf_id, worktree=Path(wf["worktree"]), git=orch.git,
                           settings=orch.settings, wf=wf, log=lambda *a, **k: None)


@pytest.fixture
def finished(orch):
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    assert orch.store.workflow(wf_id)["state"] == WF.AWAITING_APPROVAL
    return wf_id


def test_reset_refuses_a_worktree_switched_to_another_branch(orch, finished):
    """Review H2: reset verified the marker only; a user's branch checked out in the worktree was reset away."""
    ctx = _ctx(orch, finished)
    tree = ctx.worktree
    orch.git.run(tree, "checkout", "-q", "-b", "user-branch")
    (tree / "notes.txt").write_text("my work", encoding="utf-8")
    orch.git.run(tree, "add", "notes.txt")
    orch.git.run(tree, "commit", "-q", "-m", "user work")
    mine = orch.git.out(tree, "rev-parse", "HEAD")
    with pytest.raises(BlockedError, match="user-branch"):
        roles.reset_worktree(ctx, ctx.wf["base_commit"])
    assert orch.git.out(tree, "rev-parse", "HEAD") == mine and (tree / "notes.txt").exists()


def test_reset_refuses_a_branch_moved_by_someone_else(orch, finished):
    """Review H2: commits made on the workflow branch outside the workflow were discarded by the next reset."""
    ctx = _ctx(orch, finished)
    tree = ctx.worktree
    (tree / "outside.txt").write_text("added by hand", encoding="utf-8")
    orch.git.run(tree, "add", "outside.txt")
    orch.git.run(tree, "commit", "-q", "-m", "made outside the workflow")
    outside = orch.git.out(tree, "rev-parse", "HEAD")
    with pytest.raises(BlockedError, match="preserved"):
        roles.reset_worktree(ctx, ctx.wf["base_commit"])
    assert orch.git.out(tree, "rev-parse", "HEAD") == outside


def test_the_worktree_lock_excludes_another_process(orch, tmp_path):
    """Review H2: the Git lock was a thread lock, so a second process could mutate the same tree concurrently."""
    from systemfactory import gitops
    ready = tmp_path / "held"
    holder = subprocess.Popen([sys.executable, "-c", textwrap.dedent(f"""
        import sys, time, pathlib
        sys.path.insert(0, {str(Path(__file__).resolve().parents[2])!r})
        from systemfactory import gitops
        from systemfactory.config import Settings
        with gitops.worktree_lock(Settings(data_dir=pathlib.Path({str(orch.settings.data_dir)!r})), 7):
            pathlib.Path({str(ready)!r}).write_text("1")
            time.sleep(2.0)
    """)])
    try:
        deadline = time.monotonic() + 30
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert ready.exists()
        with pytest.raises(gitops.LockTimeout):
            with gitops.worktree_lock(orch.settings, 7, timeout=0.3):
                pass
        with gitops.worktree_lock(orch.settings, 7, timeout=30):  # released when the holder finishes
            pass
    finally:
        holder.wait(30)


def test_a_step_holds_the_worktree_lock_for_its_whole_attempt(orch, monkeypatch):
    """Another participant (here another thread, which does not share the re-entrant hold) cannot take the worktree
    lock while a worktree step runs, even after that step's own Git commands have finished."""
    import threading

    from systemfactory import gitops
    wf_id = submit_sample(orch, "shipping")
    real = roles.ROLES["reproduce"]
    results: list[bool] = []

    def probe(ctx):
        out = real(ctx)
        t = threading.Thread(target=lambda: results.append(_held_elsewhere(gitops, orch, wf_id)))
        t.start()
        t.join(10)
        return out
    monkeypatch.setitem(roles.ROLES, "reproduce", probe)
    run_all(orch)
    assert results == [True]
    assert not _held_elsewhere(gitops, orch, wf_id)  # released once the workflow stopped


def _held_elsewhere(gitops, orch, wf_id: int) -> bool:
    try:
        with gitops.worktree_lock(orch.settings, wf_id, timeout=0.2):
            return False
    except gitops.LockTimeout:
        return True
