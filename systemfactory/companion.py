"""Basalt, started and stopped together with the desktop program.

The person names the program and its configuration in the setup window; no request to the server can set or change them.
A Basalt that already answers at the configured address is used and left alone. The window's job object holds the
started one too, so it also ends when this process or the window crashes. Its output goes to `logs/basalt.log`."""
from __future__ import annotations

import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .sandbox import SECRET_NAME
from .v2.config.schema import WorkflowConfig

PROGRAM, CONFIG = "SF_BASALT", "SF_BASALT_CONFIG"
CONNECT_SECONDS, ANSWER_SECONDS, LOOK_SECONDS = 0.5, 3.0, 0.5
LOOK_ELSEWHERE_SECONDS = 2
STOP_SECONDS = 5  # the window waits 45 seconds for everything, and a running step may need 30 of them
START_SECONDS = 120
LOG_BYTES = 5 * 1024 * 1024
Say = Callable[[dict[str, Any]], None]


def chosen(config: WorkflowConfig, data_dir: Path, say: Say) -> Companion | None:
    """What the person chose in the setup window, for the first Basalt on this computer in the configuration."""
    program, file = os.environ.get(PROGRAM), os.environ.get(CONFIG)
    if not program or not file:
        return None
    origin = next((p.origin for p in config.providers if p.kind == "basalt" and p.scope == "loopback"
                   and p.origin.startswith("http://")), None)
    if origin is None:
        _tell(say, "failed", "The configuration names no Basalt server on this computer, so none was started.")
        return None
    keys = frozenset(p.credential_env for p in config.providers if p.credential_env)
    return Companion(withheld=keys, program=Path(program), config=Path(file), origin=origin, log=data_dir / "logs" / "basalt.log", say=say)


def who_answers(origin: str) -> str | None:
    """`basalt`, `other`, or None when nothing listens there."""
    host, port = _address(origin)
    try:
        socket.create_connection((host, port), CONNECT_SECONDS).close()
    except OSError:
        return None
    asked = http.client.HTTPConnection(host, port, timeout=ANSWER_SECONDS)
    try:
        asked.request("GET", "/health")
        body = json.loads(asked.getresponse().read(65536))
    except (OSError, http.client.HTTPException, ValueError):
        return "other"
    finally:
        asked.close()
    return "basalt" if isinstance(body, dict) and body.get("service") == "basalt" else "other"


class Companion:
    """States it reports: starting, running, late (it may still come), elsewhere (somebody else's, not stopped here), failed."""

    def __init__(self, *, program: Path, config: Path, origin: str, log: Path, say: Say,
                 withheld: frozenset[str] = frozenset()):
        self.program, self.config, self.origin, self.log, self.say = program, config, origin, log, say
        self.withheld = withheld
        self.settled = threading.Event()  # it runs, or it is known that it does not
        self._lock = threading.Lock()
        self._stopping = threading.Event()
        self._process: subprocess.Popen[bytes] | None = None
        self._thread: threading.Thread | None = None

    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Returns at once: the dashboard does not wait for Basalt. Does nothing while one is started or watched."""
        if not self.busy():
            self._thread = threading.Thread(target=self._run, name="sf-basalt", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:  # from here on none is started
            self._stopping.set()
            process = self._process
        if process is None:
            return
        if process.poll() is not None:
            return _end_group(process)
        _interrupt(process)
        try:
            process.wait(STOP_SECONDS)
        except subprocess.TimeoutExpired:
            _end(process)
        _end_group(process)

    def _tell(self, state: str, detail: str) -> None:
        _tell(self.say, state, detail)
        if state != "starting":
            self.settled.set()

    def _run(self) -> None:
        missing = next((p for p in (self.program, self.config) if not p.is_file()), None)
        if missing:
            return self._failed(f"This file is not there: {missing}")
        found = who_answers(self.origin)
        if found == "basalt":
            return self._follow()
        if found:
            return self._failed(f"Another program already uses {self.origin}.")
        try:
            process = self._begin()
        except OSError as e:
            return self._failed(f"Basalt could not be started: {e}")
        if process is not None:
            self._watch(process)

    def _begin(self) -> subprocess.Popen[bytes] | None:
        host, port = _address(self.origin)
        with self._lock:
            if self._stopping.is_set():
                return None
            self._tell("starting", f"Starting {self.program}")
            self.log.parent.mkdir(parents=True, exist_ok=True)
            if self.log.exists() and self.log.stat().st_size >= LOG_BYTES:
                self.log.replace(self.log.with_name(self.log.name + ".1"))
            with self.log.open("ab") as log:
                self._process = subprocess.Popen(
                    [str(self.program), "serve", "--config", str(self.config), "--host", host, "--port", str(port)],
                    cwd=self.config.parent, env=_environment(self.withheld), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    **_own_group())
            return self._process

    def _follow(self) -> None:
        self._tell("elsewhere", f"Basalt was already running at {self.origin}. It is used, and not stopped with this window.")
        while who_answers(self.origin) is not None:  # one that is busy may answer late
            if self._stopping.wait(LOOK_ELSEWHERE_SECONDS):
                return
        self._failed(f"The Basalt at {self.origin}, which was started elsewhere, has ended.")

    def _watch(self, process: subprocess.Popen[bytes]) -> None:
        running, late, deadline = False, False, time.monotonic() + START_SECONDS
        while process.poll() is None:
            if not running and who_answers(self.origin) == "basalt":
                running = True
                self._tell("running", f"Basalt runs at {self.origin} and stops with this window.")
            if not (running or late) and time.monotonic() > deadline:
                late = True
                self._tell("late", f"Basalt has not answered at {self.origin} for {START_SECONDS} seconds. Its output is in {self.log}")
            if self._stopping.wait(LOOK_SECONDS):
                return
        if not self._stopping.is_set():
            self._failed(f"Basalt ended with code {process.returncode}. The reason is in {self.log}")

    def _failed(self, detail: str) -> None:
        self._tell("failed", detail)


def _tell(say: Say, state: str, detail: str) -> None:
    say({"event": "basalt", "state": state, "detail": detail})


def _address(origin: str) -> tuple[str, int]:
    parts = urlsplit(origin)
    return parts.hostname or "127.0.0.1", parts.port or 80


def _environment(withheld: frozenset[str]) -> dict[str, str]:
    """The person's own, without keys and settings meant for others. Basalt's launcher may not download anything unasked."""
    def passes(name: str) -> bool:
        return not (name.upper().startswith(("SF_", "PYTHON")) or SECRET_NAME.search(name) or name in withheld)
    return {**{k: v for k, v in os.environ.items() if passes(k)}, "UV_OFFLINE": "1"}


# ---- a group of its own, because Basalt is a launcher with further processes below it
def _own_group() -> dict[str, Any]:
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def _interrupt(process: subprocess.Popen[bytes]) -> None:
    try:
        if sys.platform == "win32":
            process.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            os.killpg(process.pid, signal.SIGTERM)
    except OSError:  # no console, or it ended in this moment
        _end(process)


def _end(process: subprocess.Popen[bytes]) -> None:
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, stdin=subprocess.DEVNULL)
    else:
        _end_group(process)
    try:
        process.wait(STOP_SECONDS)
    except subprocess.TimeoutExpired:
        print("Basalt did not end; the window's job object ends it", file=sys.stderr)


def _end_group(process: subprocess.Popen[bytes]) -> None:
    """Whatever outlived the launcher. On Windows the window's job object does this."""
    if sys.platform != "win32":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
