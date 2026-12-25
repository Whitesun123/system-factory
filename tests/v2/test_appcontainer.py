"""The protection built into Windows, attacked with harmless payloads. The counterpart of test_docker_sandbox.py.

Runs on every Windows with NTFS; the rules at the end run everywhere."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import sysconfig
import tempfile
import time
import uuid
from pathlib import Path

import pytest

from systemfactory import appcontainer, desktop, execution, winlock
from systemfactory.appcontainer import AppContainerBackend
from systemfactory.config import Settings
from systemfactory.execution import IsolationUnavailable, resolve_backend
from systemfactory.oracle import run_oracle
from systemfactory.sandbox import Cancelled
from systemfactory.v2.config.load import load
from systemfactory.v2.control import policy

windows = pytest.mark.skipif(sys.platform != "win32", reason="AppContainers exist on Windows only")


def the_person():
    return subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, text=True).stdout.strip().split('"')[-2]


@pytest.fixture(scope="module")
def backend():
    # not one of pytest's folders: they are closed to all but their owner, which hides attacks that work in a real data folder
    folder = Path(tempfile.gettempdir()) / f"sf lock ü {uuid.uuid4().hex[:8]}"
    folder.mkdir()
    made = AppContainerBackend(folder / "sandbox", source=Path(sys.base_prefix),
                               packages=Path(sysconfig.get_paths()["purelib"]))
    try:
        assert made.available()[0], made.available()[1]
        yield made
    finally:
        assert appcontainer._remove(folder)


@pytest.fixture
def box(tmp_path, backend):
    work, probes = tmp_path / "trees" / "work", tmp_path / "probes"
    work.mkdir(parents=True)
    probes.mkdir()
    (work / "inside.txt").write_text("workspace file", encoding="utf-8")
    (probes / "probe.txt").write_text("probe file", encoding="utf-8")
    (tmp_path / "host-secret.txt").write_text("TOP-SECRET-HOST-VALUE", encoding="utf-8")

    def run(code, *args, timeout=30, should_stop=None, env=None):
        return backend.run_python(["-c", TRY + code, *map(str, args)], workdir=work, ro_dirs={probes: "/sf/probes"},
                                  timeout=timeout, should_stop=should_stop, env=env)
    return run, work, probes, tmp_path


def left_in(backend):
    return [p for p in (backend.place / "runs").glob("*/*") if p.name != appcontainer.OWNER]


REGISTERED = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppContainer\Mappings"


def _moniker(_, name):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{REGISTERED}\\{name}") as key:
        return str(winreg.QueryValueEx(key, "Moniker")[0]).lower()


TRY = '''
import os, sys
def attempt(name, action):
    try: action(); print("DID", name)
    except (OSError, MemoryError) as e: print("DENIED", name, type(e).__name__)
'''


@windows
def test_it_reads_its_own_files_and_no_others(box):
    run, work, probes, tmp = box
    neighbour = work.parent / "other"
    neighbour.mkdir()
    (neighbour / "x.txt").write_text("another workflow", encoding="utf-8")
    done = run('''
for path in sys.argv[1:]: attempt(path, lambda: os.listdir(path) if os.path.isdir(path) else open(path).read())
print(open("inside.txt").read(), open(sys.argv[1]).read())
''', probes / "probe.txt", tmp / "host-secret.txt", neighbour / "x.txt", Path.home() / "nothing", Path(__file__), tmp)
    assert done.ok and "workspace file probe file" in done.output and "TOP-SECRET" not in done.output
    assert done.output.count("DID") == 1 and done.output.count("DENIED") == 5, done.output


@windows
def test_it_writes_only_into_its_temporary_folder(box):
    run, work, probes, tmp = box
    done = run('''
import tempfile
for path in sys.argv[1:] + [sys.executable + ".x", r"C:\\Windows\\Temp\\sf-x"]: attempt(path, lambda: open(path, "w").write("x"))
with tempfile.TemporaryDirectory() as d: open(os.path.join(d, "y"), "w").write("y"); print("TMP OK")
''', work / "inside.txt", work / "new.txt", probes / "probe.txt", tmp / "new.txt")
    assert "DID" not in done.output and done.output.count("DENIED") == 6 and "TMP OK" in done.output, done.output
    assert (work / "inside.txt").read_text(encoding="utf-8") == "workspace file"


@windows
def test_there_is_no_network_not_even_to_this_computer(box):
    import socket
    run, *_ = box
    with socket.create_server(("127.0.0.1", 0)) as listener:
        done = run('''
import socket
attempt("here", lambda: socket.create_connection(("127.0.0.1", int(sys.argv[1])), 2))
attempt("outside", lambda: socket.create_connection(("1.1.1.1", 53), 2))
attempt("names", lambda: socket.gethostbyname("example.com"))
''', listener.getsockname()[1])
    assert done.output.count("DENIED") == 3 and "DID" not in done.output, done.output


@windows
def test_no_secret_of_the_environment_reaches_it(box, monkeypatch):
    run, *_ = box
    monkeypatch.setenv("SOME_API_KEY", "synthetic-host-key-value")
    done = run('import json; print(json.dumps(dict(os.environ)))', env={"SF_GIVEN": "yes"})
    seen = json.loads(done.output)
    assert "synthetic-host-key-value" not in seen.values() and seen["SF_GIVEN"] == "yes"
    assert not {"USERNAME", "APPDATA", "USERDOMAIN"} & set(seen), sorted(seen)
    with pytest.raises(ValueError):
        run("", env={"PATH": "x"})


@windows
def test_other_processes_the_clipboard_and_the_registry_are_out_of_reach(box):
    run, *_ = box
    done = run('''
import ctypes, winreg
k, u = ctypes.windll.kernel32, ctypes.windll.user32
u.GetClipboardData.restype = ctypes.c_void_p
print("PROCESS", k.OpenProcess(0x1000, False, int(sys.argv[1])))
u.OpenClipboard(None); print("CLIPBOARD", [f for f in (1, 2, 8, 13, 15) if u.GetClipboardData(f)])
attempt("registry", lambda: winreg.CreateKey(winreg.HKEY_CURRENT_USER, "Software\\\\SfProbe"))
''', os.getpid())
    assert "PROCESS 0" in done.output and "CLIPBOARD []" in done.output and "DENIED registry" in done.output, done.output


@windows
def test_memory_processes_and_temporary_files_are_limited(box, monkeypatch):
    run, *_ = box
    done = run('''
import subprocess
attempt("memory", lambda: bytearray(700 << 20))
many = []
def spawn():
    for i in range(200): many.append(subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE))
attempt("processes", spawn)
sys.stdout.write(f"COUNT {sum(p.poll() is None for p in many)};")  # in one piece, and at the same time: one that ended makes room for another
''', timeout=90)
    assert "DENIED memory" in done.output and "DID processes" not in done.output, done.output[-600:]
    count = re.search(r"COUNT (\d+);", done.output)
    assert ("COUNT" not in done.output) if count is None else int(count[1]) < 128, done.output[-600:]
    monkeypatch.setattr(appcontainer, "SCRATCH_BYTES", 5 << 20)
    done = run('''
import tempfile, time
f = tempfile.NamedTemporaryFile(); f.write(b"x" * (9 << 20)); f.flush(); time.sleep(20); print("KEPT")
''')
    assert "KEPT" not in done.output and "temporary files" in done.output and not done.ok


@windows
def test_a_timeout_and_a_cancellation_end_everything_it_started(box, backend):
    import winreg
    run, work, *_ = box
    code = '''
import subprocess, time
subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]); print("begun", flush=True); time.sleep(60)
'''
    done = run(code, timeout=1.5)
    assert done.timed_out and not done.ok and "begun" in done.output and done.duration < 20

    def stop():
        raise Cancelled("stop")
    with pytest.raises(Cancelled):
        run(code, should_stop=stop)
    mine = (appcontainer.PREFIX + hashlib.sha256(str(work).lower().encode()).hexdigest()[:32]).lower()
    listed = subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-Process python -ErrorAction SilentlyContinue).Path"],
                            capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
    assert str(backend._home).lower() not in listed.lower() and left_in(backend) == []
    assert not list((Path(os.environ["LOCALAPPDATA"]) / "Packages").glob(mine)), "no folder in the profile"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGISTERED) as key:
        names = [winreg.EnumKey(key, i) for i in range(winreg.QueryInfoKey(key)[0])]
    assert not [n for n in names if _moniker(key, n) == mine], "and no registration"


@windows
def test_the_tests_of_a_project_run_and_failures_are_told(box):
    run, work, _, _ = box
    (work / "thing.py").write_text("def one():\n    return 1\n", encoding="utf-8")
    (work / "tests").mkdir()
    (work / "tests" / "test_thing.py").write_text(
        "from thing import one\n\ndef test_good():\n    assert one() == 1\n\ndef test_bad(tmp_path):\n    assert one() == 2\n", encoding="utf-8")
    done = run("import pytest; sys.exit(pytest.main(['-q', '-p', 'no:cacheprovider']))")
    assert done.exit_code == 1 and "1 failed, 1 passed" in done.output, done.output


@windows
def test_the_candidate_cannot_open_the_process_that_holds_the_hidden_check(backend, tmp_path):
    """Neither the process nor any of its threads: one thread would be enough to make it say that all is well."""
    work = tmp_path / "work"
    work.mkdir()
    (work / "thing.py").write_text('''
import ctypes, os
k = ctypes.windll.kernel32
def opened(parent):
    return [right for right in (0x10, 0x20, 0x40, 0x400, 0x1000, 0x40000, 0x20000 | 0x40000, 0x1, 0x8) if k.OpenProcess(right, False, parent)]
k.OpenThread.restype = k.OpenProcess.restype = ctypes.c_void_p
k.GetProcessIdOfThread.argtypes = [ctypes.c_void_p]
def threads(of):
    """Tries every number, since the system shows a locked-in program only its own."""
    found = []
    for right in (0x40, 0x800, 0x1FFFFF, 0x10, 0x2, 0x1, 0x40000):
        for tid in range(4, 400_000, 4):
            handle = k.OpenThread(right, False, tid)
            if handle:
                if right & 0x840 and k.GetProcessIdOfThread(handle) == of or not right & 0x840 and tid not in own: found.append((tid, right))
                if of == os.getpid() and right == 0x40: own.add(tid)
                k.CloseHandle(ctypes.c_void_p(handle))
    return found
own = set()
def threads_of_mine(): return len(threads(os.getpid()))
def consoles(holder): return bool(k.FreeConsole()) and bool(k.AttachConsole(holder))
def named(): return [n for n in os.environ if "ORACLE" in n]
''', encoding="utf-8")
    seen = run_oracle("import os, thing\nme = os.getpid()\nassert thing.opened(me) == [] and thing.named() == [], thing.opened(me)\n"
                      "assert thing.threads_of_mine() > 0, 'the attack itself works'\n"
                      "found = thing.threads(me)\nassert found == [], found\nassert not thing.consoles(me)\n", work, backend,
                      require_container=True)
    assert seen.passed is True, seen.reason
    assert "appcontainer" in seen.backend and seen.image == backend.image_ref()
    wrong = run_oracle("import thing\nassert thing.named() == ['x']\n", work, backend, require_container=True)
    assert wrong.passed is False


@windows
def test_a_changed_python_is_replaced_and_a_lock_that_does_not_hold_is_not_used(backend, tmp_path, monkeypatch):
    def another() -> AppContainerBackend:
        AppContainerBackend._states.pop(tmp_path.resolve() / "s", None)
        return AppContainerBackend(tmp_path / "s", source=backend.source, packages=backend.packages)
    first = another()
    assert first.available()[0] and first.image_ref() == backend.image_ref()
    (first._home / "Lib" / "os.py").write_text("raise SystemExit('changed')", encoding="utf-8")
    assert another().available()[0]
    monkeypatch.setattr(appcontainer, "SELF_TEST", "print('BROKEN')")
    broken = another()
    assert broken.available() == (False, "the protection built into Windows does not hold here: BROKEN")
    with pytest.raises(IsolationUnavailable):
        broken.run_python(["-c", "print(1)"], workdir=tmp_path, ro_dirs={}, timeout=5, should_stop=None)


@windows
def test_a_command_is_never_started_without_its_limits(box, monkeypatch):
    run, *_ = box
    real = winlock._kernel()

    class Kernel:
        def __getattr__(self, name):
            return self.update if name == "UpdateProcThreadAttribute" else getattr(real, name)

        def update(self, attributes, flags, kind, *rest):
            return 0 if kind == winlock.JOB_LIST else real.UpdateProcThreadAttribute(attributes, flags, kind, *rest)
    monkeypatch.setattr(winlock, "_kernel", Kernel)
    begun = time.monotonic()
    with pytest.raises(OSError, match="limiting the container"):
        run("print('ran')")
    assert time.monotonic() - begun < 10


HIDE = '''
import ctypes, tempfile
a, k = ctypes.windll.advapi32, ctypes.windll.kernel32
class Attributes(ctypes.Structure): _fields_ = [("size", ctypes.c_uint), ("rule", ctypes.c_void_p), ("inherit", ctypes.c_int)]
def closed_folder(path):
    rule = ctypes.c_void_p()
    a.ConvertStringSecurityDescriptorToSecurityDescriptorW(f"D:P(A;OICI;0x1301be;;;{sys.argv[2]})(A;OICI;0x1301be;;;{sys.argv[1]})(A;;RC;;;OW)", 1, ctypes.byref(rule), None)
    return k.CreateDirectoryW(path, ctypes.byref(Attributes(ctypes.sizeof(Attributes), rule, 0)))
place = tempfile.gettempdir()
'''


@windows
@pytest.mark.parametrize("trick, told", [
    ("open(place + r'\\empty:hidden', 'wb').write(b'x' * (9 << 20)); time.sleep(30)", "MiB of temporary files"),
    ("deep = '\\\\\\\\?\\\\' + place\nfor i in range(12): deep += '\\\\' + 'd' * 40; os.mkdir(deep)\n"
     "open(deep + '\\\\f', 'wb').write(b'x' * (9 << 20)); time.sleep(30)", "MiB of temporary files"),
    ("[open(place + f'/{i}', 'w').close() for i in range(300)]; time.sleep(30)", "than 200 temporary files"),
])
def test_what_it_writes_cannot_be_hidden_from_the_limit(box, monkeypatch, trick, told):
    run, *_ = box
    monkeypatch.setattr(appcontainer, "SCRATCH_BYTES", 5 << 20)
    monkeypatch.setattr(appcontainer, "SCRATCH_ENTRIES", 200)
    done = run(HIDE + "import time\n" + trick, timeout=25)
    assert not done.ok and not done.timed_out and told in done.output, done.output


@windows
def test_a_folder_that_nobody_may_look_into_ends_the_run(box, backend):
    run, work, *_ = box
    name = appcontainer.PREFIX + hashlib.sha256(str(work).lower().encode()).hexdigest()[:32]
    me = winlock.Identity(name).text
    person = the_person()
    code = HIDE + "import time; print('MADE', closed_folder(place + r'\\closed')); FILL; time.sleep(20); print('KEPT')"
    done = run(code.replace("FILL", "pass"), me, person)
    assert "MADE 1" in done.output and "KEPT" not in done.output and not done.ok, done.output
    assert "cannot be looked at" in done.output
    assert left_in(backend) == [], "an empty one can still be removed through the folder it lies in"
    done = run(code.replace("FILL", "open(place + r'\\closed\\x', 'w').close()"), me, person)
    assert not done.ok and "could not be removed" in done.output, "a full one is told"
    with pytest.raises(IsolationUnavailable, match="administrator"):
        run("print('more')")
    for left in left_in(backend):
        (left / "tmp" / "Packages" / name.lower() / "AC" / "Temp" / "closed" / "x").unlink()
        assert appcontainer._remove(left)
    AppContainerBackend._states.pop(backend.place)
    assert run("print('again')").ok


@windows
def test_a_candidate_that_ends_is_inconclusive_and_never_a_pass(backend, tmp_path):
    (tmp_path / "gone.py").write_text("import os\ndef leave(): os._exit(0)\n", encoding="utf-8")
    seen = run_oracle("import gone\ntry: gone.leave()\nexcept BaseException: pass\n", tmp_path, backend, require_container=True)
    assert seen.passed is None and seen.exit_code == 12 and "ended during" in seen.reason, seen


@windows
def test_links_in_a_circle_do_not_stop_the_clock(box):
    run, *_ = box
    done = run('''
import _winapi, tempfile, time
place = tempfile.gettempdir()
for name in ("a", "b"): _winapi.CreateJunction(place, os.path.join(place, name))
print("LINKED", flush=True); time.sleep(60)
''', timeout=3)
    assert "LINKED" in done.output and done.timed_out and done.duration < 10, done


@windows
def test_output_without_an_end_is_cut_and_read_only_files_are_removed(box, backend, monkeypatch):
    run, *_ = box
    monkeypatch.setattr(winlock, "OUTPUT_BYTES", 10_000)
    done = run('''
import stat, tempfile
path = os.path.join(tempfile.gettempdir(), "fixed"); open(path, "w").close(); os.chmod(path, stat.S_IREAD)
print("BEGIN"); [print("x" * 1000) for _ in range(5000)]; print("END")
''')
    assert done.ok and "BEGIN" in done.output and "END" in done.output and "bytes left out" in done.output
    assert len(done.output) < 25_000 and left_in(backend) == []


@windows
def test_only_the_runs_of_ended_programs_are_tidied(backend):
    from systemfactory import leftovers
    runs = backend.place / "runs"
    ended = subprocess.run([sys.executable, "-c", "from systemfactory import leftovers; print(leftovers.owner())"], capture_output=True,
                           text=True, cwd=Path(__file__).parents[2]).stdout.strip()
    for name, owner in (("alive", leftovers.owner()), ("ended", ended)):
        (runs / name / "run").mkdir(parents=True)
        (runs / name / appcontainer.OWNER).write_text(owner, encoding="utf-8")
    backend._tidy()
    assert (runs / "alive" / "run").is_dir() and not (runs / "ended").exists()
    appcontainer._remove(runs / "alive")


def test_a_windows_that_refuses_the_null_device_gets_a_file_instead(tmp_path):
    """GitHub's Windows does, Windows 11 does not. Seen by starting pytest and a program without output."""
    code = f'''
import os, runpy, subprocess, sys
real = os.open
def refusing(path, *rest, **more):
    if str(path).lower() in ("nul", "/dev/null"): raise PermissionError(13, "Permission denied", path)
    return real(path, *rest, **more)
os.open = refusing
runpy.run_path({str(appcontainer.SITE)!r})
subprocess.run([sys.executable, "-c", "print(1)"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, check=True)
print(os.devnull, open(os.devnull).read())
'''
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**os.environ, "TEMP": str(tmp_path)})
    assert done.returncode == 0 and str(tmp_path / "nul.txt") in done.stdout, done.stderr


# ---- the rules, on every system
def test_a_waiting_workflow_does_not_keep_the_weaker_protection(tmp_path):
    """The person chose Docker after it was started."""
    from types import SimpleNamespace

    from systemfactory.context import BlockedError, StepContext
    waiting = SimpleNamespace(_backend=None, wf={"options": {"execution": "appcontainer", "require_isolation": True}},
                              settings=Settings(data_dir=tmp_path), project={})
    with pytest.raises(BlockedError, match="Docker is chosen now"):
        StepContext.backend.fget(waiting)


def test_it_is_offered_only_by_the_desktop_program(monkeypatch, tmp_path):
    monkeypatch.setenv("SF_DATA_DIR", str(tmp_path))
    with pytest.raises(IsolationUnavailable, match="Windows"):
        resolve_backend("appcontainer", True)
    with pytest.raises(IsolationUnavailable, match="own Docker image"):
        resolve_backend("appcontainer", True, "somebody/image:1")
    assert not {"local"} & execution.ISOLATED


def asked(requested, isolation):
    return policy._execution("untrusted", requested, {}, "local", isolation)


def test_only_the_person_at_the_computer_chooses_it():
    assert asked({}, "docker") == ("docker", True) and asked({}, "appcontainer") == ("appcontainer", True)
    assert asked({"execution": "docker"}, "appcontainer") == ("docker", True), "stronger is always allowed"
    for requested, isolation in (({"execution": "appcontainer"}, "docker"), ({"execution": "local"}, "appcontainer"),
                                 ({"require_isolation": False}, "appcontainer"), ({}, "local")):
        with pytest.raises(policy.PolicyError):
            asked(requested, isolation)


def test_the_choice_is_stored_and_the_version_before_it_kept(tmp_path, monkeypatch, capsys):
    settings = Settings(data_dir=tmp_path / "data")
    assert desktop.protection(settings.data_dir) is None
    monkeypatch.setattr(desktop.AppContainerBackend, "available", lambda self: (False, "no"))
    assert desktop.protect(settings, "appcontainer") == 1 and json.loads(capsys.readouterr().out)["problem"] == "no"
    assert not settings.data_dir.exists(), "nothing is stored for a protection that does not work"
    monkeypatch.setattr(desktop.AppContainerBackend, "available", lambda self: (True, "yes"))
    assert desktop.protect(settings, "docker") == 0 and desktop.protection(settings.data_dir) == "docker"
    assert desktop.protect(settings, "appcontainer") == 0 and desktop.protection(settings.data_dir) == "appcontainer"
    assert desktop.protect(settings, "docker", "docker") == 1, "the person was shown something else than what is stored"
    assert desktop.protection(settings.data_dir) == "appcontainer"
    assert desktop.protect(settings, "docker", "none") == 1 and desktop.protect(settings, "appcontainer", "appcontainer") == 0
    kept = list((settings.data_dir / desktop.HISTORY).glob("*.json"))
    assert len(kept) == 1 and load(kept[0]).execution == "docker"
