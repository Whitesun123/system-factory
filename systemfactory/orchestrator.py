"""Deterministic orchestrator: drives each workflow through its pipeline.

Responsibilities: step ordering, attempts/retries with backoff, cancellation, deadlines, budgets,
fault injection for demos, human approval gates, and leasing work to concurrent workers.
Nothing in here is AI; it is plain, testable control flow.
"""
from __future__ import annotations

import logging
import math
import os
import threading
import time
import traceback
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from pathlib import Path

from . import artifact as artifact_mod
from . import feature, gitops, projects
from . import reviewers as reviewers_mod
from . import worktrees
from .config import Settings, source_state
from .context import BlockedError, PermanentError, StepContext, TransientError
from .role_support import extract_example
from .roles import ROLES
from .sandbox import Cancelled, Git, StepTimeout
from .statemachine import IT, ITERATION_OPEN, LOOP_STEPS, PIPELINES, STEP, WF, IllegalTransition
from .ledger import Ledger
from .store import LEASE_TTL_SECONDS, Lease, LeaseLost, StaleDecision, StepOutcome, Store
from .v2.activation import CALLER_OPTIONS, Activation, activate, load_allowance
from .v2.config.schema import WorkflowConfig
from .v2.control import policy as policy_mod
from .v2.resources.model_activity import ModelActivity

log = logging.getLogger(__name__)
# steps that read or change the worktree: they run under its cross-process lock
WORKTREE_STEPS = frozenset({"workspace", "reproduce", "coding", "testing", "review", "feedback", "quality_gate"})


def source_provenance() -> dict:
    """Which System Factory code ran this workflow, recorded at submission time (not at export time)."""
    from . import __version__
    state = source_state()
    return {"system_factory_version": __version__, "source_revision": state["revision"],
            "source_dirty": state["dirty"], "source_modified_files": state["modified"],
            "recorded_at": time.time()}


class Orchestrator:
    def __init__(self, settings: Settings, store: Store | None = None):
        settings.ensure_dirs()
        self.settings = settings
        self.models = ModelActivity()  # what this process observes of its models, for display
        self.stopping = threading.Event()  # set by a draining Worker: workflows are released between steps
        self.store = store or Store(settings.db_path)
        self.git = Git(settings.empty_gitconfig, timeout=settings.command_timeout_seconds)

    # ------------------------------------------------------------------ intake
    def submit(self, title: str, body: str, *, repo: Path | str | None = None, project: str | None = None,
               source: str = "manual", options: dict | None = None, budget: dict | None = None,
               runtime: str | None = None, trust: str | None = None, config: WorkflowConfig | None = None,
               held_back: str | None = None) -> int:
        """Validate the effective policy, then create the workflow. Raises ValueError before creating anything.

        `trust="trusted-fixture"` is a Python-only declaration for test doubles and fixtures: it permits the
        local backend for inputs the caller vouches for, and is recorded on the workflow. The CLI and HTTP API
        never pass it; their built-in samples are recognised as fixtures by content.

        `config` is a loaded v2 configuration (host-trusted: the CLI and Python callers only). It decides runtime,
        roles, targets and limits; the workflow stores it and runs from that snapshot.

        `project` names a registered project (default: the first one). Its work starts from the reviewed base commit.
        `repo` is for Python callers with a repository of their own.

        `held_back` makes this a feature: checks written by the person who starts it, which no agent is shown.
        """
        if repo and project:
            raise ValueError("name a registered project or a repository, not both")
        registered: projects.Project | None = projects.get(project or projects.DEFAULT, self.settings)
        if repo:
            repo = Path(repo)
            registered = projects.at(self.settings, repo)
        else:
            repo = projects.get(project or projects.DEFAULT, self.settings).repo(self.settings)
        requested = dict(options or {})
        if runtime and requested.get("runtime") and requested["runtime"] != runtime:
            raise ValueError(f"runtime {runtime!r} contradicts options.runtime {requested['runtime']!r}")
        activation = self._activate(config, requested, budget, runtime)
        runtime = activation.runtime if activation else (
            runtime or requested.get("runtime") or self.settings.runtime)
        if runtime == "v2" and activation is None:
            raise ValueError("runtime v2 needs a configuration (submit --config FILE)")
        if runtime not in policy_mod.RUNTIME_MODE:
            raise ValueError(f"unknown runtime {runtime!r} (expected simulated or ollama)")
        if not (repo / ".git").exists():
            if registered and registered.template is None:
                raise ValueError(f"the copy of project {registered.id} is missing; add its folder again")
            raise ValueError(f"target repository not initialised: {repo} (run `python -m systemfactory init-demo`)")
        if not title.strip():
            raise ValueError("issue title is required")
        wanted = self._feature(body, held_back) if held_back is not None else {}
        unsafe = worktrees.unsafe_repo_config(self.git, repo)
        if unsafe:
            raise ValueError(f"target repository has Git configuration that can run host programs or is not "
                             f"recognised: {', '.join(unsafe)}")
        stale = projects.problem(self.git, repo, registered) if registered else None
        if stale:
            raise ValueError(stale)
        defaults = activation.defaults if activation else self.settings.runtime_options(runtime)
        policy = policy_mod.resolve(policy_mod.Request(
            runtime=runtime, requested=requested, defaults=defaults,
            host_reviewers=tuple(self.settings.reviewers), host_execution=self.settings.execution,
            isolation=config.execution if config else self.settings.isolation,
            min_reviewers=self.settings.min_reviewers, declared_trust=trust,
            builtin_fixture=self._is_builtin_fixture(registered, body),
            cloud_roles=activation.cloud_roles if activation else frozenset(),
            inactive=(*activation.inactive, *activation.proposers,
                      *(f"cloud:{r}" for r in sorted(activation.cloud_roles))) if activation else ()), reviewers_mod.execution_of)
        if wanted and policy.coder.execution == "simulated":
            raise ValueError("a feature needs a coding model: the simulated repair can only change existing code. Use a "
                             "configuration with a coder")
        options = policy.apply(policy_mod.merge_options(defaults, requested))
        record = options["policy"]
        note = (f"Effective policy: mode={record['mode']}, coder={record['coder']['adapter']} "
                f"({record['coder']['execution']}), reviewers="
                + ", ".join(f"{r['adapter']} ({r['execution']})" for r in record["reviewers"])
                + f"; execution={policy.backend}{' isolated' if policy.require_isolation else ''}, "
                f"trust={policy.trust} ({policy.trust_basis})"
                + (f"; labels: {', '.join(policy.labels)}" if policy.labels else ""))
        # one transaction: the queued workflow, its first step (triage decides the rest), provenance and policy
        return self.store.create_workflow(title.strip(), body, str(repo), source=source, options=options,
                                          budget=activation.budget if activation else
                                          {**self.settings.default_budget, **(budget or {})},
                                          steps=[PIPELINES["bug"][0]], data={"provenance": source_provenance(),
                                                                             "project": registered.record() if registered
                                                                             else None, **wanted},
                                          note=(note, record))

    @staticmethod
    def _feature(body: str, held_back: str) -> dict:
        example = extract_example(body)
        if not example:
            raise ValueError("a feature needs acceptance examples in its description: a ``` block with `>>>` calls and "
                             "their results")
        checks = feature.parse(held_back)
        unknown = feature.unknown_imports(checks, example)
        if unknown:
            raise ValueError(f"the held-back checks use {', '.join(unknown)}, which the examples in the description do not "
                             "import. Correct the name, or import it there too")
        return {"feature": {"held_back": [c.to_record() for c in checks]}}

    @staticmethod
    def _activate(config: WorkflowConfig | None, requested: dict, budget: dict | None,
                  runtime: str | None) -> Activation | None:
        if config is None:
            return None
        extra = sorted(set(requested) - CALLER_OPTIONS)
        if extra or budget or runtime:
            named = [*extra, *(["budget"] if budget else []), *(["runtime"] if runtime else [])]
            raise ValueError(f"the v2 configuration decides {', '.join(named)}; change the configuration instead")
        return activate(config, os.environ)

    @staticmethod
    def _is_builtin_fixture(project: projects.Project | None, body: str) -> bool:
        """A built-in sample issue (exact body) on the pinned base of its own project: the only automatic trusted input."""
        return project is not None and any(body == s["body"] for s in project.samples.values())

    # ------------------------------------------------------------------ execution
    def run_workflow(self, wf_id: int, lease: Lease | None = None) -> str:
        """Run a claimed (RUNNING) workflow until it waits, blocks, fails, is cancelled or completes.

        Every write is fenced by the lease (M2.2): a keeper thread renews it while steps block on I/O, and once it is
        lost (expired, recovered by another worker) this worker stops without persisting anything further. Without
        a lease, only a workflow this caller claimed through `Store.claim_next` is run: there is no implicit takeover
        of someone else's lease (use `recover` for that)."""
        lease = lease or self.store.claimed(wf_id)
        if lease is None:  # not ours to run
            return self.store.workflow(wf_id)["state"]
        keeper = LeaseKeeper(self.store, lease)
        keeper.start()
        token = _KEEPER.set(keeper)
        try:
            with self.store.bound(lease):
                try:
                    self._reconcile(wf_id, lease)
                except gitops.LockTimeout as e:
                    # the fenced-out worker still holds the worktree: wait for it on a later claim, never fail
                    return self.store.release(wf_id, f"released: {e}; reconciliation will be retried")
                try:
                    return self._drive(wf_id)  # returns at once when reconciliation blocked the workflow
                except LeaseLost:
                    raise
                except Exception as e:  # orchestrator bug: never leave a workflow stuck in RUNNING
                    self.store.log(wf_id, f"Orchestrator error: {e}", level="error",
                                   data={"traceback": traceback.format_exc()})
                    try:
                        self.store.transition(wf_id, WF.FAILED, reason=f"orchestrator error: {e}", error=str(e),
                                              lease_owner=None)
                    except IllegalTransition:
                        pass
                    return WF.FAILED
        except LeaseLost:
            return self.store.workflow(wf_id)["state"]  # fenced out: the current owner decides what happens next
        finally:
            _KEEPER.reset(token)
            keeper.stop()

    def _reconcile(self, wf_id: int, lease: Lease) -> None:
        """Resolve what an interrupted earlier owner left behind before any step runs again. Git effects are inspected
        under the worktree lock, so a fenced-out worker's last mutation has finished before it is judged (H2)."""
        self.store.reconcile_pipeline(wf_id, PIPELINES, LOOP_STEPS)
        held = Ledger(self.store).hold_open_reservations(
            wf_id, f"left reserved by an earlier owner; kept as uncertain spend (lease generation {lease.generation})",
            before_generation=lease.generation)
        notes = [f"{held} in-flight model call(s) kept as uncertain spend" if held else ""]
        notes = [n for n in notes if n]
        ambiguous = []
        effects = [e for e in self.store.open_effects(wf_id) if e["lease_generation"] < lease.generation]
        if effects:
            with gitops.worktree_lock(self.settings, wf_id):
                for eff in effects:
                    status, outcome, tip = gitops.inspect_effect(self.git, eff)
                    self.store.finish_effect(eff["id"], status, outcome, data={"workspace_tip": {
                        "commit": tip, "why": f"reconciled {eff['kind']} #{eff['id']}", "at": time.time()}}
                        if tip and status != "ambiguous" else None)
                    notes.append(f"{eff['kind']} #{eff['id']}: {status} ({outcome})")
                    if status == "ambiguous":
                        ambiguous.append(outcome)
        if notes:
            self.store.log(wf_id, "Reconciled interrupted work before resuming: " + "; ".join(notes), level="warning",
                           data={"lease_generation": lease.generation})
        if ambiguous:
            msg = "an interrupted Git effect cannot be attributed to this workflow: " + "; ".join(ambiguous)
            self.store.transition(wf_id, WF.BLOCKED, reason=msg, error=msg, lease_owner=None)

    def _drive(self, wf_id: int) -> str:
        while True:
            wf = self.store.workflow(wf_id)
            if wf["state"] != WF.RUNNING:
                return wf["state"]
            if wf["cancel_requested"]:
                return self._finish_cancel(wf_id)
            if self.stopping.is_set():  # a draining worker hands the workflow back between steps
                return self.store.release(wf_id, "released by a stopping worker between steps")
            max_wall = wf["budget"].get("max_wall_seconds")
            if max_wall and wf["started_at"] and time.time() - wf["started_at"] > max_wall:
                self.store.transition(wf_id, WF.FAILED, reason=f"wall-clock budget of {max_wall}s exhausted",
                                      error="wall-clock budget exhausted", lease_owner=None)
                return WF.FAILED
            step = self._next_step(wf_id)
            if step is None or isinstance(step, str):
                return step or self.store.workflow(wf_id)["state"]
            if step["name"] == "approval":
                return self._await_decision(wf)
            outcome = self._run_step(wf, step)
            if outcome != STEP.SUCCEEDED:
                return self.store.workflow(wf_id)["state"]

    def _next_step(self, wf_id: int) -> dict | str | None:
        """The next step in pipeline order, only when every earlier step succeeded (review C2). A failed, blocked or
        cancelled step that an interruption left without its workflow transition ends the workflow now: a later step
        is never reached past an unfinished prerequisite."""
        for s in self.store.get_steps(wf_id):
            if s["status"] == STEP.SUCCEEDED:
                continue
            if s["status"] in (STEP.PENDING, STEP.RUNNING, STEP.WAITING):
                return s
            if s["status"] == STEP.CANCELLED:
                return self._finish_cancel(wf_id)
            state = WF.BLOCKED if s["status"] == STEP.BLOCKED else WF.FAILED
            error = s["error"] or f"step '{s['name']}' {s['status']}"
            self.store.transition(wf_id, state, reason=f"{s['name']}: {error} (outcome committed before an "
                                  "interruption; reconciled)", error=error, lease_owner=None)
            return state
        self.store.transition(wf_id, WF.FAILED, reason="pipeline ended without an approval gate",
                              error="no approval step", lease_owner=None)
        return WF.FAILED

    def _prerequisites(self, wf: dict) -> list[str]:
        its = self.store.get_iterations(wf["id"])
        final = self.store.get_reviews(wf["id"], its[-1]["n"]) if its else []
        return artifact_mod.prerequisites(wf, self.store.get_steps(wf["id"]),
                                          final if wf["kind"] in artifact_mod.CODE_KINDS else None,
                                          self.settings.min_reviewers)

    def _await_decision(self, wf: dict) -> str:
        """Freeze the artifact and hand the workflow to a human, or block when its identity is incomplete."""
        wf_id = wf["id"]
        problems = self._prerequisites(wf)
        try:
            record, content = artifact_mod.freeze(self.git, wf, self.store.get_evidence(wf_id))
        except artifact_mod.ArtifactError as e:
            problems.append(str(e))
        if problems:
            msg = "the artifact cannot be presented for approval: " + "; ".join(problems)
            self.store.transition(wf_id, WF.BLOCKED, reason=msg, error=msg, lease_owner=None)
            return WF.BLOCKED
        if not self.store.await_decision(wf_id, record, content,
                                         "all automated checks done; waiting for a human decision"):
            return WF.CANCELLED  # a cancellation arrived after the last check and was honoured
        return WF.AWAITING_APPROVAL

    def _attempt_iteration(self, wf_id: int, name: str) -> int | None:
        if name not in LOOP_STEPS:
            return None
        it = self.store.current_iteration(wf_id)
        if it and it["status"] in ITERATION_OPEN:
            return it["n"]
        if name == "coding":
            return (it["n"] + 1) if it else 1
        return it["n"] if it else None

    def _run_step(self, wf: dict, step: dict) -> str:
        """Run one step's attempts. Every outcome is committed by one `Store.finish_step` (review C2)."""
        wf_id, name, role = wf["id"], step["name"], step["role"]
        max_attempts = self.settings.max_attempts_for(name)
        first = step["attempts"] + 1
        injected = int(wf["options"].get("faults", {}).get(name, 0))
        self.store.start_step(wf_id, step["id"], name,
                              f"Step '{name}' started (role: {role}, up to {max_attempts} attempts)")
        failures = self.store.retry_failures(step)
        last_error = failures[0] if failures else ""
        stop = first + max_attempts - len(failures)
        allowance = load_allowance(self.store.workflow(wf_id)["options"], name)
        for n in range(first, stop):
            att = self.store.start_attempt(wf_id, step["id"], n, self._attempt_iteration(wf_id, name))
            t0 = time.time()
            ctx = StepContext(self.settings, self.store, self.git, wf_id, name, role, attempt=n,
                              deadline=t0 + self.settings.timeout_for(name) + allowance, attempt_id=att, models=self.models)
            keeper = _KEEPER.get()
            if keeper is not None:  # a hung attempt stops being renewed and its lease expires for recovery
                keeper.until = ctx.deadline + KEEPER_GRACE_SECONDS
            try:
                ctx.check_stop()
                if n <= injected:
                    raise TransientError(f"INJECTED transient fault on attempt {n} (demo fault injection)")
                with self._worktree_guard(wf_id, name):
                    output = ROLES[name](ctx)
            except LeaseLost:
                raise  # fenced out: record nothing, the current owner re-runs this step
            except Cancelled:
                self.store.finish_step(wf_id, step["id"], att, StepOutcome(
                    "cancelled", STEP.CANCELLED, error="cancellation requested",
                    attempt_detail={"seconds": time.time() - t0}, cancel=True))
                return STEP.CANCELLED
            except (TransientError, StepTimeout) as e:
                last_error = str(e)
                detail = {"retryable": True, "seconds": time.time() - t0}
                if n == stop - 1:
                    msg = f"{name}: retries exhausted after {max_attempts} attempts; last error: {last_error}"
                    self.store.finish_step(wf_id, step["id"], att, StepOutcome(
                        "failed", STEP.FAILED, error=msg, attempt_detail={**detail, "exhausted": True},
                        events=(("warning", f"Attempt {n} failed (retryable): {e}"),),
                        close_open_iteration=(IT.FAILED, msg), wf_state=WF.FAILED, reason=msg))
                    return STEP.FAILED
                self.store.finish_attempt(att, "failed", last_error, detail)
                self.store.log(wf_id, f"Attempt {n} failed (retryable): {e}", level="warning", step=name)
                if not self._backoff(ctx, len(failures) + n - first):
                    self.store.finish_step(wf_id, step["id"], None, StepOutcome("", STEP.CANCELLED, cancel=True))
                    return STEP.CANCELLED
                self.store.log(wf_id, f"Retrying '{name}' (attempt {n + 1})", step=name)
                continue
            except BlockedError as e:
                fallback = IT.EXHAUSTED if "budget" in str(e).lower() else IT.STALLED
                self.store.finish_step(wf_id, step["id"], att, self._ended(ctx, "blocked", STEP.BLOCKED, str(e),
                                                                           WF.BLOCKED, str(e), t0, fallback))
                return STEP.BLOCKED
            except Exception as e:  # PermanentError, GitError, PermissionError, unexpected
                kind = "permanent" if isinstance(e, PermanentError) else type(e).__name__
                self.store.log(wf_id, f"Attempt {n} failed ({kind}): {e}", level="error", step=name,
                               data={"traceback": traceback.format_exc()[-3000:]})
                outcome = self._ended(ctx, "failed", STEP.FAILED, str(e), WF.FAILED, f"{name}: {e}", t0, IT.FAILED)
                self.store.finish_step(wf_id, step["id"], att, replace(outcome, attempt_detail={
                    "retryable": False, "error_type": kind, "seconds": time.time() - t0}))
                return STEP.FAILED
            else:
                add, rearm, events = self._consequences(ctx, name, output)
                self.store.finish_step(wf_id, step["id"], att, StepOutcome(
                    "succeeded", STEP.SUCCEEDED, output=output, attempt_detail={"seconds": round(time.time() - t0, 3)},
                    data=ctx.deferred_data, workflow=ctx.deferred_workflow, iteration=ctx.deferred_iteration,
                    add_steps=tuple(add), rearm=tuple(rearm),
                    events=(("info", f"Step '{name}' succeeded on attempt {n} in {time.time() - t0:.2f}s"), *events)))
                return STEP.SUCCEEDED
        msg = f"{name}: retries exhausted after {max_attempts} attempts; last error: {last_error}"
        self.store.finish_step(wf_id, step["id"], None, StepOutcome(
            "", STEP.FAILED, error=msg, close_open_iteration=(IT.FAILED, msg), wf_state=WF.FAILED, reason=msg))
        return STEP.FAILED

    @staticmethod
    def _ended(ctx: StepContext, attempt_status: str, step_status: str, error: str, wf_state: str, reason: str,
               t0: float, iteration_fallback: str) -> StepOutcome:
        """A terminal step outcome, carrying what the step decided before it stopped (iteration, escalation)."""
        return StepOutcome(attempt_status, step_status, error=error, attempt_detail={"seconds": time.time() - t0},
                           data=ctx.deferred_data, iteration=ctx.deferred_iteration,
                           close_open_iteration=(iteration_fallback, error), wf_state=wf_state, reason=reason)

    @staticmethod
    def _consequences(ctx: StepContext, name: str, output: dict) -> tuple[list, list, list]:
        """The next steps a successful step schedules, committed with it: the pipeline triage selects, and the
        loop re-arm a revision decision requires."""
        if name == "triage":
            kind = str(ctx.deferred_workflow.get("kind") or output.get("kind"))
            pipeline = PIPELINES[kind]
            return pipeline[1:], [], [("info", f"Pipeline for {kind}: " + " -> ".join(n for n, _ in pipeline))]
        if name == "feedback" and output.get("decision") == "revise":
            n = output.get("iteration")
            fields = (ctx.deferred_iteration or (0, None, {}))[2]
            items = len((fields.get("feedback") or {}).get("items", []))
            return [], list(LOOP_STEPS), [("info", f"Revision requested: iteration {n} -> {(n or 0) + 1}; {items} "
                                                   "feedback item(s) passed to the coding agent")]
        return [], [], []

    @contextmanager
    def _worktree_guard(self, wf_id: int, name: str) -> Iterator[None]:
        """Steps that may touch the worktree hold its cross-process lock for the whole attempt (review H2)."""
        if name not in WORKTREE_STEPS:
            yield
            return
        with gitops.worktree_lock(self.settings, wf_id):
            yield

    def _backoff(self, ctx: StepContext, k: int) -> bool:
        """Exponential backoff that stays responsive to cancellation. Returns False if cancelled."""
        end = time.time() + min(0.25 * 2 ** k, 2.0)
        while time.time() < end:
            if self.store.cancel_requested(ctx.wf_id):
                return False
            time.sleep(0.05)
        return True

    def _finish_cancel(self, wf_id: int, actor: str = "orchestrator") -> str:
        try:
            self.store.finish_cancel(wf_id, actor)  # iteration, steps and state in one transaction
        except IllegalTransition:
            pass  # already terminal
        return WF.CANCELLED

    # ------------------------------------------------------------------ human actions
    def recover(self, wf_id: int, actor: str = "human", *, force: bool = False) -> str:
        """Explicit recovery of a RUNNING workflow whose worker is gone (only takeover path; review H1)."""
        return self.store.recover(wf_id, f"human:{actor}", force=force)

    def cancel(self, wf_id: int, actor: str = "human") -> None:
        self._get(wf_id)
        # one transaction: request, and finish directly when no worker runs it; a RUNNING workflow is finished by
        # its worker at the next check (between candidates, while polling commands, or before the approval gate)
        self.store.cancel(wf_id, f"human:{actor}")

    def approve(self, wf_id: int, actor: str, comment: str = "", artifact_sha256: str | None = None, *,
                require_binding: bool = False) -> None:
        """`require_binding` (CLI and API): approval must name the frozen artifact the human reviewed."""
        self._decide(wf_id, "approved", actor, comment, artifact_sha256, require_binding)

    def reject(self, wf_id: int, actor: str, comment: str = "", artifact_sha256: str | None = None) -> None:
        self._decide(wf_id, "rejected", actor, comment, artifact_sha256, False)

    def _decide(self, wf_id: int, decision: str, actor: str, comment: str, artifact_sha256: str | None,
                require_binding: bool) -> None:
        """Bind the decision to the frozen artifact (M2.4). A stale proposal can be rejected, never approved."""
        actor = (actor or "").strip()
        if not actor:
            raise ValueError("approver name is required")
        wf = self._get(wf_id)
        if wf["state"] != WF.AWAITING_APPROVAL:
            raise IllegalTransition(f"workflow {wf_id} is {wf['state']}, not awaiting approval")
        if (decision == "approved" and wf["kind"] in artifact_mod.CODE_KINDS
                and wf["data"].get("quality_gate", {}).get("status") != "SUCCESS"):
            raise IllegalTransition(f"workflow {wf_id} has not passed the quality gate; it cannot be approved")
        record = wf["data"].get("artifact")
        if record is None:  # reached the gate before M2: freeze a versioned proposal first, then decide on it
            record = self._materialize_legacy(wf)
            if require_binding:
                raise StaleDecision(f"workflow {wf_id} reached its gate before decisions were bound to artifacts; its "
                                    f"proposal is now frozen as {record['sha256']}. Review it and decide again with "
                                    "that digest.")
            wf = self._get(wf_id)
        elif require_binding and artifact_sha256 is None:
            raise StaleDecision(f"approving workflow {wf_id} requires the digest of the artifact you reviewed "
                                f"(current proposal {record['sha256']})")
        given = (artifact_sha256 or "").strip().lower()
        if artifact_sha256 is not None and (len(given) < artifact_mod.MIN_PREFIX
                                            or not record["sha256"].startswith(given)):
            raise StaleDecision(f"the reviewed artifact {given[:12] or '(empty)'} is not the current proposal "
                                f"{record['sha256'][:12]}; review the current one")
        record = {**record, "bound": artifact_sha256 is not None}
        problems = artifact_mod.inspect(self.git, wf, record)
        _, gate_problems = artifact_mod.gate_evidence(wf, record, self.store.get_evidence(wf_id))
        problems.extend(gate_problems)
        if decision == "approved":
            problems += self._prerequisites(wf)
        if decision == "approved" and problems:
            self.store.log(wf_id, f"Approval by {actor} refused: " + "; ".join(problems), level="warning",
                           actor=f"human:{actor}", data={"artifact": record["sha256"], "problems": problems})
            raise StaleDecision(f"workflow {wf_id} cannot be approved: " + "; ".join(problems) +
                                ". It can still be reviewed and rejected.")
        self.store.decide(wf_id, decision, actor, comment, version=wf["decision_version"], artifact=record,
                          inspection=problems)
        if decision == "approved" and wf.get("branch"):
            self.store.log(wf_id, f"Approved commit {record['candidate_commit']} on {record['branch']}. "
                                  "Verify the branch tip before merging.", actor="orchestrator")

    def _materialize_legacy(self, wf: dict) -> dict:
        try:
            record, content = artifact_mod.freeze(self.git, wf, self.store.get_evidence(wf["id"]), frozen_at="decision")
        except artifact_mod.ArtifactError as e:
            record, content = artifact_mod.incomplete(wf, str(e), frozen_at="decision"), ""
        self.store.materialize_artifact(wf["id"], record, content, "Pre-M2 proposal frozen at decision time as "
                                        f"{record['sha256']}" + (f" (incomplete: {record['incomplete']})"
                                                                 if record.get("incomplete") else ""))
        return self._get(wf["id"])["data"]["artifact"]

    def retry(self, wf_id: int, actor: str = "human") -> dict:
        """Re-queue a failed or blocked workflow. Returns the exact budget change, which is also logged (M2.3).

        Iteration and wall-clock limits are extended just enough for one more attempt; token and cost limits are
        never raised by a retry, and the committed spend (which a retry never resets) is reported alongside."""
        wf = self._get(wf_id)
        if wf["state"] not in (WF.FAILED, WF.BLOCKED):
            raise IllegalTransition(f"only failed or blocked workflows can be retried (state: {wf['state']})")
        before, budget = dict(wf["budget"]), dict(wf["budget"])
        steps = self.store.get_steps(wf_id)
        stuck = {s["name"] for s in steps if s["status"] in (STEP.FAILED, STEP.BLOCKED)}
        loop_restart = bool(stuck & set(LOOP_STEPS) and self.store.current_iteration(wf_id))
        if loop_restart:
            done = len(self.store.get_iterations(wf_id))
            if done >= budget.get("max_iterations", 4):
                budget["max_iterations"] = done + 1
        max_wall, started = budget.get("max_wall_seconds"), wf.get("started_at")
        if max_wall and started and time.time() - started >= max_wall:
            budget["max_wall_seconds"] = int(math.ceil(time.time() - started)) + int(max_wall)
        committed = Ledger(self.store).committed(wf_id)
        delta = {k: {"before": before.get(k), "after": budget.get(k)} for k in sorted(set(before) | set(budget))
                 if before.get(k) != budget.get(k)}
        record = {"budget_delta": delta, "committed": committed.to_record(),
                  "limits": {"max_llm_tokens": budget.get("max_llm_tokens"), "max_cost_usd": budget.get("max_cost_usd")},
                  "loop_restart": loop_restart}
        changes = "; ".join(f"{k} {v['before']} -> {v['after']}" for k, v in delta.items()) or "no budget change"
        message = (f"Human retry by {actor}: {changes}. Token and cost limits unchanged; committed so far: "
                   f"{committed.tokens} tokens ({committed.reserved_tokens} held for unsettled calls), "
                   f"{committed.microusd} micro-USD." + (" The implementation loop restarts at coding."
                                                          if loop_restart else ""))
        self.store.requeue_for_retry(wf_id, f"human:{actor}", expected_budget=before, budget=budget,
                                     loop_steps=set(LOOP_STEPS), loop_restart=loop_restart, message=message,
                                     record=record)
        return record

    def _get(self, wf_id: int) -> dict:
        return self.store.workflow(wf_id)  # raises KeyError for an unknown workflow


_KEEPER: ContextVar[LeaseKeeper | None] = ContextVar("sf_lease_keeper", default=None)
KEEPER_GRACE_SECONDS = 60.0       # renewal continues this long past an attempt's deadline, then the lease lapses
STALE_SECONDS = 60.0              # legacy heartbeat cut-off; leased workflows expire by lease_expires_at
RECOVERY_INTERVAL_SECONDS = 15.0


class LeaseKeeper:
    """Renews a lease on its own thread so long model calls and container runs cannot let it expire."""

    def __init__(self, store: Store, lease: Lease, ttl: float = LEASE_TTL_SECONDS):
        self.store, self.lease, self.ttl = store, lease, ttl
        self.until: float | None = None  # set per attempt: no renewal after the attempt's deadline + grace
        self._stop = threading.Event()
        self.lost = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"sf-lease-{lease.workflow_id}", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.wait(self.ttl / 3):
            if self.until is not None and time.time() > self.until:
                return  # the attempt overran its deadline: let the lease expire so recovery can act
            try:
                ok = self.store.renew(self.lease, self.ttl)
            except Exception:  # noqa: BLE001  a busy database is retried at the next interval
                continue
            if not ok:
                self.lost.set()  # the worker notices at its next check_stop (renew fails there too)
                return


class Worker:
    """Claims queued workflows and runs them, at most `concurrency` at a time."""

    def __init__(self, orch: Orchestrator, concurrency: int | None = None):
        self.orch = orch
        self.concurrency = concurrency or orch.settings.concurrency
        self.owner = f"worker-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._slots = threading.Semaphore(self.concurrency)
        self._pool = ThreadPoolExecutor(max_workers=self.concurrency, thread_name_prefix="sf-wf")
        self._futures: set[Future] = set()
        self.active: set[int] = set()
        self.last_error: str | None = None
        self.last_loop_at: float | None = None
        self.started = False
        self.may_claim: Callable[[], bool] = lambda: True  # False while something the workflows need is still starting

    def run_until_idle(self) -> list[int]:
        """Synchronously process the queue (used by the CLI and tests). Recovers expired leases first, exactly as the
        background worker does, so a crashed run never leaves work stranded in RUNNING (review H1)."""
        self._recover()
        done = []
        while (lease := self.orch.store.claim_next_lease(self.owner)) is not None:
            self.orch.run_workflow(lease.workflow_id, lease)
            done.append(lease.workflow_id)
        return done

    def _recover(self) -> None:
        recovered = self.orch.store.recover_stale(stale_seconds=STALE_SECONDS)
        if recovered:
            log.warning("recovered stale workflows: %s", recovered)

    def start(self) -> None:
        """Start (or restart after `stop`) the background loop with a fresh pool."""
        if self._thread is not None and self._thread.is_alive():
            raise RuntimeError("the worker is already running; stop it before starting it again")
        if self._stop.is_set():  # a stopped worker's pool is shut down and its stop flag set: begin anew
            self._stop = threading.Event()
            self._pool = ThreadPoolExecutor(max_workers=self.concurrency, thread_name_prefix="sf-wf")
            self._futures = set()
        self.orch.stopping.clear()
        try:
            self._recover()
        except Exception as e:  # noqa: BLE001  reported by health(); the loop retries
            self.last_error = f"startup recovery: {type(e).__name__}: {e}"
        self._thread = threading.Thread(target=self._loop, name="sf-worker", daemon=True)
        self._thread.start()
        self.started = True

    def stop(self, drain_seconds: float = 30.0) -> bool:
        """Stop claiming, let running workflows reach their next step boundary (they are released back to the queue
        there, leases kept until then) and wait up to `drain_seconds`. True when nothing is left running."""
        self._stop.set()
        self.orch.stopping.set()
        if self._thread:
            self._thread.join(timeout=5)
        pending = [f for f in list(self._futures) if not f.done()]
        if pending:
            wait(pending, timeout=drain_seconds)
        self._pool.shutdown(wait=False, cancel_futures=True)
        return not self.active

    def health(self) -> dict:
        """What the worker is actually doing, not what it was asked to do."""
        alive = bool(self._thread and self._thread.is_alive())
        return {"started": self.started, "running": alive and not self._stop.is_set(), "thread_alive": alive,
                "stopping": self._stop.is_set(), "last_loop_at": self.last_loop_at, "last_error": self.last_error,
                "owner": self.owner, "concurrency": self.concurrency, "active_workflows": sorted(self.active)}

    def _loop(self) -> None:
        next_recovery = time.monotonic() + RECOVERY_INTERVAL_SECONDS
        failures = 0
        while not self._stop.is_set():
            self.last_loop_at = time.time()
            try:
                if time.monotonic() >= next_recovery:  # leases of crashed workers in other processes expire too
                    self._recover()
                    next_recovery = time.monotonic() + RECOVERY_INTERVAL_SECONDS
                if not self.may_claim():
                    self._stop.wait(0.2)
                    continue
                if not self._slots.acquire(timeout=0.5):
                    continue
                try:
                    lease = self.orch.store.claim_next_lease(self.owner)
                except BaseException:
                    self._slots.release()
                    raise
                failures = 0
            except Exception as e:  # noqa: BLE001  a busy or briefly unavailable store: back off and retry
                failures += 1
                self.last_error = f"{type(e).__name__}: {e}"
                log.warning("worker loop error (attempt %d): %s", failures, self.last_error)
                self._stop.wait(min(0.5 * 2 ** min(failures, 5), 15.0))
                continue
            if lease is None:
                self._slots.release()
                self._stop.wait(0.5)
                continue
            self.active.add(lease.workflow_id)
            fut = self._pool.submit(self._run, lease)
            self._futures.add(fut)
            fut.add_done_callback(self._observe)

    def _observe(self, fut: Future) -> None:
        self._futures.discard(fut)
        if not fut.cancelled() and fut.exception() is not None:
            exc = fut.exception()
            self.last_error = f"workflow run failed: {type(exc).__name__}: {exc}"
            log.error("%s", self.last_error)

    def _run(self, lease: Lease) -> None:
        wf_id = lease.workflow_id
        try:
            self.orch.run_workflow(wf_id, lease)
        finally:
            self.active.discard(wf_id)
            self._slots.release()
