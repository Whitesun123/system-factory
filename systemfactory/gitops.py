"""Git effects on a workflow's own worktree, serialized across processes (review H2).

Fencing tokens protect database writes, but Git cannot check a lease. So every participant that may change a
worktree (the worker running a step, a worker taking over after recovery, reconciliation of interrupted effects) holds
an exclusive OS file lock for that worktree, kept outside the mutable tree. A worker that lost its lease therefore
finishes or abandons its current mutation before the new owner can touch the tree, and the new owner reconciles what
it finds under the same lock. Within the lock every destructive phase re-validates, immediately before it runs: the
lease, the ownership marker, the symbolic branch and the expected tip. Edits by others (a different branch checked
out, commits that are not this workflow's) are reported and preserved, never reset away.

Creating a worktree also writes a ref in the shared repository: that is serialized by a separate per-repository lock.
"""
from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .context import BlockedError, StepContext, TransientError
from .redaction import redact
from .sandbox import GIT_LOCK
from .store import LeaseLost, bound_lease
from . import filelock, worktrees

LOCK_WAIT_SECONDS = 120.0
_held = threading.local()


class LockTimeout(TransientError):
    """Another participant held the lock for longer than the wait bound. Nothing was changed."""


@contextmanager
def file_lock(path: Path, timeout: float = LOCK_WAIT_SECONDS) -> Iterator[None]:
    """An exclusive lock on `path` shared by every process on this machine, re-entrant within one thread.

    Separate opens of the same file exclude each other (flock on POSIX, msvcrt byte-range locks on Windows), so two
    threads of one process are serialized like two processes. The OS releases the lock when its holder dies."""
    key = str(path.resolve()) if path.exists() else str(path)
    held: set[str] = getattr(_held, "keys", set())
    if key in held:
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+b")
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                filelock.acquire(f)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise LockTimeout(f"{path.name} was held by another participant for more than {timeout:.0f}s; "
                                      "nothing was changed") from None
                time.sleep(0.05)
        _held.keys = held | {key}
        try:
            yield
        finally:
            _held.keys = held
            filelock.release(f)
    finally:
        f.close()


def lock_dir(settings) -> Path:
    return Path(settings.data_dir) / "locks"


def worktree_lock(settings, wf_id: int, timeout: float = LOCK_WAIT_SECONDS):
    return file_lock(lock_dir(settings) / f"worktree-wf-{wf_id}.lock", timeout)


def repo_lock(settings, repo: Path | str, timeout: float = LOCK_WAIT_SECONDS):
    """Shared refs and the worktree registry of one target repository (worktree add, prune, branch creation)."""
    digest = hashlib.sha256(str(Path(repo).resolve()).encode()).hexdigest()[:16]
    return file_lock(lock_dir(settings) / f"repo-{digest}.lock", timeout)


# ---------------------------------------------------------------- re-validation before each destructive phase
def still_owner(ctx: StepContext) -> None:
    """The lease is still this worker's. Checked under the worktree lock, immediately before each Git mutation."""
    lease = bound_lease()
    if lease is not None and not ctx.store.lease_current(lease):
        raise LeaseLost(f"workflow {ctx.wf_id}: lease generation {lease.generation} is no longer current; the Git "
                        "mutation was not started")


def head(ctx: StepContext, path: Path) -> str:
    return ctx.git.out(path, "rev-parse", "HEAD")


def expected_tip(ctx: StepContext) -> str | None:
    """Use a recorded checkpoint, falling back to the original base for the first reset."""
    wf = ctx.wf
    for key in ("workspace_tip", "coding", "reproduce"):
        tip = (wf["data"].get(key) or {}).get("commit")
        if tip:
            return str(tip)
    return wf.get("base_commit")


def verify_tree(ctx: StepContext, owner: worktrees.Owner, *, tip: str | None) -> None:
    """Marker, symbolic branch and tip: the tree is this workflow's own, on its branch, where this workflow left it.
    Anything else belongs to someone else and is preserved."""
    worktrees.verify(ctx.worktree, owner)
    branch = worktrees.current_branch(ctx.git, ctx.worktree)
    if branch != owner.branch:
        raise BlockedError(f"worktree {ctx.worktree} has {branch or 'a detached HEAD'} checked out, not "
                           f"{owner.branch}; nothing was reset or cleaned")
    if not tip:
        raise BlockedError("no recorded worktree checkpoint or base; nothing was reset")
    current = head(ctx, ctx.worktree)
    if current != tip:
        raise BlockedError(f"branch {owner.branch} is at {current[:10]}, not at {tip[:10]} where this workflow "
                           "left it: commits made outside this workflow are preserved, nothing was reset")


def _tip(commit: str, why: str) -> dict:
    return {"workspace_tip": {"commit": commit, "why": why, "at": time.time()}}


def reset(ctx: StepContext, owner: worktrees.Owner, commit: str) -> None:
    """`reset --hard` + `clean` to `commit`, each phase preceded by the full re-validation."""
    with worktree_lock(ctx.settings, ctx.wf_id), GIT_LOCK:
        verify_tree(ctx, owner, tip=expected_tip(ctx))
        detail = {"worktree": str(ctx.worktree), "target": commit, "head_before": head(ctx, ctx.worktree)}
        effect = ctx.store.begin_effect(ctx.wf_id, "git.reset", detail)
        try:
            still_owner(ctx)
            ctx.git.run(ctx.worktree, "reset", "--hard", "-q", commit)
            still_owner(ctx)
            verify_tree(ctx, owner, tip=commit)
            ctx.git.run(ctx.worktree, "clean", "-fdq")
        except BaseException as e:
            _close(ctx, effect, "failed", f"{type(e).__name__}: {e}", tip=_observed_tip(ctx, "git.reset", detail))
            raise
        _close(ctx, effect, "done", commit, tip=_tip(commit, "reset"))


def commit(ctx: StepContext, owner: worktrees.Owner, paths: list[str], message: str) -> str:
    """Stage `paths` and commit, with the intent persisted first and the lease re-checked before each phase."""
    with worktree_lock(ctx.settings, ctx.wf_id), GIT_LOCK:
        verify_tree(ctx, owner, tip=expected_tip(ctx))
        parent = head(ctx, ctx.worktree)
        detail = {"worktree": str(ctx.worktree), "head_before": parent, "message": message, "paths": paths}
        effect = ctx.store.begin_effect(ctx.wf_id, "git.commit", detail)
        try:
            still_owner(ctx)
            ctx.git.run(ctx.worktree, "add", "--", *paths)
            still_owner(ctx)  # a lease lost after staging: the commit is not made (reconciliation unstages)
            ctx.git.run(ctx.worktree, "commit", "-q", "-m", message)
            sha = head(ctx, ctx.worktree)
        except BaseException as e:
            _close(ctx, effect, "failed", f"{type(e).__name__}: {e}", tip=_observed_tip(ctx, "git.commit", detail))
            raise
        _close(ctx, effect, "done", sha, tip=_tip(sha, "commit"))
        return sha


def _observed_tip(ctx: StepContext, kind: str, detail: dict) -> dict | None:
    """After a failure part-way through: the tip this workflow provably left (the reset target reached, or its own
    commit verified by parent, message and paths), so a later step is not blocked by its own work. Anything else
    records no tip: the branch then no longer matches and a human inspects it."""
    try:
        status, _, tip = inspect_effect(ctx.git, {"kind": kind, "detail": detail})
        if kind == "git.commit":
            return _tip(tip, "commit (the step failed after it)") if status == "done" and tip else None
        now = head(ctx, ctx.worktree)
        return _tip(now, "reset (a later phase failed)") if now == detail["target"] else None
    except Exception:  # noqa: BLE001  best effort while an error is already being raised
        return None


def _close(ctx: StepContext, effect: int, status: str, outcome: str, *, tip: dict | None = None) -> None:
    try:  # the effect's outcome and the tip it leaves are one commit: a crash cannot separate them
        ctx.store.finish_effect(effect, status, redact(outcome)[:300], data=tip)
    except LeaseLost:
        pass  # fenced out: the next owner reconciles this intent under the same lock


# ---------------------------------------------------------------- reconciliation by the next owner
def inspect_effect(git, eff: dict) -> tuple[str, str, str | None]:
    """Classify an interrupted Git effect against its durable intent. Returns (status, outcome, tip).

    A commit counts as made only when HEAD's parent is the recorded parent, its message matches and it changed
    nothing outside the recorded paths; anything else is ambiguous and blocks the workflow for a human."""
    detail, kind = eff["detail"], eff["kind"]
    worktree = Path(detail.get("worktree", ""))
    if kind not in ("git.commit", "git.reset") or not worktree.is_dir():
        return "abandoned", "not inspectable; the step runs again from its start", None
    head_now = git.run(worktree, "rev-parse", "HEAD", check=False).output.strip()
    before = detail.get("head_before")
    if kind == "git.commit":
        if head_now == before:
            return "abandoned", "the commit was not made", before
        parent = git.run(worktree, "rev-parse", "HEAD^", check=False).output.strip()
        message = git.run(worktree, "log", "-1", "--format=%B", check=False).output.strip()
        changed = git.run(worktree, "diff", "--name-only", f"{before}..{head_now}", check=False).output.splitlines()
        # intents recorded before remediation carry no paths: those are judged by parent and message only
        paths_ok = "paths" not in detail or set(changed) <= {str(p).replace("\\", "/") for p in detail["paths"]}
        if parent == before and message == str(detail.get("message", "")).strip() and paths_ok:
            return "done", f"commit {head_now[:10]} was made before the interruption (parent and paths verified)", \
                head_now
        return "ambiguous", (f"HEAD is {head_now[:10]}, which is not this workflow's recorded commit on "
                             f"{(before or '?')[:10]}; a human must inspect the branch"), None
    clean = not git.run(worktree, "status", "--porcelain", check=False).output.strip()
    if head_now == detail.get("target") and clean:
        return "done", f"worktree is at {head_now[:10]} and clean", head_now
    if head_now in (detail.get("target"), before):
        return "abandoned", "reset incomplete; the step re-runs and resets again", head_now
    return "ambiguous", f"HEAD is {head_now[:10]}, neither the reset target nor where it started", None
