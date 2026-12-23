"""Ownership of managed Git worktrees (M1.5).

`git worktree add -B` resets an existing branch and `reset --hard` / `clean -fdq` destroy uncommitted work, so
System Factory may only apply them to a worktree it provably created for this workflow. Proof is a marker in the
worktree's private administrative directory (inside the target repository's Git directory, outside the working
tree, never committed and not writable through the role workspace), naming the installation, workflow, branch
and repository. A colliding branch or a foreign directory is reported and left untouched.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from .sandbox import Git

MARKER = "sf-owner.json"

# Repository-scoped Git configuration System Factory accepts. Everything else is refused before any Git effect:
# keys such as diff.external, diff.<driver>.textconv, filter.<driver>.*, core.fsmonitor, core.pager, include.* or
# credential helpers make Git start host programs during add, commit, diff, reset or worktree operations.
SAFE_REPO_CONFIG = re.compile(
    r"^(core\.(repositoryformatversion|filemode|bare|logallrefupdates|symlinks|ignorecase|precomposeunicode|"
    r"autocrlf|eol|safecrlf|longpaths|quotepath|checkstat|trustctime)"
    r"|remote\..+\.(url|pushurl|fetch|tagopt|prune|mirror)"
    r"|branch\..+\.(remote|merge|rebase|pushremote|description)"
    r"|user\.(name|email)|extensions\.(objectformat|worktreeconfig)|init\.defaultbranch|gc\.auto)$")


class OwnershipError(Exception):
    """The worktree or branch is not provably owned by this workflow. Nothing was changed."""


@dataclass(frozen=True, slots=True)
class Owner:
    installation: str
    workflow: int
    branch: str
    repo: str  # resolved path of the target repository

    def to_record(self) -> dict:
        return asdict(self)


def unsafe_repo_config(git: Git, repo: Path) -> list[str]:
    """Keys in the repository's own (local and worktree) configuration outside SAFE_REPO_CONFIG."""
    res = git.run(repo, "config", "--list", "--show-scope", check=False)
    if not res.ok:
        return [f"<unreadable configuration: {res.output.strip()[-200:]}>"]
    keys = []
    for line in res.output.splitlines():
        scope, _, entry = line.partition("\t")
        key = entry.split("=", 1)[0].strip().lower()
        if scope in ("local", "worktree") and key and not SAFE_REPO_CONFIG.match(key):
            keys.append(key)
    return sorted(set(keys))


def check_repo_config(git: Git, repo: Path) -> None:
    unsafe = unsafe_repo_config(git, repo)
    if unsafe:
        raise OwnershipError(f"repository {repo} has Git configuration that can run host programs or is not "
                             f"recognised: {', '.join(unsafe)}. Remove it or work from a clean clone.")


def git_dir(path: Path) -> Path | None:
    """The Git directory a checkout points at: the `.git` directory itself, or the target of a `.git` file."""
    dot = Path(path) / ".git"
    if dot.is_dir():
        return dot.resolve()
    if not dot.is_file():
        return None
    text = dot.read_text(encoding="utf-8", errors="replace").strip()
    if not text.startswith("gitdir:"):
        return None
    target = Path(text.split(":", 1)[1].strip())
    return (target if target.is_absolute() else (Path(path) / target)).resolve()


def _admin_dir(path: Path, owner: Owner) -> Path:
    """The worktree's administrative directory, which must be registered under the owner's repository."""
    if (Path(path) / ".git").is_dir():
        raise OwnershipError(f"{path} is a repository, not a managed worktree")
    admin = git_dir(path)
    repo_git = git_dir(Path(owner.repo))
    if admin is None or repo_git is None:
        raise OwnershipError(f"{path} is not a Git worktree of {owner.repo}")
    if admin.parent != (repo_git / "worktrees").resolve():
        raise OwnershipError(f"{path} belongs to another repository ({admin})")
    return admin


def read_owner(path: Path, owner: Owner) -> dict | None:
    marker = _admin_dir(path, owner) / MARKER
    if not marker.is_file():
        return None
    try:
        return json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def verify(path: Path, owner: Owner) -> None:
    """Raise OwnershipError unless `path` is this owner's managed worktree. Reads two small files, no Git calls."""
    found = read_owner(path, owner)
    if found != owner.to_record():
        raise OwnershipError(f"worktree {path} is not owned by workflow {owner.workflow} of this installation "
                             f"(marker: {found or 'missing'}); refusing to reset or clean it")


def _write_owner(path: Path, owner: Owner) -> None:
    with open(_admin_dir(path, owner) / MARKER, "w", encoding="utf-8", newline="\n") as f:
        json.dump(owner.to_record(), f, sort_keys=True)


def _branch_exists(git: Git, repo: Path, branch: str) -> bool:
    return git.run(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False).ok


def current_branch(git: Git, path: Path) -> str | None:
    res = git.run(path, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    return res.output.strip() if res.ok else None


_current_branch = current_branch


def branch_tip(git: Git, repo: Path, branch: str) -> str | None:
    res = git.run(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False)
    return res.output.strip() if res.ok else None


def _intent_matches(prior: dict | None, owner: Owner, path: Path) -> bool:
    return prior is not None and prior.get("owner") == owner.to_record() and prior.get("path") == str(path)


def _require_tip(git: Git, path: Path, expected: str | None) -> None:
    if not expected or git.out(path, "rev-parse", "HEAD") != expected:
        raise OwnershipError(f"worktree {path} is not at a recorded checkpoint; its commits are preserved")


def adopt_unmarked(git: Git, path: Path, owner: Owner, *, tip: str | None) -> None:
    """Write the marker for an unmarked worktree the caller has independent evidence it created.

    Callers: an interrupted creation with a matching persisted intent, or a workflow stored before M1 whose row
    already records exactly this path and branch. The tree must be registered under the owner's repository, carry no
    marker and be on the owner's branch."""
    if read_owner(path, owner) is not None or _current_branch(git, path) != owner.branch:
        raise OwnershipError(f"worktree {path} is not an unmarked checkout of {owner.branch}; refusing to adopt it")
    _require_tip(git, path, tip)
    _write_owner(path, owner)


def ensure(git: Git, repo: Path, path: Path, branch: str, base: str, owner: Owner, prior: dict | None,
           record: Callable[[dict], None], *, legacy: bool = False,
           tip: str | None = None) -> Literal["created", "reused", "adopted"]:
    """Create or reuse this workflow's worktree. `prior` is the persisted ownership record; `record` persists one.

    The intent is persisted before any Git effect, so an interruption between creating the worktree and writing
    its marker can be recognised on retry instead of being mistaken for a foreign tree. `legacy` states that the
    workflow row (stored before M1, without an ownership record) already names this path and branch. `tip` is the
    commit this workflow last left its branch at: a branch that moved elsewhere is not recreated or checked out
    (review H2). The caller holds the worktree and repository locks.
    """
    path = Path(path)
    check_repo_config(git, repo)
    if path.exists() and any(path.iterdir()):
        try:
            verify(path, owner)
        except OwnershipError:
            if not (_intent_matches(prior, owner, path) or (legacy and prior is None)):
                raise
            adopt_unmarked(git, path, owner, tip=tip or base)
            record({"owner": owner.to_record(), "path": str(path), "status": "owned",
                    "created_branch": bool((prior or {}).get("created_branch", legacy))})
            return "adopted"
        if _current_branch(git, path) != branch:
            raise OwnershipError(f"managed worktree {path} is not on {branch}; refusing to reset it")
        _require_tip(git, path, tip or base)
        return "reused"
    git.run(repo, "worktree", "prune")
    exists = _branch_exists(git, repo, branch)
    owned_branch = _intent_matches(prior, owner, path) and bool(prior and prior.get("created_branch"))
    if exists and not owned_branch:
        raise OwnershipError(f"branch {branch} already exists in {repo} and was not created by this workflow; "
                             "refusing to reset it (rename or delete it, or use a fresh data directory)")
    if exists:
        found, expected = branch_tip(git, repo, branch), tip or base
        if found != expected:
            raise OwnershipError(f"branch {branch} is at {(found or '?')[:10]}, not at {expected[:10]} where this "
                                 "workflow left it; refusing to check it out (its commits are preserved)")
    intent = {"owner": owner.to_record(), "path": str(path), "status": "intent",
              "created_branch": owned_branch or not exists}
    record(intent)
    if exists:
        git.run(repo, "worktree", "add", "-q", str(path), branch)  # our own branch: check out, never -B
    else:
        git.run(repo, "worktree", "add", "-q", "-b", branch, str(path), base)  # -b refuses an existing branch
    _write_owner(path, owner)
    record({**intent, "status": "owned"})
    return "created"
