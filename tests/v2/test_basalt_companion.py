"""Basalt as the desktop program starts and stops it. A small stand-in answers in its place; no model is involved."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from systemfactory import companion, desktop, projects
from systemfactory.config import Settings
from systemfactory.orchestrator import Orchestrator, Worker
from systemfactory.v2.config.load import load

from .test_m9_desktop import begin, event

DOUBLE = Path(__file__).with_name("basalt_double.py")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def until(ask, seconds: float = 20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := ask():
            return found
        time.sleep(0.05)
    raise AssertionError("it did not happen in time")


@pytest.fixture
def place(tmp_path):
    folder = tmp_path / "models ü"
    folder.mkdir()
    shutil.copy(DOUBLE, folder / "serve")
    (folder / "basalt.json").write_text("{}", encoding="utf-8")
    return folder


@pytest.fixture
def make(place, tmp_path):
    made = []

    def _make(port: int, **changes):
        said: list[dict] = []
        options = {"program": Path(sys.executable), "config": place / "basalt.json", "origin": f"http://127.0.0.1:{port}",
                   "log": tmp_path / "logs" / "basalt.log", "say": said.append, **changes}
        made.append(companion.Companion(**options))
        return made[-1], said
    yield _make
    for c in made:
        c.stop()


def states(said: list[dict]) -> list[str]:
    assert all(e["event"] == "basalt" and e["detail"] for e in said)
    return [e["state"] for e in said]


def test_it_is_started_reported_when_it_answers_and_stopped(make, tmp_path):
    port = free_port()
    c, said = make(port)
    c.start()
    until(lambda: "running" in states(said))
    assert states(said) == ["starting", "running"] and companion.who_answers(f"http://127.0.0.1:{port}") == "basalt"
    c.stop()
    assert companion.who_answers(f"http://127.0.0.1:{port}") is None
    c.stop()  # a second time changes nothing
    assert states(said) == ["starting", "running"], "an end that was asked for is not a failure"
    assert "double started" in (tmp_path / "logs" / "basalt.log").read_text(encoding="utf-8")


def test_one_that_is_already_running_is_used_and_left_alone(make):
    port = free_port()
    first, said = make(port)
    first.start()
    until(lambda: "running" in states(said))
    second, seen = make(port)
    second.start()
    until(lambda: seen)
    second.stop()
    assert states(seen) == ["elsewhere"] and companion.who_answers(f"http://127.0.0.1:{port}") == "basalt"


def test_another_program_at_the_address_is_named_and_left_alone(make, place):
    port = free_port()
    (place / "basalt.json").write_text('{"service": "something"}', encoding="utf-8")
    other = subprocess.Popen([sys.executable, "serve", "--config", "basalt.json", "--host", "127.0.0.1", "--port", str(port)],
                             cwd=place, stdout=subprocess.DEVNULL)
    try:
        until(lambda: companion.who_answers(f"http://127.0.0.1:{port}"))
        c, said = make(port)
        c.start()
        until(lambda: said)
        c.stop()
        assert states(said) == ["failed"] and str(port) in said[0]["detail"] and other.poll() is None
    finally:
        other.kill()
        other.wait()


def test_an_end_that_nobody_asked_for_is_a_failure(make, place, tmp_path):
    (place / "basalt.json").write_text('{"fail": true}', encoding="utf-8")
    c, said = make(free_port())
    c.start()
    until(lambda: "failed" in states(said))
    assert states(said) == ["starting", "failed"] and "code 3" in said[-1]["detail"]
    assert "no such model" in (tmp_path / "logs" / "basalt.log").read_text(encoding="utf-8")


def test_it_can_be_started_again_after_a_failure_and_only_once(make, place):
    settings = place / "basalt.json"
    settings.write_text('{"fail": true}', encoding="utf-8")
    c, said = make(free_port())
    c.start()
    until(lambda: "failed" in states(said))
    settings.write_text("{}", encoding="utf-8")
    until(lambda: not c.busy())
    c.start()
    c.start()
    until(lambda: "running" in states(said))
    assert states(said) == ["starting", "failed", "starting", "running"]


def test_the_end_of_one_started_elsewhere_is_noticed(make):
    port = free_port()
    first, said = make(port)
    first.start()
    until(lambda: "running" in states(said))
    second, seen = make(port)
    second.start()
    until(lambda: seen)
    first.stop()
    until(lambda: "failed" in states(seen))
    assert states(seen) == ["elsewhere", "failed"]


def test_a_start_that_never_answers_is_reported(make, place, monkeypatch):
    monkeypatch.setattr(companion, "START_SECONDS", 1)
    (place / "basalt.json").write_text('{"service": "something"}', encoding="utf-8")
    c, said = make(free_port())
    c.start()
    until(lambda: "late" in states(said))
    assert states(said) == ["starting", "late"] and c.settled.is_set() and "basalt.log" in said[-1]["detail"]


@pytest.mark.parametrize("missing", ["program", "config"])
def test_a_missing_file_is_named(make, tmp_path, missing):
    c, said = make(free_port(), **{missing: tmp_path / "gone.x"})
    c.start()
    until(lambda: said)
    assert states(said) == ["failed"] and "gone.x" in said[0]["detail"]


def test_nothing_begins_after_it_was_stopped(make, place):
    c, said = make(free_port())
    c.stop()
    c.start()
    time.sleep(1)
    assert "running" not in states(said) and not (place / "environment.json").exists()


def test_it_gets_no_setting_of_ours_and_may_not_download(make, place, monkeypatch):
    monkeypatch.setenv("SF_DATA_DIR", "private")
    monkeypatch.setenv("PYTHONUTF8", "1")
    monkeypatch.setenv("SOME_API_KEY", "secret")
    monkeypatch.setenv("NAMED_IN_THE_CONFIGURATION", "secret")
    c, said = make(free_port(), withheld=frozenset({"NAMED_IN_THE_CONFIGURATION"}))
    c.start()
    until(lambda: "running" in states(said))
    env = json.loads((place / "environment.json").read_text(encoding="utf-8"))
    assert not [k for k in env if k.startswith(("SF_", "PYTHON"))] and env["UV_OFFLINE"] == "1"
    assert "secret" not in env.values()


@pytest.mark.parametrize("fails", [False, True])
def test_queued_work_waits_until_it_runs_or_failed(make, place, fails):
    (place / "basalt.json").write_text(json.dumps({"delay": 1.5, "fail": fails}), encoding="utf-8")
    c, said = make(free_port())
    c.start()
    until(lambda: "starting" in states(said))
    assert not c.settled.is_set()
    assert c.settled.wait(20) and states(said)[-1] == ("failed" if fails else "running")


def test_a_worker_claims_nothing_before_it_may(tmp_path):
    settings = Settings(data_dir=tmp_path / "data")
    projects.create_all(settings)
    orch = Orchestrator(settings)
    _, sample = projects.sample("shipping")
    wf = orch.submit(sample["title"], sample["body"], project="shopcart")
    worker, open_ = Worker(orch), threading.Event()
    worker.may_claim = open_.is_set
    worker.start()
    try:
        time.sleep(1.5)
        assert orch.store.get_workflow(wf)["state"] == "queued" and worker.last_error is None
        open_.set()
        until(lambda: orch.store.get_workflow(wf)["state"] != "queued")
    finally:
        worker.stop()


def test_a_long_log_is_put_aside(make, tmp_path, monkeypatch):
    monkeypatch.setattr(companion, "LOG_BYTES", 10)
    log = tmp_path / "logs" / "basalt.log"
    log.parent.mkdir()
    log.write_text("an earlier day, long enough", encoding="utf-8")
    c, said = make(free_port())
    c.start()
    until(lambda: "running" in states(said))
    assert "earlier" in (tmp_path / "logs" / "basalt.log.1").read_text(encoding="utf-8") and "earlier" not in log.read_text(encoding="utf-8")


# ---- what the desktop program makes of its settings
def configured(data: Path, port: int) -> Path:
    path = desktop.prepare(data)
    path.write_text(path.read_text(encoding="utf-8").replace("127.0.0.1:8080", f"127.0.0.1:{port}"), encoding="utf-8")
    return path


def test_without_a_choice_nothing_is_started(tmp_path, monkeypatch):
    monkeypatch.delenv("SF_BASALT", raising=False)
    monkeypatch.delenv("SF_BASALT_CONFIG", raising=False)
    assert companion.chosen(load(desktop.prepare(tmp_path)), tmp_path, print) is None


def test_a_server_on_another_computer_is_not_started_here(tmp_path, monkeypatch):
    monkeypatch.setenv("SF_BASALT", sys.executable)
    monkeypatch.setenv("SF_BASALT_CONFIG", str(tmp_path / "b.json"))
    said: list[dict] = []
    config = load(desktop.prepare(tmp_path))
    elsewhere = config.model_copy(update={"providers": ()})
    assert companion.chosen(elsewhere, tmp_path, said.append) is None and states(said) == ["failed"]


def test_it_lives_as_long_as_the_window(tmp_path, place):
    port = free_port()
    configured(tmp_path / "data", port)
    p = begin(tmp_path / "data", extra={"SF_BASALT": sys.executable, "SF_BASALT_CONFIG": str(place / "basalt.json")})
    try:
        seen = [event(p) for _ in range(3)]
        assert sorted(e.get("state", e["event"]) for e in seen) == ["ready", "running", "starting"]
        assert p.stdin is not None
        p.stdin.write("basalt\n")  # asked for while it runs: nothing happens
        p.stdin.flush()
        p.stdin.close()
        assert p.wait(timeout=40) == 0 and event(p) == {"event": "stopped"}
        assert companion.who_answers(f"http://127.0.0.1:{port}") is None
    finally:
        p.kill()
    assert (tmp_path / "data" / "logs" / "basalt.log").exists() and os.path.exists(place)
