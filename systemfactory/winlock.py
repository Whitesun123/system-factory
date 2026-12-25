"""Commands locked in by Windows: an AppContainer without any capability, inside a job object with limits.

An AppContainer may open only what is granted to its own identity: no files of the person, no network, no other
processes. The job limits memory, processes and CPU, closes the clipboard and ends everything when it is closed, also when
this process dies. Only plain Windows calls are used here; what is granted to whom is decided in `appcontainer`."""
from __future__ import annotations

import ctypes
import importlib
import os
import shutil
import subprocess
import threading
import time
import weakref
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from ctypes import wintypes as w
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .sandbox import CommandResult

_C: Any = ctypes  # both have parts that exist on Windows only
_OS: Any = os

SECURITY_CAPABILITIES, HANDLE_LIST, JOB_LIST = 0x20009, 0x20002, 0x2000D  # attributes of the new process
UNICODE_ENVIRONMENT, EXTENDED_STARTUP, NO_WINDOW, NO_CONSOLE = 0x400, 0x80000, 0x08000000, 0x8
USE_HANDLES = 0x100
LIMITS, UI_LIMITS, CPU_LIMIT = 9, 4, 15  # kinds of job information
KILL_ON_CLOSE, ACTIVE_PROCESSES, JOB_MEMORY, NO_ERROR_DIALOG = 0x2000, 0x8, 0x200, 0x400
ALL_UI = 0xFF  # clipboard, other windows, desktops, settings, shutdown
HARD_CPU_CAP = 0x1 | 0x4
STILL_RUNNING = 0x102
ALREADY_REGISTERED = 0x800700B7
NO_MORE_STREAMS, NOT_THERE = 38, (2, 3)
CHANNEL = "SF_CHANNEL"  # the handle on which a program sends to its partner
OUTPUT_BYTES = 2 << 20  # of the output, the beginning and the end are kept


class Capabilities(ctypes.Structure):
    _fields_ = [("sid", ctypes.c_void_p), ("list", ctypes.c_void_p), ("count", w.DWORD), ("reserved", w.DWORD)]


class StartupInfo(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR), ("x", w.DWORD),
                ("y", w.DWORD), ("width", w.DWORD), ("height", w.DWORD), ("columns", w.DWORD), ("rows", w.DWORD),
                ("fill", w.DWORD), ("flags", w.DWORD), ("show", w.WORD), ("reserved_size", w.WORD),
                ("reserved_bytes", ctypes.c_void_p), ("input", w.HANDLE), ("output", w.HANDLE), ("error", w.HANDLE),
                ("attributes", ctypes.c_void_p)]


class ProcessInfo(ctypes.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


class BasicLimits(ctypes.Structure):
    _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64), ("flags", w.DWORD), ("low", ctypes.c_size_t),
                ("high", ctypes.c_size_t), ("processes", w.DWORD), ("affinity", ctypes.c_size_t), ("priority", w.DWORD),
                ("scheduling", w.DWORD)]


class ExtendedLimits(ctypes.Structure):
    _fields_ = [("basic", BasicLimits), ("io", ctypes.c_uint64 * 6), ("process_memory", ctypes.c_size_t),
                ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t), ("peak_job", ctypes.c_size_t)]


class CpuLimit(ctypes.Structure):
    _fields_ = [("flags", w.DWORD), ("rate", w.DWORD)]


def _library(name: str) -> Any:
    return _C.WinDLL(name, use_last_error=True)


def _check(ok: Any, what: str) -> Any:
    if not ok:
        code = _C.get_last_error()
        raise OSError(f"{what} failed (Windows error {code})")
    return ok


def _kernel() -> Any:
    k = _library("kernel32")
    k.CreateProcessW.argtypes = [w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.BOOL, w.DWORD, ctypes.c_void_p,
                                 w.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p]
    k.CreateJobObjectW.restype = w.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    k.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, w.DWORD, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t,
                                            ctypes.c_void_p, ctypes.c_void_p]
    k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    k.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.c_void_p]
    k.CloseHandle.argtypes = [w.HANDLE]
    k.TerminateJobObject.argtypes = [w.HANDLE, w.UINT]
    k.FindFirstStreamW.restype = w.HANDLE
    k.FindFirstStreamW.argtypes = [w.LPCWSTR, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    k.FindNextStreamW.argtypes = [w.HANDLE, ctypes.c_void_p]
    k.FindClose.argtypes = [w.HANDLE]
    k.LocalFree.argtypes = [ctypes.c_void_p]
    return k


class Identity:
    """The identity of one AppContainer, computed from its name. Windows starts one only while its name is registered."""

    def __init__(self, name: str):
        self.name = name
        self.sid = ctypes.c_void_p()
        failed = _library("userenv").DeriveAppContainerSidFromAppContainerName(ctypes.c_wchar_p(name), ctypes.byref(self.sid))
        if failed:
            raise OSError(f"Windows gave no identity for the container ({failed & 0xFFFFFFFF:#x})")
        free = _library("advapi32").FreeSid
        free.argtypes, free.restype = [ctypes.c_void_p], ctypes.c_void_p
        weakref.finalize(self, free, self.sid.value)
        written = ctypes.c_wchar_p()
        _check(_library("advapi32").ConvertSidToStringSidW(self.sid, ctypes.byref(written)), "reading the identity")
        self.text = str(written.value)
        _kernel().LocalFree(ctypes.cast(written, ctypes.c_void_p))

    def register(self) -> None:
        """Windows also makes a folder in the person's profile that the container could fill. It is removed at once."""
        name = ctypes.c_wchar_p(self.name)
        failed = _library("userenv").CreateAppContainerProfile(name, name, name, None, 0, ctypes.byref(ctypes.c_void_p())) & 0xFFFFFFFF
        if failed not in (0, ALREADY_REGISTERED):
            raise OSError(f"Windows did not register the container ({failed:#x})")
        folder = Path(os.environ["LOCALAPPDATA"]) / "Packages" / self.name.lower()
        shutil.rmtree(folder, ignore_errors=True)
        if folder.exists():
            raise OSError(f"{folder} could not be removed")


def unregister(name: str) -> None:
    _library("userenv").DeleteAppContainerProfile(ctypes.c_wchar_p(name))


def _job(k: Any, memory: int, processes: int) -> int:
    job = _check(k.CreateJobObjectW(None, None), "creating the job")
    limits = ExtendedLimits()
    limits.basic.flags = KILL_ON_CLOSE | ACTIVE_PROCESSES | JOB_MEMORY | NO_ERROR_DIALOG
    limits.basic.processes, limits.job_memory = processes, memory
    cpu = CpuLimit(HARD_CPU_CAP, max(1, 10000 // (os.cpu_count() or 1)))  # as much as one processor
    try:
        for kind, value in ((LIMITS, limits), (UI_LIMITS, w.DWORD(ALL_UI)), (CPU_LIMIT, cpu)):
            _check(k.SetInformationJobObject(job, kind, ctypes.byref(value), ctypes.sizeof(value)), "limiting the job")
    except OSError:
        k.CloseHandle(job)
        raise
    return int(job)


class StreamData(ctypes.Structure):
    _fields_ = [("size", ctypes.c_int64), ("name", w.WCHAR * 296)]


def size_with_streams(path: str) -> int:
    """All the data of a file or folder. NTFS keeps more than one stream, and shows only the size of the first."""
    k, data = _kernel(), StreamData()
    found = k.FindFirstStreamW(path, 0, ctypes.byref(data), 0)
    if found == w.HANDLE(-1).value:
        code = _C.get_last_error()
        if code == NO_MORE_STREAMS:
            return 0
        raise FileNotFoundError(path) if code in NOT_THERE else PermissionError(f"{path} (Windows error {code})")
    total = 0
    try:
        while True:
            total += data.size
            if not k.FindNextStreamW(found, ctypes.byref(data)):
                return total
    finally:
        k.FindClose(found)


@dataclass(frozen=True)
class Program:
    identity: Identity
    argv: list[str]
    env: Mapping[str, str] = field(repr=False)


def _start(k: Any, job: int, program: Program, cwd: Path, handles: tuple[int, int, int], sends: int | None) -> ProcessInfo:
    """Begins inside the job, and with the named handles only. `sends` is one more, for a program that has a partner."""
    size = ctypes.c_size_t()
    k.InitializeProcThreadAttributeList(None, 3, 0, ctypes.byref(size))
    attributes = ctypes.create_string_buffer(size.value)
    _check(k.InitializeProcThreadAttributeList(attributes, 3, 0, ctypes.byref(size)), "preparing the container")
    try:
        given = sorted({*handles, *([] if sends is None else [sends])})
        values = ((SECURITY_CAPABILITIES, Capabilities(program.identity.sid, None, 0, 0)),
                  (HANDLE_LIST, (w.HANDLE * len(given))(*given)), (JOB_LIST, (w.HANDLE * 1)(job)))
        for kind, value in values:
            _check(k.UpdateProcThreadAttribute(attributes, 0, kind, ctypes.byref(value), ctypes.sizeof(value), None, None),
                   "limiting the container")
        info, started = StartupInfo(), ProcessInfo()
        info.size, info.flags = ctypes.sizeof(info), USE_HANDLES
        info.input, info.output, info.error = handles
        info.attributes = ctypes.addressof(attributes)
        env = {**program.env, **({} if sends is None else {CHANNEL: str(sends)})}
        block = ctypes.create_unicode_buffer("\0".join(f"{a}={b}" for a, b in sorted(env.items(), key=lambda x: x[0].upper())) + "\0\0")
        # one with a partner has no console: a console is shared by its number, and the partner could reach for it
        flags = UNICODE_ENVIRONMENT | EXTENDED_STARTUP | (NO_WINDOW if sends is None else NO_CONSOLE)
        _check(k.CreateProcessW(program.argv[0], ctypes.create_unicode_buffer(subprocess.list2cmdline(program.argv)), None, None,
                                True, flags, block, str(cwd), ctypes.byref(info), ctypes.byref(started)), "starting the container")
        return started
    finally:
        k.DeleteProcThreadAttributeList(attributes)


@contextmanager
def _closing() -> Iterator[list[int]]:
    """File descriptors that are closed at the end, whatever happens."""
    fds: list[int] = []
    try:
        yield fds
    finally:
        for fd in fds:
            os.close(fd)


def _start_all(k: Any, job: int, main: Program, partner: Program | None, cwd: Path, output: int) -> list[ProcessInfo]:
    """The partner's input and output are pipes to `main`. All ends are closed here, so each notices when the other ends."""
    handle_of = importlib.import_module("msvcrt").get_osfhandle
    with _closing() as fds:
        fds.append(os.open(os.devnull, os.O_RDONLY))
        if partner is not None:
            fds.extend((*os.pipe(), *os.pipe()))
        given = [handle_of(fd) for fd in fds]
        for handle in (*given, handle_of(output)):
            _OS.set_handle_inheritable(handle, True)
        out = handle_of(output)
        if partner is None:
            return [_start(k, job, main, cwd, (given[0], out, out), None)]
        _, asked, asks, answered, answers = given
        first = _start(k, job, main, cwd, (answered, out, out), asks)
        try:
            return [first, _start(k, job, partner, cwd, (asked, answers, out), None)]
        except OSError:
            _forget(k, [first])
            raise


def _forget(k: Any, started: list[ProcessInfo]) -> None:
    for one in started:
        k.CloseHandle(one.thread)
        k.CloseHandle(one.process)


def run(main: Program, cwd: Path, *, partner: Program | None = None, timeout: float, should_stop: Callable[[], None] | None,
        memory: int, processes: int, poll: float = 0.05, watch: Callable[[bool], str | None] = lambda ended: None) -> CommandResult:
    """Like `sandbox.run_command`. `partner` is another program with another identity in the same limits, which `main` talks to.
    `watch` names a broken limit that Windows does not enforce itself; it is asked once more after the end."""
    k, begun = _kernel(), time.monotonic()
    job = _job(k, memory, processes)
    started: list[ProcessInfo] = []
    output = Output()
    code, ended = w.DWORD(0), ""
    try:
        with _closing() as mine:
            ours, theirs = os.pipe()
            mine.append(theirs)
            output.follow(ours)
            started = _start_all(k, job, main, partner, cwd, theirs)
        while k.WaitForSingleObject(started[0].process, int(poll * 1000)) == STILL_RUNNING and not ended:
            if should_stop is not None:
                should_stop()
            if time.monotonic() - begun > timeout:
                ended = f"[killed after {timeout}s timeout]"
            elif broken := watch(False):
                ended = f"[stopped: {broken}]"
        k.GetExitCodeProcess(started[0].process, ctypes.byref(code))
    finally:
        k.TerminateJobObject(job, 1)  # whatever is left running, too
        for one in started:
            k.WaitForSingleObject(one.process, 5000)
        _forget(k, started)
        k.CloseHandle(job)
        output.thread.join(10)
    if not ended and (broken := watch(True)):
        ended = f"[stopped: {broken}]"
    exit_code = -1 if ended else ctypes.c_int32(code.value).value
    return CommandResult(main.argv, str(cwd), exit_code, output.text() + (f"\n{ended}" if ended else ""), time.monotonic() - begun,
                         timed_out="timeout" in ended)


class Output:
    """Reads until the last writer is gone, and keeps the beginning and the end: a program may print without an end."""

    def __init__(self) -> None:
        self.first, self.last, self.dropped = bytearray(), bytearray(), 0
        self.thread = threading.Thread(target=lambda: None)

    def follow(self, fd: int) -> None:
        self.thread = threading.Thread(target=self._read, args=(fd,), daemon=True)
        self.thread.start()

    def _read(self, fd: int) -> None:
        half = OUTPUT_BYTES // 2
        with os.fdopen(fd, "rb", buffering=0) as f:
            while part := f.read(65536):
                room = half - len(self.first)
                self.first += part[:room]
                self.last += part[room:]
                if len(self.last) > 2 * half:
                    self.dropped += len(self.last) - half
                    del self.last[:-half]

    def text(self) -> str:
        between = f"\n[{self.dropped} bytes left out]\n".encode() if self.dropped else b""
        return bytes(self.first + between + self.last).decode("utf-8", errors="replace").replace("\r\n", "\n")
