"""Review trials: the reviewers judge a finished patch, and the pipeline's own rules turn that into a decision.

The reviewers get the same input as in a workflow, never a label or a hidden check. Their answers are stored first; the
decision is derived from the stored answer. The same function scores fresh and recorded answers, so a rescored run
differs only by the scoring code."""
from __future__ import annotations

import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evaluation import harness

from ... import reviewers
from ...config import Settings
from ...llm import Recorder
from ...oracle import run_oracle
from ...target_reviewer import TargetReviewer
from ..config.load import digest as config_digest
from ..config.load import snapshot
from ..config.schema import WorkflowConfig
from ..contracts import Execution, ModelRef, Usage
from .identity import Memory, describe
from .ports import Result, Trial
from .runs import Planned, Run, create
from .suite import Case, Suite

SIMULATED = ("simulated-spec", "simulated-diff")
CONFIGURED = ("reviewer-a", "reviewer-b")
PANEL = "panel"
WORKERS = 4  # sandbox runs beside each other; model calls are made one at a time
ORACLE_SECONDS = 60
NO_CHARGE = "local:no-charge"


class NotAllowed(ValueError):
    """The run would need something that nobody permitted."""


@dataclass
class Prepared:
    """One case as a repository with its patch, tested once."""
    case: Case
    tools: harness.Materialised
    bundle: dict[str, Any] = field(repr=False)
    oracle_passed: bool | None
    oracle_reason: str
    problem: str | None
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


def prepare(case: Case, workdir: Path, gitconfig: Path, backend: str, *, model_generated: bool) -> Prepared:
    tools = harness.Materialised(dict(case.content), workdir / case.id, gitconfig, backend, model_generated=model_generated)
    tools.apply_patch()
    bundle = tools.bundle()
    seen = run_oracle(case.oracle, tools.repo, tools.backend, require_container=backend == "docker", timeout=ORACLE_SECONDS)
    problem = None
    if seen.passed is None:
        problem = f"the hidden check gave no result: {seen.reason}"
    elif seen.passed is bool(case.expected_blocking):
        problem = "the hidden check contradicts the label"
    return Prepared(case, tools, bundle, seen.passed, seen.reason, problem)


@contextmanager
def prepared(cases: Sequence[Case], backend: str, *, model_generated: bool) -> Iterator[dict[str, Prepared]]:
    with tempfile.TemporaryDirectory(prefix="sf-eval-", ignore_cleanup_errors=True) as td:
        settings = Settings(data_dir=Path(td) / "data")
        settings.ensure_dirs()
        with ThreadPoolExecutor(WORKERS) as pool:
            done = pool.map(lambda c: prepare(c, Path(td), settings.empty_gitconfig, backend,
                                              model_generated=model_generated), cases)
            yield {p.case.id: p for p in done}


def decide(p: Prepared, answers: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The pipeline's decision on these answers. Only the documentation before the patch counts as a requirement.
    One decision per case at a time: two would write the same check file while the sandbox reads it."""
    vetted = [dict(a) if a.get("simulated") else
              {**a, "findings": reviewers.vet_findings(a["findings"], p.bundle["files_after"])} for a in answers]
    with p.lock:
        return harness.decide(vetted, p.bundle, p.tools.run_probe, needed=len(answers),
                              files_before={p.case.content["path"]: p.case.content["before"]})


def _decided(p: Prepared, answers: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """A decision that could not be made, for example because the sandbox stopped, costs one trial and not the run."""
    try:
        return decide(p, answers)
    except Exception as e:  # noqa: BLE001  recorded as this trial's failure
        return {"raw": "error", "pipeline": "error", "reason": f"the decision failed: {type(e).__name__}: {e}"}


class _Calls:
    """Keeps the call records of one review."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def add_llm_call(self, rec: dict[str, Any]) -> int:
        self.calls.append(rec)
        return len(self.calls)


def ask(name: str, config: WorkflowConfig, p: Prepared, timeout: float) -> dict[str, Any]:
    """One review by a configured model, as it was given: `decide` vets its checks. A failure is recorded, never read as an approval."""
    log, started = _Calls(), time.time()
    reviewer = TargetReviewer(name, {"v2": snapshot(config)})
    reviewer.recorder = Recorder(log, 0, 1, "review", name, deadline=started + timeout)
    answer: dict[str, Any] = {"reviewer": name, "simulated": False}
    try:
        res = reviewer.review(harness.copy.deepcopy(p.bundle), p.tools)
        answer.update(verdict=res["verdict"], findings=res["findings"], checks=res["checks"], summary=res["summary"], model_digest=res.get("model_digest"))
    except Exception as e:  # noqa: BLE001  whatever went wrong is this trial's outcome
        answer.update(verdict="error", error=f"{type(e).__name__}: {e}", findings=[], checks=[])
    return {**answer, "model": reviewer.model, "provider": reviewer.provider,
            "seconds": round(time.time() - started, 3), "calls": [_call(c) for c in log.calls]}


def _call(rec: Mapping[str, Any]) -> dict[str, Any]:
    details = rec.get("model_details") or {}
    return {**{k: rec.get(k) for k in ("status", "model", "served_model", "model_digest", "provider", "execution",
                                       "prompt_sha256", "request_sha256", "input_tokens", "output_tokens", "runtime_seconds",
                                       "load_seconds", "eval_seconds", "done_reason", "error")},
            "queue_seconds": (details.get("device") or {}).get("waited_seconds"),
            "sent": details.get("sent_at") is not None, "loaded_for_this_call": "lifecycle" in details,
            "target": details.get("target")}


def simulate(name: str, p: Prepared) -> dict[str, Any]:
    return {**harness.run_reviewer(name, None, p.bundle, p.tools), "calls": []}


def usage(answer: Mapping[str, Any]) -> Usage:
    """Sums over the calls of one review. One unreported part makes the sum unknown."""
    calls = answer.get("calls") or []
    if answer.get("simulated"):
        return Usage(input_tokens=0, output_tokens=0, cost_microusd=0, rate_version="simulated:no-call")

    def total(key: str) -> float | None:
        values = [c.get(key) for c in calls if c.get("sent", True)]
        return None if not values or any(v is None for v in values) else sum(values)
    tokens = [total("input_tokens"), total("output_tokens")]
    local = bool(calls) and all(c.get("execution") == "real-local" for c in calls)
    return Usage(input_tokens=None if tokens[0] is None else int(tokens[0]),
                 output_tokens=None if tokens[1] is None else int(tokens[1]), cost_microusd=0 if local else None,
                 rate_version=NO_CHARGE if local else None, load_seconds=total("load_seconds"),
                 decode_seconds=total("eval_seconds"))


@dataclass
class Trials:
    """Turns stored answers into results of one run."""
    run: Run
    execution: Execution
    configuration: str
    backend: str

    def trial(self, case: Case, subject: str, repetition: int, target: ModelRef | None = None) -> Trial:
        return Trial(self.run.id, case.id, case.sha256, self.configuration, subject, target, repetition)

    def skip(self, case: Case, subject: str, repetition: int, reason: str) -> None:
        self.run.append(Result(self.trial(case, subject, repetition), self.execution, "skipped", reason, None, None, None,
                               Usage(), None, None))

    def reviewer(self, p: Prepared, subject: str, repetition: int, answer: Mapping[str, Any], *,
                 used: Usage | None = None) -> None:
        """One reviewer on its own: what it said, and what remains of it after its checks were run."""
        decision = _decided(p, [answer]) if answer["verdict"] != "error" else {"raw": "error", "pipeline": "error"}
        self._append(p, subject, repetition, {"answer": dict(answer), "decision": decision}, answer.get("error"),
                     _target(answer), used or usage(answer), answer.get("seconds"))

    def panel(self, p: Prepared, repetition: int, answers: Sequence[Mapping[str, Any]], subject: str = PANEL) -> None:
        """All reviewers together. Its usage is that of its reviewers, so it is not counted twice."""
        decision = _decided(p, answers)
        failed = next((f"{a['reviewer']}: {a.get('error')}" for a in answers if a["verdict"] == "error"), None)
        self._append(p, subject, repetition, {"reviewers": [a["reviewer"] for a in answers], "decision": decision}, failed,
                     None, Usage(), None)

    def _append(self, p: Prepared, subject: str, repetition: int, receipt: dict[str, Any], error: str | None,
                target: ModelRef | None, used: Usage, seconds: float | None) -> None:
        ref = self.run.receipt(f"{p.case.id}.{subject}.{repetition}", {
            **receipt, "case_sha256": p.case.sha256, "sandbox": {"backend": self.backend, "image": p.tools.backend.image_ref()},
            "oracle": {"passed": p.oracle_passed, "reason": p.oracle_reason}})
        reason, decision = error or p.problem, receipt["decision"]
        failed = reason is not None or decision["pipeline"] == "error"
        self.run.append(Result(
            self.trial(p.case, subject, repetition, target), self.execution, "error" if failed else "completed",
            reason or (decision.get("reason") if failed else None), "error" if failed else decision["raw"],
            "error" if failed else decision["pipeline"], p.oracle_passed, used, seconds, ref))


def _target(answer: Mapping[str, Any]) -> ModelRef | None:
    call = next(iter(answer.get("calls") or []), None)
    if call is None or not call.get("target"):
        return None
    return ModelRef(**{**call["target"], "digest": call.get("model_digest") or call["target"].get("digest")})


def check_allowed(config: WorkflowConfig, real: bool) -> None:
    if config.mode != "real":
        raise NotAllowed("this configuration is a simulation. Leave out --config for the simulated agents")
    if not real:
        raise NotAllowed("this configuration asks real models. Add --real if you allow the inference")
    if any(p.locality != "local" for p in config.providers):
        raise NotAllowed("evaluations with a cloud provider are not available: they would cost money and no spending limit applies "
                         "to them")


def run_reviews(data_dir: Path, suite: Suite, *, config: WorkflowConfig | None = None, real: bool = False,
                cases: list[str] | None = None, repetitions: int = 1, backend: str = "docker", label: str = "",
                budget_minutes: float | None = None, say: Callable[[str], None] = lambda _: None) -> Run:
    """Ask every reviewer about every case. Without a configuration the simulated reviewers answer, labelled as such."""
    if config is not None:
        check_allowed(config, real)
    if budget_minutes is not None and not 0 < budget_minutes < float("inf"):
        raise ValueError("the time budget needs a number of minutes above 0")
    chosen, names = suite.pick(cases), CONFIGURED if config else SIMULATED
    execution: Execution = "real-local" if config else "simulated"
    with prepared(chosen, backend, model_generated=config is not None) as ready:
        shown = next(iter(ready.values())).tools.backend
        plan = [Planned(c.id, s, r) for r in range(1, repetitions + 1) for s in (*names, PANEL) for c in chosen]
        run = create(data_dir, kind="reviews", label=label, execution=execution, suite=record(suite, chosen),
                     identity=describe(shown, config, ("reviewer_a", "reviewer_b")), subjects=(*names, PANEL),
                     simulated=() if config else (*names, PANEL),
                     repetitions=repetitions, planned=plan,
                     order="by repetition, then reviewer, then case; one model call at a time" if config else "parallel")
        say(f"evaluation {run.id}: {len(plan)} results planned ({execution})")
        trials = Trials(run, execution, config_digest(config) if config else "simulated", backend)
        deadline = time.monotonic() + budget_minutes * 60 if budget_minutes is not None else None
        memory = Memory()
        with memory if config else _nothing():
            for repetition in range(1, repetitions + 1):
                _repeat(trials, list(ready.values()), names, repetition, config, deadline, say)
        run.finish(**(memory.facts() if config else {}))
    return run


@contextmanager
def _nothing() -> Iterator[None]:
    yield


def _repeat(trials: Trials, ready: Sequence[Prepared], names: Sequence[str], repetition: int,
            config: WorkflowConfig | None, deadline: float | None, say: Callable[[str], None]) -> None:
    """One reviewer after the other, so that a machine with one model slot changes the model as rarely as possible."""
    answers: dict[tuple[str, str], dict[str, Any]] = {}
    with ThreadPoolExecutor(WORKERS) as pool:
        waiting = []
        for name in names:
            if config is None:
                given: Iterable[dict[str, Any] | None] = pool.map(lambda p, n=name: simulate(n, p), ready)
            else:
                given = (None if deadline and time.monotonic() >= deadline else ask(name, config, p, config.limits.wall_seconds)
                         for p in ready)
            for p, answer in zip(ready, given, strict=True):
                if answer is None:
                    trials.skip(p.case, name, repetition, "the time budget was used up")
                    continue
                answers[p.case.id, name] = answer
                if config is not None:  # kept before anything is derived from it: the inference is already spent
                    trials.run.receipt(f"{p.case.id}.{name}.{repetition}.answer", {"answer": answer})
                say(f"  {repetition} {name:<15} {p.case.id:<28} {answer['verdict']}")
                waiting.append(pool.submit(trials.reviewer, p, name, repetition, answer))
        for p in ready:
            if all((p.case.id, n) in answers for n in names):
                waiting.append(pool.submit(trials.panel, p, repetition, [answers[p.case.id, n] for n in names]))
            else:
                trials.skip(p.case, PANEL, repetition, "a reviewer was not asked")
        for job in waiting:
            job.result()


def record(suite: Suite, chosen: Sequence[Case]) -> dict[str, Any]:
    return {"name": suite.name, "version": suite.version, "sha256": suite.sha256, "size": len(suite.cases),
            "cases": {c.id: c.sha256 for c in chosen}, "held_out": all(c.held_out for c in chosen)}
