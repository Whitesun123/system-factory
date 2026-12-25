"""Projects a person adds: a private copy of a folder of theirs, made only when they ask (D111).

The folder is read and never written to, and Git is never run with the settings of a repository found in it. What is
copied is what Git would add, without secrets, links and nested repositories. Before a copy is offered for work, its
tests run locked in like any other untrusted code. Every copy is a commit; workflows start from the one named in
`projects.json`. Clients of the API name a project and never a folder: only the desktop window and the command line do."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import Any

from . import gitops, worktrees
from .config import PROJECT_ROOT, Settings
from .context import PYTEST, pytest_counts
from .demo import _remove
from .execution import IsolationUnavailable, resolve_backend
from .redaction import _SHAPES
from .sandbox import CommandResult, Git, GitError

REGISTRY = "projects.json"
MAX_FILES, MAX_FILE_BYTES, MAX_BYTES = 5_000, 5_000_000, 200_000_000
NO_TESTS = 5  # pytest's exit code when it finds none
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
RESERVED = {"con", "prn", "aux", "nul", *(f"{d}{n}" for d in ("com", "lpt") for n in range(1, 10))}
NEVER = ("node_modules/", ".venv/", "venv/", "__pycache__/", ".pytest_cache/", ".mypy_cache/", ".ruff_cache/", ".tox/",
         "*.pyc")  # even when the project's own .gitignore does not name them
SECRETS = (".env", ".env.*", "*.env", ".envrc", "*credentials*", "service-account*.json", "service_account*.json", "kubeconfig",
           "*.tfstate", "*.tfstate.*", "*.pem", "*.key", "*.pfx", "*.p12", "*.ppk", "*.jks", "*.keystore", "*.kdbx", "id_rsa*",
           "id_dsa*", "id_ecdsa*", "id_ed25519*", ".netrc", "_netrc", ".pypirc", ".npmrc", ".git-credentials",
           "secrets.json", "secrets.toml", "secrets.yaml", "secrets.yml")
NO_SECRETS = (".env.example", ".env.sample", ".env.template", "example.env", "sample.env")
SECRET_FOLDERS = {".aws", ".ssh", ".azure", ".gnupg", ".kube", ".docker"}
CODE_WITH_ANY_NAME = (".py", ".pyi", ".md")  # `credentials.py` is code; its content is still looked at
# what agents read and edit has LF line ends in the copy, as in the included projects; the folder itself stays as it is
# and is always shown to the person who decides, whatever the project's own .gitattributes say
ATTRIBUTES = "* -ident !filter\n" + "".join(f"*.{x} text eol=lf diff !working-tree-encoding\n" for x in ("py", "pyi", "md", "toml", "cfg", "ini"))


SRC = "This project keeps its code in a folder named src. That layout is not supported yet."
UPDATING = "sf-updating"  # in our repository, while an update moves its files


class ProjectProblem(ValueError):
    """Why a folder cannot be used, in words for the person who chose it."""


class FolderChanged(ProjectProblem):
    """Other files would be copied than the person was shown."""


FAILURES = (ProjectProblem, GitError, OSError, IsolationUnavailable, worktrees.OwnershipError, gitops.LockTimeout,
            subprocess.SubprocessError)  # what looking, adding and removing can end with


@dataclass(frozen=True)
class Entry:
    id: str
    source: str
    base_commit: str
    files: int
    tests: int | None  # None: the project has none
    copied_at: float
    removed: bool = False

    @property
    def summary(self) -> str:
        tests = f"{self.tests} test{'s' * (self.tests != 1)} passed" if self.tests else "no tests yet"
        return f"Your project: {self.files} file{'s' * (self.files != 1)}, {tests}, copied {time.strftime('%Y-%m-%d', time.localtime(self.copied_at))}"


@dataclass(frozen=True)
class Selection:
    files: tuple[str, ...]
    size: int
    left_out: tuple[tuple[str, str], ...]  # path and reason
    suspicious: tuple[str, ...] = field(default=())  # copied, but they seem to hold a key

    @property
    def seen(self) -> str:
        """Names what the person was shown: which files, and which of them seem to hold a key."""
        return hashlib.sha256(json.dumps([self.files, self.suspicious]).encode()).hexdigest()


# ---- the registry
def entries(settings: Settings, *, strict: bool = False) -> dict[str, Entry]:
    """What was added, removed ones included. An unreadable registry offers nothing, and is never written over."""
    path = settings.data_dir / REGISTRY
    try:
        found = [Entry(**e) for e in json.loads(path.read_text(encoding="utf-8"))["projects"]]
        if not all(_valid(e) for e in found):
            raise ValueError("an entry is not valid")
        return {e.id: e for e in found}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        if strict:
            raise ProjectProblem(f"The list of your projects cannot be read: {REGISTRY} in the data folder. Correct or "
                                 "move that file first.") from e
        print(f"{REGISTRY} cannot be read, so added projects are not offered: {type(e).__name__}", file=sys.stderr)
        return {}


def _valid(e: Entry) -> bool:
    return (isinstance(e.source, str) and isinstance(e.removed, bool) and isinstance(e.copied_at, (int, float))
            and isinstance(e.files, int) and (e.tests is None or isinstance(e.tests, int))
            and bool(NAME.fullmatch(e.id)) and bool(re.fullmatch(r"[0-9a-f]{40,64}", e.base_commit)))


def _store(settings: Settings, entry: Entry) -> None:
    with gitops.file_lock(gitops.lock_dir(settings) / "projects.lock"):
        known = {**entries(settings, strict=True), entry.id: entry}
        path = settings.data_dir / REGISTRY
        partial = path.with_suffix(".tmp")
        partial.write_text(json.dumps({"version": 1, "projects": [asdict(e) for e in known.values()]}, indent=2) + "\n",
                           encoding="utf-8", newline="\n")
        _patiently(lambda: partial.replace(path))


def remove(settings: Settings, ident: str) -> None:
    """No longer offered. The copy stays, because workflows and their evidence refer to it."""
    entry = entries(settings, strict=True).get(ident)
    if entry is None or entry.removed:
        raise ProjectProblem(f"There is no added project named {ident}.")
    _store(settings, replace(entry, removed=True))


# ---- which folder, which name
def _folder(settings: Settings, chosen: str) -> Path:
    if not chosen.strip():
        raise ProjectProblem("Choose the folder of your project.")
    folder = Path(chosen.strip())
    if not folder.is_absolute() or not folder.is_dir():
        raise ProjectProblem("This folder does not exist.")
    folder = folder.resolve()
    home = Path.home().resolve()
    if folder == Path(folder.anchor) or folder == home or folder in home.parents:
        raise ProjectProblem("Choose the folder of one project, not a whole drive or your personal folder.")
    for own in (settings.data_dir.resolve(), PROJECT_ROOT.resolve()):
        if folder == own or own in folder.parents or folder in own.parents:
            raise ProjectProblem("This folder belongs to System Factory or contains it. Choose the folder of your project.")
    return folder


def _taken(settings: Settings, known: dict[str, Entry], name: str) -> bool:
    from .projects import PROJECTS  # imports this module
    return name in PROJECTS or name in known or name in RESERVED or (settings.repos_dir / name).exists()


def _name(settings: Settings, known: dict[str, Entry], folder: Path, wanted: str) -> str:
    """The name asked for, or one made from the folder's name."""
    if wanted:
        if not NAME.fullmatch(wanted):
            raise ProjectProblem("A name has up to 40 small letters, digits, - and _, and begins with a letter or digit.")
        if _taken(settings, known, wanted):
            raise ProjectProblem(f"The name {wanted} is already used. Choose another one.")
        return wanted
    made = re.sub(r"[^a-z0-9_-]+", "-", folder.name.lower()).strip("-_")[:36] or "project"
    return next(n for n in (made, *(f"{made}-{i}" for i in range(2, 1000))) if not _taken(settings, known, n))


def _find(settings: Settings, folder: str, ident: str) -> tuple[Path, str, Entry | None]:
    """The folder, the project's name and what is stored of it. A folder that was added before keeps its name."""
    known = entries(settings, strict=True)
    if not folder and ident:
        if ident not in known:
            raise ProjectProblem(f"There is no added project named {ident}.")
        folder = known[ident].source
    path = _folder(settings, folder)
    before = next((e for e in known.values() if os.path.normcase(e.source) == os.path.normcase(str(path))), None)
    if before:
        if ident not in ("", before.id):
            raise ProjectProblem(f"This folder was added before as {before.id} and keeps that name.")
        return path, before.id, before
    return path, _name(settings, known, path, ident), None


# ---- what is copied
def _why_left_out(root: Path, rel: str, real: dict[Path, bool]) -> str | None:
    if rel.endswith("/"):
        return "another Git repository"
    path, name = root / rel, PurePosixPath(rel).name.lower()
    named = any(fnmatchcase(name, p) for p in SECRETS) and not name.endswith(CODE_WITH_ANY_NAME) and name not in NO_SECRETS
    if named or SECRET_FOLDERS & {p.lower() for p in PurePosixPath(rel).parts[:-1]}:
        return "may hold passwords or keys"
    if path.parent not in real:
        real[path.parent] = os.path.normcase(os.path.realpath(path.parent)) == os.path.normcase(path.parent)
    if not real[path.parent] or path.is_symlink():
        return "a link"
    try:
        size = path.lstat().st_size
    except OSError:
        return "cannot be read"
    return f"larger than {MAX_FILE_BYTES // 1_000_000} MB" if size > MAX_FILE_BYTES else None


def _holds_key(path: Path) -> bool:
    try:
        text = path.read_bytes()[:1_000_000].decode("utf-8", "ignore")
    except OSError:
        return False
    return any(rx.search(text) for rx, label in _SHAPES if label.startswith("<redacted:"))


def select(git: Git, repo: Path, root: Path) -> Selection:
    """What Git would add from `root`. `repo` is a repository of ours, so none of the folder's own settings are used."""
    ignore = [arg for pattern in NEVER for arg in ("-x", pattern)]
    # a part of a larger repository also obeys the .gitignore files above it, and what the person excluded only locally
    home = Path.home().resolve()
    above = [p for p in root.parents if p != home and p not in home.parents]  # one that holds the settings of a person is not meant
    top = next((p for p in (root, *above) if (p / ".git").exists()), root)
    local = _local_excludes(top)
    if local:
        ignore += ["-X", str(local)]
    listed = git.listing(root, "ls-files", "-z", "--others", "--exclude-standard", *ignore,
                         extra_env=_outside(repo, top, repo / "no-index"))
    real: dict[Path, bool] = {}
    kept, left, size = [], [], 0
    for rel in filter(None, listed.split("\0")):
        why = _why_left_out(root, rel, real)
        if why:
            left.append((rel, why))
            continue
        kept.append(rel)
        size += (root / rel).lstat().st_size
        if len(kept) > MAX_FILES or size > MAX_BYTES:
            raise ProjectProblem(f"This folder is too large: more than {MAX_FILES} files or {MAX_BYTES // 1_000_000} MB. "
                                 "Choose a smaller part, or name what is not needed in a .gitignore file.")
    code = [f for f in kept if f.endswith(".py")]
    if not code:
        raise ProjectProblem("There is no Python file in this folder. Only Python projects can be used." if top == root else
                             "There is no Python file in this folder, or the repository it belongs to ignores them.")
    if all(f.startswith(("src/", "tests/", "test/")) or "/" not in f for f in code) and any(
            f.startswith("src/") and f != "src/__init__.py" for f in code) and "src/__init__.py" not in code:
        raise ProjectProblem(SRC)
    return Selection(tuple(kept), size, tuple(left), tuple(f for f in kept if _holds_key(root / f)))


def _local_excludes(top: Path) -> Path | None:
    """The repository's own list beside its .gitignore. In a further worktree or a submodule `.git` is a file that says
    where the repository is. A place on the network is never opened."""
    def follow(base: Path, text: str) -> Path | None:
        return None if text.replace("\\", "/").startswith("//") else base / text
    where: Path | None = top / ".git"
    try:
        if where and where.is_file():
            where = follow(top, where.read_text(encoding="utf-8").strip().removeprefix("gitdir:").strip())
        if where and (where / "commondir").is_file():
            where = follow(where, (where / "commondir").read_text(encoding="utf-8").strip())
        found = where / "info" / "exclude" if where else None
        return found if found and found.is_file() else None
    except (OSError, ValueError):
        return None


def _outside(repo: Path, tree: Path, index: Path) -> dict[str, str]:
    """Our repository looking at another folder. A `.git` inside that folder is never opened."""
    return {"GIT_DIR": str(repo / ".git"), "GIT_WORK_TREE": str(tree), "GIT_INDEX_FILE": str(index),
            "GIT_LITERAL_PATHSPECS": "1"}


@contextmanager
def _scratch(settings: Settings) -> Iterator[tuple[Git, Path]]:
    """A folder of our own with an empty repository in it."""
    settings.ensure_dirs()
    place = settings.data_dir / "imports"
    place.mkdir(exist_ok=True)
    for old in place.iterdir():  # what an interrupted addition left behind
        if time.time() - old.stat().st_mtime > 3600:
            _discard(old)
    scratch, git = Path(tempfile.mkdtemp(dir=place)), Git(settings.empty_gitconfig)
    try:
        repo = scratch / "repo"
        repo.mkdir()
        git.run(repo, "init", "-q", "-b", "main")
        git.run(repo, "config", "core.longpaths", "true")
        (repo / ".git" / "info").mkdir(exist_ok=True)
        (repo / ".git" / "info" / "attributes").write_text(ATTRIBUTES, encoding="ascii", newline="\n")
        yield git, scratch
    finally:
        _discard(scratch)


def _discard(path: Path) -> None:
    try:
        _remove(path)
    except OSError:
        shutil.rmtree(path, ignore_errors=True)  # the rest goes at a later addition


# ---- what the person is shown first
def look(settings: Settings, folder: str = "", ident: str = "") -> dict[str, Any]:
    """What would be copied. Changes nothing and runs nothing of the project."""
    root, name, before = _find(settings, folder, ident)
    with _scratch(settings) as (git, scratch):
        found = select(git, scratch / "repo", root)
    return {"id": name, "folder": str(root), "known": before is not None and not before.removed,
            "named": before is not None, "files": len(found.files),
            "bytes": found.size, "left_out": [f"{p}: {why}" for p, why in found.left_out],
            "suspicious": list(found.suspicious), "seen": found.seen}


# ---- adding and updating
def add(settings: Settings, folder: str = "", ident: str = "", seen: str = "") -> Entry:
    """Copy the folder as it is now, run its tests locked in, and offer the copy for work. If anything is wrong, nothing
    is offered, and an earlier copy stays in use. `seen` is what `look` showed the person."""
    root, name, before = _find(settings, folder, ident)
    if before and not (settings.repos_dir / name).exists():
        before = None  # the copy is gone: make it anew
    with _scratch(settings) as (git, scratch):
        found = select(git, scratch / "repo", root)
        if seen and seen != found.seen:
            raise FolderChanged("The files in the folder have changed since they were shown.")
        repo = settings.repos_dir / name if before else scratch / "repo"
        if before:
            with gitops.repo_lock(settings, repo):
                _untouched(git, repo, before)
        commit = _commit(git, scratch, repo, root, found, before)
        _export(git, repo, commit, scratch)
        tests = _tests(settings, scratch / "check", found)
        entry = Entry(name, str(root), commit, len(found.files), tests, time.time())
        with gitops.repo_lock(settings, settings.repos_dir / name):
            if before:
                _update(settings, git, repo, before, entry)
            else:
                _create(settings, git, repo, entry)
        return entry


def _create(settings: Settings, git: Git, made: Path, entry: Entry) -> None:
    git.run(made, "update-ref", "refs/heads/main", entry.base_commit)
    git.run(made, "reset", "-q", "--hard", "main")
    place = settings.repos_dir / entry.id
    if place.exists():
        raise ProjectProblem(f"The name {entry.id} was taken in the meantime. Try again.")
    _patiently(lambda: made.rename(place))
    try:
        _store(settings, entry)
    except (OSError, ProjectProblem):
        _discard(place)  # otherwise the name would stay taken by a project that nobody is offered
        raise


def _update(settings: Settings, git: Git, repo: Path, before: Entry, entry: Entry) -> None:
    """Both were looked at before the tests ran, so they are looked at again."""
    if entries(settings, strict=True).get(entry.id) != before:
        raise ProjectProblem(f"{entry.id} was changed in the meantime. Try again.")
    _untouched(git, repo, before)
    mark = repo / ".git" / UPDATING
    mark.write_text(json.dumps([before.base_commit, entry.base_commit]), encoding="utf-8")
    try:
        _store(settings, entry)  # first: a `main` that stays behind is harmless, one that is ahead is not
    except (OSError, ProjectProblem, gitops.LockTimeout):
        mark.unlink()  # nothing has moved
        raise
    try:
        git.run(repo, "update-ref", "refs/heads/main", entry.base_commit)
        git.run(repo, "reset", "-q", "--hard", "main")
    except GitError as e:
        raise ProjectProblem("New workflows use the new state, but the files of the copy could not all be replaced. "
                             "Perhaps a program has one open. Close it and update again.") from e
    mark.unlink()


def _finish(git: Git, repo: Path, before: Entry) -> None:
    """End an update of ours that was interrupted while it moved the files. Only what is in the old or the new state is
    replaced; anything else is somebody's work and is left for `_untouched` to report. The caller holds the lock."""
    mark = repo / ".git" / UPDATING
    try:
        states = json.loads(mark.read_text(encoding="utf-8"))
        old, new = str(states[0]), str(states[1])
    except FileNotFoundError:
        return
    except (ValueError, LookupError, TypeError):
        mark.unlink()  # cut off while it was written, so before anything moved
        return
    for left in ("index.lock", "HEAD.lock", "refs/heads/main.lock"):  # of a Git of ours that was ended
        (repo / ".git" / left).unlink(missing_ok=True)
    if git.out(repo, "symbolic-ref", "HEAD") != "refs/heads/main" or git.out(repo, "rev-parse", "main") not in (old, new) \
            or before.base_commit not in (old, new):
        return
    ours = {line for state in (old, new) for line in _blobs(git, repo, state)}
    git.run(repo, "read-tree", before.base_commit)
    listed = git.listing(repo, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all", extra_env={}).split("\0")
    there = {line[3:] for line in listed if line and (repo / line[3:]).exists()}  # a file can be listed twice
    if any((name, _blob(repo / name)) not in ours for name in there):
        return
    for name in there:
        (repo / name).unlink()
    git.run(repo, "update-ref", "refs/heads/main", before.base_commit)
    git.run(repo, "reset", "-q", "--hard", "main")
    mark.unlink()


def _blobs(git: Git, repo: Path, commit: str) -> Iterator[tuple[str, str]]:
    for line in filter(None, git.listing(repo, "ls-tree", "-r", "-z", commit, extra_env={}).split("\0")):
        about, name = line.split("\t", 1)
        yield name, about.split()[2]


def _blob(path: Path) -> str:
    data = path.read_bytes()
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def _untouched(git: Git, repo: Path, before: Entry) -> None:
    """Nothing that somebody changed in our copy by hand is thrown away."""
    worktrees.check_repo_config(git, repo)
    _finish(git, repo, before)
    if git.out(repo, "status", "--porcelain") or git.out(repo, "symbolic-ref", "HEAD") != "refs/heads/main" or \
            not git.run(repo, "merge-base", "--is-ancestor", "main", before.base_commit, check=False).ok:
        raise ProjectProblem(f"Somebody changed the copy of {before.id} in the data folder. Save those changes elsewhere and "
                             "undo them there, then update again.")


def _commit(git: Git, scratch: Path, repo: Path, root: Path, found: Selection, before: Entry | None) -> str:
    env = _outside(repo, root, scratch / "index")
    names = scratch / "names"
    names.write_bytes(b"\0".join(f.encode("utf-8") for f in found.files))
    try:
        git.run(root, "add", "--force", f"--pathspec-from-file={names}", "--pathspec-file-nul", extra_env=env)
    except GitError as e:
        raise ProjectProblem("The folder could not be copied. Perhaps a file changed or is locked: try again.") from e
    tree = git.run(root, "write-tree", extra_env=env).output.strip()
    if before and git.out(repo, "rev-parse", f"{before.base_commit}^{{tree}}") == tree:
        return before.base_commit
    parent = ["-p", before.base_commit] if before else []
    return git.out(repo, "commit-tree", tree, *parent, "-m", "Copy of the project's folder")


def _export(git: Git, repo: Path, commit: str, scratch: Path) -> None:
    """The files of the copy, without a repository around them, for the first run of the tests."""
    env, target = {"GIT_INDEX_FILE": str(scratch / "check-index")}, scratch / "check"
    target.mkdir()
    git.run(repo, "read-tree", commit, extra_env=env)
    git.run(repo, "checkout-index", "--all", f"--prefix={target.as_posix()}/", extra_env=env)


def _tests(settings: Settings, work: Path, found: Selection) -> int | None:
    """How many tests passed, None when there are none. A project whose own tests fail cannot show that a change is good."""
    try:
        backend = resolve_backend(settings.isolation, True)
    except IsolationUnavailable as e:
        raise ProjectProblem(f"The tests cannot run, because the chosen protection is not available: {e}") from e
    result = backend.run_python(list(PYTEST), workdir=work, ro_dirs={}, timeout=settings.command_timeout_seconds,
                                should_stop=None)
    if result.exit_code == NO_TESTS and not result.timed_out:
        return None
    if not result.ok:
        raise ProjectProblem(_why_failed(result, found, settings.command_timeout_seconds))
    return pytest_counts(result.output)["passed"] or 0


def _why_failed(result: CommandResult, found: Selection, seconds: float) -> str:
    if result.timed_out:
        return f"The project's own tests took longer than {seconds:.0f} seconds. They have to pass before work can start."
    missing = re.search(r"No module named '([A-Za-z_]\w*)", result.output)
    if missing and any(f.startswith((f"src/{missing[1]}/", f"src/{missing[1]}.py")) for f in found.files):
        return SRC
    if missing and not any(PurePosixPath(f).parts[0] in (missing[1], f"{missing[1]}.py") for f in found.files):
        return (f"The project needs the package {missing[1]}, which is not available where code is tested. Only Python's own "
                "library and pytest are. Projects that need other packages cannot be used yet.")
    tail = "\n".join(result.output.strip().splitlines()[-12:])[-1500:]
    return ("The project's own tests do not pass. They have to pass before work can start. They ran without network and "
            f"without access to your other files.\n\n{tail}")


def _patiently(move: Callable[[], object]) -> None:
    """Windows refuses while somebody has a file open: a reader of the list, or a virus scanner."""
    for wait in (0.1, 0.3, 1.0, 2.0):
        try:
            move()
            return
        except PermissionError:
            time.sleep(wait)
    move()
