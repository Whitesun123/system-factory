"""Score recorded answers again with the present code. No provider is constructed or contacted; only the sandbox runs.

The recorded answers of version 1 (`evaluation/results/cache.jsonl`) are read, never written. Each must belong to the
unchanged case: the key it was stored under is computed again from the case, the role, the model and its digest."""
from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from evaluation import harness

from ...config import PROJECT_ROOT
from ..contracts import Usage
from .identity import describe
from .reviews import PANEL, SIMULATED, WORKERS, Prepared, Trials, prepared, record, simulate, usage
from .runs import UNFINISHED, Planned, Run, RunError, Stored, create, read
from .suite import Suite, load

V1 = PROJECT_ROOT / "evaluation" / "results"
Answers = dict[tuple[str, str, int], dict[str, Any]]  # case, subject, repetition


@dataclass(frozen=True)
class Source:
    name: str
    suite: Suite
    case_ids: list[str]
    answers: Answers
    panels: Mapping[str, tuple[str, ...]]
    recorded: Mapping[tuple[str, str, int], tuple[str, str]]  # raw and verified decision at that time
    identity: Mapping[str, Any]
    used: Mapping[tuple[str, str, int], Usage]
    subjects: list[str]
    repetitions: int = 1
    problems: Sequence[str] = ()
    simulated: Sequence[str] = ()


def rescore(data_dir: Path, source: str, *, backend: str = "docker", cases: list[str] | None = None, label: str = "",
            say: Callable[[str], None] = lambda _: None) -> tuple[Run, list[dict[str, Any]]]:
    """A new run with the recorded answers of `source` (a run id, or `v1`), and every decision that came out different."""
    found = _version_1(cases, backend) if source == "v1" else _stored(read(data_dir, source), cases)
    chosen = found.suite.pick(found.case_ids)
    subjects, repetitions = found.subjects, found.repetitions
    model_written = any(not a.get("simulated") for a in found.answers.values())
    with prepared(chosen, backend, model_generated=model_written) as ready:
        plan = [Planned(c.id, s, r) for r in range(1, repetitions + 1) for s in subjects for c in chosen]
        shown = describe(next(iter(ready.values())).tools.backend, None, ())
        run = create(data_dir, kind="rescore", label=label or f"rescored {source}", execution="replay",
                     suite=record(found.suite, chosen), subjects=subjects, repetitions=repetitions, planned=plan, order="parallel", source=found.name,
                     source_problems=found.problems,
                     simulated=found.simulated,
                     identity={**found.identity, **{k: shown[k] for k in ("code", "sandbox", "tools", "source")}})
        say(f"evaluation {run.id}: rescoring {found.name}, {len(found.answers)} recorded answers, no model is asked")
        trials = Trials(run, "replay", str(found.identity.get("configuration")), backend)
        with ThreadPoolExecutor(WORKERS) as pool:
            for job in [pool.submit(_case, trials, p, found, repetitions) for p in ready.values()]:
                job.result()
        changed = differences(found.recorded, read(data_dir, run.id))
        run.finish(compared=len(found.recorded), changed=changed)
    return run, changed


def _case(trials: Trials, p: Prepared, found: Source, repetitions: int) -> None:
    subjects = [s for s in found.subjects if s not in found.panels]
    for r in range(1, repetitions + 1):
        for s in subjects:
            key = (p.case.id, s, r)
            if (answer := found.answers.get(key)) is None:
                trials.skip(p.case, s, r, "no recorded answer")
            else:
                trials.reviewer(p, s, r, answer, used=found.used.get(key))
        for name, members in found.panels.items():
            given = [found.answers.get((p.case.id, m, r)) for m in members]
            if any(a is None for a in given):
                trials.skip(p.case, name, r, "no recorded answer of every reviewer")
            else:
                trials.panel(p, r, [a for a in given if a is not None], name)


def differences(recorded: Mapping[tuple[str, str, int], tuple[str, str]], now: Stored) -> list[dict[str, Any]]:
    """Every recorded decision that the present code does not reproduce, including one that is missing now."""
    new = {(r["trial"]["case_id"], r["trial"]["subject"], r["trial"]["repetition"]): (r["raw"], r["verified"])
           for r in now.results if r["status"] != "skipped"}
    return [{"case": k[0], "subject": k[1], "repetition": k[2], "before": list(old), "now": list(new.get(k, (None, None)))}
            for k, old in sorted(recorded.items()) if new.get(k) != old]


def _stored(run: Stored, cases: list[str] | None) -> Source:
    if run.manifest["kind"] == "tasks":
        raise RunError("only review answers can be scored again; a workflow has to be run again")
    if damaged := [p for p in run.problems if p != UNFINISHED and not p.startswith("its source ")]:
        raise RunError(f"evaluation run {run.id} cannot be used: {damaged[0]}")
    suite = load(run.manifest["suite"]["name"])
    now = {c.id: c.sha256 for c in suite.cases}
    if stale := [c for c, sha in run.manifest["suite"]["cases"].items() if now.get(c) != sha]:
        raise RunError(f"these cases changed since run {run.id}: {', '.join(stale)}")
    answers: Answers = {}
    recorded, used = {}, {}
    subjects = run.manifest["subjects"]
    withheld: set[tuple[str, int]] = set()
    wanted = set(cases or run.manifest["suite"]["cases"])
    for r in run.results:
        t = r["trial"]
        key = (t["case_id"], t["subject"], t["repetition"])
        if r["status"] == "skipped" or t["case_id"] not in wanted:
            continue
        receipt = run.receipt(r["evidence_ref"])
        if receipt.get("redacted"):  # not what the reviewer said any more, so its checks could come out differently
            withheld.add((t["case_id"], t["repetition"]))
            continue
        recorded[key] = (r["raw"], r["verified"])
        if "answer" in receipt:
            answers[key], used[key] = receipt["answer"], Usage(**r["usage"])
    ids = [c for c in run.manifest["suite"]["cases"] if c in wanted]
    recorded = {k: v for k, v in recorded.items() if (k[0], k[2]) not in withheld or k in answers}
    problems = [*run.problems, *(f"an answer about {c} (repetition {r}) was stored without a text that looked like a secret, "
                                 "so it is not scored again" for c, r in sorted(withheld))]
    panels = {s: _members(s, subjects) for s in subjects if s.startswith(PANEL)}
    return Source(run.id, suite, ids, answers, panels, recorded, run.manifest["identity"], used, subjects,
                  run.manifest["repetitions"], problems, run.manifest["simulated"])


def _members(panel: str, subjects: Sequence[str]) -> tuple[str, ...]:
    """`panel:a+b` names its reviewers; plain `panel` means all of them."""
    named = panel.removeprefix(f"{PANEL}:")
    return tuple(named.split("+")) if named != panel else tuple(s for s in subjects if not s.startswith(PANEL))


def _version_1(cases: list[str] | None, backend: str) -> Source:
    """The answers behind the published report, with the decisions it states."""
    report = json.loads((V1 / "report.json").read_text(encoding="utf-8"))
    suite = load("seen")
    chosen = [c.id for c in suite.pick(cases)]
    answers: Answers = {}
    for line in (V1 / "cache.jsonl").read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        content = next((dict(c.content) for c in suite.cases if c.id == rec["case"]), None)
        if content is None or rec["key"] != _v1_key(content, rec):
            raise RunError(f"the recorded answer for {rec['case']} belongs to another version of the case")
        if rec["case"] in chosen:
            answers[rec["case"], f"{rec['role']}={rec['model']}", 1] = _v1_answer(rec)
    panels = {name: _members(name, ()) for row in report["cases"] for name in row["decisions"]
              if name.startswith("panel:")}
    recorded = {(row["case"], name, 1): (d["raw"], d["pipeline"]) for row in report["cases"] if row["case"] in chosen
                for name, d in row["decisions"].items()}
    models = {s: {"model_id": s.partition("=")[2], "digest": report["model_digests"][s.partition("=")[2]]}
              for s in report["configs"]}
    identity = {"configuration": f"v1 report of {report['generated_at']}", "profile": None, "targets": models,
                "providers": {"ollama": {"kind": "ollama", "locality": "local", "version": report["ollama_version"]}},
                "limits": {}, "sampling": {"seed": SEED_V1, "temperature": 0, "seed_support": "not verified"},
                "prompts": report["prompt_hashes"]}
    ran = {k: usage(a) for k, a in answers.items()}
    _add_simulated(suite, chosen, answers, backend)
    return Source("v1", suite, chosen, answers, panels, recorded, identity, ran,
                  [*dict.fromkeys(s for _, s, _ in answers), *panels],
                  simulated=[*SIMULATED, *(p for p, members in panels.items() if set(members) <= set(SIMULATED))])


SEED_V1 = 7


def _v1_key(content: dict[str, Any], rec: Mapping[str, Any]) -> str:
    return harness.sha(json.dumps([harness.case_hash(content), rec["role"], rec["model"], rec["digest"], rec["prompt_hash"]]))


def _v1_answer(rec: Mapping[str, Any]) -> dict[str, Any]:
    review = rec["review"]
    calls = [{**c, "execution": "real-local", "sent": True, "queue_seconds": None,
              "target": {"provider_id": "ollama", "model_id": rec["model"], "digest": rec["digest"]}}
             for c in review.get("llm_calls") or []]
    return {**review, "calls": calls}


def _add_simulated(suite: Suite, chosen: Sequence[str], answers: Answers, backend: str) -> None:
    """The rule-based reviewers of the report call no model: they answer again instead of being read from a record."""
    with prepared(suite.pick(list(chosen)), backend, model_generated=False) as ready, ThreadPoolExecutor(WORKERS) as pool:
        jobs = {(p.case.id, name, 1): pool.submit(simulate, name, p) for p in ready.values() for name in SIMULATED}
        answers.update({key: job.result() for key, job in jobs.items()})


__all__ = ["PANEL", "differences", "rescore"]
