"""One receipt per check: what was run, where, on which candidate, for which requirement and with what result.

A receipt names the executions it rests on (`test_run_ids`); backend, image and exit code are copied from those rows and
never from a model. A check that was refused before it ran has a receipt too, with no execution. Receipts are stored as
evidence of kind `check_receipts` and exported as `check-receipts.json`."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict
from typing import Any, NamedTuple, cast

from . import loop
from .context import StepContext
from .requirements_index import Requirement, reference
from .role_support import execute_probe
from .v2.evidence.ports import EvidenceState, Receipt

KIND = "check_receipts"
TESTER = "qa"  # the source name of checks proposed by the tester


class Execution(NamedTuple):
    ok: bool
    output: str
    test_run_id: int


class Runner:
    """Runs checks and remembers which execution belongs to which check."""

    def __init__(self, ctx: StepContext, tag: str):
        self.ctx, self.tag = ctx, tag
        self.runs: dict[str, list[Execution]] = {}
        self._cited: dict[str, int] = {}

    def __call__(self, source: str) -> tuple[bool, str]:
        run = Execution(*execute_probe(self.ctx, source, self.tag))
        self.runs.setdefault(source, []).append(run)
        return run.ok, run.output

    def receipt(self, probe: str, **facts: Any) -> Receipt:
        """The receipt of a check that ran here. If it ran more than once with different results, the exit code is
        unknown."""
        nth = self._cited.get(probe, 0)
        self._cited[probe] = nth + 1
        run = self.runs[probe][nth].test_run_id
        row = next(r for r in self.ctx.store.get_test_runs(self.ctx.wf_id) if r["id"] == run)
        return Receipt(check_id=loop.probe_id(probe), step=self.ctx.step, commit=row["commit_sha"],
                       backend=row["backend"], image=row["image"], exit_code=row["exit_code"],
                       timed_out=row["timed_out"], test_run_ids=(run,), **facts)


def for_feedback(runner: Runner, n: int, agg: Mapping[str, Any], requirements: Sequence[Requirement],
                 reviews: Iterable[Mapping[str, Any]]) -> list[Receipt]:
    """Receipts for every check and every executable finding that an iteration's evidence rests on."""
    ids = {r["reviewer"]: r.get("review_id") for r in reviews}
    sentences = loop.requirement_sentences([text for _, text in requirements])
    out = []
    for row in agg["checks"]:
        ref = reference(loop.ground(row.get("rule") or "", row.get("expected"), sentences), requirements)
        common = {"iteration": n, "source": row["reviewer"], "review_id": ids.get(row["reviewer"]),
                  "call": row.get("call"), "expected": row.get("expected"),
                  "requirement_ref": row.get("requirement_ref") or ref,
                  "state": cast(EvidenceState, row["evidence_state"])}
        out.append(runner.receipt(row["probe"], reason=None, **common) if row["valid"] else
                   refused(runner.ctx.step, row.get("invalid_reason") or "refused", **common))
    for f in (f for item in agg["items"] for f in item["findings"]):
        # findings of the test step were not run here; their checks have receipts of that step
        if f["probe"] in runner.runs and not f.get("prechecked") and f["reviewer"] != "deterministic-tests":
            out.append(runner.receipt(
                f["probe"], iteration=n, source=f["reviewer"], review_id=ids.get(f["reviewer"]), call=None, expected=None,
                requirement_ref=reference(f.get("grounding"), requirements), reason=f["title"], state=f["evidence_state"]))
    return out


def refused(step: str, reason: str, *, call: Any, expected: Any, **facts: Any) -> Receipt:
    """A check that never ran: rejected by validation, so there is no execution to point to."""
    ident = "X-" + hashlib.sha256(json.dumps([call, expected], default=str).encode()).hexdigest()[:8]
    return Receipt(check_id=ident, step=step, commit=None, backend=None, image=None, exit_code=None, timed_out=False,
                   test_run_ids=(), call=None if call is None else str(call),
                   expected=None if expected is None else str(expected), reason=reason, **facts)


def replay(runner: Runner, n: int, sources: Iterable[str], source: str) -> list[Receipt]:
    """Run stored checks again. Each receipt keeps the requirement its check was first accepted for."""
    known: dict[str, str] = {}
    for r in stored(runner.ctx.store, runner.ctx.wf_id):
        if r["requirement_ref"]:
            known.setdefault(r["check_id"], r["requirement_ref"])
    states: dict[str, EvidenceState] = {"pass": "passed", "invalid": "invalid", "probe-error": "invalid"}
    out = []
    for probe in sources:
        outcome = loop.classify_probe(*runner(probe))
        out.append(runner.receipt(probe, iteration=n, source=source, review_id=None, call=None, expected=None,
                                  requirement_ref=known.get(loop.probe_id(probe)),
                                  reason=None if outcome == "pass" else outcome,
                                  state=states.get(outcome, "confirmed")))
    return out


def record(ctx: StepContext, title: str, receipts: Sequence[Receipt]) -> None:
    if not receipts:
        return
    lines = [f"{r.check_id} [{r.source}] {r.state}: {r.call or r.reason or 'stored check'} — requirement "
             f"{r.requirement_ref or 'none'}, " + (f"exit {r.exit_code} on {r.image or r.backend}, test run "
                                                   f"{', '.join(map(str, r.test_run_ids))}" if r.test_run_ids else
                                                   f"not run ({r.reason})") for r in receipts]
    ctx.evidence(KIND, title, "\n".join(lines), receipts=[asdict(r) for r in receipts])


def stored(store: Any, wf_id: int) -> list[dict[str, Any]]:
    return [r for e in store.get_evidence(wf_id) if e["kind"] == KIND for r in (e["data"] or {}).get("receipts", [])]


# ------------------------------------------------------------------ what a review was given
def input_digest(bundle: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(bundle, sort_keys=True, default=str).encode("utf-8", "surrogatepass")).hexdigest()


def review_inputs(store: Any, wf_id: int) -> dict[int, dict[str, Any]]:
    """Candidate commit and input digest of each recorded review, by review id. Reviews from before M5 have none."""
    return {e["data"]["review_id"]: {"commit": e["data"]["commit"], "input_sha256": e["data"]["input_sha256"]}
            for e in store.get_evidence(wf_id)
            if e["kind"] == "review" and (e["data"] or {}).get("input_sha256") and "review_id" in e["data"]}


def same_input(reviews: Sequence[Mapping[str, Any]], inputs: Mapping[int, Mapping[str, Any]],
               commit: str) -> tuple[bool, str]:
    """Whether the effective reviews of the final iteration judged this very candidate from identical input."""
    found = [inputs[r["id"]] for r in reviews if r["id"] in inputs]
    if reviews and not found:
        return True, "reviews recorded before inputs were (legacy record)"
    if len(found) != len(reviews):
        return False, f"{len(reviews) - len(found)} review(s) have no recorded input"
    if any(f["commit"] != commit for f in found):
        return False, "a review judged another commit than the final one"
    if len({f["input_sha256"] for f in found}) != 1:
        return False, "the reviewers were given different input"
    return True, f"{len(found)} review(s) of {commit[:10]} from one identical input ({found[0]['input_sha256'][:10]})"
