"""M9.7: a project that a person adds from a folder of theirs. No model runs."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import sysconfig
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from systemfactory import appcontainer, cli, desktop, own_projects, projects
from systemfactory.api import create_app
from systemfactory.config import PROJECT_ROOT
from systemfactory.execution import LocalExecutionBackend
from systemfactory.orchestrator import Orchestrator
from systemfactory.own_projects import ProjectProblem, add, entries, look, remove
from systemfactory.role_support import is_test
from systemfactory.sandbox import Git
from systemfactory.statemachine import WF

from ..conftest import run_all

CODE = b'"""Prices."""\r\n\r\nLIMIT = 10\r\n\r\n\r\ndef cheap(price):\r\n    """Prices of 10 or less are cheap."""\r\n    return price < LIMIT\r\n'
TEST = b"from shop.prices import cheap\n\n\ndef test_cheap():\n    assert cheap(3)\n"
BODY = "Prices of 10 or less are cheap, but 10 is not. This is wrong.\n\n```python\n>>> from shop.prices import cheap\n>>> cheap(10)\nTrue\n```\n"


@pytest.fixture
def unlocked(monkeypatch):
    """The project's tests are this file's own text, so they may run here without a lock."""
    asked = []

    def backend(name, require_isolation, image=None):
        asked.append((name, require_isolation))
        return LocalExecutionBackend()
    monkeypatch.setattr(own_projects, "resolve_backend", backend)
    return asked


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "My Shop ü"
    write(root, {"shop/__init__.py": b"", "shop/prices.py": CODE, "tests/test_prices.py": TEST, "README.md": b"# Shop\r\n"})
    return root


def write(root: Path, files: dict[str, bytes]) -> None:
    for name, content in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(content)


def state(root: Path) -> dict[str, bytes]:
    return {str(f.relative_to(root)): f.read_bytes() for f in root.rglob("*") if f.is_file()}


# ---- adding
def test_a_folder_becomes_a_project_and_is_not_touched(settings, folder, unlocked):
    before = state(folder)
    entry = add(settings, str(folder))
    assert (entry.id, entry.files, entry.tests) == ("my-shop", 4, 1) and "4 files, 1 test passed" in entry.summary
    assert state(folder) == before and unlocked == [("docker", True)]
    project = projects.get("my-shop", settings)
    assert project.template is None and projects.problem(Orchestrator(settings).git, project.repo(settings), project) is None
    assert (project.repo(settings) / "shop/prices.py").read_bytes() == CODE.replace(b"\r\n", b"\n")
    assert not list((settings.data_dir / "imports").iterdir())


def test_a_bug_in_it_is_fixed_like_any_other(settings, folder, unlocked, monkeypatch):
    add(settings, str(folder))
    orch = Orchestrator(settings)
    wf = orch.submit("The price 10 is not cheap", BODY, project="my-shop")
    row = orch.store.workflow(wf)
    assert row["options"]["policy"]["trust"] == "untrusted" and row["options"]["require_isolation"] is True
    monkeypatch.setattr("systemfactory.context.resolve_backend", lambda *_: LocalExecutionBackend())
    run_all(orch)
    row = orch.store.workflow(wf)
    assert row["state"] == WF.AWAITING_APPROVAL, row["error"]
    assert "price <= LIMIT" in orch.git.out(row["repo"], "show", f"{row['branch']}:shop/prices.py")


def test_a_project_without_tests_can_be_used_and_says_so(settings, folder, unlocked, monkeypatch):
    (folder / "tests/test_prices.py").unlink()
    assert "no tests yet" in add(settings, str(folder)).summary
    orch = Orchestrator(settings)
    wf = orch.submit("The price 10 is not cheap", BODY, project="my-shop")
    monkeypatch.setattr("systemfactory.context.resolve_backend", lambda *_: LocalExecutionBackend())
    run_all(orch)
    assert orch.store.workflow(wf)["state"] == WF.AWAITING_APPROVAL
    assert any("no tests yet" in e["message"] for e in orch.store.get_events(wf))


def test_tests_that_fail_offer_nothing(settings, folder, unlocked):
    write(folder, {"tests/test_bad.py": b"def test_bad():\n    assert 1 == 2\n"})
    with pytest.raises(ProjectProblem, match="own tests do not pass"):
        add(settings, str(folder))
    assert entries(settings) == {} and not (settings.repos_dir / "my-shop").exists()


def test_a_missing_package_is_named(settings, folder, unlocked):
    write(folder, {"shop/web.py": b"import surely_not_installed.client\n", "tests/test_web.py": b"import shop.web\n"})
    with pytest.raises(ProjectProblem, match="needs the package surely_not_installed"):
        add(settings, str(folder))


def test_a_src_layout_beside_scripts_is_named_too(settings, tmp_path, unlocked):
    write(tmp_path / "p", {"src/pkg_of_mine/a.py": b"", "tools/x.py": b"", "tests/test_a.py": b"import pkg_of_mine.a\n"})
    with pytest.raises(ProjectProblem, match="folder named src"):
        add(settings, str(tmp_path / "p"))


def test_without_a_lock_nothing_runs(settings, folder, monkeypatch):
    monkeypatch.setenv("SF_DOCKER", "no-docker-here")
    with pytest.raises(ProjectProblem, match="protection is not available"):
        add(replace(settings, isolation="docker"), str(folder))
    assert entries(settings) == {}


@pytest.mark.skipif(sys.platform != "win32", reason="the protection built into Windows")
def test_the_tests_run_locked_in_by_windows(settings, folder, tmp_path, monkeypatch):
    lock = appcontainer.AppContainerBackend(tmp_path / "sandbox", source=Path(sys.base_prefix), packages=Path(sysconfig.get_paths()["purelib"]))
    monkeypatch.setattr(appcontainer, "AppContainerBackend", lambda: lock)
    secret = tmp_path / "secret.txt"
    secret.write_text("x", encoding="utf-8")
    write(folder, {"tests/test_out.py": f"import pytest\n\n\ndef test_out():\n    with pytest.raises(PermissionError):\n        open({str(secret)!r})\n".encode()})
    assert add(replace(settings, isolation="appcontainer"), str(folder)).tests == 2


# ---- what is copied
def test_secrets_ignored_files_and_other_repositories_stay_out(settings, folder, unlocked):
    write(folder, {".env": b"KEY=1", "certs/server.KEY": b"k", ".env.example": b"KEY=", "prod.env": b"P=1", ".aws/config": b"", "service-account.json": b"{}", "shop/credentials.py": b"", ".gitignore": b"local/\n!.env\n!node_modules/\n",
                   "local/notes.txt": b"n", "node_modules/a.js": b"", ".venv/lib/x.py": b"", "big.bin": b"0" * 5_000_001,
                   "shop/settings.py": b"TOKEN = 'ghp_" + b"a" * 30 + b"'\n", "other/a.py": b""})
    subprocess.run(["git", "init", "-q", str(folder / "other")], check=True)
    found = look(settings, str(folder))
    assert sorted(x.split(":")[0] for x in found["left_out"]) == [".aws/config", ".env", "big.bin", "certs/server.KEY", "other/", "prod.env", "service-account.json"]
    assert found["suspicious"] == ["shop/settings.py"] and not found["known"]
    add(settings, str(folder))
    copied = Orchestrator(settings).git.out(settings.repos_dir / "my-shop", "ls-files").splitlines()
    assert copied == [".env.example", ".gitignore", "README.md", "shop/__init__.py", "shop/credentials.py", "shop/prices.py", "shop/settings.py", "tests/test_prices.py"]


def test_what_the_person_excluded_elsewhere_stays_out_too(settings, folder, unlocked):
    top = folder.parent / "larger"
    top.mkdir()
    folder.rename(top / "part")
    subprocess.run(["git", "init", "-q", str(top)], check=True)
    write(top, {".gitignore": b"part/one.txt\n", ".git/info/exclude": b"two.txt\n", "part/one.txt": b"", "part/two.txt": b"", "beside.py": b""})
    assert look(settings, str(top / "part"))["files"] == 4 and add(settings, str(top / "part")).files == 4


def test_a_second_worktree_obeys_the_same_list(settings, folder, unlocked):
    git = ["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    write(folder, {".git/info/exclude": b"private.txt\n"})
    for args in (["add", "-A"], ["commit", "-qm", "a"], ["worktree", "add", "-q", str(folder.parent / "second")]):
        subprocess.run([*git, *args], check=True, capture_output=True)
    write(folder.parent / "second", {"private.txt": b"secret"})
    assert look(settings, str(folder.parent / "second"))["files"] == look(settings, str(folder))["files"]


def test_a_repository_on_the_network_is_not_asked(tmp_path):
    write(tmp_path, {".git": b"gitdir: //server/share/x\n"})
    assert own_projects._local_excludes(tmp_path) is None


def test_a_folder_that_its_repository_ignores_is_explained(settings, folder, unlocked):
    subprocess.run(["git", "init", "-q", str(folder.parent)], check=True)
    write(folder.parent, {".gitignore": f"{folder.name}/\n".encode()})
    with pytest.raises(ProjectProblem, match="repository it belongs to ignores them"):
        look(settings, str(folder))


def test_only_what_was_shown_is_copied(settings, folder, unlocked):
    seen = look(settings, str(folder))["seen"]
    write(folder, {"new.txt": b""})
    with pytest.raises(own_projects.FolderChanged):
        add(settings, str(folder), seen=seen)
    assert add(settings, str(folder), seen=look(settings, str(folder))["seen"]).files == 5


def test_the_projects_attributes_cannot_hide_a_change(settings, folder, unlocked):
    write(folder, {".gitattributes": b"*.py -diff ident working-tree-encoding=UTF-16\n"})
    add(settings, str(folder))
    write(folder, {"shop/prices.py": CODE.replace(b"10", b"11")})
    new, git, repo = add(settings, str(folder)), Orchestrator(settings).git, settings.repos_dir / "my-shop"
    assert "+LIMIT = 11" in git.out(repo, "diff", f"{new.base_commit}^", new.base_commit)


def test_the_settings_of_the_folders_own_repository_are_never_used(settings, folder, unlocked, tmp_path):
    mark = tmp_path / "ran"
    subprocess.run(["git", "init", "-q", str(folder)], check=True)
    command = f'"{sys.executable}" -c "open({str(mark)!r}, chr(119))"'.replace("\\", "/")
    for key in ("core.fsmonitor", "filter.x.clean", "core.sshCommand"):
        subprocess.run(["git", "-C", str(folder), "config", key, command], check=True)
    write(folder, {".gitattributes": b"*.py filter=x\n", ".git/hooks/post-index-change": b"#!/bin/sh\ntouch ran\n"})
    assert add(settings, str(folder)).tests == 1 and not mark.exists()
    assert (settings.repos_dir / "my-shop/shop/prices.py").exists()


def test_links_out_of_the_folder_are_not_followed(settings, folder, tmp_path):
    outside = tmp_path / "outside"
    write(outside, {"private.py": b"x = 1\n"})
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(folder / "linked"), str(outside)], check=True, capture_output=True)
    else:
        (folder / "linked").symlink_to(outside)
    found = look(settings, str(folder))
    assert found["files"] == 4


@pytest.mark.parametrize("files, why", [({"a.txt": b""}, "no Python file"), ({"src/shop/a.py": b"", "tests/test_a.py": b""}, "folder named src")])
def test_folders_that_cannot_work_are_explained(settings, tmp_path, files, why):
    write(tmp_path / "p", files)
    with pytest.raises(ProjectProblem, match=why):
        look(settings, str(tmp_path / "p"))


def test_too_many_files_are_refused(settings, folder, monkeypatch):
    monkeypatch.setattr(own_projects, "MAX_FILES", 3)
    with pytest.raises(ProjectProblem, match="too large"):
        look(settings, str(folder))


def test_whole_drives_and_our_own_folders_are_refused(settings):
    settings.ensure_dirs()
    for path, why in [(Path.home(), "personal folder"), (Path.home().parent, "personal folder"), (Path(Path.cwd().anchor), "drive"), (settings.data_dir, "System Factory"),
                      (settings.data_dir.parent, "System Factory"), (PROJECT_ROOT / "demo", "System Factory"),
                      (settings.data_dir / "absent", "does not exist"), (Path("."), "does not exist"), (Path(""), "does not exist")]:
        with pytest.raises(ProjectProblem, match=why):
            look(settings, str(path))
    with pytest.raises(ProjectProblem, match="Choose the folder"):
        look(settings)


# ---- names, updates, removal
def test_names_are_checked_and_never_taken_twice(settings, folder, tmp_path, unlocked):
    projects.create_all(settings)
    for name, why in [("../x", "small letters"), ("shopcart", "already used"), ("nul", "already used")]:
        with pytest.raises(ProjectProblem, match=why):
            look(settings, str(folder), name)
    other = tmp_path / "shopcart"
    write(other, {"a.py": b""})
    assert look(settings, str(other))["id"] == "shopcart-2"


def test_an_update_takes_the_new_state_and_leaves_earlier_work_alone(settings, folder, unlocked):
    first = add(settings, str(folder))
    orch = Orchestrator(settings)
    wf = orch.submit("The price 10 is not cheap", BODY, project="my-shop")
    assert add(settings, str(folder)).base_commit == first.base_commit  # nothing changed
    write(folder, {"shop/more.py": b"X = 1\n"})
    (folder / "README.md").unlink()
    assert look(settings, ident="my-shop")["known"]
    second = add(settings, ident="my-shop")
    repo = settings.repos_dir / "my-shop"
    assert orch.git.out(repo, "rev-parse", "main^") == first.base_commit and second.base_commit != first.base_commit
    assert orch.git.out(repo, "status", "--porcelain") == "" and not (repo / "README.md").exists()
    assert orch.store.workflow(wf)["data"]["project"]["base_commit"] == first.base_commit
    write(folder, {"tests/test_bad.py": b"def test_bad():\n    assert 0\n"})
    with pytest.raises(ProjectProblem):
        add(settings, ident="my-shop")
    assert entries(settings)["my-shop"] == second and orch.git.out(repo, "rev-parse", "main") == second.base_commit


def test_changes_made_by_hand_in_the_copy_are_not_thrown_away(settings, folder, unlocked):
    add(settings, str(folder))
    repo, git = settings.repos_dir / "my-shop", Orchestrator(settings).git
    (repo / "note.txt").write_text("mine", encoding="utf-8")
    write(folder, {"shop/more.py": b"X = 1\n"})
    with pytest.raises(ProjectProblem, match="changed the copy"):
        add(settings, str(folder))
    git.run(repo, "add", "-A")
    git.run(repo, "commit", "-q", "-m", "mine")
    with pytest.raises(ProjectProblem, match="changed the copy"):
        add(settings, str(folder))
    assert (repo / "note.txt").read_text(encoding="utf-8") == "mine"


def interrupted(settings, folder, monkeypatch, at):
    """An update that ends before the Git command `at`, as when the window is closed. The copy is half moved."""
    write(folder, {"shop/old.py": b"OLD = 1\n"})
    add(settings, str(folder))
    (folder / "shop/old.py").unlink()
    write(folder, {"shop/more.py": b"X = 1\n", "shop/prices.py": CODE.replace(b"10", b"11")})
    run = Git.run

    def stop(self, cwd, *args, **kw):
        if args[0] == at and Path(cwd).name == "my-shop":
            raise KeyboardInterrupt
        return run(self, cwd, *args, **kw)
    with monkeypatch.context() as patch:
        patch.setattr(Git, "run", stop)
        with pytest.raises(KeyboardInterrupt):
            add(settings, str(folder))
    return settings.repos_dir / "my-shop"


@pytest.mark.parametrize("at", ["update-ref", "reset"])
def test_an_interrupted_update_can_be_repeated(settings, folder, unlocked, monkeypatch, at):
    repo = interrupted(settings, folder, monkeypatch, at)
    write(repo, {".git/index.lock": b"", "shop/more.py": b"X = 1\n"})  # Git was ended after one file
    write(folder, {"shop/again.py": b"X = 1\n"})
    new, git = add(settings, str(folder)), Orchestrator(settings).git
    assert git.out(repo, "status", "--porcelain") == "" and git.out(repo, "rev-parse", "main") == new.base_commit
    assert not (repo / "shop/old.py").exists() and (repo / "shop/again.py").exists()
    assert not (repo / ".git" / own_projects.UPDATING).exists()


@pytest.mark.parametrize("at", ["update-ref", "reset"])
@pytest.mark.parametrize("name", ["shop/__init__.py", "shop/prices.py", "shop/mine.py"])
def test_work_done_after_an_interrupted_update_is_kept(settings, folder, unlocked, monkeypatch, at, name):
    repo = interrupted(settings, folder, monkeypatch, at)
    write(repo, {name: b"MINE = 1\n"})
    with pytest.raises(ProjectProblem, match="Somebody changed"):
        add(settings, str(folder))
    assert (repo / name).read_bytes() == b"MINE = 1\n"


def test_an_update_that_was_not_recorded_leaves_no_mark(settings, folder, unlocked, monkeypatch):
    before = add(settings, str(folder))
    write(folder, {"shop/more.py": b"X = 1\n"})

    def full(*_):
        raise OSError("disk full")
    with monkeypatch.context() as patch:
        patch.setattr(own_projects, "_store", full)
        with pytest.raises(OSError):
            add(settings, str(folder))
    repo = settings.repos_dir / "my-shop"
    assert not (repo / ".git" / own_projects.UPDATING).exists() and own_projects.entries(settings)["my-shop"] == before


def test_a_list_that_cannot_be_written_leaves_no_copy(settings, folder, unlocked, monkeypatch):
    def full(*_):
        raise OSError("disk full")
    monkeypatch.setattr(own_projects, "_store", full)
    with pytest.raises(OSError):
        add(settings, str(folder))
    assert not (settings.repos_dir / "my-shop").exists()


def test_a_removal_during_an_update_stands(settings, folder, monkeypatch, unlocked):
    add(settings, str(folder))
    monkeypatch.setattr(own_projects, "_tests", lambda *_: remove(settings, "my-shop"))
    with pytest.raises(ProjectProblem, match="in the meantime"):
        add(settings, str(folder))
    assert "my-shop" not in projects.known(settings)


@pytest.mark.parametrize("name", ["tests/test_issue_1.py", "test_issue_1.py"])
def test_a_test_of_the_same_name_is_kept(settings, folder, unlocked, monkeypatch, name):
    write(folder, {name: TEST})
    add(settings, str(folder))
    orch = Orchestrator(settings)
    wf = orch.submit("The price 10 is not cheap", BODY, project="my-shop")
    monkeypatch.setattr("systemfactory.context.resolve_backend", lambda *_: LocalExecutionBackend())
    run_all(orch)
    row = orch.store.workflow(wf)
    assert row["state"] == WF.AWAITING_APPROVAL, row["error"]
    assert orch.git.out(row["repo"], "diff", "--name-only", "main", row["branch"]).splitlines() == ["shop/prices.py", "tests/test_issue_1_2.py"]


def test_a_copy_that_is_gone_is_made_anew(settings, folder, unlocked):
    add(settings, str(folder))
    own_projects._remove(settings.repos_dir / "my-shop")
    with pytest.raises(ValueError, match="add its folder again"):
        Orchestrator(settings).submit("t", BODY, project="my-shop")
    assert add(settings, str(folder)).id == "my-shop"
    Orchestrator(settings).submit("t", BODY, project="my-shop")


def test_a_removed_project_is_not_offered_and_can_come_back(settings, folder, unlocked):
    add(settings, str(folder))
    remove(settings, "my-shop")
    assert "my-shop" not in projects.known(settings) and (settings.repos_dir / "my-shop").exists()
    with pytest.raises(ProjectProblem):
        remove(settings, "my-shop")
    with pytest.raises(ValueError, match="unknown project"):
        Orchestrator(settings).submit("t", BODY, project="my-shop")
    with pytest.raises(ProjectProblem, match="keeps that name"):
        add(settings, str(folder), "other")
    found = look(settings, str(folder))
    assert found["named"] and not found["known"]
    assert add(settings, str(folder)).id == "my-shop" and "my-shop" in projects.known(settings)


def test_a_project_whose_folder_is_gone_can_be_removed(settings, folder, unlocked):
    add(settings, str(folder))
    folder.rename(folder.parent / "moved")
    with pytest.raises(ProjectProblem, match="does not exist"):
        look(settings, ident="my-shop")
    remove(settings, "my-shop")
    assert "my-shop" not in projects.known(settings)


@pytest.mark.parametrize("text", ["{", "[]", '{"projects": [{"id": "../x"}]}',
                                  json.dumps({"projects": [{"id": "x", "source": "s", "base_commit": "0" * 40, "files": 1, "tests": 1, "copied_at": "x"}]}),
                                  json.dumps({"projects": [{"id": "../x", "source": "s", "base_commit": "0" * 40, "files": 1, "tests": 1, "copied_at": 1}]})])
def test_a_damaged_list_offers_nothing_and_is_not_overwritten(settings, folder, unlocked, text, capsys):
    settings.ensure_dirs()
    path = settings.data_dir / own_projects.REGISTRY
    path.write_text(text, encoding="utf-8")
    assert list(projects.known(settings)) == list(projects.PROJECTS) and "cannot be read" in capsys.readouterr().err
    with pytest.raises(ProjectProblem, match="cannot be read"):
        add(settings, str(folder))
    assert path.read_text(encoding="utf-8") == text


# ---- who may ask
def test_the_page_sees_the_project_but_not_its_folder(settings, folder, unlocked):
    add(settings, str(folder))
    with TestClient(create_app(settings, start_worker=False), base_url="http://127.0.0.1") as client:
        found = client.get("/api/v2/session")
        assert [(p["id"], p["own"]) for p in found.json()["projects"]] == [("my-shop", True), ("shopcart", False), ("timesheet", False)]
        assert folder.name not in found.text
        made = client.post("/api/v2/runs", json={"mode": "simulated", "project": "my-shop", "title": "t", "body": BODY})
        assert made.status_code == 201
        assert not any("add-project" in r.path or "own" in r.path for r in client.app.routes if hasattr(r, "path"))


def ask(settings, monkeypatch, capsys, action, folder="", name=""):
    monkeypatch.setenv("SF_PROJECT_FOLDER", str(folder))
    monkeypatch.setenv("SF_PROJECT_NAME", name)
    code = desktop.project(settings, action)
    return code, json.loads(capsys.readouterr().out.splitlines()[-1])


def test_the_window_asks_looks_adds_and_removes(settings, folder, unlocked, monkeypatch, capsys):
    assert ask(settings, monkeypatch, capsys, "project-look", folder)[1]["files"] == 4
    code, found = ask(settings, monkeypatch, capsys, "project-add", folder, "mine")
    assert (code, found["id"], found["problem"]) == (0, "mine", "")
    assert ask(settings, monkeypatch, capsys, "project-remove", name="mine")[0] == 0
    code, found = ask(settings, monkeypatch, capsys, "project-look")
    assert code == 1 and "Choose the folder" in found["problem"]


def test_the_command_line_adds_and_removes(settings, folder, unlocked, monkeypatch, capsys):
    monkeypatch.setenv("SF_DATA_DIR", str(settings.data_dir))
    monkeypatch.setattr(cli.Settings, "from_env", lambda: settings)
    write(folder, {".env": b"", "shop/key.py": b"K = 'ghp_" + b"a" * 30 + b"'\n"})
    with pytest.raises(SystemExit, match="look at those files"):
        cli.main(["add-project", str(folder), "--name", "mine"])
    cli.main(["add-project", str(folder), "--name", "mine", "--yes"])
    cli.main(["projects"])
    out = capsys.readouterr().out
    assert "left out: .env" in out and "mine: Your project" in out
    cli.main(["remove-project", "mine"])
    with pytest.raises(SystemExit, match="nothing changed"):
        cli.main(["remove-project", "mine"])


def test_tests_are_recognised_wherever_they_lie():
    assert all(map(is_test, ["tests/a.py", "pkg/tests/a.py", "test/a.py", "test_a.py", "a_test.py", "conftest.py"]))
    assert not any(map(is_test, ["a.py", "pkg/contest.py", "latest/a.py", os.path.basename("testing.py")]))
