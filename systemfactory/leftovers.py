"""Sandbox containers whose System Factory process is gone.

A container is normally removed by the process that started it. Killing that process does not stop its container, so
each one carries a label with its owner. A process number alone is reused by the system: the start time belongs to it."""
from __future__ import annotations

import os
import platform
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

LABEL = "systemfactory.owner"
DOCKER_SECONDS = 30


def owner(pid: int | None = None) -> str:
    """`machine|process|start time` of a process of this machine, by default this one."""
    return _owner(pid or os.getpid())


@lru_cache(maxsize=8)
def _owner(pid: int) -> str:
    return f"{_place()}|{pid}|{_started(pid) or 0}"


@lru_cache(maxsize=1)
def _place() -> str:
    """Where a process number has a meaning. Windows, a WSL distribution and a container can share one name and one Docker."""
    if not sys.platform.startswith("linux"):
        return f"{platform.node()}/{sys.platform}"
    try:
        boot = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
        return f"{platform.node()}/{sys.platform}/{boot}/{os.stat('/proc/self/ns/pid').st_ino}"
    except OSError:
        return f"unknown/{os.urandom(8).hex()}"  # matches nothing: such containers are never removed from elsewhere


def gone(label: str) -> bool:
    """True only when the process certainly ended. What cannot be judged from here counts as alive."""
    node, _, rest = label.partition("|")
    pid, _, started = rest.partition("|")
    if node != _place() or not pid.isdecimal() or not started.isdecimal() or started == "0":
        return False
    now = _started(int(pid))
    return now is not None and str(now) != started


def clean(docker: str | None = None) -> list[str]:
    """Remove the containers of ended processes; returns their names. Without a reachable Docker there are none."""
    docker = docker or os.environ.get("SF_DOCKER", "docker")
    try:
        found = subprocess.run([docker, "ps", "-a", "--filter", f"label={LABEL}", "--format",
                                '{{.Names}}\t{{.Label "' + LABEL + '"}}'], capture_output=True, text=True,
                               timeout=DOCKER_SECONDS, stdin=subprocess.DEVNULL)
        rows = [line.split("\t", 1) for line in found.stdout.splitlines() if "\t" in line]
        names = [name for name, label in rows if gone(label)]
        if names:
            subprocess.run([docker, "rm", "-f", *names], capture_output=True, timeout=DOCKER_SECONDS,
                           stdin=subprocess.DEVNULL)
        return names
    except (OSError, subprocess.TimeoutExpired):
        return []


def _started(pid: int) -> int | None:
    """When the process began, in units of the system. 0: there is no such process. None: it cannot be told."""
    return _started_windows(pid) if sys.platform == "win32" else _started_linux(pid)


def _started_linux(pid: int) -> int | None:
    if not Path("/proc/self/stat").exists():
        return None
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        try:
            os.kill(pid, 0)  # signal 0 only asks: /proc may hide the processes of others
        except ProcessLookupError:
            return 0
        except OSError:
            pass
        return None
    except OSError:
        return None
    fields = stat.rpartition(")")[2].split()  # the name before it may contain anything
    return 0 if fields[0] in "ZX" else int(fields[19])


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _QUERY, _SYNCHRONIZE, _WAIT_TIMEOUT, _NO_SUCH_PROCESS = 0x1000, 0x00100000, 0x102, 87
    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.OpenProcess.restype = wintypes.HANDLE
    _kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel.GetProcessTimes.argtypes = [wintypes.HANDLE, *[ctypes.POINTER(wintypes.FILETIME)] * 4]
    _kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    _kernel.CloseHandle.argtypes = [wintypes.HANDLE]

    def _started_windows(pid: int) -> int | None:
        handle = _kernel.OpenProcess(_QUERY | _SYNCHRONIZE, False, pid)
        if not handle:
            return 0 if ctypes.get_last_error() == _NO_SUCH_PROCESS else None
        try:
            if _kernel.WaitForSingleObject(handle, 0) != _WAIT_TIMEOUT:
                return 0  # it ended; somebody still holds a handle to it
            began, *others = [wintypes.FILETIME() for _ in range(4)]
            if not _kernel.GetProcessTimes(handle, began, *others):
                return None
            return (began.dwHighDateTime << 32) | began.dwLowDateTime
        finally:
            _kernel.CloseHandle(handle)
else:
    def _started_windows(pid: int) -> int | None:
        return None
