"""M1.6 hardening: model-generated code always runs sandboxed; oracle completion cannot come from the candidate."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from systemfactory import oracle_driver as driver
from systemfactory.context import BlockedError, StepContext, executes_untrusted
from systemfactory.execution import DockerExecutionBackend, IsolationUnavailable, LocalExecutionBackend
from systemfactory.oracle import run_oracle

from ..conftest import DOCKER_OK, DOCKER_WHY, submit_sample

LOCAL = LocalExecutionBackend()
BACKENDS = [pytest.param(LOCAL, id="process"),
            pytest.param(DockerExecutionBackend(), id="container",
                         marks=pytest.mark.skipif(not DOCKER_OK, reason=f"docker sandbox unavailable: {DOCKER_WHY}"))]


# ---- 1. model-generated code always requires the sandbox -----------------------------------------------------------
@pytest.mark.parametrize("runtime, options", [
    ("ollama", {}),
    ("ollama", {"execution": "local", "require_isolation": False}),
    ("simulated", {"reviewers": ["ollama-a", "simulated-diff"]}),
])
def test_python_callers_cannot_declare_model_output_a_trusted_fixture(orch, runtime, options):
    with pytest.raises(ValueError, match="cannot cover model-generated output"):
        submit_sample(orch, "shipping", runtime=runtime, options=options, trust="trusted-fixture")
    assert orch.store.list_workflows() == []


def test_model_roles_without_a_declaration_get_the_isolated_container(orch):
    wf_id = submit_sample(orch, "shipping", runtime="ollama")
    opts = orch.store.get_workflow(wf_id)["options"]
    assert (opts["execution"], opts["require_isolation"], opts["policy"]["trust"]) == ("docker", True, "untrusted")


def _step(orch, settings, options: dict) -> StepContext:
    wf_id = orch.store.create_workflow("t", "b", str(settings.demo_repo), source="test", options=options, budget={})
    return StepContext(settings, orch.store, orch.git, wf_id, "reproduce", "qa", 1, time.time() + 60)


@pytest.mark.parametrize("options", [
    # a stored record edited after submit: trust says fixture, but a role is a real model
    {"execution": "local", "require_isolation": False, "coder": "ollama",
     "policy": {"trust": "trusted-fixture", "coder": {"execution": "real-local"}, "reviewers": []}},
    {"execution": "local", "require_isolation": False,
     "policy": {"trust": "trusted-fixture", "coder": {"execution": "simulated"},
                "reviewers": [{"execution": "simulated"}, {"execution": "real-cloud"}]}},
    {"execution": "local", "require_isolation": False, "policy": {"trust": "something-else"}},
    {"execution": "docker", "require_isolation": False, "coder": "ollama"},  # pre-M1 row, isolation not required
    {"execution": "local", "reviewers": ["ollama-a", "simulated-diff"]},     # pre-M1 row, real reviewer
])
def test_execution_backstop_blocks_any_record_that_runs_model_output_unsandboxed(orch, settings, options):
    assert executes_untrusted(options)
    with pytest.raises(BlockedError, match="Nothing was executed"):
        _ = _step(orch, settings, options).backend


def test_execution_backstop_leaves_trusted_simulated_fixtures_alone():
    # review H8: a row without a stored policy proves nothing about its input, even with simulated-looking roles
    assert executes_untrusted({"execution": "local", "coder": "simulated-repair",
                               "reviewers": ["simulated-spec", "simulated-diff"]})
    assert not executes_untrusted({"policy": {"trust": "trusted-fixture", "coder": {"execution": "simulated"},
                                              "reviewers": [{"execution": "simulated"}]}})


def test_evaluation_refuses_host_execution_of_model_written_checks(tmp_path):
    from evaluation import harness
    from systemfactory.config import Settings
    s = Settings(data_dir=tmp_path / "d")
    s.ensure_dirs()
    with pytest.raises(IsolationUnavailable, match="Nothing was executed"):
        harness.Materialised(harness.load_case("bulk-partial"), tmp_path / "w", s.empty_gitconfig, "local",
                             model_generated=True)
    assert not (tmp_path / "w").exists()


# ---- 2. oracle completion comes from the trusted driver, not from candidate output ---------------------------------
def _candidate(tmp_path: Path, source: str, name: str = "cand") -> Path:
    (tmp_path / f"{name}.py").write_text(source, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("source, oracle, expected", [
    ("def f():\n    return 2\n", "from cand import f\nassert f() == 2", True),
    ("def f():\n    return 3\n", "from cand import f\nassert f() == 2", False),
    # ends the process at import, before the oracle could fail: was a pass before M1.3, inconclusive since
    ("import os\nos._exit(0)\n", "import cand\nassert False", None),
    # forges the driver's own completion line, then exits 0 from inside a call
    ("import os, sys\ndef f():\n    print('SF-ORACLE: complete', flush=True)\n"
     "    sys.stderr.write('SF-ORACLE: complete\\n'); sys.stderr.flush()\n    os._exit(0)\n",
     "from cand import f\nassert f() == 2", None),
    # a value whose comparison always succeeds never reaches the oracle
    ("class Always:\n    def __eq__(self, other):\n        return True\n\ndef f():\n    return Always()\n",
     "from cand import f\nassert f() == 2", False),
    ("class S(str):\n    def __eq__(self, other):\n        return True\n    __hash__ = str.__hash__\n\n"
     "def f():\n    return S('wrong')\n", "from cand import f\nassert f() == 'right'", False),
    # the oracle swallows everything, yet a vanished candidate is never a pass
    ("import os\ndef f():\n    os._exit(0)\n",
     "from cand import f\ntry:\n    f()\nexcept BaseException:\n    pass", None),
    # candidate exceptions keep their builtin meaning, including subclasses the oracle catches by base class
    ("class Bad(ValueError):\n    pass\n\ndef f(x):\n    if x < 0:\n        raise Bad('negative')\n    return x\n",
     "from cand import f\ntry:\n    f(-1)\nexcept ValueError:\n    ok = True\nassert ok and f(4) == 4", True),
    ("def f():\n    raise SystemExit(0)\n", "from cand import f\nf()", None),  # ends the candidate process
    # data fidelity: containers, identity of singletons, keyword arguments, star import
    ("def f(a, *, b):\n    return (a, [b], {'k': {1, 2}}, None, False, b'x', 0.1)\n",
     "from cand import *\nr = f(1, b=2)\nassert r == (1, [2], {'k': {1, 2}}, None, False, b'x', 0.1)\n"
     "assert type(r) is tuple and r[4] is False and r[3] is None", True),
    ("LIMIT = 50\n", "import cand\nassert cand.LIMIT == 50", True),
    ("import missing_dependency\n", "import cand", False),
])
def test_oracle_outcome_is_decided_by_the_trusted_driver(worktree, backend, source, oracle, expected):
    res = run_oracle(oracle, _candidate(worktree, source), backend, require_container=False, timeout=60)
    assert res.passed is expected, res.reason


@pytest.mark.parametrize("backend", BACKENDS)
def test_worktree_startup_hooks_cannot_mark_the_oracle_complete(worktree, backend):
    # sitecustomize runs at interpreter start in the candidate process only; the driver runs isolated (-I)
    _candidate(worktree, "import os, sys\nprint('SF-ORACLE: complete')\nos._exit(0)\n", "sitecustomize")
    _candidate(worktree, "def f():\n    return 1\n")
    assert run_oracle("from cand import f\nassert f() == 1", worktree, backend, require_container=False).passed is None


@pytest.mark.skipif(not DOCKER_OK, reason=f"docker sandbox unavailable: {DOCKER_WHY}")
def test_candidate_cannot_reach_the_driver_through_proc_in_the_container(worktree):
    _candidate(worktree, "import os\n"
                         "def probe():\n"
                         "    out = []\n"
                         "    for path, mode in ((f'/proc/{os.getppid()}/fd/1', 'w'), (f'/proc/{os.getppid()}/mem', 'rb')):\n"
                         "        try:\n"
                         "            open(path, mode).close()\n"
                         "            out.append(path)\n"
                         "        except OSError:\n"
                         "            pass\n"
                         "    return out, os.getppid()\n")
    res = run_oracle("from cand import probe\nassert probe() == ([], 1)", worktree, DockerExecutionBackend(),
                     require_container=True)
    assert res.passed is True, res.reason


def test_channel_codec_accepts_only_plain_data():
    value = (1, 2.5, "s", None, True, b"\x00", [1, (2,)], {"a": frozenset({1})}, {3})
    assert driver.decode(driver.encode(value)) == value
    for bad in (object(), print, type("S", (str,), {})("x"), _deep(70)):
        with pytest.raises(driver.Unencodable):
            driver.encode(bad)
    for bad in ({"pickle": []}, {"tuple": 1}, {"dict": [[[1], 2]]}, {"a": 1, "b": 2}, {"bytes": "zz"}):
        with pytest.raises(driver.ProtocolViolation):
            driver.decode(bad)


def _deep(n: int) -> list:
    out: list = []
    for _ in range(n):
        out = [out]
    return out


@pytest.mark.parametrize("mro, expected", [
    (["Bad", "ValueError", "Exception", "BaseException", "object"], ValueError),
    (["SystemExit", "BaseException", "object"], driver.CandidateError),
    (["KeyboardInterrupt", "BaseException", "object"], driver.CandidateError),
    (["StopIteration", "Exception"], Exception),
    (["UnicodeDecodeError", "ValueError"], ValueError),  # constructor needs five arguments: falls back to the base
    ("not-a-list", driver.CandidateError),
])
def test_candidate_exceptions_map_only_to_ordinary_builtin_exceptions(mro, expected):
    exc = driver.rebuild_exception({"mro": mro, "message": "m"})
    assert type(exc) is expected


# ---- independent security review of M1.6 ---------------------------------------------------------------------------
@pytest.mark.parametrize("options", [
    # the stored policy says "all simulated, trusted fixture" but the options the roles dispatch from disagree
    {"execution": "local", "coder": "ollama",
     "policy": {"trust": "trusted-fixture", "coder": {"execution": "simulated"}, "reviewers": []}},
    {"execution": "local", "reviewers": ["claude", "simulated-diff"],
     "policy": {"trust": "trusted-fixture", "coder": {"execution": "simulated"}, "reviewers": []}},
    {"execution": "local", "reviewers": ["some-unknown-model"],
     "policy": {"trust": "trusted-fixture", "coder": {"execution": "simulated"}, "reviewers": []}},
])
def test_backstop_trusts_neither_the_policy_nor_the_options_alone(options):
    assert executes_untrusted(options)


@pytest.mark.parametrize("backend", BACKENDS)
def test_candidate_cannot_read_the_hidden_oracle(worktree, backend):
    # The oracle's text (expected values) must not be visible to the candidate: not in argv, not in its environment.
    _candidate(worktree, "import os, sys\n"
                         "def peek():\n"
                         "    seen = ' '.join(sys.argv) + ' '.join(os.environ.values())\n"
                         "    try:\n"
                         "        seen += open(f'/proc/{os.getppid()}/cmdline', 'rb').read().decode('latin-1')\n"
                         "    except OSError:\n"
                         "        pass\n"
                         "    return 'SECRET-EXPECTED-VALUE' in seen\n")
    oracle = "from cand import peek\nassert peek() is False  # SECRET-EXPECTED-VALUE"
    res = run_oracle(oracle, worktree, backend, require_container=False)
    assert res.passed is True, res.reason


@pytest.mark.parametrize("backend", BACKENDS)
def test_only_worktree_modules_are_proxied(worktree, backend):
    _candidate(worktree, "X = 1\n")
    oracle = ("import importlib.util\n"
              "assert importlib.util.find_spec('definitely_not_installed_mod') is None\n"
              "try:\n    import _winapi_or_msvcrt_absent_probe\nexcept ImportError:\n    ok = True\n"
              "assert ok\nimport cand\nassert cand.X == 1")
    assert run_oracle(oracle, worktree, backend, require_container=False).passed is True


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("source, oracle", [
    ("import threading\nLOCK = threading.Lock()\n", "import cand\nassert cand.LOCK"),        # truthy opaque value
    ("import threading\nLOCK = threading.Lock()\n", "import cand\nassert cand.LOCK != 1"),
    # a module reply naming a trusted module the parent never loaded is not imported in the parent
    ("import ftplib as F\n", "import cand\nassert cand.F"),
])
def test_values_without_a_plain_form_cannot_satisfy_an_assertion(worktree, backend, source, oracle):
    res = run_oracle(oracle, _candidate(worktree, source), backend, require_container=False)
    assert res.passed is False, res.reason


def test_corrupt_or_out_of_order_replies_end_the_evaluation_inconclusively():
    import io

    class FakeChild:
        def __init__(self, reply: bytes):
            self.stdin, self.stdout = io.BytesIO(), io.BytesIO(reply)

        def poll(self):
            return None

    for reply in (b"[" * 200_000 + b"\n", b'{"ok": {}, "id": 7}\n', b'{"ok": {}}\n'):
        channel = driver.Channel(FakeChild(reply))
        with pytest.raises(driver.DriverStop):
            channel.request({"op": "get"})
        assert channel.failure is not None and channel.failure.code == driver.EXIT_INCONCLUSIVE
