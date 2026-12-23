"""M1.3: oracles and auxiliary execution go through approved backends and fail closed."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from systemfactory.config import PROJECT_ROOT
from systemfactory.execution import DockerExecutionBackend, IsolationUnavailable, LocalExecutionBackend
from systemfactory.oracle import DRIVER, DRIVER_IN_CONTAINER, run_oracle
from systemfactory.sandbox import CommandResult, Git

DOCKER = DockerExecutionBackend()
DOCKER_OK, DOCKER_WHY = DOCKER.available()
needs_docker = pytest.mark.skipif(not DOCKER_OK, reason=f"docker sandbox unavailable: {DOCKER_WHY}")


class FakeBackend:
    def __init__(self, isolation: str, result: CommandResult | None = None):
        self.name = "fake"
        self.isolation = isolation
        self.result = result
        self.calls: list[list[str]] = []

    def available(self) -> tuple[bool, str]:
        return True, "fake"

    def run_python(self, args, *, workdir, ro_dirs, timeout, should_stop, env=None):
        self.calls.append(list(args))
        self.env = env
        assert self.result is not None
        return self.result


def _result(exit_code: int, output: str = "", timed_out: bool = False) -> CommandResult:
    return CommandResult(["python"], ".", exit_code, output, 0.1, timed_out)


def test_oracle_refuses_process_backend_when_container_required(tmp_path):
    fake = FakeBackend("process", _result(0))
    with pytest.raises(IsolationUnavailable, match="Nothing was executed"):
        run_oracle("pass", tmp_path, fake, require_container=True)
    assert fake.calls == []


@pytest.mark.parametrize("result, passed, reason", [
    (_result(0), True, "oracle passed"),
    (_result(10, "Traceback (most recent call last):\n  ...\nAssertionError\nSF-ORACLE: specification violated"),
     False, "specification violated: AssertionError"),
    (_result(10, "ZeroDivisionError: division by zero\nSF-ORACLE: specification violated"), False, "ZeroDivisionError"),
    (_result(11, "SF-ORACLE: candidate returned a value the oracle cannot verify"), False, "cannot verify"),
    (_result(12, "SF-ORACLE: candidate process ended during the oracle"), None, "candidate process ended"),
    (_result(-1, "", timed_out=True), None, "timed out"),
    (_result(125, "docker: Error response from daemon"), None, "exit code 125"),
    (_result(137, "[container killed: exit 137]"), None, "exit code 137"),
    (_result(1, "Traceback (most recent call last):\nAssertionError"), None, "exit code 1"),  # not the driver's code
])
def test_oracle_outcomes_are_three_valued(tmp_path, result, passed, reason):
    res = run_oracle("pass", tmp_path, FakeBackend("container", result), require_container=True)
    assert res.passed is passed and reason in res.reason and res.backend == "fake (container)"


def test_trusted_fixture_oracle_runs_on_the_local_backend(tmp_path):
    (tmp_path / "mod.py").write_text("def f():\n    return 2\n", encoding="utf-8")
    local = LocalExecutionBackend()
    assert run_oracle("from mod import f; assert f() == 2", tmp_path, local, require_container=False).passed is True
    failed = run_oracle("from mod import f; assert f() == 3", tmp_path, local, require_container=False)
    assert failed.passed is False and "AssertionError" in failed.reason


def test_evaluation_harness_raises_on_inconclusive_oracle(tmp_path, monkeypatch):
    from evaluation import harness
    from systemfactory.config import Settings
    s = Settings(data_dir=tmp_path / "d")
    s.ensure_dirs()
    m = harness.Materialised(harness.load_case("bulk-partial"), tmp_path / "w", s.empty_gitconfig)
    monkeypatch.setattr(m, "backend", FakeBackend("process", _result(-1, timed_out=True)))
    with pytest.raises(RuntimeError, match="inconclusive"):
        m.oracle_passes()


def _real_demo_module():
    spec = importlib.util.spec_from_file_location("sf_real_demo", PROJECT_ROOT / "scripts" / "real_demo.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_real_demo_oracle_never_runs_on_the_host(tmp_path):
    demo = _real_demo_module()
    fake = FakeBackend("process", _result(0))
    with pytest.raises(IsolationUnavailable):
        demo.scenario_oracle({"worktree": str(tmp_path)}, "bulk", fake)
    assert fake.calls == []
    contained = FakeBackend("container", _result(0))
    out = demo.scenario_oracle({"worktree": str(tmp_path)}, "bulk", contained)
    assert out["spec_satisfied_by_oracle"] is True and out["oracle_backend"] == "fake (container)"
    assert contained.calls == [["-I", str(DRIVER)]]  # the oracle is not on the command line
    assert contained.env == {"SF_ORACLE": demo.ORACLES["bulk"]}


def _repo_with_hostile_config(tmp_path: Path, git: Git) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    marker = tmp_path / "hook-ran.txt"
    git.run(repo, "init", "-q", "-b", "main")
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text(f"#!/bin/sh\necho ran > '{marker.as_posix()}'\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    py = Path(sys.executable).as_posix()
    with open(repo / ".git" / "config", "a", encoding="utf-8") as f:  # repository-local config is untrusted
        f.write(f"[core]\n\tfsmonitor = \"{py}\" -c \"open('{marker.as_posix()}','w').write('fsmonitor')\"\n")
    (repo / "a.txt").write_text("a", encoding="utf-8")
    return repo, marker


def test_git_helper_ignores_repository_hooks_and_fsmonitor(tmp_path):
    gitconfig = tmp_path / "gitconfig-empty"
    gitconfig.write_text("", encoding="utf-8")
    git = Git(gitconfig)
    repo, marker = _repo_with_hostile_config(tmp_path, git)
    git.run(repo, "add", "-A")
    git.run(repo, "status", "--porcelain")
    git.run(repo, "commit", "-q", "-m", "x")
    assert not marker.exists()
    assert not Path(git.no_hooks).exists()


@needs_docker
def test_oracle_executes_inside_the_container(worktree):
    (worktree / "mod.py").write_text("def f():\n    return 2\n", encoding="utf-8")
    code = "import os; from mod import f; assert os.getuid() == 65534 and os.getcwd() == '/work' and f() == 2"
    res = run_oracle(code, worktree, DOCKER, require_container=True)
    assert res.passed is True and res.backend == "docker (container)", res.reason
    assert run_oracle("from mod import f; assert f() == 3", worktree, DOCKER, require_container=True).passed is False
    (worktree / "early.py").write_text("import os\nos._exit(0)\n", encoding="utf-8")
    assert run_oracle("import early; assert False", worktree, DOCKER, require_container=True).passed is None
    assert DRIVER_IN_CONTAINER.startswith("/sf/")

