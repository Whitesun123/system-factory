"""Hidden-oracle execution through an approved execution backend.

An oracle is full-specification code the agents never see. It exercises the candidate, so it touches untrusted code
whenever the candidate came from a model: callers state whether container isolation is required and this module
refuses a weaker backend. Outcomes are three-valued so infrastructure trouble is never scored as a spec violation.

The oracle never runs in the same process as candidate code (see `oracle_driver`): a trusted parent evaluates every
assertion on plain data returned by a separate candidate process, and a pass is the parent's own exit status after its
last statement. Nothing the candidate prints or returns can mark the oracle complete.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import oracle_driver as driver
from .appcontainer import AppContainerBackend
from .execution import ISOLATED, ExecutionBackend, IsolationUnavailable

DRIVER = Path(driver.__file__).resolve()
DRIVER_IN_CONTAINER = "/sf/oracle_driver.py"


@dataclass(frozen=True)
class OracleResult:
    passed: bool | None  # None: inconclusive (infrastructure, timeout, broken channel): never a pass or a violation
    reason: str
    backend: str
    exit_code: int
    timed_out: bool
    image: str | None = None  # the sandbox image (name@id) the candidate ran in; None for a host process


def run_oracle(code: str, worktree: Path, backend: ExecutionBackend, *, require_container: bool,
               timeout: float = 60.0, should_stop: Callable[[], None] | None = None) -> OracleResult:
    if require_container and backend.isolation not in ISOLATED:
        raise IsolationUnavailable(f"oracle requires container isolation; backend '{backend.name}' provides "
                                   f"'{backend.isolation}'. Nothing was executed.")
    # The oracle travels in an environment variable, never in argv: /proc/<pid>/cmdline is world-readable inside the
    # container, while the driver's environment is not (it is non-dumpable) and it removes the variable before the
    # candidate process starts.
    image = _image(backend)  # the environment as it is when the run starts
    if isinstance(backend, AppContainerBackend):  # there a child would have the driver's identity and could open its threads
        res = backend.run_apart(["-I", str(DRIVER)], [str(DRIVER), "--child"], workdir=Path(worktree), ro_dirs={DRIVER: ""},
                                timeout=timeout, should_stop=should_stop, env={driver.ORACLE_ENV: code})
    else:
        res = backend.run_python(["-I", str(DRIVER)], workdir=Path(worktree), ro_dirs={DRIVER: DRIVER_IN_CONTAINER},
                                 timeout=timeout, should_stop=should_stop, env={driver.ORACLE_ENV: code})
    label = f"{backend.name} ({backend.isolation})"
    if res.timed_out:
        return OracleResult(None, f"oracle timed out after {timeout:g}s", label, res.exit_code, True, image)
    detail = _detail(res.output)
    if res.exit_code == driver.EXIT_PASSED:
        return OracleResult(True, "oracle passed: every statement ran against values from the candidate process",
                            label, 0, False, image)
    if res.exit_code in (driver.EXIT_VIOLATED, driver.EXIT_UNVERIFIABLE):
        return OracleResult(False, f"specification violated: {detail}", label, res.exit_code, False, image)
    return OracleResult(None, f"inconclusive: exit code {res.exit_code} ({detail})", label, res.exit_code, False,
                        image)


def _image(backend: ExecutionBackend) -> str | None:
    ref = getattr(backend, "image_ref", None)  # test doubles may not implement it
    return ref() if callable(ref) else None


def _detail(output: str) -> str:
    """Diagnostic text only (the candidate shares stderr and can write lines); never used to decide the outcome."""
    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    tagged = [ln.removeprefix("SF-ORACLE: ") for ln in lines if ln.startswith("SF-ORACLE: ")]
    traceback_tail = [ln for ln in lines if not ln.startswith("SF-ORACLE: ")]
    if tagged and tagged[-1] == "specification violated" and traceback_tail:
        return traceback_tail[-1][:300]
    return (tagged or lines or [""])[-1][:300]
