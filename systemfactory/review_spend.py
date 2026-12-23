"""Spend accounting for reviewers outside the recorded model-call path (M2.3).

Recorded calls (local models through `llm.Recorder`) are reserved and settled per call by the recorder. Adapters that
call a provider themselves (the cloud SDK reviewer) declare an upper bound with `bound(bundle)`: it is reserved before
the review runs, so a review the budget cannot cover is refused before anything is sent, and the reservation is then
settled with the spend the provider reported, or kept as `uncertain` when the review failed without reporting it.
Adapters without a bound (an operator's external command) can only report spend after the fact; that is recorded once
per review key and labelled as such."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from .context import StepContext
from .ledger import AlreadyDispatched, Ledger, count, debit_microusd, record_external_in, settle_in
from .store import LeaseLost, bound_lease


def review_key(ctx: StepContext, adapter: Any, iteration: int) -> str:
    lease = bound_lease()
    return f"wf{ctx.wf_id}:g{lease.generation if lease else 0}:{ctx.step}:{adapter.name}:i{iteration}:a{ctx.attempt}"


def reserve(ctx: StepContext, adapter: Any, bundle: dict, iteration: int) -> str | None:
    """Reserve the adapter's declared bound before it runs. Raises BudgetRefused (nothing sent). None: no bound."""
    bounder = getattr(adapter, "bound", None)
    # the `simulated` label is about honest labelling, not spend: a test double that reports spend is charged (v1)
    if getattr(adapter, "recorder", None) is not None or not callable(bounder):
        return None
    tokens, microusd = bounder(bundle)
    key = review_key(ctx, adapter, iteration)
    lease = bound_lease()
    # the request identity lets recovery tell a reservation that was never sent (unsent) from one that may have been
    request = hashlib.sha256(json.dumps(bundle, sort_keys=True, default=str).encode("utf-8")).hexdigest()
    Ledger(ctx.store).reserve(key, ctx.wf_id, tokens=tokens, microusd=microusd, request_sha256=request,
                              rate_version=f"{adapter.provider}:{getattr(adapter, 'rate_version', 'price-table')}",
                              step=ctx.step, role=adapter.name, attempt_id=ctx.attempt,
                              lease_generation=lease.generation if lease else None)
    return key


def dispatch(ctx: StepContext, key: str | None) -> None:
    """Immediately before the adapter sends anything: cancellation, ownership and deadline, then the single right to
    send the reserved review (review H4, H5)."""
    ctx.check_stop()
    lease = bound_lease()
    if lease is not None and not ctx.store.lease_current(lease):
        raise LeaseLost(f"workflow {ctx.wf_id}: the lease was lost before the review was sent")
    if key is not None:
        Ledger(ctx.store).dispatch(key)


def _reported(rec: dict) -> tuple[int | None, int | None, int | None]:
    """The adapter's reported usage, validated: tokens are non-negative integers and cost a finite non-negative
    amount; anything else is unknown (None), never zero (review H7)."""
    try:
        cost = debit_microusd(rec.get("cost_usd"))
    except ValueError:
        cost = None
    return count(rec.get("input_tokens")), count(rec.get("output_tokens")), cost


def reported_usage(res: dict) -> dict:
    """Usage as stored with a review: valid counts and a finite non-negative cost, None otherwise (a malformed value
    from an adapter must not break recording the review, nor be counted as zero)."""
    ins, outs, _ = _reported(res)
    cost = res.get("cost_usd")
    ok = (isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost >= 0 and cost != float("inf"))
    return {"input_tokens": ins, "output_tokens": outs, "cost_usd": cost if ok else None}


def settle(ctx: StepContext, adapter: Any, key: str | None, rec: dict, iteration: int) -> None:
    """Settle a reserved review, or record after-the-fact spend for adapters that declare no bound."""
    with ctx.store.tx(ctx.wf_id) as c:
        settle_review_in(c, ctx, adapter, key, rec, iteration)


def settle_review_in(c: sqlite3.Connection, ctx: StepContext, adapter: Any, key: str | None,
                     rec: dict, iteration: int, *, dispatched: bool = True) -> str | None:
    """Return the ledger identity to persist with the review evidence."""
    ins, outs, cost = _reported(rec)
    if key is not None:
        if not dispatched:
            row = c.execute("SELECT status FROM ledger WHERE call_id = ?", (key,)).fetchone()
            if row["status"] != "reserved":
                raise AlreadyDispatched(f"another caller owns {key}")
        if rec["verdict"] == "error" and rec.get("sent") is False:
            settle_in(c, key, "unsent", note=f"{adapter.provider}: the request never left ({rec.get('error')})")
        elif rec["verdict"] == "error" and ins is None and outs is None and cost is None:
            settle_in(c, key, "uncertain", note=f"{adapter.provider} review failed without reporting usage")
        else:  # unknown components stay None: the ledger keeps their bound
            settle_in(c, key, "settled", input_tokens=ins, output_tokens=outs, cost_microusd=cost)
        return key
    if rec.get("llm_call_id") is not None:
        row = c.execute("SELECT call_id FROM llm_calls WHERE id = ? AND workflow_id = ?",
                        (rec["llm_call_id"], ctx.wf_id)).fetchone()
        return row[0] if row else None  # recorder already settled the call
    if getattr(adapter, "recorder", None) is not None:
        return None  # every call it made is already in the ledger; without one, nothing was sent
    if adapter.simulated and ins is None and outs is None and cost is None:
        return None  # a declared test double that reports nothing: there is no spend to record
    reported = "after the call" if (ins, outs, cost) != (None, None, None) else "usage not reported"
    call_id = review_key(ctx, adapter, iteration)
    record_external_in(c, call_id, ctx.wf_id, input_tokens=ins, output_tokens=outs,
                       cost_microusd=cost, step=ctx.step, role=adapter.name,
                       note=f"{adapter.provider}/{rec.get('model')}: {reported} (no bound declared)")
    return call_id
