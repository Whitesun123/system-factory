"""Reservation ledger for model calls (M2.3).

Every model call is reserved before dispatch under a durable call id, then settled exactly once:

    reserved    -> dispatched  the one caller holding the right to send it (review H5); nobody else may send it
    reserved    -> unsent      it definitely never left (refused before send, never dispatched before a crash)
    dispatched  -> settled     the provider answered; actual usage recorded (None when the provider did not report it)
    dispatched  -> unsent      the connection was refused: nothing reached a model
    dispatched  -> uncertain   it may have run (timeout, cancellation mid-flight, lost lease): the reservation is kept

An uncertain entry changes only through `resolve`, an operator decision recorded with actor, reason, evidence and the
amounts before and after (review H6). Bounds are split into input and output tokens, and every component the provider
reported counts at its actual value, never below it (review H7).

Budget decisions use committed spend = opening balance (legacy counters) + actual usage of settled calls (the
reservation when usage is unreported) + reservations of reserved and uncertain calls. A reservation that would cross
the limit is refused before any request is sent. Settlement is idempotent by call id, so a retry, a restart or a
duplicate settle can neither reset nor double-charge usage. Malformed responses are settled like any other answer
(they consumed tokens) and counted. Money is integer micro-USD: limits round down, debits round up.

The legacy `usage` counters (llm_tokens, cost_usd) are still maintained, from the same transaction as settlement, for
the dashboard and v1 readers; new counters: unreported_calls, malformed_responses, uncertain_calls.
"""
from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation
from typing import Any, Literal

from .redaction import redact, redact_obj
from .store import Store, hold_in

Outcome = Literal["settled", "unsent", "uncertain"]
MICRO = 1_000_000
HELD = ("reserved", "dispatched", "uncertain")


class BudgetRefused(Exception):
    """Reserving this call would exceed the workflow's token or cost budget. Nothing was sent."""


class LedgerConflict(Exception):
    """A settled call was settled again with different usage, or a request does not match its reservation."""


class AlreadyDispatched(LedgerConflict):
    """Another caller holds the right to send this call. It must observe that call's result, never send again."""


def _usd(value: Any) -> Decimal:
    """An amount in USD, parsed exactly from its decimal text (never via binary float arithmetic)."""
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError) as e:
        raise ValueError(f"not an amount: {value!r}") from e
    if not d.is_finite() or d < 0:
        raise ValueError(f"amounts must be finite and non-negative: {value!r}")
    return d


def limit_microusd(usd: float | str | None) -> int | None:
    """A limit in integer micro-USD, rounded down once (a limit never grows by rounding)."""
    return None if usd is None else int((_usd(usd) * MICRO).to_integral_value(ROUND_FLOOR))


def debit_microusd(usd: float | str | None) -> int | None:
    """A charge in integer micro-USD, rounded up once (a charge never shrinks by rounding). None stays unknown."""
    return None if usd is None else int((_usd(usd) * MICRO).to_integral_value(ROUND_CEILING))


def count(value: Any) -> int | None:
    """A provider-reported token counter: a non-negative integer, or None when unreported or unusable."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


@dataclass(frozen=True)
class Committed:
    tokens: int
    microusd: int
    reserved_tokens: int  # part of `tokens` held by reserved or uncertain calls

    def to_record(self) -> dict:
        return {"tokens": self.tokens, "microusd": self.microusd, "held_tokens": self.reserved_tokens}


def entry_tokens(r: sqlite3.Row | dict) -> tuple[int, int]:
    """(counted, held) tokens of one ledger entry. A settled entry counts each reported component at its actual value
    and an unreported one at its bound; a held entry counts its bound, or more when a component is already known."""
    if r["status"] == "unsent":
        return 0, 0
    ins, outs = r["input_tokens"], r["output_tokens"]
    rin, rout = r["reserved_input_tokens"], r["reserved_output_tokens"]
    if r["status"] == "settled" and ins is not None and outs is not None:
        return ins + outs, 0
    if rin is not None and rout is not None:  # split bound: never less than a known component
        t = (ins if ins is not None else rin) + (outs if outs is not None else rout)
        t = max(t, (ins or 0) + (outs or 0))
    else:  # entries reserved before the split: the combined bound, or the known part when that is larger
        t = max(r["reserved_tokens"], (ins or 0) + (outs or 0))
    return t, t - (ins or 0) - (outs or 0) if r["status"] == "settled" else t


def entry_microusd(r: sqlite3.Row | dict) -> int:
    if r["status"] == "unsent":
        return 0
    if r["status"] == "settled" and r["cost_microusd"] is not None:
        return r["cost_microusd"]
    return max(r["reserved_microusd"], r["cost_microusd"] or 0)  # unknown cost keeps its bound


def _committed(c: sqlite3.Connection, wf_id: int) -> Committed:
    usage = json.loads(c.execute("SELECT usage FROM workflows WHERE id = ?", (wf_id,)).fetchone()["usage"] or "{}")
    opening = usage.get("opening_balance") or {}
    tokens = int(opening.get("llm_tokens") or 0)
    micro = debit_microusd(opening.get("cost_usd") or 0) or 0
    held = 0
    for r in c.execute("SELECT * FROM ledger WHERE workflow_id = ?", (wf_id,)):
        t, h = entry_tokens(r)
        tokens, held, micro = tokens + t, held + h, micro + entry_microusd(r)
    return Committed(tokens, micro, held)


def _month_start(now: float) -> float:
    return datetime.fromtimestamp(now, timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()


def month_microusd_in(c: sqlite3.Connection, now: float) -> int:
    """What all workflows together have spent or reserved in this calendar month (UTC)."""
    return sum(entry_microusd(r) for r in c.execute(
        "SELECT * FROM ledger WHERE created_at >= ? AND (reserved_microusd > 0 OR cost_microusd > 0)", (_month_start(now),)))


def overruns(store: Store, wf_id: int, budget: dict, *, loop_started_at: float | None = None,
             now: float | None = None) -> list[str]:
    """Every hard limit the workflow has gone past, from the one accounting view admission uses (review H7). Spending
    exactly up to a limit is not an overrun, so a zero limit with free calls never blocks."""
    committed = Ledger(store).committed(wf_id)
    now = time.time() if now is None else now
    out = []
    max_tokens, max_micro = budget.get("max_llm_tokens"), limit_microusd(budget.get("max_cost_usd"))
    if max_tokens is not None and committed.tokens > max_tokens:
        out.append(f"llm_tokens: {committed.tokens} committed > {max_tokens} (held: {committed.reserved_tokens})")
    if max_micro is not None and committed.microusd > max_micro:
        out.append(f"cost: {committed.microusd} micro-USD committed > {max_micro}")
    max_loop = budget.get("max_loop_seconds")
    if max_loop and loop_started_at is not None and now - loop_started_at > max_loop:
        out.append(f"loop time: {now - loop_started_at:.0f}s > {max_loop}s")
    return out


def _check_month(c: sqlite3.Connection, microusd: int, limit: int | None) -> None:
    if not microusd or limit is None:
        return
    spent = month_microusd_in(c, time.time())
    if spent + microusd > limit:
        raise BudgetRefused(f"monthly limit: {spent} micro-USD spent or reserved by all workflows + {microusd} reserved "
                            f"would exceed {limit}; nothing was sent")


@dataclass(frozen=True, slots=True)
class PaidTerms:
    """What the person who runs the server allows now. Together with a workflow's own terms the stricter one counts."""
    providers: frozenset[str]
    max_cost_microusd: int
    max_month_cost_microusd: int


class Ledger:
    def __init__(self, store: Store):
        self.store = store

    def committed(self, wf_id: int) -> Committed:
        with self.store._conn() as c:
            return _committed(c, wf_id)

    def month_microusd(self) -> int:
        with self.store._conn() as c:
            return month_microusd_in(c, time.time())

    def entries(self, wf_id: int) -> list[dict]:
        with self.store._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM ledger WHERE workflow_id = ? ORDER BY created_at, call_id",
                                               (wf_id,))]

    def entry(self, call_id: str) -> dict | None:
        with self.store._conn() as c:
            row = c.execute("SELECT * FROM ledger WHERE call_id = ?", (call_id,)).fetchone()
        return dict(row) if row else None

    def reserve(self, call_id: str | None, wf_id: int, *, tokens: int | None = None, microusd: int,
                rate_version: str | None, step: str | None = None, role: str | None = None,
                attempt_id: int | None = None, lease_generation: int | None = None, input_tokens: int | None = None,
                output_tokens: int | None = None, request_sha256: str | None = None, attempt_row: int | None = None,
                prefix: str | None = None, model: str | None = None) -> dict:
        """Durably reserve a bound before dispatch, or raise BudgetRefused (nothing sent).

        With `call_id` None a fresh id `<prefix>:c<n>` is allocated inside the transaction, so two callers of one
        attempt never share an id (review H5). An existing id is observed, never re-authorized: its request and bound
        must match, and only `dispatch` grants the right to send."""
        if input_tokens is not None and output_tokens is not None:
            tokens = input_tokens + output_tokens
        if tokens is None or tokens < 0 or microusd < 0 or min(input_tokens or 0, output_tokens or 0) < 0:
            raise ValueError("reservation bounds must be given and non-negative")
        with self.store.tx(wf_id) as c:
            if attempt_row is not None:
                self.store._scope(c, "attempts", attempt_row)
            if call_id is None:
                if not prefix:
                    raise ValueError("a call id or an id prefix is required")
                n = c.execute("SELECT COUNT(*) FROM ledger WHERE call_id LIKE ? ESCAPE '\\'",
                              (prefix.replace("%", "\\%").replace("_", "\\_") + ":c%",)).fetchone()[0]
                call_id = f"{prefix}:c{n + 1}"
            existing = c.execute("SELECT * FROM ledger WHERE call_id = ?", (call_id,)).fetchone()
            if existing is not None:
                if existing["workflow_id"] != wf_id:
                    raise LedgerConflict(f"call id {call_id} belongs to workflow {existing['workflow_id']}")
                if (existing["request_sha256"], existing["reserved_tokens"], existing["reserved_microusd"]) != (
                        request_sha256, tokens, microusd):
                    raise LedgerConflict(f"call id {call_id} was reserved for a different request or bound")
                if existing["status"] != "reserved":  # a finished or dispatched call id never authorizes a new send
                    raise AlreadyDispatched(f"call id {call_id} is already {existing['status']}; refusing to dispatch")
                return dict(existing)
            budget = json.loads(c.execute("SELECT budget FROM workflows WHERE id = ?", (wf_id,)).fetchone()["budget"])
            now = _committed(c, wf_id)
            max_tokens, max_micro = budget.get("max_llm_tokens"), limit_microusd(budget.get("max_cost_usd"))
            max_month, terms = limit_microusd(budget.get("max_month_cost_usd")), self.store.paid_terms()
            if microusd and terms is not None:
                max_micro = min(terms.max_cost_microusd, max_micro if max_micro is not None else terms.max_cost_microusd)
                max_month = min(terms.max_month_cost_microusd,
                                max_month if max_month is not None else terms.max_month_cost_microusd)
            if max_tokens is not None and now.tokens + tokens > max_tokens:
                raise BudgetRefused(f"llm_tokens: {now.tokens} committed + {tokens} reserved for this call would "
                                    f"exceed {max_tokens}; nothing was sent")
            if max_micro is not None and now.microusd + microusd > max_micro:
                raise BudgetRefused(f"cost_usd: {now.microusd} micro-USD committed + {microusd} reserved would "
                                    f"exceed {max_micro}; nothing was sent")
            _check_month(c, microusd, max_month)
            c.execute("INSERT INTO ledger(call_id, workflow_id, step, role, attempt_id, lease_generation, status,"
                      " reserved_tokens, reserved_microusd, rate_version, created_at, reserved_input_tokens,"
                      " reserved_output_tokens, request_sha256, attempt_row, note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,"
                      "?,?)", (call_id, wf_id, step, role, attempt_id, lease_generation, "reserved", tokens, microusd,
                               rate_version, time.time(), input_tokens, output_tokens, request_sha256, attempt_row,
                               f"model {model}" if model else None))
            return dict(c.execute("SELECT * FROM ledger WHERE call_id = ?", (call_id,)).fetchone())

    def dispatch(self, call_id: str) -> None:
        """Take the single right to send a reserved call (reserved -> dispatched). Exactly one caller succeeds; the
        lease bound to this thread is checked in the same transaction, so a fenced-out worker cannot send."""
        with self.store.tx() as c:
            row = c.execute("SELECT workflow_id, status FROM ledger WHERE call_id = ?", (call_id,)).fetchone()
            if row is None:
                raise KeyError(f"no reservation for call {call_id}")
            self.store.check_scope(row["workflow_id"])
            if c.execute("UPDATE ledger SET status = 'dispatched', dispatched_at = ? WHERE call_id = ? AND status ="
                         " 'reserved'", (time.time(), call_id)).rowcount != 1:
                raise AlreadyDispatched(f"call {call_id} is {row['status']}; it was not sent again")

    def settle(self, call_id: str, outcome: Outcome, *, input_tokens: int | None = None,
               output_tokens: int | None = None, cost_microusd: int | None = None, llm_call_id: int | None = None,
               note: str | None = None) -> dict:
        """Record how a reserved call ended. Applies counter deltas exactly once per call id."""
        with self.store.tx() as c:
            return settle_in(c, call_id, outcome, input_tokens=input_tokens, output_tokens=output_tokens,
                             cost_microusd=cost_microusd, llm_call_id=llm_call_id, note=note)

    def mark_malformed(self, call_id: str, reason: str) -> None:
        """The answer was settled but unusable (invalid JSON, wrong schema). Counted once per call."""
        with self.store.tx() as c:
            row = c.execute("SELECT workflow_id, malformed FROM ledger WHERE call_id = ?", (call_id,)).fetchone()
            if row is None or row["malformed"]:
                return
            self.store.check_scope(row["workflow_id"])
            c.execute("UPDATE ledger SET malformed = 1, note = ? WHERE call_id = ?", (redact(reason)[:300], call_id))
            _bump(c, row["workflow_id"], malformed_responses=1)

    def abandon(self, call_id: str, note: str, *, reserved_only: bool = False) -> None:
        """An attempt ended (cancellation, deadline) while it held this call: a call that was never dispatched is
        released as unsent; a dispatched one may have been billed and stays as uncertain."""
        with self.store.tx() as c:
            row = c.execute("SELECT status FROM ledger WHERE call_id = ?", (call_id,)).fetchone()
            if row is None or row["status"] not in ("reserved", "dispatched"):
                return
            if reserved_only and row["status"] != "reserved":
                return
            settle_in(c, call_id, "unsent" if row["status"] == "reserved" else "uncertain", note=note)

    def record_external(self, call_id: str, wf_id: int, *, input_tokens: int | None, output_tokens: int | None,
                        cost_microusd: int | None, step: str, role: str, note: str) -> dict:
        """An adapter outside the call service reported its usage after the fact (validated counts, None where not
        reported): reserve exactly that and settle. Unreported components stay None (review H7)."""
        with self.store.tx(wf_id) as c:
            return record_external_in(c, call_id, wf_id, input_tokens=input_tokens, output_tokens=output_tokens,
                                      cost_microusd=cost_microusd, step=step, role=role, note=note)

    def hold_open_reservations(self, wf_id: int, note: str, *, before_generation: int | None = None) -> int:
        """After an interruption: a dispatched call of an earlier owner may have run, so its spend is kept as
        uncertain; a call it reserved but provably never dispatched is released as unsent."""
        with self.store.tx(wf_id) as c:
            return hold_in(c, wf_id, note, before_generation)

    def resolve(self, call_id: str, *, actor: str, reason: str, evidence: str, outcome: Literal["settled", "unsent"],
                input_tokens: int | None = None, output_tokens: int | None = None,
                cost_microusd: int | None = None) -> dict:
        """An operator's audited resolution of an entry whose outcome is unknown (review H6).

        Only an `uncertain` entry can be resolved: one still reserved or dispatched belongs to a live call, whose own
        reply settles it, and releasing it by hand would let that reply go uncounted. Version-checked (the entry must
        still be uncertain), idempotent (repeating the same resolution returns the recorded one), append-only
        (`ledger_resolutions` keeps actor, reason, evidence and the amounts before and after) and conservative
        (unknown components keep their bound). The original reservation and its call links stay in place."""
        if not (actor.strip() and reason.strip() and evidence.strip()):
            raise ValueError("a resolution needs an actor, a reason and an evidence reference")
        if outcome not in ("settled", "unsent"):
            raise ValueError("an uncertain call resolves to settled or unsent")
        for v in (input_tokens, output_tokens, cost_microusd):
            if v is not None and count(v) is None:
                raise ValueError("amounts must be non-negative integers")
        proposed = {"status": outcome, "input_tokens": input_tokens, "output_tokens": output_tokens,
                    "cost_microusd": cost_microusd}
        with self.store.tx() as c:
            row = c.execute("SELECT * FROM ledger WHERE call_id = ?", (call_id,)).fetchone()
            if row is None:
                raise KeyError(f"no ledger entry {call_id}")
            self.store.check_scope(row["workflow_id"])
            if row["status"] != "uncertain":
                last = c.execute("SELECT * FROM ledger_resolutions WHERE call_id = ? ORDER BY id DESC LIMIT 1",
                                 (call_id,)).fetchone()
                if last is not None and {k: json.loads(last["after"]).get(k) for k in proposed} == proposed:
                    return dict(last)  # the same resolution again (a retried command): nothing changes
                raise LedgerConflict(f"ledger entry {call_id} is {row['status']}, not uncertain; only an entry whose "
                                     "outcome is unknown can be resolved by hand")
            before = _amounts(row)
            settle_in(c, call_id, outcome, input_tokens=input_tokens, output_tokens=output_tokens,
                      cost_microusd=cost_microusd, note=redact(f"resolved by {actor}: {reason}")[:300])
            after = _amounts(c.execute("SELECT * FROM ledger WHERE call_id = ?", (call_id,)).fetchone())
            rid = c.execute("INSERT INTO ledger_resolutions(call_id, workflow_id, actor, reason, evidence, before,"
                            " after, created_at) VALUES (?,?,?,?,?,?,?,?)",
                            (call_id, row["workflow_id"], actor, reason, evidence, json.dumps(before),
                             json.dumps(after), time.time())).lastrowid
            c.execute("INSERT INTO events(workflow_id, ts, level, step, actor, message, data) VALUES (?,?,?,?,?,?,?)",
                      (row["workflow_id"], time.time(), "warning", row["step"], redact(f"human:{actor}"),
                       redact(f"Ledger entry {call_id} resolved: {before['status']} -> {after['status']} ({reason})"),
                       json.dumps(redact_obj({"resolution": rid, "evidence": evidence, "before": before,
                                              "after": after}))))
            return dict(c.execute("SELECT * FROM ledger_resolutions WHERE id = ?", (rid,)).fetchone())

    def resolutions(self, wf_id: int) -> list[dict]:
        with self.store._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM ledger_resolutions WHERE workflow_id = ? ORDER BY id",
                                               (wf_id,))]

    def unresolved_paid(self, wf_id: int, *, step: str, role: str) -> list[dict]:
        """Entries that may have been billed for this step and role without a known outcome (uncertain, or dispatched
        by an attempt that ended without settling): their work is never repeated automatically (review H6),
        whatever the retry policy says."""
        with self.store._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM ledger WHERE workflow_id = ? AND step = ? AND role = ?"
                                               " AND status IN ('uncertain', 'dispatched')"
                                               " AND reserved_microusd > 0",
                                               (wf_id, step, role))]


def record_external_in(c: sqlite3.Connection, call_id: str, wf_id: int, *, input_tokens: int | None,
                       output_tokens: int | None, cost_microusd: int | None, step: str, role: str, note: str) -> dict:
    """An already incurred charge must be inserted and settled together."""
    Store.check_scope(wf_id)
    for v in (input_tokens, output_tokens, cost_microusd):
        if v is not None and count(v) is None:
            raise ValueError("reported usage must be non-negative integers")
    row = c.execute("SELECT workflow_id FROM ledger WHERE call_id = ?", (call_id,)).fetchone()
    if row is None:
        tokens = (input_tokens or 0) + (output_tokens or 0)
        c.execute("INSERT INTO ledger(call_id, workflow_id, step, role, status, reserved_tokens,"
                  " reserved_microusd, rate_version, note, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (call_id, wf_id, step, role, "reserved", tokens, cost_microusd or 0, "adapter-reported", note,
                   time.time()))
    elif row["workflow_id"] != wf_id:
        raise LedgerConflict(f"call id {call_id} belongs to another workflow")
    return settle_in(c, call_id, "settled", input_tokens=input_tokens, output_tokens=output_tokens,
                     cost_microusd=cost_microusd)


def _amounts(r: sqlite3.Row) -> dict:
    tokens, held = entry_tokens(r)
    return {"status": r["status"], "input_tokens": r["input_tokens"], "output_tokens": r["output_tokens"],
            "cost_microusd": r["cost_microusd"], "reserved_tokens": r["reserved_tokens"],
            "reserved_microusd": r["reserved_microusd"], "counted_tokens": tokens, "held_tokens": held,
            "counted_microusd": entry_microusd(r)}


def settle_in(c: sqlite3.Connection, call_id: str, outcome: Outcome, *, input_tokens: int | None = None,
              output_tokens: int | None = None, cost_microusd: int | None = None, llm_call_id: int | None = None,
              note: str | None = None) -> dict:
    """`Ledger.settle` inside a caller's transaction (so the call row and its settlement commit together)."""
    row = c.execute("SELECT * FROM ledger WHERE call_id = ?", (call_id,)).fetchone()
    if row is None:
        raise KeyError(f"no reservation for call {call_id}")
    Store.check_scope(row["workflow_id"])
    if llm_call_id is not None:
        Store._scope(c, "llm_calls", llm_call_id)
    if row["status"] in ("settled", "unsent"):
        same = (row["status"], row["input_tokens"], row["output_tokens"], row["cost_microusd"]) == (
            outcome, input_tokens, output_tokens, cost_microusd)
        if not same and outcome != "uncertain":
            raise LedgerConflict(f"call {call_id} was already {row['status']} with different usage")
        return dict(row)  # duplicate settle (retry, restart): no second charge
    if outcome == "uncertain":
        c.execute("UPDATE ledger SET status = 'uncertain', note = ?, llm_call_id = COALESCE(?, llm_call_id)"
                  " WHERE call_id = ?", (note or "outcome unknown", llm_call_id, call_id))
        if row["status"] in ("reserved", "dispatched"):
            _bump(c, row["workflow_id"], uncertain_calls=1)
    else:
        c.execute("UPDATE ledger SET status = ?, input_tokens = ?, output_tokens = ?, cost_microusd = ?,"
                  " llm_call_id = COALESCE(?, llm_call_id), note = COALESCE(?, note), settled_at = ?"
                  " WHERE call_id = ?", (outcome, input_tokens, output_tokens, cost_microusd, llm_call_id,
                                         note, time.time(), call_id))
        was_uncertain = -1 if row["status"] == "uncertain" else 0  # resolved either way: no longer uncertain
        if outcome == "settled":
            known = input_tokens is not None and output_tokens is not None
            _bump(c, row["workflow_id"], llm_tokens=(input_tokens or 0) + (output_tokens or 0),
                  cost_usd=(cost_microusd or 0) / MICRO, unreported_calls=0 if known else 1,
                  uncertain_calls=was_uncertain)
        else:
            _bump(c, row["workflow_id"], uncertain_calls=was_uncertain)
    return dict(c.execute("SELECT * FROM ledger WHERE call_id = ?", (call_id,)).fetchone())


def _bump(c: sqlite3.Connection, wf_id: int, **deltas: float) -> None:
    usage = json.loads(c.execute("SELECT usage FROM workflows WHERE id = ?", (wf_id,)).fetchone()["usage"] or "{}")
    for k, v in deltas.items():
        if v:
            usage[k] = usage.get(k, 0) + v
    c.execute("UPDATE workflows SET usage = ? WHERE id = ?", (json.dumps(usage), wf_id))
