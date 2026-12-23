"""Read-only host and GPU measurements. Whatever cannot be read is None; nothing is estimated or cached.

NVIDIA devices are read through `nvidia-smi`. Without it there is one snapshot of the host with an unknown device."""
from __future__ import annotations

import csv
import io
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from .ports import Snapshot

QUERY = "uuid,memory.total,memory.free,utilization.gpu"
QUERY_SECONDS = 5.0
NO_DEVICE = "host"
MIB = 1024 * 1024


def sample() -> tuple[Snapshot, ...]:
    now = datetime.now(timezone.utc)  # taken before the reads, so an age is never understated
    total, available = _host_memory()
    rows = _nvidia()
    if not rows:
        return (Snapshot(now, NO_DEVICE, None, None, total, available, "host memory only"),)
    return tuple(Snapshot(now, uuid, vram_total, vram_free, total, available, "nvidia-smi", busy)
                 for uuid, vram_total, vram_free, busy in rows)


def _nvidia() -> list[tuple[str, int | None, int | None, int | None]]:
    tool = shutil.which("nvidia-smi")
    if tool is None:
        return []
    try:
        done = subprocess.run([tool, f"--query-gpu={QUERY}", "--format=csv,noheader,nounits"], capture_output=True,
                              text=True, timeout=QUERY_SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return []
    return parse(done.stdout) if done.returncode == 0 else []


def parse(output: str) -> list[tuple[str, int | None, int | None, int | None]]:
    rows = [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(output))]
    return [(r[0], _number(r[1]), _number(r[2]), _number(r[3])) for r in rows if len(r) == 4 and r[0]]


def _number(cell: str) -> int | None:
    return int(cell) if cell.isascii() and cell.isdigit() else None  # "[N/A]", "[Not Supported]"


if sys.platform == "win32":
    import ctypes

    class _MemoryStatus(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                    ("available", ctypes.c_ulonglong), ("total_page", ctypes.c_ulonglong),
                    ("available_page", ctypes.c_ulonglong), ("total_virtual", ctypes.c_ulonglong),
                    ("available_virtual", ctypes.c_ulonglong), ("extended", ctypes.c_ulonglong)]

    def _host_memory() -> tuple[int | None, int | None]:
        status = _MemoryStatus()
        status.length = ctypes.sizeof(status)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None, None
        return status.total // MIB, status.available // MIB
else:
    def _host_memory() -> tuple[int | None, int | None]:
        try:
            lines = Path("/proc/meminfo").read_text(encoding="ascii").splitlines()
        except (OSError, UnicodeDecodeError):
            return None, None
        kib = {name: _number(rest.split()[0]) for name, _, rest in (line.partition(":") for line in lines)
               if rest.split()}
        total, available = kib.get("MemTotal"), kib.get("MemAvailable")
        return (None if total is None else total // 1024), (None if available is None else available // 1024)
