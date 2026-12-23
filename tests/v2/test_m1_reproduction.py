"""M1.4: only a genuine failing expectation on the base commit counts as reproduction."""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from systemfactory import reproduction, roles
from systemfactory.context import StepContext
from systemfactory.execution import LocalExecutionBackend
from systemfactory.roles import REPRO_TEMPLATE
from systemfactory.sandbox import CommandResult
from systemfactory.statemachine import WF

from ..conftest import run_all, submit_sample

TEST_REL = "tests/test_issue_7.py"
TARGET = ("def f(x):\n    return x + 1\n\n\ndef g(x):\n    raise ValueError('bad')\n\n\ndef h(x):\n    return undefined_name\n"
          "\n\ndef m(x):\n    raise ValueError('first line\\nModuleNotFoundError: only the message tail')\n")


def _run(tmp_path: Path, example: str, *, conftest: str | None = None, extra_test: str | None = None,
         timeout: float = 60) -> CommandResult:
    (tmp_path / "m.py").write_text(TARGET, encoding="utf-8")
    tests = tmp_path / "tests"
    tests.mkdir(exist_ok=True)
    (tests / "test_issue_7.py").write_text(REPRO_TEMPLATE.format(issue_id=7, title="t", example=example),
                                           encoding="utf-8")
    if conftest is not None:
        (tests / "conftest.py").write_text(conftest, encoding="utf-8")
    if extra_test is not None:
        (tests / "test_other.py").write_text(extra_test, encoding="utf-8")
    return LocalExecutionBackend().run_python(["-m", "pytest", "-q", "-p", "no:cacheprovider", TEST_REL],
                                              workdir=tmp_path, ro_dirs={}, timeout=timeout, should_stop=None)


@pytest.mark.parametrize("example, status, kind", [
    (">>> from m import f\n>>> f(1)\n3\n", "reproduced", "mismatch"),
    (">>> from m import g\n>>> g(1)\n1\n", "reproduced", "exception:ValueError"),
    (">>> from m import h\n>>> h(1)\n1\n", "reproduced", "exception:NameError"),          # raised by target code
    (">>> from m import m\n>>> m(1)\n1\n", "reproduced", "exception:ValueError"),       # multi-line message
    (">>> from m import f\n>>> f(1)\n2\n", "not_reproduced", None),
    (">>> from nope import f\n>>> f(1)\n2\n", "inconclusive", "exception:ModuleNotFoundError"),  # missing module
    (">>> from m import f\n>>> k(1)\n2\n", "inconclusive", "exception:NameError"),        # broken example
    (">>> from m import f\n>>> f(1\n2\n", "inconclusive", "exception:SyntaxError"),
    (">>> open('/nonexistent/dir/x.txt')\n1\n", "inconclusive", "exception:FileNotFoundError"),
    # review M1: failures that never enter the target code
    (">>> from m import f\n>>> 1 / 0\n1\n", "inconclusive", "exception:ZeroDivisionError"),
    (">>> from m import f\n>>> int('invalid')\n1\n", "inconclusive", "exception:ValueError"),
    (">>> from m import f\n>>> 1 + 1\n3\n", "inconclusive", "mismatch"),
    (">>> from m import f\n>>> y = f(1)\n>>> y\n3\n", "reproduced", "mismatch"),          # via a variable
])
def test_classification_of_real_pytest_runs(tmp_path, example, status, kind):
    outcome = reproduction.classify(_run(tmp_path, example), TEST_REL, 7, example)
    assert (outcome.status, outcome.failure_kind) == (status, kind), outcome.reason
    assert (outcome.signature is not None) is (status == "reproduced")


def test_collection_error_is_inconclusive(tmp_path):
    res = _run(tmp_path, ">>> from m import f\n>>> f(1)\n3\n", conftest="raise RuntimeError('broken conftest')\n")
    outcome = reproduction.classify(res, TEST_REL, 7)
    assert outcome.status == "inconclusive" and "exited with" in outcome.reason


def test_failure_must_come_from_the_generated_test(tmp_path):
    res = _run(tmp_path, ">>> from m import f\n>>> f(1)\n3\n")
    other = CommandResult(res.argv, res.cwd, 1, res.output.replace("test_issue_7.py::", "test_other.py::"), 0.1)
    assert reproduction.classify(other, TEST_REL, 7).status == "inconclusive"


@pytest.mark.parametrize("result, reason", [
    (CommandResult(["x"], ".", -1, "", 60.0, True), "timed out"),
    (CommandResult(["x"], ".", 5, "no tests ran", 0.1), "exited with 5"),
    (CommandResult(["x"], ".", 125, "docker: Error response from daemon", 0.1), "exited with 125"),
    (CommandResult(["x"], ".", 137, "[container killed: exit 137]", 0.1), "exited with 137"),
    (CommandResult(["x"], ".", 1, "FAILED tests/test_issue_7.py::test_issue_7_reproduction\n1 failed, 1 error", 0.1),
     "setup or collection error"),
])
def test_infrastructure_outcomes_are_inconclusive(result, reason):
    outcome = reproduction.classify(result, TEST_REL, 7)
    assert outcome.status == "inconclusive" and reason in outcome.reason


def test_sample_reproduction_is_recorded_and_carried_to_the_gate(orch):
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.AWAITING_APPROVAL
    rec = wf["data"]["reproduce"]["reproduction"]
    assert rec["status"] == "reproduced" and rec["failure_kind"] == "mismatch"
    assert rec["node"] == f"tests/test_issue_{wf['issue_id']}.py::test_issue_{wf['issue_id']}_reproduction"
    assert rec["example"] == "cart.shipping()" and len(rec["test_blob"]) == 40
    gate = wf["data"]["quality_gate"]["checks"]["repro_fails_on_base"]
    assert gate["ok"] and rec["node"] in gate["note"] and "unchanged since checkpoint" in gate["note"]


def test_inconclusive_example_blocks_before_any_checkpoint_or_coding(orch):
    body = ("Shipping is wrong for the cart.\n\n```python\n>>> import missing_dependency\n"
            ">>> from shopcart.cart import Cart\n>>> Cart().shipping()\n0.0\n```\n")
    wf_id = orch.submit("Totals wrong", body, trust="trusted-fixture")
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    assert wf["state"] == WF.BLOCKED and "Reproduction inconclusive" in wf["error"]
    assert "ModuleNotFoundError" in wf["error"]
    assert "reproduce" not in wf["data"] and orch.store.get_iterations(wf_id) == []
    branch_log = orch.git.out(Path(wf["worktree"]), "log", "--format=%s")
    assert "reproduce issue" not in branch_log


def test_gate_refuses_a_reproduction_test_changed_after_the_checkpoint(orch, settings):
    wf_id = submit_sample(orch, "shipping")
    run_all(orch)
    wf = orch.store.workflow(wf_id)
    repro = wf["data"]["reproduce"]
    ctx = StepContext(settings, orch.store, orch.git, wf_id, "quality_gate", "quality-gate", 1, time.time() + 60)
    assert roles._base_failure_check(ctx, repro, repro["test_path"])[0] is True
    path = Path(wf["worktree"]) / repro["test_path"]
    path.write_text(path.read_text(encoding="utf-8") + "\n# weakened\n", encoding="utf-8")
    orch.git.run(Path(wf["worktree"]), "commit", "-q", "-am", "edit test")
    ok, note = roles._base_failure_check(ctx, repro, repro["test_path"])
    assert not ok and "differs from the checkpoint" in note
    ok, note = roles._base_failure_check(ctx, {**repro, "reproduction": {**repro["reproduction"],
                                                                         "status": "inconclusive", "reason": "x"}},
                                         repro["test_path"])
    assert not ok and "not a genuine reproduction" in note
    legacy = {k: v for k, v in repro.items() if k != "reproduction"}
    assert roles._base_failure_check(ctx, legacy, repro["test_path"]) == (
        True, "reproduction test failed on the base commit (legacy record, unclassified)")
