"""The backend as the desktop window starts, watches and stops it (`python -m systemfactory desktop ...`).

The window and this process speak in lines. Input: `start` once the window's job object holds this process, `basalt` to
start the local model server again after a failure, and the end
of the input when the window closes or dies. Output: one JSON object per line: `ready`, `failed`, `stopped`, or `basalt`
with the state of the local model server."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
from dataclasses import replace
from pathlib import Path
from typing import IO, Any

from . import companion, leftovers, migrations, own_projects
from .appcontainer import AppContainerBackend
from .config import PROJECT_ROOT, Settings
from .execution import SANDBOX_IMAGE
from .v2.config.edit import set_execution
from .v2.config.load import ConfigError, load

CONFIG_NAME, HISTORY = "system-factory.json", "configurations"  # the history is that of the Configuration page
TEMPLATE = PROJECT_ROOT / "models" / "system-factory.managed.json"
PORT = 8760  # the usual one, so that the window keeps what it stored for this address
CHECK_SECONDS = 20
BUILD_SECONDS = 1800
PROJECT_ACTIONS = ("project-look", "project-add", "project-remove")
_saying = threading.Lock()


def add_parser(sub: Any) -> None:
    p = sub.add_parser("desktop", help="used by the desktop window: checks, sandbox image, server, clean-up")
    p.add_argument("action", choices=["check", "build-image", "serve", "clean", "protect", *PROJECT_ACTIONS])
    p.add_argument("protection", nargs="?", choices=["docker", "appcontainer"], help="for protect: what locks in model-written code")
    p.add_argument("--seen", choices=["none", "docker", "appcontainer"], help="for protect: what the person was shown as stored")


def run(settings: Settings, args: argparse.Namespace) -> int:
    if args.action == "check":
        print(json.dumps({"checks": checks(), "protection": protection(settings.data_dir)}))
        return 0
    if args.action == "protect":
        return protect(settings, args.protection or "docker", args.seen)
    if args.action in PROJECT_ACTIONS:
        return project(settings, args.action)
    if args.action == "build-image":
        return build_image()
    if args.action == "clean":
        print(json.dumps({"removed": leftovers.clean()}))
        return 0
    return serve(settings)


# ---- first start
def prepare(data_dir: Path) -> Path:
    """The configuration file in the person's data folder. It is written once and never replaced."""
    path = data_dir / CONFIG_NAME
    if not path.exists():
        data_dir.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".tmp")  # never half a file under the real name
        partial.write_text(TEMPLATE.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        partial.replace(path)
    return path


def protection(data_dir: Path) -> str | None:
    """What is chosen now, or None when nothing was: before the first start, or when the file cannot be read."""
    path = data_dir / CONFIG_NAME
    try:
        return load(path).execution if path.exists() else None
    except ConfigError:
        return None


def protect(settings: Settings, choice: str, seen: str | None = None) -> int:
    """Stores the choice of the setup window. The one built into Windows is tried out first. A folder whose stored choice is
    not the one the person was shown is left as it is: nobody may lose the stronger protection without noticing."""
    try:
        stored = protection(settings.data_dir) or "none"
        if seen is not None and seen != stored:
            raise OSError(f"This data folder already has a protection: {stored}. Press Check again, then choose.")
        if choice == "appcontainer":
            ok, why = AppContainerBackend(settings.data_dir / "sandbox").available()
            if not ok:
                raise OSError(why)
        path = prepare(settings.data_dir)
        set_execution(path, choice, settings.data_dir / HISTORY)
    except (ConfigError, OSError) as e:
        print(json.dumps({"problem": str(e)}))
        return 1
    print(json.dumps({"problem": ""}))
    return 0


def project(settings: Settings, action: str) -> int:
    """For the window's project dialog, which passes folder and name in the environment: no quoting can go wrong."""
    folder, name = os.environ.get("SF_PROJECT_FOLDER", ""), os.environ.get("SF_PROJECT_NAME", "")
    try:
        if action == "project-look":
            answer = own_projects.look(settings, folder, name)
        elif action == "project-add":
            chosen = replace(settings, isolation=load(prepare(settings.data_dir)).execution)
            entry = own_projects.add(chosen, folder, name, os.environ.get("SF_PROJECT_SEEN", ""))
            answer = {"id": entry.id, "summary": entry.summary, "tests": entry.tests or 0}
        else:
            own_projects.remove(settings, name)
            answer = {"id": name}
    except (*own_projects.FAILURES, ConfigError) as e:
        print(json.dumps({"problem": str(e), "changed": isinstance(e, own_projects.FolderChanged)}))
        return 1
    print(json.dumps({"problem": "", **answer}))
    return 0


def checks() -> list[dict[str, Any]]:
    """What this machine offers. Starts and installs nothing."""
    git, docker = shutil.which("git"), shutil.which(os.environ.get("SF_DOCKER", "docker"))
    git_version = _answer([git, "--version"]) if git else None
    engine = _answer([docker, "info", "--format", "{{.ServerVersion}}"]) if docker else None
    image = _answer([docker, "image", "inspect", "--format", "{{.Id}}", SANDBOX_IMAGE]) if docker and engine else None
    return [
        _check("git", "Git", git_version, "Git was not found.", required=True,
               purpose="Every change is made in a separate Git worktree."),
        _check("docker", "Docker", engine,
               "Docker is installed but not running." if docker else "Docker was not found.",
               purpose="Runs the separate Linux system in which the code is locked in."),
        _check("sandbox", "Sandbox image", image and "built", "The image is not built yet." if engine else "Needs Docker first.",
               purpose="The container image in which code and tests run. Building it downloads Python from Docker Hub.")]


def _check(ident: str, name: str, found: str | None, problem: str, *, purpose: str, required: bool = False) -> dict[str, Any]:
    return {"id": ident, "name": name, "ok": bool(found), "detail": found or problem, "purpose": purpose, "required": required}


def _answer(argv: list[str]) -> str | None:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=CHECK_SECONDS, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (done.stdout.strip() or None) if done.returncode == 0 else None


def build_image() -> int:
    """Asked for by the person: this step uses the network. The base image and packages are pinned by hash."""
    try:
        return subprocess.run([os.environ.get("SF_DOCKER", "docker"), "build", "--progress", "plain", "-t", SANDBOX_IMAGE,
                               str(PROJECT_ROOT / "sandbox")], timeout=BUILD_SECONDS, stdin=subprocess.DEVNULL).returncode
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"the image was not built: {type(e).__name__}", file=sys.stderr)
        return 1


# ---- the server
def serve(settings: Settings) -> int:
    window = _take_input()
    if window.readline().strip() != "start":
        return 0
    try:
        config_path = prepare(settings.data_dir)
        config = load(config_path)
        removed = leftovers.clean()
        if removed:
            print(f"removed containers of an ended process: {', '.join(removed)}", file=sys.stderr)
        clean = _serve(replace(settings, isolation=config.execution), config, config_path, window)
    except migrations.SchemaTooNew as e:
        return _failed("newer-data", e)
    except (migrations.MigrationError, sqlite3.Error) as e:
        return _failed("data", e)
    except ConfigError as e:
        return _failed("configuration", e)
    except OSError as e:
        return _failed("files", e)
    if not clean:
        return 1  # a step was still running: the window then removes its containers
    _say({"event": "stopped"})
    return 0


def _serve(settings: Settings, config: Any, config_path: Path, window: IO[str]) -> bool:
    import uvicorn

    from .api import close_streams, create_app
    app = create_app(settings, config=config, config_path=config_path)
    listener = _listen()
    url = f"http://127.0.0.1:{listener.getsockname()[1]}/app/"

    class Server(uvicorn.Server):
        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            await super().startup(sockets)
            if self.started:
                _say({"event": "ready", "url": url})

    server = Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=3))

    basalt = companion.chosen(config, settings.data_dir, _say)
    if basalt:  # a workflow left in the queue would otherwise use up its attempts before Basalt answers
        app.state.worker.may_claim = basalt.settled.is_set

    def follow_window() -> None:
        for line in window:  # until the window closes it, or ends
            if line.strip() == "basalt" and basalt:
                basalt.start()  # the person asked for another try
        close_streams(app)
        server.should_exit = True

    threading.Thread(target=follow_window, name="sf-window", daemon=True).start()
    if basalt:
        basalt.start()
    try:
        server.run(sockets=[listener])
    finally:
        if basalt and not app.state.worker.active:  # a step that still runs needs it; then the window's job object ends both
            basalt.stop()
    return server.started and not app.state.worker.active


def _listen() -> socket.socket:
    for port in (PORT, 0):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if sys.platform == "win32":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)  # nobody else may take the address over
        try:
            s.bind(("127.0.0.1", port))
            return s
        except OSError:
            s.close()
            if port == 0:
                raise
    raise AssertionError("unreachable")


def _take_input() -> IO[str]:
    """This process alone reads the window's pipe. Started tools get an empty input: on Windows a program that inherits
    a pipe somebody is reading from hangs at its start."""
    own = os.dup(0)
    empty = os.open(os.devnull, os.O_RDONLY)
    os.dup2(empty, 0)
    os.close(empty)
    return os.fdopen(own, encoding="utf-8")


def _failed(kind: str, e: Exception) -> int:
    _say({"event": "failed", "kind": kind, "reason": str(e)})
    return 1


def _say(event: dict[str, Any]) -> None:
    with _saying:  # one line at a time, whichever thread speaks
        print(json.dumps(event), flush=True)
