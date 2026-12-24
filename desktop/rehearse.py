"""Drive the built desktop program as a person and as bad luck would. Run after `python desktop/build.py --rehearsal`:

    python desktop/rehearse.py [--installer]

Windows open and close by themselves. Everything happens in a temporary folder, no model is loaded and no provider is asked.
`--installer` also installs, updates and removes a copy named "System Factory Rehearsal" for this user."""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "build" / "desktop"
EXE = "System Factory.exe"
WM_CLOSE = 0x0010
START_SECONDS, STOP_SECONDS, RUN_SECONDS = 60, 50, 120
results: list[tuple[str, bool]] = []


def check(what: str, ok: bool) -> None:
    results.append((what, ok))
    print(f"{'ok  ' if ok else 'FAIL'} {what}", flush=True)


def until(seconds: float, ask: Callable[[], Any]) -> Any:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = ask()
        if found:
            return found
        time.sleep(0.25)
    return None


class Program:
    """One started copy with its data folder."""

    def __init__(self, folder: Path, data: Path, *, given: bool = True, debug: int | None = None):
        self.folder, self.data, self.log = folder, data, data / "logs" / "desktop.log"
        self.seen = len(self.lines())
        env = {**os.environ, **({"WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS": f"--remote-debugging-port={debug}"} if debug else {})}
        self.argv = [str(folder / EXE), *(["--data", str(data)] if given else [])]
        self.process = subprocess.Popen(self.argv, env=env, cwd=tempfile.gettempdir())

    def lines(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def said(self, event: str) -> dict[str, Any] | None:
        for line in self.lines()[self.seen:]:
            text = line.partition("Z ")[2]
            if text.startswith("{") and json.loads(text).get("event") == event:
                return json.loads(text)
        return None

    def ready(self) -> str:
        found = until(START_SECONDS, lambda: self.said("ready") or self.said("failed"))
        if not found or found["event"] != "ready":
            raise SystemExit(f"the program did not start: {found}\n" + "\n".join(self.lines()[-20:]))
        return str(found["url"]).removesuffix("/app/")

    def close(self) -> bool:
        """The person closes the window."""
        for window in windows(self.process.pid):
            ctypes.windll.user32.PostMessageW(window, WM_CLOSE, 0, 0)
        try:
            return self.process.wait(STOP_SECONDS) == 0
        except subprocess.TimeoutExpired:
            return False

    def left(self) -> list[str]:
        return [f"{p['Name']} {p['ProcessId']}" for p in processes()
                if str(self.data).lower() in (p["CommandLine"] or "").lower()
                or (p["ExecutablePath"] or "").lower().startswith(str(self.folder).lower() + "\\")]

    def nothing_left(self) -> bool:
        return bool(until(15, lambda: not self.left()))


def windows(pid: int) -> list[int]:
    found: list[int] = []
    user = ctypes.windll.user32

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(window: int, _: int) -> bool:
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(window, ctypes.byref(owner))
        if owner.value == pid and user.IsWindowVisible(window):
            found.append(window)
        return True
    user.EnumWindows(each, 0)
    return found


def processes() -> list[dict[str, Any]]:
    script = ("Get-CimInstance Win32_Process -Filter \"Name='python.exe' or Name='System Factory.exe' or Name='msedgewebview2.exe' "
              "or Name='git.exe'\" | Select-Object Name,ProcessId,ExecutablePath,CommandLine | ConvertTo-Json -Compress")
    out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, encoding="utf-8",
                         errors="replace").stdout.strip()
    found = json.loads(out) if out else []
    return found if isinstance(found, list) else [found]


def ask(url: str, body: dict[str, Any] | None = None) -> Any:
    request = urllib.request.Request(url, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=15) as r:
        return json.load(r)


def kill(pid: int) -> None:
    subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)  # this one alone, as a crash would


def backend(program: Program) -> int:
    return next(int(p["ProcessId"]) for p in processes() if p["Name"] == "python.exe" and "desktop serve" in (p["CommandLine"] or "")
                and (p["ExecutablePath"] or "").lower().startswith(str(program.folder).lower() + "\\"))


# ---- what is rehearsed
def an_ordinary_day(folder: Path, data: Path) -> None:
    program = Program(folder, data, debug=9333)
    base = program.ready()

    def page() -> Any:
        try:
            return [p for p in ask("http://127.0.0.1:9333/json/list") if p["type"] == "page" and p["url"].startswith(base)]
        except OSError:
            return None
    shown = until(30, page)
    check("the window shows the dashboard", bool(shown) and "System Factory" in shown[0]["title"])
    again = subprocess.run(program.argv, timeout=20)
    check("a second start only raises the first window", again.returncode == 0 and program.process.poll() is None)
    made = ask(f"{base}/api/v2/runs", {"mode": "simulated", "sample": "shipping"})

    def state() -> str:
        return next(str(r["state"]) for r in ask(f"{base}/api/v2/runs") if r["id"] == made["id"])
    until(RUN_SECONDS, lambda: state() not in ("queued", "running"))
    check(f"a simulated workflow runs with the Python inside ({state()})", state() == "awaiting_approval")
    record = json.loads((folder / "app/BUILD.json").read_text(encoding="utf-8"))
    run = ask(f"{base}/api/workflows/{made['id']}")
    check("its record names the revision of the build", record["revision"] in json.dumps(run))
    before = tree(folder)
    check("closing ends the program in order", program.close() and program.said("stopped") is not None)
    check("nothing is left running", program.nothing_left())
    check("the program folder was not written to", tree(folder) == before)

    program = Program(folder, data)
    base = program.ready()
    check("the workflow is still there after a restart", ask(f"{base}/api/v2/runs")[0]["state"] == "awaiting_approval")
    kill(backend(program))
    check("a crash of the backend is noticed and the window stays",
          bool(until(10, lambda: any("backend ended" in x for x in program.lines()[program.seen:]))) and program.process.poll() is None)
    check("the window still closes", program.close() and program.nothing_left())


def a_killed_window(folder: Path, data: Path) -> None:
    program = Program(folder, data)
    program.ready()
    container = f"sf-exec-rehearsal-{os.getpid()}"
    docker = shutil.which("docker")
    sys.path.insert(0, str(ROOT))
    from systemfactory import leftovers
    started = bool(docker) and subprocess.run(
        [str(docker), "run", "-d", "--rm", "--name", container, "--network", "none", "--label",
         f"{leftovers.LABEL}={leftovers.owner(backend(program))}", "systemfactory-sandbox:1", "sleep", "120"], capture_output=True).returncode == 0
    kill(program.process.pid)
    check("killing the window ends everything it started", program.nothing_left())
    program = Program(folder, data)
    program.ready()
    if started:
        names = subprocess.run([str(docker), "ps", "-a", "--format", "{{.Names}}"], capture_output=True, text=True).stdout.split()
        check("the next start removes the container that was left", container not in names)
        subprocess.run([str(docker), "rm", "-f", container], capture_output=True)
    else:
        print("skip the container that was left: Docker or the sandbox image is not available", flush=True)
    check("and works as before", program.close() and program.nothing_left())


def a_portable_copy(archive: Path, to: Path) -> None:
    with zipfile.ZipFile(archive) as z:
        z.extractall(to)
    folder = to / "System Factory"
    (folder / "data").mkdir()
    (folder / "desktop.json").write_text('{"data": "data"}', encoding="utf-8")
    program = Program(folder, folder / "data", given=False)
    program.ready()
    moved = to / "elsewhere"
    check("a portable copy keeps its data beside itself", (folder / "data/systemfactory.db").exists()
          and bool(until(20, lambda: (folder / "webview").exists())))
    check("a portable copy closes in order", program.close() and program.nothing_left())
    until(10, lambda: movable(folder, moved))
    program = Program(moved, moved / "data", given=False)
    program.ready()
    check("it can be moved with its data", program.close() and program.nothing_left() and not folder.exists())


def a_missing_drive(folder: Path, to: Path) -> None:
    copy = to / "System Factory"
    shutil.copytree(folder, copy)
    (copy / "portable.txt").write_text("", encoding="utf-8")
    absent = to / "absent" / "data"
    (copy / "desktop.json").write_text(json.dumps({"data": str(absent)}), encoding="utf-8")
    program = Program(copy, absent, given=False)
    until(10, lambda: windows(program.process.pid))
    time.sleep(2)
    check("a data folder that is not there is not made anew", program.process.poll() is None and not absent.exists())
    check("and the window closes", program.close() and program.nothing_left())


def movable(folder: Path, to: Path) -> bool:
    try:
        folder.rename(to)
        return True
    except OSError:
        return False


def an_installation(setup: Path, to: Path) -> None:
    folder, data = to / "program", to / "data"
    quiet = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER"]

    def install() -> bool:
        return subprocess.run([str(setup), *quiet, f"/DIR={folder}"], timeout=180).returncode == 0
    (folder / "app").mkdir(parents=True)
    own = folder / "app/somebody's own file.txt"
    own.write_text("keep", encoding="utf-8")
    check("it refuses a folder with other files and leaves them alone", not install() and own.read_text(encoding="utf-8") == "keep")
    shutil.rmtree(folder)
    check("it installs without administrator rights", install() and (folder / EXE).exists())
    program = Program(folder, data)
    program.ready()
    check("the installed program starts and closes", program.close() and program.nothing_left())
    database = (data / "systemfactory.db").read_bytes()
    stale = folder / "app/systemfactory/removed_in_this_version.py"
    stale.write_text("", encoding="utf-8")
    check("an update replaces the program and leaves the data alone",
          install() and not stale.exists() and (data / "systemfactory.db").read_bytes() == database)
    subprocess.run([str(folder / "unins000.exe"), *quiet], timeout=120)
    check("uninstalling removes the program", bool(until(30, lambda: not folder.exists())))
    check("uninstalling keeps the data", (data / "systemfactory.db").read_bytes() == database)


def tree(folder: Path) -> dict[str, tuple[int, int]]:
    return {str(f.relative_to(folder)): (f.stat().st_size, f.stat().st_mtime_ns) for f in folder.rglob("*") if f.is_file()}


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--installer", action="store_true")
    args = p.parse_args()
    folder = OUT / "System Factory"
    # spaces and letters outside ASCII, as in a person's name
    with tempfile.TemporaryDirectory(prefix="sf rehearsal ü ", ignore_cleanup_errors=True) as name:
        place = Path(name).resolve()
        an_ordinary_day(folder, place / "day")
        a_killed_window(folder, place / "killed")
        a_missing_drive(folder, place / "missing")
        a_portable_copy(next(OUT.glob("*-portable.zip")), place / "portable")
        if args.installer:
            an_installation(next(OUT.glob("*-rehearsal.exe")), place / "installed")
    failed = [what for what, ok in results if not ok]
    print(f"{len(results) - len(failed)} of {len(results)} hold")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
