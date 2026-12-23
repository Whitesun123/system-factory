"""One local generation at a time on this machine, across workflows, processes and data directories (D19, D50).

The slot is an OS file lock, so a holder that dies gives it back. That proves the holder is gone, not that the model
server stopped: a cut-off request can keep the GPU busy. The holder therefore writes down its call and clears the
note only when the server is known to have finished. Whoever finds a note left behind waits until the devices are
observed idle. If that cannot be observed, nothing is sent until a named operator clears the note."""
from __future__ import annotations

import json
import logging
import os
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Any

from ... import filelock
from ..files import patiently
from . import monitor
from .ports import Sampler, Snapshot
from .register import Register, RegisterDamaged

log = logging.getLogger("systemfactory")

WAIT_POLL_SECONDS = 0.2
IDLE_PERCENT = 25        # an idle desktop was measured at 11-14%; a generating model uses most of the device
IDLE_SAMPLES = 3         # in a row: the counter dips between prompt processing and generation
IDLE_POLL_SECONDS = 1.0
MAX_SAMPLE_AGE_SECONDS = 10.0
NOTE_FIELDS = ("call_id", "model", "base_url", "pid", "since", "state", "reason")


class DeviceError(RuntimeError):
    """The slot was not granted. Nothing was sent."""


class DeviceBusy(DeviceError):
    """Another call held the slot for the whole wait."""


class DeviceUncertain(DeviceError):
    """An earlier call may still be running on the device and nothing here can show that it stopped."""


def default_dir() -> Path:
    """Per user, not per data directory: two installations still share one GPU."""
    configured = os.environ.get("SF_DEVICE_DIR")
    if configured:
        return Path(configured).expanduser().resolve()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "SystemFactory"
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "systemfactory"


@dataclass(frozen=True)
class Grant:
    slot: DeviceSlot
    file: IO[bytes]
    waited_seconds: float
    reconciled: str | None  # how an earlier uncertain call was shown to have ended

    def release(self, *, completion_known: bool, reason: str = "") -> None:
        try:
            if completion_known:
                self.slot.clear()
            else:
                self.slot.mark_uncertain(reason)
        except OSError as e:  # the note stays: the next caller treats the device as uncertain, which is safe
            log.warning("the device note could not be updated: %s", e)
        finally:
            _unlock(self.file)


class DeviceSlot:
    def __init__(self, directory: Path | None = None, sampler: Sampler | None = None):
        self.directory = directory or default_dir()
        self.lock_path = self.directory / "device.lock"
        self.note_path = self.directory / "device.json"
        self.history_path = self.directory / "device-history.jsonl"
        self.sampler = sampler or monitor.sample
        self.models = Register(self.directory)

    # ---- the slot
    def acquire(self, call: dict[str, Any], *, timeout: float, check: Callable[[], None],
                settles: str | None = None) -> Grant:
        """Wait up to `timeout` seconds. `check` raises to end the wait (cancellation, lost lease, deadline).
        `settles` names the endpoint whose unfinished load or unload this caller will follow to its end itself."""
        started = time.monotonic()
        give_up = started + timeout
        f = self._open()
        try:
            while not _try_lock(f):
                check()
                if time.monotonic() >= give_up:
                    raise DeviceBusy(f"the local generation slot stayed busy for {timeout:.0f}s ({self._holder()}); "
                                     "nothing was sent")
                time.sleep(WAIT_POLL_SECONDS)
        except BaseException:
            f.close()
            raise
        try:
            reconciled = self._reconcile(give_up, check)
            self._refuse_unfinished(settles)
            self._write({**call, "pid": os.getpid(), "since": _now(), "state": "generating"})
        except OSError as e:
            _unlock(f)
            raise DeviceUncertain(f"the device note in {self.directory} cannot be written: {e}") from e
        except BaseException:
            _unlock(f)
            raise
        return Grant(self, f, round(time.monotonic() - started, 3), reconciled)

    def _open(self) -> IO[bytes]:
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            return open(self.lock_path, "a+b")
        except OSError as e:
            raise DeviceUncertain(f"the device lock in {self.directory} cannot be opened: {e}") from e

    # ---- a note left behind
    def _reconcile(self, give_up: float, check: Callable[[], None]) -> str | None:
        note = self.note()
        if note is None:
            return None
        idle = unknown = 0
        while True:
            check()
            state = _activity(self.sampler())
            idle = idle + 1 if state == "idle" else 0
            unknown = unknown + 1 if state == "unknown" else 0
            if idle >= IDLE_SAMPLES:
                how = f"observed idle after {_describe(note)}"
                self._remember("observed-idle", note, None, how)
                return how
            if unknown >= IDLE_SAMPLES or time.monotonic() >= give_up:
                seen = "its activity cannot be read" if state == "unknown" else "the device is still busy"
                raise DeviceUncertain(
                    f"{_describe(note)} may still be running and {seen}. Nothing was sent. Check the model server, "
                    "then run: python -m systemfactory device release --by NAME --reason TEXT")
            time.sleep(IDLE_POLL_SECONDS)

    def _refuse_unfinished(self, settles: str | None) -> None:
        """A quiet GPU does not show that a load ended: reading weights from disk hardly uses it."""
        try:
            others = {k: p for k, p in self.models.unfinished().items() if k != settles}
        except RegisterDamaged as e:
            raise DeviceUncertain(f"{e}. Nothing was sent. Check the model server, then run: python -m systemfactory "
                                  "device release --by NAME --reason TEXT") from e
        for endpoint, p in others.items():
            raise DeviceUncertain(
                f"the {p.action} of {p.model} at {endpoint} was interrupted and its end was never seen. Nothing was "
                "sent. A call to that server settles it; otherwise check the server, then run: python -m systemfactory "
                "device release --by NAME --reason TEXT")

    def release_by_operator(self, by: str, reason: str) -> dict[str, Any] | None:
        """Clear a note on a person's word, recorded as such. Refused while a live process holds the slot."""
        if not by.strip() or not reason.strip():
            raise DeviceError("a release needs a name and a reason")
        f = self._open()
        if not _try_lock(f):
            f.close()
            raise DeviceBusy(f"the slot is held by a running process ({self._holder()}); nothing was changed")
        try:
            note, changes = self.note(), self.models.clear_unfinished()
            if changes is not None:
                note = {**(note or {}), "models": changes}
            if note is not None:
                self._remember("operator", note, by.strip(), reason.strip())
                self.clear()
            return note
        finally:
            _unlock(f)

    # ---- the note (only written while holding the lock)
    def note(self) -> dict[str, Any] | None:
        """The call last recorded on the device, or None when it is known to be free. Damage reads as uncertain."""
        try:
            value = json.loads(self.note_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, RecursionError):
            return {"state": "unreadable"}
        return {k: value.get(k) for k in NOTE_FIELDS} if isinstance(value, dict) else {"state": "unreadable"}

    def held(self) -> bool:
        f = self._open()
        if not _try_lock(f):
            f.close()
            return True
        _unlock(f)
        return False

    def clear(self) -> None:
        patiently(lambda: self.note_path.unlink(missing_ok=True))

    def mark_uncertain(self, reason: str) -> None:
        self._write({**(self.note() or {}), "state": "uncertain", "reason": reason[:300]})

    def _write(self, note: dict[str, Any]) -> None:
        part = self.note_path.with_suffix(".part")
        part.write_text(json.dumps(note), encoding="utf-8")
        patiently(lambda: os.replace(part, self.note_path))

    def _remember(self, how: str, note: dict[str, Any], by: str | None, reason: str) -> None:
        with open(self.history_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": _now(), "how": how, "by": by, "reason": reason, "call": note}) + "\n")

    def _holder(self) -> str:
        note = self.note()
        return _describe(note) if note else "no call recorded"


def _activity(snapshots: tuple[Snapshot, ...]) -> str:
    """idle only when every device was just read and is quiet; one unreadable device leaves the answer unknown."""
    if not snapshots or any(s.utilization_percent is None or not s.fresh(MAX_SAMPLE_AGE_SECONDS) for s in snapshots):
        return "unknown"
    return "idle" if all((s.utilization_percent or 0) <= IDLE_PERCENT for s in snapshots) else "busy"


def _describe(note: dict[str, Any]) -> str:
    if note.get("state") == "unreadable":
        return "an earlier call (its note is damaged)"
    return f"call {note.get('call_id')} to {note.get('model')} from {note.get('since')}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _try_lock(f: IO[bytes]) -> bool:
    try:
        filelock.acquire(f)
    except OSError:
        return False
    return True


def _unlock(f: IO[bytes]) -> None:
    try:
        filelock.release(f)
    except OSError:
        pass  # closing the file releases it as well
    f.close()
