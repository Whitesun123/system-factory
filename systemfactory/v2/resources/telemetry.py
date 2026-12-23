"""Hardware readings for display. Read-only, optional, and never used to admit a call (that is `monitor`).

NVIDIA values come from the driver's NVML library when it is present, else from `nvidia-smi`. Neither is required:
without them every GPU field is None. A value that cannot be read is None, never zero and never the previous one."""
from __future__ import annotations

import csv
import ctypes
import io
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from . import monitor

SAMPLE_SECONDS = 1.0      # nvml
SLOW_SAMPLE_SECONDS = 3.0  # nvidia-smi starts a process for every reading
HISTORY = 600
SMI_FIELDS = ("name", "utilization.gpu", "memory.total", "memory.used", "memory.free", "temperature.gpu",
              "power.draw", "power.limit")
NVML_NAMES = ("nvml.dll",) if sys.platform == "win32" else ("libnvidia-ml.so.1",)
MIB = 1024 * 1024


@dataclass(frozen=True)
class Gpu:
    index: int
    name: str | None
    utilization_percent: float | None
    vram_total_mib: float | None
    vram_used_mib: float | None
    vram_free_mib: float | None
    temperature_c: float | None
    power_watts: float | None
    power_limit_watts: float | None


@dataclass(frozen=True)
class Reading:
    at: float
    source: str  # nvml | nvidia-smi | none
    gpus: tuple[Gpu, ...]
    cpu_percent: float | None
    ram_total_mib: int | None
    ram_available_mib: int | None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class Nvml:
    """The few read-only NVML calls needed here, through ctypes: no package, no CUDA toolkit."""

    class _Utilization(ctypes.Structure):
        _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]

    class _Memory(ctypes.Structure):
        _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]

    def __init__(self, library: Any):
        self.lib = library
        if self.lib.nvmlInit_v2() != 0:
            raise OSError("NVML did not initialise")

    @classmethod
    def load(cls) -> Nvml | None:
        for name in NVML_NAMES:
            try:
                return cls(ctypes.CDLL(name))
            except (OSError, AttributeError):
                continue
        return None

    def read(self) -> tuple[Gpu, ...]:
        count = ctypes.c_uint()
        if self.lib.nvmlDeviceGetCount_v2(ctypes.byref(count)) != 0:
            raise OSError("NVML lists no devices")
        return tuple(self._gpu(i) for i in range(count.value))

    def _gpu(self, index: int) -> Gpu:
        handle = ctypes.c_void_p()
        if self.lib.nvmlDeviceGetHandleByIndex_v2(index, ctypes.byref(handle)) != 0:
            return Gpu(index, None, None, None, None, None, None, None, None)
        name = ctypes.create_string_buffer(96)
        named = self.lib.nvmlDeviceGetName(handle, name, 96) == 0
        use, mem = self._Utilization(), self._Memory()
        used = self.lib.nvmlDeviceGetUtilizationRates(handle, ctypes.byref(use)) == 0
        sized = self.lib.nvmlDeviceGetMemoryInfo(handle, ctypes.byref(mem)) == 0
        total, used_mib, free = (mem.total / MIB, mem.used / MIB, mem.free / MIB) if sized else (None, None, None)
        milliwatts, limit = self._uint("nvmlDeviceGetPowerUsage", handle), self._uint("nvmlDeviceGetEnforcedPowerLimit", handle)
        return Gpu(index, name.value.decode("utf-8", "replace") if named else None, float(use.gpu) if used else None,
                   total, used_mib, free, self._uint("nvmlDeviceGetTemperature", handle, 0),
                   None if milliwatts is None else milliwatts / 1000, None if limit is None else limit / 1000)

    def _uint(self, function: str, handle: ctypes.c_void_p, *args: int) -> float | None:
        value = ctypes.c_uint()
        try:
            ok = getattr(self.lib, function)(handle, *args, ctypes.byref(value)) == 0
        except AttributeError:
            return None
        return float(value.value) if ok else None


def smi() -> tuple[Gpu, ...]:
    tool = shutil.which("nvidia-smi")
    if tool is None:
        return ()
    try:
        done = subprocess.run([tool, f"--query-gpu={','.join(SMI_FIELDS)}", "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, timeout=5,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return ()
    return parse_smi(done.stdout) if done.returncode == 0 else ()


def parse_smi(output: str) -> tuple[Gpu, ...]:
    rows = [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(output))]
    return tuple(Gpu(i, r[0] or None, *(_float(c) for c in r[1:]))
                 for i, r in enumerate(row for row in rows if len(row) == len(SMI_FIELDS)))


def _float(cell: str) -> float | None:
    try:
        value = float(cell)
    except ValueError:  # "[N/A]", "[Not Supported]"
        return None
    return value if value == value and abs(value) != float("inf") else None


def cpu_times() -> tuple[int, int] | None:
    """(idle, total) processor time since boot, in units that only matter as differences."""
    if sys.platform == "win32":
        idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
        if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        return idle.value, kernel.value + user.value  # kernel time includes idle time
    try:
        fields = [int(v) for v in Path("/proc/stat").read_text(encoding="ascii").splitlines()[0].split()[1:9]]
    except (OSError, ValueError, IndexError):
        return None
    return fields[3] + fields[4], sum(fields)


class Telemetry:
    """The latest reading and a short history in memory. Reads only when asked, at most once per interval."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._history: deque[Reading] = deque(maxlen=HISTORY)
        self._nvml: Nvml | None = None
        self._looked = False
        self._cpu: tuple[int, int] | None = None
        self._read_at = float("-inf")

    @property
    def interval(self) -> float:
        return SAMPLE_SECONDS if self._nvml is not None else SLOW_SAMPLE_SECONDS

    def current(self) -> Reading:
        with self._lock:
            if self._history and time.monotonic() - self._read_at < self.interval * 0.9:
                return self._history[-1]
            reading = self._read()
            self._read_at = time.monotonic()
            self._history.append(reading)
            return reading

    def history(self) -> list[Reading]:
        with self._lock:
            return list(self._history)

    def _read(self) -> Reading:
        at = time.time()
        source, gpus = self._gpus()
        total, available = monitor._host_memory()
        return Reading(at, source, gpus, self._cpu_percent(), total, available)

    def _gpus(self) -> tuple[str, tuple[Gpu, ...]]:
        if not self._looked:
            self._looked, self._nvml = True, Nvml.load()
        if self._nvml is not None:
            try:
                return "nvml", self._nvml.read()
            except OSError:
                self._nvml = None  # a driver update or a lost device: fall back from now on
        gpus = smi()
        return ("nvidia-smi", gpus) if gpus else ("none", ())

    def _cpu_percent(self) -> float | None:
        before, now = self._cpu, cpu_times()
        self._cpu = now
        if before is None or now is None or now[1] <= before[1]:
            return None  # the first reading has nothing to compare with
        busy = 1 - (now[0] - before[0]) / (now[1] - before[1])
        return round(min(max(busy, 0.0), 1.0) * 100, 1)
