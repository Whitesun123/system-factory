"""Loop step 3: the independent review panel (split out of roles.py, review L1).

Reviewers run in isolation from each other, each review is reserved and settled through `review_spend`, a finished
review is reused instead of re-run (one effective review per reviewer and candidate) and a call that may have been
billed without a known outcome blocks instead of being repeated (review H6)."""
from __future__ import annotations

import copy
import time
from typing import Any

from . import receipts, review_spend
from . import reviewers as reviewers_mod
from .context import BlockedError, StepContext, TransientError, role_snapshot
from .ledger import AlreadyDispatched, BudgetRefused, Ledger
from .role_support import _previous_iterations, base_contents, run_probe
from .sandbox import Cancelled, StepTimeout
from .statemachine import IT
from .store import LeaseLost


# ------------------------------------------------------------------ loop step 3: independent reviewers
class _ReviewTools:
    def __init__(self, ctx: StepContext, n: int):
        self.ctx, self.n = ctx, n

    def run_probe(self, source: str) -> tuple[bool, str]:
        return run_probe(self.ctx, source, tag=f"review-{self.n}")


def review_bundle(ctx: StepContext, it: dict) -> dict:
    wf = ctx.wf
    data = wf["data"]
    checkpoint = data["reproduce"]["commit"]
    targets = data["plan"]["target_files"]
    changed = ctx.git.out(ctx.worktree, "diff", "--name-only", f"{checkpoint}..HEAD").splitlines()
    return {
        "iteration": it["n"],
        "issue": {"title": wf["issue_title"], "body": wf["issue_body"]},
        "prd": data.get("requirements", {}), "plan": data.get("plan", {}),
        "diff": ctx.git.out(ctx.worktree, "diff", f"{checkpoint}..HEAD", "--", *targets),
        "diff_u0": ctx.git.out(ctx.worktree, "diff", "-U0", f"{checkpoint}..HEAD", "--", *targets),
        "changed_files": changed,
        "files_after": {f: ctx.workspace([]).read_text(f) for f in changed if f in targets},
        "files_before": base_contents(ctx, [f for f in changed if f in targets]),
        "tests": it["tests"], "fingerprint": it["fingerprint"], "patch": it["patch"],
        "previous_iterations": [
            {"n": p["n"], "decision": p["decision"], "reason": p["decision_reason"], "fingerprint": p["fingerprint"],
             "feedback": [{"id": i["id"], "severity": i["severity"], "title": i["title"], "location": i["location"]}
                          for i in (p.get("feedback") or {}).get("items", [])]}
            for p in _previous_iterations(ctx, it["n"])],
    }


def review_panel(ctx: StepContext) -> dict:
    it = ctx.set_phase(IT.REVIEWING)
    n = it["n"]
    adapters = _admitted_panel(ctx, n)
    bundle = review_bundle(ctx, it)
    # what every reviewer of this candidate is given; the gate compares it across the panel
    given = {"commit": it.get("commit"), "input_sha256": receipts.input_digest(bundle)}
    completed = _completed_reviews(ctx, n, given)
    results = []
    for adapter in adapters:
        ctx.check_stop()
        if adapter.name in completed:  # one effective review per reviewer and candidate: a finished one is reused
            results.append(_reused_review(completed[adapter.name], adapter))
            ctx.log(f"Iteration {n}: reusing the completed review of {adapter.name} (not run or charged again)")
            continue
        results.append(_run_review(ctx, adapter, bundle, n, given))
    ok = [r for r in results if r["verdict"] != "error"]
    if len(ok) < ctx.settings.min_reviewers:
        raise TransientError(f"only {len(ok)} of {len(results)} reviewers completed; "
                             f"{ctx.settings.min_reviewers} independent reviews are required")
    div = reviewers_mod.diversity(results)
    ctx.log(f"Iteration {n}: {len(ok)} independent reviews — " +
            ", ".join(f"{r['reviewer']}={r['verdict']}" for r in results) + f". Diversity: {div['label']}")
    return {"iteration": n, "reviews": results, "diversity": div, "files_after": bundle["files_after"]}


def _admitted_panel(ctx: StepContext, n: int) -> list[Any]:
    """The reviewers this workflow was admitted with, never the host's current ones (H8)."""
    options = ctx.wf["options"]
    snapshot = role_snapshot(ctx.wf)
    allow_sim = options.get("allow_simulated_reviewers", True)
    adapters, notes = reviewers_mod.resolve(list(snapshot.reviewers), ctx.settings.min_reviewers,
                                            snapshot.options(options), ctx.settings, allow_simulated=allow_sim)
    for note in notes:
        ctx.log(note, level="warning")
    if len(adapters) < ctx.settings.min_reviewers:
        raise TransientError(f"only {len(adapters)} reviewer(s) available, {ctx.settings.min_reviewers} required "
                             f"(simulated substitutes {'allowed' if allow_sim else 'NOT allowed in this runtime'}): "
                             + "; ".join(notes))
    for a in adapters:
        if hasattr(a, "recorder"):
            a.recorder = ctx.recorder(n, a.name)
    return adapters


def _run_review(ctx: StepContext, adapter: Any, bundle: dict, n: int, given: dict[str, Any]) -> dict[str, Any]:
    """Reserve, send and record one review."""
    ambiguous = Ledger(ctx.store).unresolved_paid(ctx.wf_id, step=ctx.step, role=adapter.name)
    if ambiguous:  # it may already have been billed: never repeated automatically (review H6)
        raise BlockedError(f"reviewer '{adapter.name}' has {len(ambiguous)} call(s) that may have been billed "
                           f"without a known outcome ({', '.join(e['call_id'] for e in ambiguous)}); resolve "
                           "them with `ledger-resolve` before the review runs again")
    t0 = time.time()
    rec: dict[str, Any] = {"reviewer": adapter.name, "adapter": adapter.name, "provider": adapter.provider,
                           "model": adapter.model, "simulated": adapter.simulated, "technique": adapter.technique}
    key = None
    blocked = False
    dispatched = False  # until the right to send is taken, a failure means nothing left this process
    try:
        key = review_spend.reserve(ctx, adapter, bundle, n)  # declared bound reserved before anything is sent
        review_spend.dispatch(ctx, key)  # re-checks ownership and cancellation, then takes the right to send
        dispatched = True
        rec.update(_reviewed(adapter, bundle, _ReviewTools(ctx, n)))
    except AlreadyDispatched as e:
        raise BlockedError(f"review already dispatched: {e}") from e
    except (Cancelled, StepTimeout) as e:
        if key is not None:  # the step ends here: a review that may have been sent is never repeated blindly
            Ledger(ctx.store).abandon(key, f"review ended by {type(e).__name__}", reserved_only=not dispatched)
        raise  # cancellation and deadlines end the step; they are not reviewer errors
    except LeaseLost:
        raise  # nothing can be written; the next owner's reconciliation holds what this attempt left open
    except BudgetRefused as e:
        ctx.defer_iteration(n, IT.EXHAUSTED, decision="exhausted", decision_reason=str(e))
        raise BlockedError(f"Escalated: LLM budget exhausted: {e} (reviewer '{adapter.name}' not run)") from e
    except Exception as e:  # a reviewer failure is recorded, never silently treated as approval
        # a failure before dispatch (reservation, a locked store) sent nothing; after it, only the adapter knows
        blocked = isinstance(e, reviewers_mod.ReviewerBlocked)
        rec.update(provider=adapter.provider, model=adapter.model, technique=adapter.technique,
                   verdict="error", error=f"{type(e).__name__}: {e}", findings=[],
                   sent=dispatched and getattr(e, "sent", True))
        spent = getattr(e, "usage", None)  # an adapter that failed after being charged still reports its spend
        if isinstance(spent, dict):
            rec.update(review_spend.reported_usage(spent))
    rec["seconds"] = round(time.time() - t0, 3)
    try:
        rec["review_id"] = _record_review(ctx, adapter, n, rec, key, dispatched, given)
    except BaseException:
        if key is not None:  # never left `dispatched`: an uncertain entry can be resolved by a human (ledger-resolve)
            Ledger(ctx.store).abandon(key, "the review could not be recorded after the call",
                                      reserved_only=not dispatched)
        raise
    if blocked:
        raise BlockedError(f"reviewer '{adapter.name}' cannot run: {rec['error']}. A human must fix the setup.")
    return rec


def _reviewed(adapter: Any, bundle: dict, tools: _ReviewTools) -> dict[str, Any]:
    # deep copy: reviewers cannot see or influence each other's input or output
    res = adapter.review(copy.deepcopy(bundle), tools)
    findings = res.get("findings", [])
    if adapter.name not in reviewers_mod.TRUSTED_REVIEWERS:
        findings = reviewers_mod.vet_findings(findings, bundle["files_after"])
    return {"provider": adapter.provider, "technique": adapter.technique, "verdict": res["verdict"],
            "summary": res.get("summary", ""), "findings": findings, **review_spend.reported_usage(res),
            "model": res.get("model", adapter.model), "execution": res.get("execution"),
            "model_digest": res.get("model_digest"), "llm_call_id": res.get("llm_call_id"),
            "checks": res.get("checks", []), "analysis": res.get("analysis", "")}


def _completed_reviews(ctx: StepContext, n: int, given: dict[str, Any]) -> dict[str, dict]:
    """The latest finished (non-error) review of each reviewer in iteration n, from earlier attempts of this step. A
    review of another candidate, of other input or of unrecorded input is not reused: the gate could not vouch for it."""
    inputs = receipts.review_inputs(ctx.store, ctx.wf_id)
    return {r["reviewer"]: r for r in ctx.store.get_reviews(ctx.wf_id, n)
            if r["verdict"] != "error" and inputs.get(r["id"]) == given}


def _reused_review(row: dict, adapter: Any) -> dict:
    keys = ("reviewer", "adapter", "provider", "model", "simulated", "verdict", "summary", "findings", "input_tokens",
            "output_tokens", "cost_usd", "execution", "model_digest", "llm_call_id", "checks", "analysis", "seconds")
    return {**{k: row.get(k) for k in keys}, "technique": adapter.technique, "review_id": row["id"], "reused_from_review": row["id"]}


def _record_review(ctx: StepContext, adapter: Any, n: int, rec: dict, key: str | None,
                   dispatched: bool, given: dict[str, Any] | None = None) -> int:
    label = "SIMULATED" if rec["simulated"] else "REAL MODEL"
    body = (f"{rec['provider']} / {rec['model']} ({label}) — technique: {adapter.technique}\n"
            f"verdict: {rec['verdict']}\n{rec.get('summary') or rec.get('error', '')}\n\n" +
            "\n".join(f"[{f.get('severity')}] {f.get('title')}\n    {f.get('detail', '')}" for f in rec["findings"]))
    title = f"Iteration {n}: reviewer {adapter.name} — {rec['verdict']}"
    return ctx.store.add_review(ctx.wf_id, n, rec, evidence=(ctx.step, title, body), given=given, settle=lambda c:
                                review_spend.settle_review_in(c, ctx, adapter, key, rec, n, dispatched=dispatched))
