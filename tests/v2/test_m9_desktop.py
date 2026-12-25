"""M9: what the desktop window relies on. The window itself is checked by desktop/rehearse.py on Windows."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from systemfactory import config as config_mod
from systemfactory import desktop, leftovers, migrations
from systemfactory.config import Settings
from systemfactory.execution import DockerExecutionBackend
from systemfactory.orchestrator import source_provenance
from systemfactory.store import Store
from systemfactory.v2.config.load import load

from ..conftest import needs_docker

ROOT = Path(__file__).resolve().parents[2]


# ---- first start
def test_the_first_start_writes_a_usable_configuration_and_later_starts_keep_it(tmp_path):
    path = desktop.prepare(tmp_path / "data")
    assert load(path).providers and path.parent == tmp_path / "data"
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    edited = path.read_bytes()
    assert desktop.prepare(tmp_path / "data") == path and path.read_bytes() == edited


@pytest.mark.parametrize("found, docker, expected", [
    ({"git": "git", "docker": "docker"}, "daemon", {"git": True, "docker": False, "sandbox": False}),
    ({"git": "git", "docker": "docker"}, "image", {"git": True, "docker": True, "sandbox": False}),
    ({"git": "git", "docker": "docker"}, "ok", {"git": True, "docker": True, "sandbox": True}),
    ({}, "ok", {"git": False, "docker": False, "sandbox": False})])
def test_the_checks_say_what_is_missing_and_what_it_is_for(monkeypatch, found, docker, expected):
    def run(argv, **_):
        failing = (argv[1] == "info" and docker == "daemon") or (argv[1] == "image" and docker == "image")
        return subprocess.CompletedProcess(argv, int(failing), "1.2.3\n", "no")
    monkeypatch.setattr(desktop.shutil, "which", found.get)
    monkeypatch.setattr(desktop.subprocess, "run", run)
    checks = desktop.checks()
    assert {c["id"]: c["ok"] for c in checks} == expected
    assert [c["id"] for c in checks if c["required"]] == ["git"]
    assert all(c["detail"] and c["purpose"] for c in checks)


def test_a_check_that_hangs_is_a_failed_check(monkeypatch):
    def run(argv, **_):
        raise subprocess.TimeoutExpired(argv, 1)
    monkeypatch.setattr(desktop.shutil, "which", lambda name: name)
    monkeypatch.setattr(desktop.subprocess, "run", run)
    assert not any(c["ok"] for c in desktop.checks())


# ---- the server under a window
def begin(data: Path, *, say: str | None = "start\n", extra: dict[str, str] | None = None) -> subprocess.Popen[str]:
    p = subprocess.Popen([sys.executable, "-B", "-m", "systemfactory", "desktop", "serve"], cwd=ROOT, text=True,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8",
                         env={**{k: v for k, v in os.environ.items() if not k.startswith("SF_BASALT")}, "SF_DATA_DIR": str(data),
                              **(extra or {})})
    if say is not None:
        assert p.stdin is not None
        p.stdin.write(say)
        p.stdin.flush()
    return p


def event(p: subprocess.Popen[str]) -> dict:
    assert p.stdout is not None
    return json.loads(p.stdout.readline())


def test_the_server_reports_its_address_and_ends_when_the_window_does(tmp_path):
    p = begin(tmp_path / "data")
    try:
        ready = event(p)
        assert ready["event"] == "ready" and ready["url"].startswith("http://127.0.0.1:")
        base = ready["url"].split("/app/")[0]
        with urllib.request.urlopen(f"{base}/api/v2/configuration", timeout=10) as r:
            assert json.load(r)["editable"] is True
        # a second one finds the usual port taken and uses another
        q = begin(tmp_path / "other")
        try:
            assert event(q)["url"] != ready["url"]
        finally:
            q.communicate(timeout=30)
        assert p.stdin is not None
        p.stdin.close()  # as Windows does when the window's process is gone
        assert p.wait(timeout=30) == 0 and event(p) == {"event": "stopped"}
    finally:
        p.kill()


def test_nothing_begins_before_the_window_owns_the_process(tmp_path):
    p = begin(tmp_path / "data", say=None)
    p.communicate(timeout=30)
    assert p.returncode == 0 and not (tmp_path / "data").exists()


def test_a_database_of_a_newer_version_is_explained_and_left_alone(tmp_path):
    db = tmp_path / "data" / "systemfactory.db"
    Store(db)
    c = migrations.connect(db)
    c.execute(f"PRAGMA user_version = {migrations.LATEST + 1}")
    c.close()
    before = db.read_bytes()
    p = begin(tmp_path / "data")
    try:
        failed = event(p)
        p.communicate(timeout=30)
    finally:
        p.kill()
    assert failed["event"] == "failed" and failed["kind"] == "newer-data" and "newer" in failed["reason"]
    assert p.returncode == 1 and db.read_bytes() == before


def test_a_damaged_database_is_explained_and_left_alone(tmp_path):
    db = tmp_path / "data" / "systemfactory.db"
    db.parent.mkdir()
    db.write_bytes(b"this is not a database " * 100)
    before = db.read_bytes()
    p = begin(tmp_path / "data")
    try:
        failed = event(p)
        p.communicate(timeout=30)
    finally:
        p.kill()
    assert (failed["event"], failed["kind"], p.returncode) == ("failed", "data", 1) and db.read_bytes() == before


def test_going_back_to_an_older_version_restores_the_copy_made_before_the_update(tmp_path):
    db = tmp_path / "systemfactory.db"
    Store(db)
    copy = migrations.backup(db)
    c = migrations.connect(db)
    c.execute(f"PRAGMA user_version = {migrations.LATEST + 1}")
    c.close()
    with pytest.raises(migrations.SchemaTooNew):
        Store(db)
    migrations.restore(copy, db)
    assert Store(db).list_workflows() == []


def test_a_broken_configuration_is_explained(tmp_path):
    desktop.prepare(tmp_path / "data").write_text("{", encoding="utf-8")
    p = begin(tmp_path / "data")
    try:
        failed = event(p)
        p.communicate(timeout=30)
    finally:
        p.kill()
    assert failed["kind"] == "configuration" and p.returncode == 1


def test_an_end_with_a_step_still_running_is_not_called_orderly(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(desktop, "_take_input", lambda: io.StringIO("start\n"))
    monkeypatch.setattr(desktop, "_serve", lambda *a: False)
    assert desktop.serve(Settings(data_dir=tmp_path / "data")) == 1 and "stopped" not in capsys.readouterr().out


# ---- containers
def test_an_owner_is_recognised_by_more_than_its_number():
    mine = leftovers.owner()
    node, pid, started = mine.rsplit("|", 2)
    assert leftovers.gone(mine) is False
    assert leftovers.gone(f"{node}|{pid}|{int(started) - 1}") is True, "another process had this number before"
    assert leftovers.gone(f"elsewhere|{pid}|{started}") is False, "another machine cannot be judged from here"
    host = node.partition("/")[0]
    assert leftovers.gone(f"{host}/another-system|{pid}|1") is False, "WSL can have the name and the Docker of its Windows"
    assert leftovers.gone("") is False and leftovers.gone("a|b|c") is False
    child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    label = leftovers.owner(child.pid)
    assert leftovers.gone(label) is False
    child.communicate(b"\n")
    assert leftovers.gone(label) is True


def test_every_container_names_its_owner(tmp_path):
    argv = DockerExecutionBackend(docker="docker").argv(["-c", "0"], workdir=tmp_path, ro_dirs={}, name="sf-exec-x")
    assert f"{leftovers.LABEL}={leftovers.owner()}" in argv and argv.index("--label") < argv.index("-w")


@needs_docker
def test_only_containers_of_ended_processes_are_removed():
    node, pid, started = leftovers.owner().rsplit("|", 2)
    owners = {"sf-exec-test-gone": f"{node}|{pid}|{int(started) - 1}", "sf-exec-test-mine": leftovers.owner()}
    try:
        for name, label in owners.items():
            subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "--network", "none", "--label",
                            f"{leftovers.LABEL}={label}", "systemfactory-sandbox:1", "sleep", "60"], check=True,
                           capture_output=True, timeout=60)
        assert leftovers.clean() == ["sf-exec-test-gone"]
        assert leftovers.clean() == []
    finally:
        subprocess.run(["docker", "rm", "-f", *owners], capture_output=True, timeout=60)


# ---- a packaged copy has no Git history
def test_a_packaged_copy_says_which_revision_it_was_built_from(tmp_path, monkeypatch):
    monkeypatch.setattr(config_mod, "PROJECT_ROOT", tmp_path)
    assert source_provenance()["source_revision"] is None, "a repository around the folder is not ours"
    (tmp_path / "BUILD.json").write_text(json.dumps({"revision": "a" * 40, "dirty": True}), encoding="utf-8")
    found = source_provenance()
    assert (found["source_revision"], found["source_dirty"]) == ("a" * 40, True)
    assert found["recorded_at"] <= time.time()
