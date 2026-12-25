"""What a role sees while it runs: restricted helpers for logging, evidence, commands and budgets."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import Settings
from .execution import ExecutionBackend, IsolationUnavailable, resolve_backend
from .ledger import overruns
from .redaction import redact
from .sandbox import Cancelled, CommandResult, Git, StepTimeout, Workspace
from .store import Store
from .v2.control.policy import ISOLATED_BACKENDS, REAL_CODERS, REVIEWER_MODEL_KEY
from .v2.resources.model_activity import ModelActivity


class TransientError(Exception):
    """Retryable failure (flaky tool, search tier exhausted, timeout)."""


class PermanentError(Exception):
    """Non-retryable failure: the workflow fails and keeps its evidence for a human."""


class BlockedError(Exception):
    """Needs human input before it can continue (e.g. cannot reproduce, unsupported work type)."""


def executes_untrusted(opts: dict) -> bool:
    """Whether a workflow's stored options mean it executes untrusted code. Defence in depth behind the submit-time
    policy: a later edit of the record must not weaken isolation. Both the stored policy and the options the roles
    actually dispatch from are consulted, and either one marking a real model role or untrusted input is enough."""
    from .reviewers import execution_of  # local import: reviewers depends on modules that import this one
    names = [str(n) for n in (opts.get("reviewers") or [])]
    dispatched = (opts.get("coder") in MODEL_CODERS or opts.get("runtime") in ("ollama", "v2")
                  or any(execution_of(n) != "simulated" for n in names))  # unknown names count as real
    policy = opts.get("policy")
    if policy is None:  # rows stored before M1: nothing proves the input is a trusted fixture (review H8)
        return True
    roles = [policy.get("coder") or {}, *(policy.get("reviewers") or [])]
    recorded = policy.get("trust") != "trusted-fixture" or any(r.get("execution") != "simulated" for r in roles)
    return dispatched or recorded


MODEL_CODERS = frozenset(REAL_CODERS)
PYTEST = ("-m", "pytest", "-q", "-p", "no:cacheprovider")
LEGACY_SIMULATED_PANEL = ("simulated-spec", "simulated-diff")  # the v1 engine's own panel


@dataclass(frozen=True)
class RoleSnapshot:
    """The roles a workflow was admitted with. Resolved from its stored record only, never from the host's current
    settings, so a resumed workflow runs the panel its isolation was checked for (review H8)."""
    coder: str
    coder_model: str | None
    reviewers: tuple[str, ...]
    reviewer_models: tuple[tuple[str, str], ...] = ()  # option key (reviewer_a/b) -> the model admitted

    def options(self, options: dict) -> dict:
        """The workflow's options with the admitted reviewer models made explicit for adapter construction."""
        return {**options, "models": {**(options.get("models") or {}), **dict(self.reviewer_models)}}


def role_snapshot(wf: dict) -> RoleSnapshot:
    opts = wf["options"]
    policy = opts.get("policy") or {}
    coder_rec = policy.get("coder") or {}
    coder = opts.get("coder") or coder_rec.get("adapter") or "simulated-repair"
    coder_model = (opts.get("models") or {}).get("coder") or coder_rec.get("model")
    if coder in MODEL_CODERS and not coder_model:
        raise BlockedError("this workflow was stored without its coder model; it is not resumed with the host's "
                           "current model. Re-submit it, or record the model explicitly.")
    names = [str(n) for n in (opts.get("reviewers") or [])] or \
        [str(r["adapter"]) for r in (policy.get("reviewers") or []) if r.get("adapter")]
    if not names:
        if opts.get("runtime", "simulated") != "simulated" or coder in MODEL_CODERS:
            raise BlockedError("this workflow was stored without its reviewer assignment; it is not resumed with the "
                               "host's current reviewers. Re-submit it, or record the panel explicitly.")
        names = list(LEGACY_SIMULATED_PANEL)  # a v1 simulated row: its own original engine
    recorded = {str(r.get("adapter")): r.get("model") for r in (policy.get("reviewers") or [])}
    pinned = []
    for name, key in REVIEWER_MODEL_KEY.items():
        if name not in names:
            continue
        model = (opts.get("models") or {}).get(key) or recorded.get(name)
        if not model:  # like the coder: never resumed with whatever the host is configured with today
            raise BlockedError(f"this workflow was stored without the model of reviewer {name}; it is not resumed "
                               "with the host's current model. Re-submit it, or record the model explicitly.")
        pinned.append((key, str(model)))
    return RoleSnapshot(coder, coder_model, tuple(names), tuple(pinned))


@dataclass
class StepContext:
    settings: Settings
    store: Store
    git: Git
    wf_id: int
    step: str
    role: str
    attempt: int
    deadline: float
    attempt_id: int | None = None  # the attempts row this context belongs to
    models: ModelActivity | None = None  # where this process shows what it observes of its models
    _last_heartbeat: float = field(default=0.0)
    _backend: ExecutionBackend | None = field(default=None)
    # results the step decides, committed atomically with its outcome by the orchestrator (review C2)
    deferred_data: dict = field(default_factory=dict)
    deferred_workflow: dict = field(default_factory=dict)
    deferred_iteration: tuple[int, str | None, dict] | None = field(default=None)

    def defer_data(self, key: str, value: object) -> None:
        self.deferred_data[key] = value

    def defer_workflow(self, **fields: object) -> None:
        self.deferred_workflow.update(fields)

    def defer_iteration(self, n: int, status: str | None = None, **fields: object) -> None:
        """Iteration results (fields, and a closing status) the step commits with its own outcome."""
        if self.deferred_iteration is not None and self.deferred_iteration[0] == n:
            _, old_status, old_fields = self.deferred_iteration
            status, fields = status or old_status, {**old_fields, **fields}
        self.deferred_iteration = (n, status, dict(fields))

    # ---- state
    @property
    def wf(self) -> dict:
        return self.store.workflow(self.wf_id)

    @property
    def data(self) -> dict:
        return self.wf["data"]

    @property
    def project(self) -> dict:
        """The registered project as it was when the workflow was submitted; empty for any other repository."""
        return self.data.get("project") or {}

    @property
    def worktree(self) -> Path:
        wt = self.wf.get("worktree")
        if not wt:
            raise PermanentError("workspace has not been created")
        return Path(wt)

    # ---- audit
    def log(self, message: str, level: str = "info", **data) -> None:
        self.store.log(self.wf_id, message, level=level, step=self.step, actor=self.role, data=data or None)

    def evidence(self, kind: str, title: str, content: str, **data) -> None:
        self.store.add_evidence(self.wf_id, self.step, kind, title, content, data or None)

    # ---- cooperative cancellation, deadlines, budgets
    def check_stop(self) -> None:
        now = time.time()
        if now - self._last_heartbeat > 2:
            self.store.heartbeat(self.wf_id)
            self._last_heartbeat = now
        if self.store.cancel_requested(self.wf_id):
            raise Cancelled("cancellation requested")
        if now > self.deadline:
            raise StepTimeout(f"step '{self.step}' exceeded its deadline")

    def call_deadline(self) -> float:
        """The earliest of the step, workflow wall-clock and implementation-loop deadlines (review H4)."""
        wf = self.wf
        budget = wf["budget"]
        deadlines = [self.deadline]
        if budget.get("max_wall_seconds") and wf.get("started_at"):
            deadlines.append(wf["started_at"] + budget["max_wall_seconds"])
        if budget.get("max_loop_seconds"):
            its = self.store.get_iterations(self.wf_id)
            if its and its[0].get("started_at"):
                deadlines.append(its[0]["started_at"] + budget["max_loop_seconds"])
        return min(deadlines)

    def recorder(self, iteration: int | None, role: str):
        """A model-call recorder bound to this attempt's deadlines, cancellation and lease (M2.3)."""
        from .llm import Recorder
        return Recorder(self.store, self.wf_id, iteration, self.step, role, attempt=self.attempt,
                        deadline=self.call_deadline(), should_stop=self.check_stop, attempt_row=self.attempt_id,
                        models=self.models)

    def charge(self, **deltas: float) -> None:
        usage = self.store.add_usage(self.wf_id, **deltas)
        budget = self.wf["budget"]
        for key, limit_key in (("candidate_evals", "max_candidate_evals"), ("test_runs", "max_test_runs")):
            if limit_key in budget and usage.get(key, 0) > budget[limit_key]:
                raise PermanentError(f"budget exhausted: {key}={usage[key]} > {budget[limit_key]}")
        exceeded = overruns(self.store, self.wf_id, budget)
        if exceeded:
            raise BlockedError("LLM budget exhausted: " + ", ".join(exceeded))

    # ---- implementation loop
    def iteration(self) -> dict:
        it = self.store.current_iteration(self.wf_id)
        if it is None:
            raise PermanentError("no implementation-loop iteration is open")
        return it

    def set_phase(self, phase: str) -> dict:
        it = self.iteration()
        self.store.update_iteration(self.wf_id, it["n"], status=phase)
        return self.iteration()

    # ---- tools
    def workspace(self, writable: list[str]) -> Workspace:
        return Workspace(self.worktree, writable)

    @property
    def probes_dir(self) -> Path:
        d = self.settings.data_dir / "probes" / f"wf-{self.wf_id}"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def backend(self) -> ExecutionBackend:
        """The workflow's execution backend. Fails closed: never substitutes weaker isolation."""
        if self._backend is None:
            opts = self.wf["options"]
            name = opts.get("execution") or self.settings.execution
            if name == "appcontainer" and self.settings.isolation == "docker":  # the person chose the stronger one since
                raise BlockedError("this workflow was started with the protection built into Windows, and Docker is chosen now. "
                                   "Nothing was executed; start it again as a new workflow.")
            recorded = opts.get("require_isolation")
            # a v1 row never recorded the flag: on the container backend its untrusted input is run with isolation
            # required (fail closed, D36). A row that recorded False explicitly stays blocked (D24).
            require = bool(recorded) if recorded is not None else (executes_untrusted(opts) and name == "docker")
            if executes_untrusted(opts) and (name not in ISOLATED_BACKENDS or not require):
                raise BlockedError(f"this workflow executes untrusted inputs but execution is '{name}' "
                                   f"(isolation required: {require}). Nothing was executed.")
            try:
                self._backend = resolve_backend(name, require, self.project.get("image"))
            except IsolationUnavailable as e:
                raise BlockedError(f"{e}. Nothing was executed; " + (
                                       "open File, Setup to check the protection." if name == "appcontainer" else
                                       "start Docker / build the sandbox image, or explicitly choose the local backend for "
                                       "trusted code.")) from e
        return self._backend

    def run_python(self, *args: str, timeout: float | None = None) -> CommandResult:
        """Run Python inside the worktree through the workflow's execution backend."""
        backend = self.backend
        self.charge(test_runs=1)
        return backend.run_python(list(args), workdir=self.worktree, ro_dirs={self.probes_dir: "/sf/probes"},
                                  timeout=timeout or self.settings.command_timeout_seconds,
                                  should_stop=self.check_stop)

    def run_pytest(self, *paths: str, purpose: str | None = None) -> CommandResult:
        """Run pytest and persist the run (command, commit, exit code, pass/fail counts) as test evidence."""
        image = self.backend.image_ref()  # identity of the environment as it is when the run starts
        command = [*(self.project.get("test_command") or PYTEST), *paths]
        res = self.run_python(*command)
        counts = pytest_counts(res.output)
        self.receipt(res, purpose=purpose or ("suite" if not paths else " ".join(paths)),
                     command=" ".join(["python", *command]), image=image, counts=counts)
        return res

    def receipt(self, res: CommandResult, *, purpose: str, command: str, image: str | None,
                counts: dict | None = None) -> int:
        """Persist one execution: step, attempt, role, commit, backend, image and outcome (review M3).
        Returns the id of the stored row."""
        counts = counts or {"summary": None, "passed": None, "failed": None, "errors": None}
        try:
            commit = self.git.out(self.worktree, "rev-parse", "HEAD")
        except Exception:
            commit = None
        it = self.store.current_iteration(self.wf_id)
        return self.store.add_test_run(self.wf_id, {
            "iteration": it["n"] if it else None, "step": self.step, "purpose": purpose, "command": command,
            "commit_sha": commit, "exit_code": res.exit_code, "timed_out": res.timed_out,
            "seconds": round(res.duration, 3), "summary": counts["summary"], "passed": counts["passed"],
            "failed": counts["failed"], "errors": counts["errors"], "output_tail": redact(res.output, code=True)[-2000:],
            "backend": f"{self.backend.name} ({self.backend.isolation})", "image": image,
            "attempt_row": self.attempt_id, "role": self.role})


def pytest_counts(output: str) -> dict:
    """Parse pytest's final summary line into counts (None when pytest printed no summary)."""
    lines = [ln.strip("= ").strip() for ln in output.strip().splitlines() if ln.strip()]
    summary = next((ln for ln in reversed(lines) if re.search(r"\d+ (passed|failed|error)", ln)), lines[-1] if lines else "")
    def n(word: str) -> int | None:
        m = re.search(rf"(\d+) {word}", summary)
        return int(m.group(1)) if m else (0 if re.search(r"\d+ (passed|failed|error)", summary) else None)
    return {"summary": summary, "passed": n("passed"), "failed": n("failed"), "errors": n("errors?")}
