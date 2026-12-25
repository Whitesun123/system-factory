"""The protection built into Windows, for the desktop program: model-written code runs in an AppContainer (`winlock`).

It is chosen by the person in the setup window and never replaces Docker by itself. What the code gets: a small Python of
its own, its worktree and probes to read, and an empty folder to write in. Each workflow has an identity of its own, so
one cannot read another, and a hidden check has one that differs from that of the code it checks. Before the first use the lock is tried out; if it does not hold, nothing runs.

Weaker than a container in one way: the code shares Windows itself, and may read what Windows shows to every app."""
from __future__ import annotations

import hashlib
import os
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import replace
from pathlib import Path
from typing import Any

from . import config as config_mod
from . import leftovers, winlock
from .sandbox import CommandResult

EVERY_APP = "*S-1-15-2-1"  # Windows' name for all AppContainers
LEFT_OUT = ("site-packages", "test", "tests", "idlelib", "tkinter", "turtledemo", "ensurepip", "venv")
PACKAGES = ("pytest", "_pytest", "pluggy", "iniconfig", "packaging", "pygments", "colorama")
SITE = Path(__file__).with_name("lock_site.py")
MEMORY, PROCESSES, SCRATCH_BYTES = 512 << 20, 128, 64 << 20  # as in the Docker sandbox
SCRATCH_ENTRIES, FREE_BYTES, CLOSED_LOOKS = 20_000, 1 << 30, 5
GRANT_SECONDS, REMOVE_SECONDS = 120, 3
OWNER = "owner.txt"
LEFT = "code left temporary files that could not be removed. An administrator has to delete this folder before anything else runs: {}"
CHECK = ".check"  # ends the identity of a hidden check
PREFIX = "SystemFactory."
SELF_TEST = """
import os, socket, sys
secret, work = sys.argv[1:3]
def locked_in():
    try: socket.create_connection(("192.0.2.1", 9), 1)  # an address for examples
    except PermissionError: return True  # any other answer came from the network, or from having none
    except OSError: return False
    return False
def refused(action):
    try: action()
    except OSError: return True
    return False
def alone(port):
    try: socket.create_connection(("127.0.0.1", port), 1)
    except OSError: return True
    return False
held = [refused(lambda: open(secret)), refused(lambda: open(os.path.join(work, "new"), "w")),
        alone(int(sys.argv[3])), locked_in(),
        refused(lambda: os.listdir(os.path.dirname(secret)))]
import tempfile
open(os.devnull).close()  # pytest cannot start without it
with tempfile.TemporaryFile() as f: f.write(b"x")
print("HELD" if all(held) else f"BROKEN {held}")
"""


class AppContainerBackend:
    name, isolation = "appcontainer", "appcontainer"
    _states: dict[Path, tuple[bool, str, str | None]] = {}
    _sessions: dict[Path, Path] = {}
    _lock = threading.RLock()
    _running: Counter[str] = Counter()

    def __init__(self, place: Path | None = None, source: Path | None = None, packages: Path | None = None):
        """`source` is the Python to take, by default the one inside the desktop program."""
        self.place = (place or config_mod.Settings.from_env().data_dir / "sandbox").resolve()
        packaged = (config_mod.PROJECT_ROOT / "BUILD.json").is_file()
        self.source = source or (Path(sys.base_prefix) if packaged else None)
        self.packages = packages or (self.source / "Lib" / "site-packages" if self.source else None)
        self._granted: set[tuple[Path, str]] = set()

    # ---- before the first use
    def available(self) -> tuple[bool, str]:
        with self._lock:
            if self.place not in self._states:
                self._states[self.place] = self._prepare()
            ok, why, _ = self._states[self.place]
            return ok, why

    def image_ref(self) -> str | None:
        """Names the Python by its content, as a Docker image is named."""
        self.available()
        return self._states[self.place][2]

    def _prepare(self) -> tuple[bool, str, str | None]:
        if sys.platform != "win32":
            return False, "the protection built into Windows needs Windows", None
        if self.source is None or self.packages is None:
            return False, "the protection built into Windows is part of the desktop program only; use Docker here", None
        try:
            self.place.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(self.place).free < FREE_BYTES:
                return False, f"the drive of {self.place} is almost full: 1 GiB must be free", None
            digest = self._python(self.source, self.packages)
            problem = self._try_out()
        except (OSError, subprocess.SubprocessError) as e:
            return False, f"the protection built into Windows could not be set up: {e}", None
        if problem:
            return False, f"the protection built into Windows does not hold here: {problem}", None
        version = ".".join(map(str, sys.version_info[:3]))
        return True, "locked in by Windows (AppContainer)", f"windows-appcontainer:python-{version}@sha256:{digest}"

    def _python(self, source: Path, packages: Path) -> str:
        wanted = _selection(source, packages)
        digest = _digest(wanted)
        self._home = self.place / f"python-{digest[:16]}"
        if not self._home.is_dir() or _digest({f.relative_to(self._home).as_posix(): f for f in self._home.rglob("*")
                                               if f.is_file()}) != digest:
            for old in self.place.glob("python-*"):
                shutil.rmtree(old)
            partial = self.place / f"new-{uuid.uuid4().hex[:8]}"
            for name, file in wanted.items():
                (partial / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, partial / name)
            partial.replace(self._home)
        self._tidy()
        _grant(self._home, EVERY_APP, "(OI)(CI)(RX)")
        return digest

    def _try_out(self) -> str | None:
        folder = self._session() / f"trial-{uuid.uuid4().hex[:8]}"
        (folder / "work").mkdir(parents=True)
        secret = folder / "secret.txt"
        secret.write_text("secret", encoding="utf-8")
        listener = socket.create_server(("127.0.0.1", 0))  # somebody really listens: only the lock can refuse
        try:
            done = self._run(["-c", SELF_TEST, str(secret), str(folder / "work"), str(listener.getsockname()[1])],
                             folder / "work", {}, 60, None, {})
        finally:
            listener.close()
            _remove(folder)
        return None if done.exit_code == 0 and done.output.strip() == "HELD" else done.output.strip()[-300:] or f"code {done.exit_code}"

    # ---- one command
    def _ready(self) -> None:
        from .execution import IsolationUnavailable
        ok, why = self.available()
        if not ok:
            raise IsolationUnavailable(why)
        self._home = next(self.place.glob("python-*"))

    def run_python(self, args: list[str], *, workdir: Path, ro_dirs: dict[Path, str], timeout: float,
                   should_stop: Callable[[], None] | None, env: dict[str, str] | None = None) -> CommandResult:
        extra = dict(env or {})
        if any(not k.startswith("SF_") for k in extra):
            raise ValueError("only SF_* variables may be passed into the sandbox")
        self._ready()
        return self._run(args, Path(workdir).resolve(), ro_dirs, timeout, should_stop, extra)

    def run_apart(self, args: list[str], partner: list[str], *, workdir: Path, ro_dirs: dict[Path, str], timeout: float,
                  should_stop: Callable[[], None] | None, env: dict[str, str]) -> CommandResult:
        """Two programs that talk through pipes. `partner` holds untrusted code and gets nothing of `env`; the first has an
        identity of its own, so its processes, threads and files are out of the partner's reach."""
        self._ready()
        return self._run(args, Path(workdir).resolve(), ro_dirs, timeout, should_stop, env, partner)

    def _run(self, args: list[str], work: Path, readable: dict[Path, str], timeout: float,
             should_stop: Callable[[], None] | None, extra: dict[str, str], partner: list[str] | None = None) -> CommandResult:
        name = PREFIX + hashlib.sha256(str(work).lower().encode()).hexdigest()[:32]
        folder = self._session() / uuid.uuid4().hex[:12]
        given = folder / "given"
        given.mkdir(parents=True)
        renamed = {}
        for path in map(Path, readable):
            if not path.is_dir():  # a file of this program: its folder stays closed
                shutil.copyfile(path, given / path.name)
                renamed[str(path)] = str(given / path.name)
        folders = [p.resolve() for p in map(Path, readable) if p.is_dir()]

        def program(name: str, arguments: list[str], extra: dict[str, str]) -> tuple[winlock.Program, Path]:
            identity, scratch = winlock.Identity(name), folder / ("check" if name.endswith(CHECK) else "tmp")
            # Windows itself points TEMP of an AppContainer here, below the LOCALAPPDATA it is given
            (scratch / "Packages" / name.lower() / "AC" / "Temp").mkdir(parents=True)
            self._once(work.parent, EVERY_APP, "(RA,S,X)")  # its attributes, not its content: pytest looks for packages above
            for path in (work, *folders):
                self._once(path, f"*{identity.text}", "(OI)(CI)(RX)")
            _grant(given, f"*{identity.text}", "(OI)(CI)(RX)")
            _grant(scratch, f"*{identity.text}", "(OI)(CI)(M)")
            argv = [str(self._home / "python.exe"), *(renamed.get(a, a) for a in arguments)]
            return winlock.Program(identity, argv, self._environment(work, scratch, extra)), scratch
        try:
            main, scratch = program(name + (CHECK if partner else ""), args, extra)
            other = None
            if partner:
                other, scratch = program(name, partner, {})  # the scratch of the untrusted one is watched
            with ExitStack() as registered:
                for each in filter(None, (main, other)):
                    registered.enter_context(self._registered(each.identity, folder))
                done = winlock.run(main, work, partner=other, timeout=timeout, should_stop=should_stop, memory=MEMORY,
                                   processes=PROCESSES, watch=ScratchWatch(scratch))
        except BaseException:
            _remove(folder)
            raise
        if not _remove(folder):
            why = LEFT.format(folder)
            with self._lock:  # no further run may add to it
                self._states[self.place] = (False, why, None)
            return replace(done, exit_code=-1, output=f"{done.output}\n[stopped: {why}]")
        return done

    # ---- the folders of the runs of one process
    def _session(self) -> Path:
        with self._lock:
            session = self._sessions.get(self.place)
            if session is None:
                session = self.place / "runs" / uuid.uuid4().hex[:12]
                session.mkdir(parents=True)
                (session / OWNER).write_text(leftovers.owner(), encoding="utf-8")
                self._sessions[self.place] = session
            return session

    def _tidy(self) -> None:
        """After a process that was killed. Another one that still runs, such as the server beside the setup window, is left alone."""
        for owner in self.place.glob(f"runs/*/{OWNER}"):
            if leftovers.gone(owner.read_text(encoding="utf-8")):
                for left in owner.parent.glob(f"*/{PREFIX}*"):
                    winlock.unregister(left.name)
                if not _remove(owner.parent):
                    raise OSError(LEFT.format(owner.parent))

    @contextmanager
    def _registered(self, identity: winlock.Identity, folder: Path) -> Iterator[None]:
        """While at least one of its commands runs. The name in `folder` lets the next start clean up after a crash."""
        (folder / identity.name).touch()
        with self._lock:
            if not self._running[identity.name]:
                identity.register()
            self._running[identity.name] += 1
        try:
            yield
        finally:
            with self._lock:
                self._running[identity.name] -= 1
                if not self._running[identity.name]:
                    winlock.unregister(identity.name)

    def _once(self, path: Path, who: str, rights: str) -> None:
        with self._lock:
            if (path, who) not in self._granted:
                _grant(path, who, rights)
                self._granted.add((path, who))

    def _environment(self, work: Path, scratch: Path, extra: dict[str, str]) -> dict[str, str]:
        root = os.environ.get("SYSTEMROOT", r"C:\Windows")
        return {"SYSTEMROOT": root, "PATH": f"{self._home};{root}\\System32", "TEMP": str(scratch), "TMP": str(scratch),
                "LOCALAPPDATA": str(scratch), "USERPROFILE": str(scratch), "HOME": str(scratch), "PYTHONPATH": str(work),
                "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", **extra}


def _selection(source: Path, packages: Path) -> dict[str, Path]:
    """The files of the small Python: the interpreter, its library, and the test runner."""
    chosen = {f.name: f for f in source.iterdir() if f.suffix.lower() in (".exe", ".dll")}
    chosen["Lib/site-packages/sitecustomize.py"] = SITE
    if (packages / "py.py").is_file():  # a part of pytest
        chosen["Lib/site-packages/py.py"] = packages / "py.py"
    folders = [(source / "DLLs", "DLLs"), (source / "Lib", "Lib"), *((packages / p, f"Lib/site-packages/{p}") for p in PACKAGES)]
    for folder, name in folders:
        for f in folder.rglob("*") if folder.is_dir() else ():
            inner = f.relative_to(folder)
            if f.is_file() and not (name == "Lib" and inner.parts[0] in LEFT_OUT):
                chosen[f"{name}/{inner.as_posix()}"] = f
    return chosen


def _digest(files: dict[str, Path]) -> str:
    total = hashlib.sha256()
    for name in sorted(files):
        total.update(f"{name}\0{hashlib.sha256(files[name].read_bytes()).hexdigest()}\n".encode())
    return total.hexdigest()


def _grant(path: Path, who: str, rights: str) -> None:
    done = subprocess.run(["icacls", str(path), "/grant", f"{who}:{rights}", "/Q"], capture_output=True, timeout=GRANT_SECONDS,
                          stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if done.returncode:
        raise OSError(f"access to {path} could not be set (is the drive formatted with NTFS?)")


def _long(path: Path) -> str:
    """A form without the limit of 260 characters: what lies deeper would look as if it were not there."""
    return "\\\\?\\" + str(path) if sys.platform == "win32" else str(path)


def _remove(folder: Path) -> bool:
    """Also what is read only. False when something is left."""
    def again(action: Callable[[str], None], path: str, _: object) -> None:
        with suppress(OSError):
            os.chmod(path, stat.S_IWRITE)
            action(path)
    handler: Any = {"onexc" if sys.version_info >= (3, 12) else "onerror": again}
    end = time.monotonic() + REMOVE_SECONDS
    while folder.exists():
        shutil.rmtree(_long(folder), **handler)
        if folder.exists():
            if time.monotonic() > end:  # a virus scanner may hold a file for a moment
                return False
            time.sleep(0.1)
    return True


class ScratchWatch:
    """Looks at what untrusted code writes. The code may try to hide it or to keep the watcher busy: links are not followed,
    the number of files has a limit, and what cannot be looked at counts as a broken limit."""

    def __init__(self, scratch: Path):
        self.scratch, self.next, self.closed = scratch, 0.0, 0

    def __call__(self, ended: bool) -> str | None:
        now = time.monotonic()
        if now < self.next and not ended:
            return None
        used, entries, closed = self._look()
        self.next = time.monotonic() + 10 * (time.monotonic() - now)  # at most a tenth of the time
        self.closed = self.closed + 1 if closed else 0
        if used > SCRATCH_BYTES:
            return f"more than {SCRATCH_BYTES >> 20} MiB of temporary files"
        if entries > SCRATCH_ENTRIES:
            return f"more than {SCRATCH_ENTRIES} temporary files"
        if closed and (ended or self.closed >= CLOSED_LOOKS):  # one that is just being deleted cannot be opened either
            return "temporary files that cannot be looked at"
        if shutil.disk_usage(self.scratch).free < FREE_BYTES:
            return "the drive is almost full"
        return None

    def _look(self) -> tuple[int, int, bool]:
        used, entries, closed, folders = 0, 0, False, [_long(self.scratch)]
        while folders and used <= SCRATCH_BYTES and entries <= SCRATCH_ENTRIES:
            try:
                with os.scandir(folders.pop()) as found:
                    for entry in found:
                        entries += 1
                        if entries > SCRATCH_ENTRIES:
                            break
                        with suppress(FileNotFoundError):  # this one was removed in this moment
                            used += winlock.size_with_streams(entry.path)
                            info: Any = entry.stat(follow_symlinks=False)
                            if entry.is_dir(follow_symlinks=False) and not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                                folders.append(entry.path)
            except FileNotFoundError:
                continue
            except OSError:
                closed = True
        return used, entries, closed
