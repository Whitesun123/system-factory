"""Workflow trials: whole workflows on registered projects, scored afterwards by a hidden check.

Every trial goes through the ordinary orchestrator with its limits, sandbox and quality gate, in a data directory of its
own inside the run. Nothing is ever approved here: the workflows end waiting for a person, or stopped."""
from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ...config import Settings
from ...execution import resolve_backend
from ...oracle import run_oracle
from ...orchestrator import Orchestrator, Worker
from ...projects import create_all
from ..config.load import digest as config_digest
from ..config.schema import WorkflowConfig
from ..contracts import Execution, Usage
from .identity import Memory, describe
from .ports import Decision, Result, Trial
from .reviews import NO_CHARGE, ORACLE_SECONDS, NotAllowed, _nothing, check_allowed, record
from .runs import Planned, Run, create
from .suite import Case, Suite

WORKFLOW = "workflow"
WORKERS = 3
SIMULATED_AGENTS = {"execution": "docker", "require_isolation": True, "coder": "simulated-repair",
                    "reviewers": ["simulated-spec", "simulated-diff"]}
POLL_SECONDS = 0.5
ACTIVE = ("queued", "running")


def run_tasks(data_dir: Path, suite: Suite, *, config: WorkflowConfig | None = None, real: bool = False,
              cases: list[str] | None = None, repetitions: int = 1, label: str = "",
              say: Callable[[str], None] = lambda _: None) -> Run:
    if config is not None:
        check_allowed(config, real)
        config = config.model_copy(update={"execution": "docker"}) if config.execution != "docker" else config  # comparable
    chosen, backend = suite.pick(cases), resolve_backend("docker", require_isolation=True)
    execution: Execution = "real-local" if config else "simulated"
    plan = [Planned(c.id, WORKFLOW, r) for r in range(1, repetitions + 1) for c in chosen]
    run = create(data_dir, kind="tasks", label=label, execution=execution, suite=record(suite, chosen),
                 identity=describe(backend, config, ("planner", "coder", "reviewer_a", "reviewer_b", "qa")),
                 subjects=(WORKFLOW,), simulated=() if config else (WORKFLOW,), repetitions=repetitions, planned=plan,
                 order="one workflow at a time" if config else f"{WORKERS} workflows at a time")
    say(f"evaluation {run.id}: {len(plan)} workflows planned ({execution})")
    settings = Settings(data_dir=run.path / "workspace")
    settings.ensure_dirs()
    create_all(settings)
    orch = Orchestrator(settings)
    submitted: dict[int, tuple[Case, int]] = {}
    for p in plan:
        case = next(c for c in chosen if c.id == p.case_id)
        issue = case.content["issue"]
        options = {} if config else dict(SIMULATED_AGENTS)  # named here: SF_REVIEWERS or SF_CODER must not decide
        wf = orch.submit(issue["title"], issue["body"], project=case.content["project"], source=f"evaluation:{run.id}",
                         options=options, runtime=None if config else "simulated", config=config)
        _check_policy(orch.store.workflow(wf)["options"], simulated=config is None)
        submitted[wf] = (case, p.repetition)
    memory = Memory()
    with memory if config else _nothing():
        _work(settings, 1 if config else WORKERS, orch, set(submitted),
              lambda wf: say(_score(run, orch, wf, *submitted[wf], execution, config)))
    run.finish(**(memory.facts() if config else {}))
    return run


def _check_policy(options: Mapping[str, Any], *, simulated: bool) -> None:
    """What was stored decides what will run, so this is read back before any worker starts."""
    if (options["policy"]["mode"] == "simulated") is not simulated or options.get("execution") != "docker":
        raise NotAllowed("the workflow would not run with the agents and the sandbox of this evaluation; nothing was started")


def _work(settings: Settings, workers: int, orch: Orchestrator, waiting: set[int], score: Callable[[int], None]) -> None:
    """Score each workflow as soon as it ends, so that an interruption costs only what was still running."""
    with ThreadPoolExecutor(workers) as pool:
        jobs = [pool.submit(lambda: Worker(Orchestrator(settings), concurrency=1).run_until_idle()) for _ in range(workers)]
        while waiting:
            over = all(j.done() for j in jobs)
            ended = {i for i in waiting if over or orch.store.workflow(i)["state"] not in ACTIVE}
            for wf_id in sorted(ended):
                score(wf_id)
            waiting = waiting - ended
            if waiting:
                time.sleep(POLL_SECONDS)
        for job in jobs:
            job.result()


def _score(run: Run, orch: Orchestrator, wf_id: int, case: Case, repetition: int, execution: Execution,
           config: WorkflowConfig | None) -> str:
    wf, calls = orch.store.workflow(wf_id), orch.store.get_llm_calls(wf_id)
    iterations = orch.store.get_iterations(wf_id)
    decision, passed, reason = _outcome(wf["state"], iterations), None, wf["error"]
    if wf["worktree"] and Path(wf["worktree"]).exists():
        try:
            seen = run_oracle(case.oracle, Path(wf["worktree"]), resolve_backend("docker", require_isolation=True),
                              require_container=True, timeout=ORACLE_SECONDS)
            passed, reason = seen.passed, reason or (seen.reason if seen.passed is not True else None)
        except Exception as e:  # noqa: BLE001  costs this trial, not the run
            reason = reason or f"the hidden check could not run: {type(e).__name__}: {e}"
    broken = decision is None or (decision == "approve" and passed is None)
    ref = run.receipt(f"{case.id}.{WORKFLOW}.{repetition}", {
        "workflow": wf_id, "state": wf["state"], "error": wf["error"], "iterations": len(iterations),
        "usage": wf["usage"], "case_sha256": case.sha256, "oracle_passed": passed, "oracle_reason": reason,
        "artifact_sha256": (wf["data"].get("artifact") or {}).get("sha256"),
        "calls": [{k: c.get(k) for k in ("role", "status", "model", "model_digest", "input_tokens", "output_tokens",
                                         "runtime_seconds", "load_seconds", "eval_seconds")} for c in calls]})
    trial = Trial(run.id, case.id, case.sha256, config_digest(config) if config else "simulated", WORKFLOW, None, repetition)
    elapsed = (wf["finished_at"] or time.time()) - wf["started_at"] if wf["started_at"] else None
    run.append(Result(trial, execution, "error" if broken else "completed", reason if broken or passed is False else None,
                      None, "error" if broken else decision, passed, _usage(calls, execution), elapsed, ref))
    return f"  {repetition} {case.id:<20} {wf['state']:<18} hidden check: {_words(passed)}"


def _outcome(state: str, iterations: list[dict[str, Any]]) -> Decision | None:
    """Handing over to a person counts as an answer only if the loop itself judged its last attempt. A workflow that was
    stopped by anything else, such as a model that did not answer, failed."""
    if state == "awaiting_approval":
        return "approve"
    judged = bool(iterations) and iterations[-1]["decision"] in ("stalled", "exhausted")
    return "escalate" if state == "blocked" and judged else None


def _usage(calls: list[dict[str, Any]], execution: Execution) -> Usage:
    if execution == "simulated" and not calls:
        return Usage(input_tokens=0, output_tokens=0, cost_microusd=0, rate_version="simulated:no-call")

    def total(key: str) -> float | None:
        values = [c.get(key) for c in calls]
        return None if not values or any(v is None for v in values) else sum(values)  # type: ignore[arg-type]
    tokens = [total("input_tokens"), total("output_tokens")]
    return Usage(input_tokens=None if tokens[0] is None else int(tokens[0]),
                 output_tokens=None if tokens[1] is None else int(tokens[1]), cost_microusd=0 if calls else None,
                 rate_version=NO_CHARGE if calls else None, load_seconds=total("load_seconds"),
                 decode_seconds=total("eval_seconds"))


def _words(passed: bool | None) -> str:
    return {True: "passed", False: "failed", None: "no result"}[passed]
