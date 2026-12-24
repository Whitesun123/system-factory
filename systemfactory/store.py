"""SQLite-backed persistent workflow state: issues, workflows, steps, attempts, events, evidence, approvals.

Every write goes through a short BEGIN IMMEDIATE transaction so that concurrent workers (threads or processes) cannot
double-claim or race transitions. A worker that owns a workflow binds its lease (owner + generation) to its thread;
every write it makes then first checks, inside the same transaction, that the lease is still current. A worker whose
lease expired or was taken over cannot persist anything (M2.2 fencing).
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterator

from . import migrations
from .redaction import redact, redact_obj
from .statemachine import IT, ITERATION_OPEN, STEP, WF, IllegalTransition, check_iteration_transition, \
    check_transition

if TYPE_CHECKING:
    from .ledger import PaidTerms


LEASE_TTL_SECONDS = 30.0


class StaleDecision(IllegalTransition):
    """The decision was made against a proposal that is no longer the current one."""


class LeaseLost(Exception):
    """This worker no longer owns the workflow: its lease expired or another worker took it over. Stop, write nothing."""


@dataclass(frozen=True)
class Lease:
    workflow_id: int
    owner: str
    generation: int
    epoch: str | None = None


_BOUND_LEASE: ContextVar[Lease | None] = ContextVar("sf_bound_lease", default=None)
_SNAPSHOT: ContextVar[tuple[Store, sqlite3.Connection] | None] = ContextVar("sf_store_snapshot", default=None)


@dataclass(frozen=True)
class StepOutcome:
    """Everything one step transition commits (see `Store.finish_step`)."""
    attempt_status: str
    step_status: str
    output: dict | None = None
    error: str | None = None
    attempt_detail: dict | None = None
    data: dict = field(default_factory=dict)               # workflow data keys set with the step
    workflow: dict = field(default_factory=dict)           # workflow columns set with the step (kind, ...)
    iteration: tuple[int, str | None, dict] | None = None  # (n, status, fields) the step decided
    close_open_iteration: tuple[str, str] | None = None    # (status, reason) when the step decided nothing
    add_steps: tuple[tuple[str, str], ...] = ()
    rearm: tuple[str, ...] = ()
    events: tuple[tuple[str, str], ...] = ()
    wf_state: str | None = None                            # terminal transition (failed, blocked)
    reason: str = ""
    cancel: bool = False


def hold_in(c: sqlite3.Connection, wf_id: int, note: str, before_generation: int | None) -> int:
    """Settle what a gone owner left open in the ledger (inside the caller's transaction). A call it reserved with a
    request identity but never dispatched provably never left: unsent. A dispatched call, or one reserved by a writer
    that did not record dispatch, may have run: its spend is kept as uncertain. Returns the number held."""
    scope = " AND (? IS NULL OR COALESCE(lease_generation, 0) < ?)"
    args = (wf_id, before_generation, before_generation)
    c.execute("UPDATE ledger SET status = 'unsent', note = ?, settled_at = ? WHERE workflow_id = ? AND status ="
              " 'reserved' AND request_sha256 IS NOT NULL AND dispatched_at IS NULL" + scope,
              ("never dispatched before its owner stopped", _now(), *args))
    held = c.execute("UPDATE ledger SET status = 'uncertain', note = ? WHERE workflow_id = ? AND status IN"
                     " ('reserved', 'dispatched')" + scope, (note, *args)).rowcount
    if held:
        usage = json.loads(c.execute("SELECT usage FROM workflows WHERE id = ?", (wf_id,)).fetchone()[0] or "{}")
        usage["uncertain_calls"] = usage.get("uncertain_calls", 0) + held
        c.execute("UPDATE workflows SET usage = ? WHERE id = ?", (json.dumps(usage), wf_id))
    return held


def bound_lease() -> Lease | None:
    """The lease bound to the current thread or task, if any."""
    return _BOUND_LEASE.get()

JSON_COLUMNS = {"options", "budget", "usage", "data", "output", "detail", "patch", "tests", "feedback", "findings",
                "model_details", "args", "checks"}


def _now() -> float:
    return time.time()


def _row(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    for k in JSON_COLUMNS & out.keys():
        out[k] = json.loads(out[k]) if out[k] else {}
    return out


def _required(row: sqlite3.Row | None, what: str) -> dict:
    out = _row(row)
    if out is None:
        raise KeyError(f"{what} not found")
    return out


def _rows(rows: list[sqlite3.Row]) -> list[dict]:
    return [r for r in (_row(x) for x in rows) if r is not None]


def _rowid(cur: sqlite3.Cursor) -> int:
    if cur.lastrowid is None:
        raise RuntimeError("INSERT did not return a row id")
    return cur.lastrowid


class Store:
    def __init__(self, path: Path | str):
        self.path = str(path)
        # Numbered migrations with a verified pre-migration backup (M2.1). Nothing else writes before this succeeds.
        self.migration = migrations.migrate(self.path)
        self.paid_terms: Callable[[], PaidTerms | None] = lambda: None  # set by the server: its present configuration
        self._claimed: dict[int, Lease] = {}
        self._claimed_lock = threading.Lock()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        snap = _SNAPSHOT.get()
        if snap is not None and snap[0] is self:  # inside `snapshot()`: every read sees the same database version
            yield snap[1]
            return
        c = migrations.connect(self.path)  # a writer of the current schema: passes the writer barrier
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        try:
            yield c
        finally:
            c.close()

    @contextmanager
    def snapshot(self) -> Iterator[None]:
        """Read-only consistency: every read made through this Store inside the block comes from one transaction."""
        if _SNAPSHOT.get() is not None:
            yield
            return
        with self._conn() as c:
            c.execute("BEGIN")
            c.execute("SELECT 1 FROM workflows LIMIT 1").fetchall()  # start the read transaction now
            token = _SNAPSHOT.set((self, c))
            try:
                yield
            finally:
                _SNAPSHOT.reset(token)
                c.execute("ROLLBACK")

    @contextmanager
    def tx(self, wf_id: int | None = None) -> Iterator[sqlite3.Connection]:
        """A write transaction. With a lease bound to this thread, the lease is checked inside the transaction (owner,
        generation, state and expiry) and, when `wf_id` is given, the write must concern the bound workflow."""
        if _SNAPSHOT.get() is not None:
            raise RuntimeError("writes are not allowed inside Store.snapshot()")
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                lease = _BOUND_LEASE.get()
                if lease is not None:
                    if wf_id is not None:
                        self.check_scope(wf_id)
                    self._check_lease(c, lease)
                yield c
                c.execute("COMMIT")
            except BaseException as e:
                c.execute("ROLLBACK")
                if isinstance(e, sqlite3.DatabaseError) and migrations.MAINTENANCE_MESSAGE in str(e):
                    raise migrations.MaintenanceInProgress(str(e)) from e
                raise

    # ---------------------------------------------------------------- ownership (M2.2)
    @staticmethod
    def check_scope(wf_id: int) -> None:
        lease = bound_lease()
        if lease is not None and wf_id != lease.workflow_id:
            raise LeaseLost(f"this worker holds workflow {lease.workflow_id}, not workflow {wf_id}")

    @staticmethod
    def _check_lease(c: sqlite3.Connection, lease: Lease, now: float | None = None) -> None:
        """The single ownership predicate: the bound workflow is RUNNING under this owner and generation, and the lease
        has not expired (an expired lease is lost even before a sweeper re-queues the workflow)."""
        row = c.execute("SELECT state, lease_owner, lease_generation, lease_expires_at, "
                        "(SELECT value FROM sf_meta WHERE key='restore_epoch') AS epoch FROM workflows WHERE id = ?",
                        (lease.workflow_id,)).fetchone()
        now = _now() if now is None else now
        expired = row is not None and row["lease_expires_at"] is not None and row["lease_expires_at"] < now
        if row is None or expired or row["epoch"] != lease.epoch or (row["state"], row["lease_owner"], row["lease_generation"]) != (
                WF.RUNNING, lease.owner, lease.generation):
            raise LeaseLost(f"workflow {lease.workflow_id}: lease {lease.owner}#{lease.generation} is no longer "
                            f"current" + (f" (state {row['state']}, owner {row['lease_owner']}#"
                                          f"{row['lease_generation']}{', expired' if expired else ''})" if row else ""))

    @staticmethod
    def _scope(c: sqlite3.Connection, table: str, row_id: int) -> None:
        """With a lease bound, a write addressed by row id must concern the bound workflow."""
        lease = _BOUND_LEASE.get()
        if lease is None:
            return
        row = c.execute(f"SELECT workflow_id FROM {table} WHERE id = ?", (row_id,)).fetchone()
        if row is None or row[0] != lease.workflow_id:
            raise LeaseLost(f"{table} row {row_id} does not belong to workflow {lease.workflow_id}")

    @contextmanager
    def bound(self, lease: Lease | None) -> Iterator[None]:
        """Fence every write made by this thread (or task) with `lease` while the block runs."""
        token = _BOUND_LEASE.set(lease)
        try:
            yield
        finally:
            _BOUND_LEASE.reset(token)

    def lease_of(self, wf_id: int) -> Lease | None:
        with self._conn() as c:
            row = c.execute("SELECT state, lease_owner, lease_generation, (SELECT value FROM sf_meta WHERE "
                            "key='restore_epoch') AS epoch FROM workflows WHERE id = ?",
                            (wf_id,)).fetchone()
        if row is None or row["state"] != WF.RUNNING or not row["lease_owner"]:
            return None
        return Lease(wf_id, row["lease_owner"], row["lease_generation"], row["epoch"])

    def lease_current(self, lease: Lease) -> bool:
        with self._conn() as c:
            try:
                self._check_lease(c, lease)
            except LeaseLost:
                return False
        return True

    def renew(self, lease: Lease, ttl: float = LEASE_TTL_SECONDS) -> bool:
        """Extend the lease. False if it is no longer this owner's (it must then stop without writing)."""
        try:
            with self.tx(lease.workflow_id) as c:
                ts = _now()  # after BEGIN IMMEDIATE, including any wait for the writer
                self._check_lease(c, lease, ts)
                c.execute("UPDATE workflows SET heartbeat_at = ?, lease_expires_at = ? WHERE id = ?",
                          (ts, ts + ttl, lease.workflow_id))
        except LeaseLost:
            return False
        return True

    # ---------------------------------------------------------------- effect intents (M2.2)
    def begin_effect(self, wf_id: int, kind: str, detail: dict) -> int:
        """Persist the intent of a side effect (Git, request) before performing it."""
        lease = _BOUND_LEASE.get()
        with self.tx(wf_id) as c:
            return _rowid(c.execute("INSERT INTO effects(workflow_id, kind, lease_generation, status, detail,"
                                    " created_at) VALUES (?,?,?,?,?,?)",
                                    (wf_id, kind, lease.generation if lease else 0, "intent", json.dumps(detail),
                                     _now())))

    def finish_effect(self, effect_id: int, status: str, outcome: str, *, data: dict | None = None) -> None:
        """Close an effect intent. `data` (workflow data keys, such as the branch tip the effect produced) is written
        in the same transaction, so no crash can separate the effect's outcome from what it implies."""
        with self.tx() as c:
            self._scope(c, "effects", effect_id)
            c.execute("UPDATE effects SET status = ?, outcome = ?, finished_at = ? WHERE id = ? AND status = 'intent'",
                      (status, outcome, _now(), effect_id))
            if data:
                wf_id = c.execute("SELECT workflow_id FROM effects WHERE id = ?", (effect_id,)).fetchone()[0]
                row = c.execute("SELECT data FROM workflows WHERE id = ?", (wf_id,)).fetchone()
                c.execute("UPDATE workflows SET data = ?, updated_at = ? WHERE id = ?",
                          (json.dumps({**json.loads(row[0] or "{}"), **data}), _now(), wf_id))

    def open_effects(self, wf_id: int) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM effects WHERE workflow_id = ? AND status = 'intent' ORDER BY id",
                             (wf_id,)).fetchall()
        out = _rows(rows)
        for r in out:
            r["detail"] = json.loads(r["detail"]) if isinstance(r["detail"], str) else r["detail"]
        return out

    # ---------------------------------------------------------------- issues / workflows
    def create_workflow(self, title: str, body: str, repo: str, *, source: str = "manual",
                        options: dict | None = None, budget: dict | None = None,
                        steps: list[tuple[str, str]] | None = None, data: dict | None = None,
                        note: tuple[str, dict] | None = None) -> int:
        """Create the issue, the queued workflow, its first steps, its data and its policy record atomically: a queued
        workflow is never visible without a runnable first step (review C2)."""
        ts = _now()
        if bound_lease() is not None:
            raise LeaseLost("a leased worker cannot modify the global queue")
        with self.tx() as c:
            issue_id = _rowid(c.execute(
                "INSERT INTO issues(title, body, source, created_at) VALUES (?,?,?,?)",
                (title, body, source, ts)))
            wf_id = _rowid(c.execute(
                "INSERT INTO workflows(issue_id, repo, state, options, budget, usage, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (issue_id, repo, WF.QUEUED, json.dumps(options or {}), json.dumps(budget or {}),
                 json.dumps({"candidate_evals": 0, "test_runs": 0, "llm_tokens": 0, "cost_usd": 0.0}),
                 ts, ts)))
            if data:
                c.execute("UPDATE workflows SET data = ? WHERE id = ?", (json.dumps(data), wf_id))
            self._add_steps(c, wf_id, steps or [])
            self._event(c, wf_id, "info", None, "intake", f"Issue #{issue_id} received from {source}: {title}")
            if note:
                self._event(c, wf_id, "info", None, "orchestrator", note[0], note[1])
        return wf_id

    def get_workflow(self, wf_id: int) -> dict | None:
        with self._conn() as c:
            row = c.execute(
                "SELECT w.*, i.title AS issue_title, i.body AS issue_body, i.source AS issue_source"
                " FROM workflows w JOIN issues i ON i.id = w.issue_id WHERE w.id = ?", (wf_id,)).fetchone()
        return _row(row)

    def workflow(self, wf_id: int) -> dict:
        """The workflow, or KeyError: control-plane code must not continue on a missing workflow."""
        wf = self.get_workflow(wf_id)
        if wf is None:
            raise KeyError(f"workflow {wf_id} not found")
        return wf

    def list_workflows(self, limit: int = 200) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT w.*, i.title AS issue_title, i.source AS issue_source,"
                " (SELECT COALESCE(SUM(attempts),0) FROM steps s WHERE s.workflow_id = w.id) AS total_attempts"
                " FROM workflows w JOIN issues i ON i.id = w.issue_id ORDER BY w.id DESC LIMIT ?",
                (limit,)).fetchall()
        return _rows(rows)

    def update_workflow(self, wf_id: int, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = _now()
        if isinstance(fields.get("error"), str):
            fields["error"] = redact(fields["error"])
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = [json.dumps(v) if k in JSON_COLUMNS else v for k, v in fields.items()]
        with self.tx(wf_id) as c:
            c.execute(f"UPDATE workflows SET {cols} WHERE id = ?", (*vals, wf_id))

    def merge_data(self, wf_id: int, key: str, value: Any) -> None:
        with self.tx(wf_id) as c:
            row = c.execute("SELECT data FROM workflows WHERE id = ?", (wf_id,)).fetchone()
            data = json.loads(row["data"])
            data[key] = value
            c.execute("UPDATE workflows SET data = ?, updated_at = ? WHERE id = ?",
                      (json.dumps(data), _now(), wf_id))

    def add_usage(self, wf_id: int, **deltas: float) -> dict:
        with self.tx(wf_id) as c:
            row = c.execute("SELECT usage FROM workflows WHERE id = ?", (wf_id,)).fetchone()
            usage = json.loads(row["usage"])
            for k, v in deltas.items():
                usage[k] = usage.get(k, 0) + v
            c.execute("UPDATE workflows SET usage = ? WHERE id = ?", (json.dumps(usage), wf_id))
        return usage

    def transition(self, wf_id: int, new_state: str, *, actor: str = "orchestrator",
                   reason: str = "", **fields: Any) -> str:
        """Validated state change. Returns the previous state."""
        with self.tx(wf_id) as c:
            return self._transition(c, wf_id, new_state, actor, reason, fields)

    def _transition(self, c: sqlite3.Connection, wf_id: int, new_state: str, actor: str, reason: str,
                    fields: dict[str, Any]) -> str:
        row = c.execute("SELECT state FROM workflows WHERE id = ?", (wf_id,)).fetchone()
        if row is None:
            raise KeyError(f"workflow {wf_id} not found")
        old = row["state"]
        check_transition(old, new_state)
        ts = _now()
        if old == WF.RUNNING and new_state != WF.RUNNING:
            self._hold_reservations(c, wf_id, f"still open when the workflow left running ({new_state})")
        fields = {**fields, "state": new_state, "updated_at": ts}
        if isinstance(fields.get("error"), str):
            fields["error"] = redact(fields["error"])
        if new_state == WF.RUNNING:
            fields.setdefault("started_at", ts)
            fields.setdefault("finished_at", None)
        elif old in (WF.RUNNING, WF.QUEUED):
            # finished_at = when automation stopped; human decision time lives in `approvals`.
            fields.setdefault("finished_at", ts)
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = [json.dumps(v) if k in JSON_COLUMNS else v for k, v in fields.items()]
        c.execute(f"UPDATE workflows SET {cols} WHERE id = ?", (*vals, wf_id))
        msg = f"State {old} -> {new_state}" + (f": {reason}" if reason else "")
        self._event(c, wf_id, "info", None, actor, msg, {"from": old, "to": new_state})
        return old

    def await_decision(self, wf_id: int, artifact: dict, content: str, reason: str) -> int:
        """Freeze the artifact and hand the workflow to a human, atomically (M2.4). Returns the decision version.

        The gated content (diff or draft) is kept as evidence, so the decision and later exports never need the
        worktree or a provider to show what was reviewed."""
        with self.tx(wf_id) as c:
            row = c.execute("SELECT data, decision_version, cancel_requested FROM workflows WHERE id = ?",
                            (wf_id,)).fetchone()
            if row["cancel_requested"]:  # requested after the worker's last check: honour it, freeze nothing
                self._finish_cancel_in(c, wf_id, "orchestrator")
                return 0
            version = row["decision_version"] + 1
            ref = _rowid(c.execute("INSERT INTO evidence(workflow_id, step, kind, title, content, data, created_at)"
                                   " VALUES (?,?,?,?,?,?,?)",
                                   (wf_id, "approval", "artifact", f"Artifact for decision v{version} "
                                    f"({artifact['sha256'][:12]})", content, json.dumps(artifact), _now())))
            frozen = {**artifact, "evidence_id": ref, "decision_version": version}
            data = {**json.loads(row["data"] or "{}"), "artifact": frozen}
            c.execute("UPDATE steps SET status = ?, started_at = ? WHERE workflow_id = ? AND name = 'approval'",
                      (STEP.WAITING, _now(), wf_id))
            self._transition(c, wf_id, WF.AWAITING_APPROVAL, "orchestrator", reason,
                             {"current_step": "approval", "lease_owner": None, "lease_expires_at": None,
                              "data": data, "decision_version": version})
            self._event(c, wf_id, "info", "approval", "orchestrator",
                        f"Artifact frozen for review: {artifact['sha256']}", {"artifact": frozen})
        return version

    def materialize_artifact(self, wf_id: int, artifact: dict, content: str, reason: str) -> int:
        """Freeze the proposal of a workflow that reached its gate before M2 (no artifact yet), keeping it awaiting
        a decision. Returns the new decision version (review H9)."""
        with self.tx(wf_id) as c:
            row = c.execute("SELECT state, data, decision_version FROM workflows WHERE id = ?", (wf_id,)).fetchone()
            if row["state"] != WF.AWAITING_APPROVAL:
                raise IllegalTransition(f"workflow {wf_id} is {row['state']}, not awaiting approval")
            data = json.loads(row["data"] or "{}")
            if data.get("artifact"):
                return row["decision_version"]  # someone else materialized it first
            version = row["decision_version"] + 1
            ref = _rowid(c.execute("INSERT INTO evidence(workflow_id, step, kind, title, content, data, created_at)"
                                   " VALUES (?,?,?,?,?,?,?)",
                                   (wf_id, "approval", "artifact", f"Artifact for decision v{version} "
                                    f"({artifact['sha256'][:12]}, frozen at decision)", content, json.dumps(artifact),
                                    _now())))
            data["artifact"] = {**artifact, "evidence_id": ref, "decision_version": version}
            c.execute("UPDATE workflows SET data = ?, decision_version = ?, updated_at = ? WHERE id = ?",
                      (json.dumps(data), version, _now(), wf_id))
            self._event(c, wf_id, "warning", "approval", "orchestrator", reason, {"artifact": data["artifact"]})
            return version

    def decide(self, wf_id: int, decision: str, actor: str, comment: str, *, version: int, artifact: dict,
               inspection: list[str]) -> None:
        """Record one human decision on one frozen artifact, atomically (M2.4).

        State, decision version, approvals row, approval step and event are written in one transaction, so of
        concurrent decisions from the CLI and the API exactly one wins and none is left half-recorded. Inside the
        transaction the stored proposal is compared again with what was inspected: the artifact itself, and for an
        approval the effective policy and the preserved content (review H9)."""
        from . import artifact as artifact_mod
        new_state = WF.APPROVED if decision == "approved" else WF.REJECTED
        with self.tx(wf_id) as c:
            row = c.execute("SELECT * FROM workflows WHERE id = ?",
                            (wf_id,)).fetchone()
            if row is None:
                raise KeyError(f"workflow {wf_id} not found")
            if row["state"] != WF.AWAITING_APPROVAL:
                raise IllegalTransition(f"workflow {wf_id} is {row['state']}, not awaiting approval")
            if row["decision_version"] != version:
                raise StaleDecision(f"workflow {wf_id} changed while the decision was being made (decision version "
                                    f"{row['decision_version']}, expected {version}); review it again")
            stored = json.loads(row["data"] or "{}").get("artifact") or {}
            if stored.get("sha256") != artifact.get("sha256"):
                raise StaleDecision(f"workflow {wf_id}: the stored proposal is no longer the inspected one")
            if decision == "approved":
                wf_now = _required(row, "workflow")
                if (stored != {k: v for k, v in artifact.items() if k != "bound"}
                        or stored.get("workflow_id") != wf_id or stored.get("kind") != wf_now["kind"]
                        or stored.get("decision_version") != version or artifact_mod.digest(stored) != stored.get("sha256")):
                    raise StaleDecision("the stored artifact changed during approval")
                if wf_now["kind"] == "support":
                    if artifact_mod.draft_digest(wf_now) != stored.get("draft_sha256"):
                        raise StaleDecision("the drafted answer changed during approval")
                elif any(wf_now.get(k) != stored.get(k) for k in ("branch", "base_commit", "repo")):
                    raise StaleDecision("the reviewed branch or base changed during approval")
                if artifact.get("policy_sha256") != artifact_mod.policy_sha256(wf_now):
                    raise StaleDecision(f"workflow {wf_id}: the effective policy changed after the artifact was frozen")
                evidence = _rows(c.execute("SELECT * FROM evidence WHERE workflow_id = ? AND "
                                           "(id = ? OR 'evidence:' || id = ?)",
                                           (wf_id, stored.get("evidence_id"), stored.get("gate_ref"))).fetchall())
                _, problems = artifact_mod.gate_evidence(wf_now, stored, evidence)
                if problems:
                    raise StaleDecision(problems[0])
                content, _ = artifact_mod.preserved_content(stored, evidence)
                if content is None:
                    raise StaleDecision(f"workflow {wf_id}: the preserved reviewed content is missing or changed")
            self._transition(c, wf_id, new_state, f"human:{actor}", comment or decision,
                             {"decision_version": version + 1})
            # the frozen record exactly as digested; what the decision-time inspection found is kept beside it
            c.execute("INSERT INTO approvals(workflow_id, decision, actor, comment, ts, artifact, inspection, step,"
                      " from_state, gate_ref, decision_version) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (wf_id, decision, actor, comment, _now(), json.dumps(artifact), json.dumps(inspection),
                       "approval", row["state"], artifact.get("gate_ref"), version))
            output = {"decision": decision, "actor": actor, "comment": comment, "artifact": artifact.get("sha256")}
            c.execute("UPDATE steps SET status = ?, finished_at = ?, output = ? WHERE workflow_id = ? AND name ="
                      " 'approval'", (STEP.SUCCEEDED, _now(), json.dumps(output), wf_id))
            if c.execute("SELECT changes()").fetchone()[0] != 1:
                raise IllegalTransition(f"workflow {wf_id} has no approval step")

    def claim_next(self, owner: str) -> int | None:
        """Atomically move the oldest queued workflow to running and lease it to `owner` (v1 API). The lease is kept
        for this Store's caller, so `Orchestrator.run_workflow(wf_id)` runs under it without any takeover."""
        lease = self.claim_next_lease(owner)
        if lease is None:
            return None
        with self._claimed_lock:
            self._claimed[lease.workflow_id] = lease
        return lease.workflow_id

    def claimed(self, wf_id: int) -> Lease | None:
        """The lease this Store's caller obtained through `claim_next`, if it is still the current one."""
        with self._claimed_lock:
            lease = self._claimed.pop(wf_id, None)
        return lease if lease is not None and self.lease_current(lease) else None

    def claim_next_lease(self, owner: str, ttl: float = LEASE_TTL_SECONDS) -> Lease | None:
        """Claim the oldest queued workflow with a new lease generation (fencing token)."""
        if bound_lease() is not None:
            raise LeaseLost("a leased worker cannot modify the global queue")
        with self.tx() as c:
            row = c.execute("SELECT id, lease_generation FROM workflows WHERE state = ? AND cancel_requested = 0"
                            " ORDER BY id LIMIT 1", (WF.QUEUED,)).fetchone()
            if row is None:
                return None
            ts, generation = _now(), row["lease_generation"] + 1
            c.execute("UPDATE workflows SET state = ?, lease_owner = ?, lease_generation = ?, heartbeat_at = ?,"
                      " lease_expires_at = ?, updated_at = ?, started_at = COALESCE(started_at, ?), finished_at = NULL"
                      " WHERE id = ?", (WF.RUNNING, owner, generation, ts, ts + ttl, ts, ts, row["id"]))
            self._event(c, row["id"], "info", None, "orchestrator",
                        f"State queued -> running: claimed by {owner} (lease generation {generation})",
                        {"from": WF.QUEUED, "to": WF.RUNNING, "lease_generation": generation})
            epoch = c.execute("SELECT value FROM sf_meta WHERE key = 'restore_epoch'").fetchone()
            return Lease(row["id"], owner, generation, epoch[0] if epoch else None)

    def heartbeat(self, wf_id: int) -> None:
        """Legacy unfenced heartbeat; leased workers renew through `renew`."""
        lease = _BOUND_LEASE.get()
        if lease is not None and lease.workflow_id == wf_id:
            if not self.renew(lease):
                raise LeaseLost(f"workflow {wf_id}: lease {lease.owner}#{lease.generation} is no longer current")
            return
        with self.tx(wf_id) as c:
            c.execute("UPDATE workflows SET heartbeat_at = ? WHERE id = ?", (_now(), wf_id))

    def request_cancel(self, wf_id: int) -> None:
        with self.tx(wf_id) as c:
            c.execute("UPDATE workflows SET cancel_requested = 1, updated_at = ? WHERE id = ?", (_now(), wf_id))

    def cancel_requested(self, wf_id: int) -> bool:
        with self._conn() as c:
            row = c.execute("SELECT cancel_requested FROM workflows WHERE id = ?", (wf_id,)).fetchone()
        return bool(row and row["cancel_requested"])

    def recover_stale(self, stale_seconds: float = 60.0) -> list[int]:
        """Re-queue running workflows whose lease expired or whose worker stopped heart-beating (crash recovery).

        The old owner is fenced out (owner cleared; the next claim gets a new generation). Its outstanding model
        reservations become `uncertain` (their spend is kept) and its open effect intents are reconciled by the next
        owner before any step runs."""
        now = _now()
        cutoff = now - stale_seconds
        recovered = []
        if bound_lease() is not None:
            raise LeaseLost("a leased worker cannot modify the global queue")
        with self.tx() as c:
            # a lease with an explicit expiry is judged by it alone; the heartbeat age only for rows a v1 worker claimed
            rows = c.execute("SELECT id, lease_owner, lease_generation, cancel_requested FROM workflows WHERE state = ?"
                             " AND ((lease_expires_at IS NOT NULL AND lease_expires_at < ?) OR (lease_expires_at IS"
                             " NULL AND (heartbeat_at IS NULL OR heartbeat_at < ?)))"
                             " OR (state = ? AND cancel_requested = 1)",
                             (WF.RUNNING, now, cutoff, WF.QUEUED)).fetchall()
            for r in rows:
                self._recover_in(c, r["id"], f"{r['lease_owner']}#{r['lease_generation']}", bool(r["cancel_requested"]),
                                 "worker lease expired")
                recovered.append(r["id"])
        return recovered

    def _recover_in(self, c: sqlite3.Connection, wf_id: int, previous: str, cancel: bool, why: str) -> str:
        """Fence out the previous owner: interrupted attempts and running steps are closed, in-flight calls are held,
        and the workflow is re-queued, or cancelled when a cancellation was requested before the crash."""
        ts = _now()
        held = self._hold_reservations(c, wf_id, "owner lost its lease during the call")
        c.execute("UPDATE attempts SET status = 'interrupted', error = ?, finished_at = ? WHERE workflow_id = ? AND"
                  " finished_at IS NULL", (why, ts, wf_id))
        c.execute("UPDATE steps SET status = ?, error = ? WHERE workflow_id = ? AND status = ?",
                  (STEP.PENDING, f"interrupted: {why}", wf_id, STEP.RUNNING))
        note = f"; {held} in-flight model call(s) kept as uncertain spend" if held else ""
        if cancel:  # requested before the owner died: honour it instead of re-queuing work nobody can claim
            self._event(c, wf_id, "warning", None, "orchestrator",
                        f"Recovered workflow from {previous}; its pending cancellation is completed{note}",
                        {"uncertain_calls": held})
            self._finish_cancel_in(c, wf_id, "orchestrator")
            return WF.CANCELLED
        c.execute("UPDATE workflows SET state = ?, lease_owner = NULL, lease_expires_at = NULL, current_step = NULL,"
                  " updated_at = ? WHERE id = ?", (WF.QUEUED, ts, wf_id))
        self._event(c, wf_id, "warning", None, "orchestrator", f"Recovered stale workflow from {previous}; re-queued"
                    + note, {"from": WF.RUNNING, "to": WF.QUEUED, "uncertain_calls": held})
        return WF.QUEUED

    @staticmethod
    def _hold_reservations(c: sqlite3.Connection, wf_id: int, note: str) -> int:
        return hold_in(c, wf_id, note, None)

    def recover(self, wf_id: int, actor: str, *, force: bool = False) -> str:
        """Explicit recovery of one RUNNING workflow (operator action). Without `force` only an expired lease is taken
        away; with it, a live owner is fenced out as well. Returns the resulting state."""
        with self.tx(wf_id) as c:
            row = c.execute("SELECT state, lease_owner, lease_generation, lease_expires_at, cancel_requested FROM"
                            " workflows WHERE id = ?", (wf_id,)).fetchone()
            if row is None:
                raise KeyError(f"workflow {wf_id} not found")
            if row["state"] != WF.RUNNING:
                return row["state"]
            live = row["lease_expires_at"] is not None and row["lease_expires_at"] >= _now()
            if live and not force:
                raise IllegalTransition(f"workflow {wf_id} is owned by {row['lease_owner']}#{row['lease_generation']} "
                                        "until its lease expires; recover it with force to fence that owner out")
            self._event(c, wf_id, "warning", None, actor, f"Recovery requested by {actor}"
                        + (" (forced: the live owner is fenced out)" if live else ""))
            return self._recover_in(c, wf_id, f"{row['lease_owner']}#{row['lease_generation']}",
                                    bool(row["cancel_requested"]), f"recovered by {actor}")

    def cancel(self, wf_id: int, actor: str) -> str:
        """Request cancellation and, if no worker runs the workflow, finish it: one transaction (M2.2)."""
        with self.tx(wf_id) as c:
            row = c.execute("SELECT state FROM workflows WHERE id = ?", (wf_id,)).fetchone()
            if row is None:
                raise KeyError(f"workflow {wf_id} not found")
            if row["state"] in (WF.APPROVED, WF.REJECTED, WF.CANCELLED):
                raise IllegalTransition(f"workflow {wf_id} is already {row['state']}")
            c.execute("UPDATE workflows SET cancel_requested = 1, updated_at = ? WHERE id = ?", (_now(), wf_id))
            self._event(c, wf_id, "info", None, actor, f"Cancellation requested by {actor.removeprefix('human:')}")
            if row["state"] == WF.RUNNING:
                return WF.RUNNING  # the owning worker observes the flag at its next check
            self._finish_cancel_in(c, wf_id, actor)
        return WF.CANCELLED

    def finish_cancel(self, wf_id: int, actor: str = "orchestrator") -> None:
        """The running worker honours a cancellation request: iteration, steps and state in one transaction."""
        with self.tx(wf_id) as c:
            self._finish_cancel_in(c, wf_id, actor)

    def _finish_cancel_in(self, c: sqlite3.Connection, wf_id: int, actor: str) -> None:
        ts = _now()
        c.execute("UPDATE attempts SET status = 'cancelled', finished_at = ? WHERE workflow_id = ? "
                  "AND finished_at IS NULL", (ts, wf_id))
        c.execute(f"UPDATE iterations SET status = ?, decision = ?, decision_reason = ?, finished_at = ? WHERE"
                  f" workflow_id = ? AND status IN ({','.join('?' * len(ITERATION_OPEN))})",
                  (IT.CANCELLED, IT.CANCELLED, "cancelled by request", ts, wf_id, *sorted(ITERATION_OPEN)))
        c.execute("UPDATE steps SET status = ?, finished_at = ? WHERE workflow_id = ? AND status IN (?,?,?)",
                  (STEP.CANCELLED, ts, wf_id, STEP.PENDING, STEP.RUNNING, STEP.WAITING))
        self._transition(c, wf_id, WF.CANCELLED, actor, "cancelled by request",
                         {"lease_owner": None, "lease_expires_at": None})

    def requeue_for_retry(self, wf_id: int, actor: str, *, expected_budget: dict, budget: dict, loop_steps: set[str],
                          loop_restart: bool, message: str, record: dict) -> None:
        """A human retry as one transaction, guarded by state and by the budget the delta was computed from."""
        with self.tx(wf_id) as c:
            row = c.execute("SELECT state, budget FROM workflows WHERE id = ?", (wf_id,)).fetchone()
            if row is None:
                raise KeyError(f"workflow {wf_id} not found")
            if row["state"] not in (WF.FAILED, WF.BLOCKED):
                raise IllegalTransition(f"only failed or blocked workflows can be retried (state: {row['state']})")
            if json.loads(row["budget"]) != expected_budget:
                raise IllegalTransition(f"workflow {wf_id} changed while the retry was prepared; try again")
            for s in c.execute("SELECT id, name, status FROM steps WHERE workflow_id = ?", (wf_id,)).fetchall():
                if loop_restart and s["name"] in loop_steps:
                    c.execute("UPDATE steps SET status = ?, attempts = 0, error = NULL WHERE id = ?",
                              (STEP.PENDING, s["id"]))
                elif not loop_restart and s["status"] in (STEP.FAILED, STEP.BLOCKED):
                    c.execute("UPDATE steps SET status = ?, error = NULL WHERE id = ?", (STEP.PENDING, s["id"]))
            c.execute("UPDATE workflows SET error = NULL, cancel_requested = 0, budget = ?, updated_at = ? WHERE id = ?",
                      (json.dumps(budget), _now(), wf_id))
            self._event(c, wf_id, "info", None, actor, message, record)
            self._transition(c, wf_id, WF.QUEUED, actor, "manual retry", {})

    def counts_by_state(self) -> dict[str, int]:
        with self._conn() as c:
            rows = c.execute("SELECT state, COUNT(*) AS n FROM workflows GROUP BY state").fetchall()
        return {r["state"]: r["n"] for r in rows}

    # ---------------------------------------------------------------- steps / attempts
    def add_steps(self, wf_id: int, steps: list[tuple[str, str]]) -> None:
        with self.tx(wf_id) as c:
            self._add_steps(c, wf_id, steps)

    @staticmethod
    def _add_steps(c: sqlite3.Connection, wf_id: int, steps: list[tuple[str, str]]) -> None:
        existing = {r[0] for r in c.execute("SELECT name FROM steps WHERE workflow_id = ?", (wf_id,))}
        seq = c.execute("SELECT COALESCE(MAX(seq), -1) FROM steps WHERE workflow_id = ?", (wf_id,)).fetchone()[0]
        for name, role in steps:
            if name in existing:
                continue
            seq += 1
            c.execute("INSERT INTO steps(workflow_id, seq, name, role, status) VALUES (?,?,?,?,?)",
                      (wf_id, seq, name, role, STEP.PENDING))

    def start_step(self, wf_id: int, step_id: int, name: str, message: str) -> None:
        with self.tx(wf_id) as c:
            self._scope(c, "steps", step_id)
            c.execute("UPDATE steps SET status = ?, started_at = ?, error = NULL WHERE id = ?",
                      (STEP.RUNNING, _now(), step_id))
            c.execute("UPDATE workflows SET current_step = ?, updated_at = ? WHERE id = ?", (name, _now(), wf_id))
            self._event(c, wf_id, "info", name, "orchestrator", message)

    def finish_step(self, wf_id: int, step_id: int, attempt_id: int | None, outcome: StepOutcome) -> None:
        """Commit one logical step transition atomically (review C2): the attempt's result, the step's status and
        output, the workflow data derived from it, the iteration's result, the next steps (pipeline expansion, loop
        re-arm) or the workflow's terminal transition, and the audit event. Nothing a later step depends on can be
        committed without the rest."""
        o = outcome
        with self.tx(wf_id) as c:
            self._scope(c, "steps", step_id)
            name = c.execute("SELECT name FROM steps WHERE id = ?", (step_id,)).fetchone()[0]
            ts = _now()
            if attempt_id is not None:
                self._scope(c, "attempts", attempt_id)
                c.execute("UPDATE attempts SET status = ?, error = ?, detail = ?, finished_at = ? WHERE id = ?",
                          (o.attempt_status, redact(o.error) if o.error else None,
                           json.dumps(redact_obj(o.attempt_detail or {})), ts, attempt_id))
            c.execute("UPDATE steps SET status = ?, error = ?, finished_at = ?" + (", output = ?" if o.output is not None
                                                                                  else "") + " WHERE id = ?",
                      (o.step_status, redact(o.error) if o.error else None, ts,
                       *((json.dumps(o.output),) if o.output is not None else ()), step_id))
            data_updates = dict(o.data)
            if o.output is not None and o.step_status == STEP.SUCCEEDED:
                data_updates[name] = o.output
            if data_updates or o.workflow:
                row = c.execute("SELECT data FROM workflows WHERE id = ?", (wf_id,)).fetchone()
                fields = {**o.workflow, "data": {**json.loads(row[0] or "{}"), **data_updates}, "updated_at": ts}
                cols = ", ".join(f"{k} = ?" for k in fields)
                c.execute(f"UPDATE workflows SET {cols} WHERE id = ?",
                          (*[json.dumps(v) if k in JSON_COLUMNS else v for k, v in fields.items()], wf_id))
            if o.iteration is not None:
                n, status, fields = o.iteration
                self._update_iteration(c, wf_id, n, status, dict(fields))
            if o.close_open_iteration is not None:  # no-op when the step's own decision already closed it
                self._close_open_iteration(c, wf_id, *o.close_open_iteration)
            if o.add_steps:
                self._add_steps(c, wf_id, list(o.add_steps))
            if o.rearm:
                marks = ",".join("?" * len(o.rearm))
                c.execute(f"UPDATE steps SET status = ?, attempts = 0, error = NULL, started_at = NULL, finished_at ="
                          f" NULL WHERE workflow_id = ? AND name IN ({marks})", (STEP.PENDING, wf_id, *o.rearm))
            for level, message in o.events:
                self._event(c, wf_id, level, name, "orchestrator", message)
            if o.cancel:
                self._finish_cancel_in(c, wf_id, "orchestrator")
            elif o.wf_state is not None:
                self._transition(c, wf_id, o.wf_state, "orchestrator", o.reason,
                                 {"error": o.error, "lease_owner": None})

    def release(self, wf_id: int, reason: str) -> str:
        """Serialize a worker handoff with the final cancellation check."""
        with self.tx(wf_id) as c:
            if c.execute("SELECT cancel_requested FROM workflows WHERE id = ?", (wf_id,)).fetchone()[0]:
                self._finish_cancel_in(c, wf_id, "orchestrator")
                return WF.CANCELLED
            self._transition(c, wf_id, WF.QUEUED, "orchestrator", reason,
                             {"lease_owner": None, "lease_expires_at": None, "current_step": None})
            return WF.QUEUED

    def reconcile_pipeline(self, wf_id: int, pipelines: dict[str, list[tuple[str, str]]], loop_steps: list[str]
                           ) -> list[str]:
        """Repair what an interruption between separate commits left inconsistent in rows written before the atomic
        step commands (legacy partial states, review C2). Returns what was repaired."""
        notes: list[str] = []
        with self.tx(wf_id) as c:
            wf = c.execute("SELECT kind, data FROM workflows WHERE id = ?", (wf_id,)).fetchone()
            steps = [dict(r) for r in c.execute("SELECT id, name, status, output FROM steps WHERE workflow_id = ?"
                                                " ORDER BY seq", (wf_id,))]
            data = json.loads(wf["data"] or "{}")
            names = {s["name"] for s in steps}
            done = {s["name"]: s for s in steps if s["status"] == STEP.SUCCEEDED}
            if "triage" in done:
                kind = wf["kind"] or json.loads(done["triage"]["output"] or "{}").get("kind")
                if kind in pipelines and not wf["kind"]:
                    c.execute("UPDATE workflows SET kind = ? WHERE id = ?", (kind, wf_id))
                    notes.append(f"kind {kind} restored from the triage output")
                missing = [s for s in pipelines.get(kind or "", [])[1:] if s[0] not in names]
                # a row that has its last step is whole: it was made when the pipeline was shorter
                if missing and pipelines[kind][-1][0] not in names:
                    self._add_steps(c, wf_id, missing)
                    notes.append("pipeline completed: " + ", ".join(n for n, _ in missing))
            lost = {n: json.loads(s["output"] or "{}") for n, s in done.items() if n not in data}
            if lost:
                data.update(lost)
                c.execute("UPDATE workflows SET data = ? WHERE id = ?", (json.dumps(data), wf_id))
                notes.append("workflow data restored from step outputs: " + ", ".join(sorted(lost)))
            loop = [s for s in steps if s["name"] in loop_steps]
            first_open = next((i for i, s in enumerate(loop) if s["status"] != STEP.SUCCEEDED), None)
            feedback = done.get("feedback")
            revised = feedback is not None and json.loads(feedback["output"] or "{}").get("decision") == "revise"
            if first_open is None:  # every loop step succeeded: only a revision that was never re-armed is wrong
                rearm = [s["name"] for s in loop] if revised else []
            else:  # after the first unfinished loop step, nothing may stay succeeded from the previous pass
                rearm = [s["name"] for s in loop[first_open + 1:] if s["status"] == STEP.SUCCEEDED]
            if rearm:
                marks = ",".join("?" * len(rearm))
                c.execute(f"UPDATE steps SET status = ?, attempts = 0, error = NULL, started_at = NULL, finished_at ="
                          f" NULL WHERE workflow_id = ? AND name IN ({marks})", (STEP.PENDING, wf_id, *rearm))
                notes.append("implementation loop re-armed: " + ", ".join(rearm))
            status = {s["name"]: s["status"] for s in steps}
            status.update({n: STEP.PENDING for n in rearm})
            it = c.execute("SELECT n, status FROM iterations WHERE workflow_id = ? ORDER BY n DESC LIMIT 1",
                           (wf_id,)).fetchone()
            if it is not None and it["status"] not in ITERATION_OPEN and it["status"] != IT.CANCELLED \
                    and status.get("review") == STEP.SUCCEEDED and status.get("feedback") == STEP.PENDING:
                # this pass's aggregation closed the iteration but its step never committed: decide it again
                c.execute("UPDATE iterations SET status = ?, decision = NULL, decision_reason = NULL, finished_at ="
                          " NULL WHERE workflow_id = ? AND n = ?", (IT.AGGREGATING, wf_id, it["n"]))
                notes.append(f"iteration {it['n']} re-opened for aggregation (its decision never committed)")
            if notes:
                self._event(c, wf_id, "warning", None, "orchestrator",
                            "Reconciled an interrupted pipeline: " + "; ".join(notes))
        return notes

    def get_steps(self, wf_id: int) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM steps WHERE workflow_id = ? ORDER BY seq", (wf_id,)).fetchall()
        return _rows(rows)

    def step(self, wf_id: int, name: str) -> dict:
        """The named step, or KeyError."""
        s = self.get_step(wf_id, name)
        if s is None:
            raise KeyError(f"step {name!r} of workflow {wf_id} not found")
        return s

    def get_step(self, wf_id: int, name: str) -> dict | None:
        with self._conn() as c:
            return _row(c.execute("SELECT * FROM steps WHERE workflow_id = ? AND name = ?",
                                  (wf_id, name)).fetchone())

    def update_step(self, step_id: int, **fields: Any) -> None:
        if isinstance(fields.get("error"), str):
            fields["error"] = redact(fields["error"])
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = [json.dumps(v) if k in JSON_COLUMNS else v for k, v in fields.items()]
        with self.tx() as c:
            self._scope(c, "steps", step_id)
            c.execute(f"UPDATE steps SET {cols} WHERE id = ?", (*vals, step_id))

    def start_attempt(self, wf_id: int, step_id: int, n: int, iteration: int | None = None) -> int:
        with self.tx(wf_id) as c:
            self._scope(c, "steps", step_id)
            c.execute("UPDATE steps SET attempts = ? WHERE id = ?", (n, step_id))
            return _rowid(c.execute("INSERT INTO attempts(step_id, workflow_id, n, status, started_at, iteration)"
                             " VALUES (?,?,?,?,?,?)", (step_id, wf_id, n, "running", _now(), iteration)))

    def finish_attempt(self, attempt_id: int, status: str, error: str | None = None,
                       detail: dict | None = None) -> None:
        with self.tx() as c:
            self._scope(c, "attempts", attempt_id)
            c.execute("UPDATE attempts SET status = ?, error = ?, detail = ?, finished_at = ? WHERE id = ?",
                      (status, redact(error) if error else error, json.dumps(redact_obj(detail or {})), _now(),
                       attempt_id))

    def retry_failures(self, step: dict) -> list[str]:
        """Only completed retryable failures consume the allowance. Rearm resets n to 1.
        A terminal attempt can only be followed by a new cycle after a human retry."""
        if not step["attempts"]:
            return []
        with self._conn() as c:
            # Pre-fix terminal attempts lack an exhausted marker. The previous finish
            # time remains on a manually retried step until its next terminal outcome.
            rows = c.execute("SELECT status, error, detail FROM attempts WHERE step_id = ? AND finished_at > ? "
                             "ORDER BY id DESC LIMIT ?", (step["id"], step["finished_at"] or 0,
                                                          step["attempts"])).fetchall()
        failures = []
        for row in rows:
            if row["status"] == "interrupted":
                continue
            detail = json.loads(row["detail"] or "{}")
            if row["status"] != "failed" or not detail.get("retryable") or detail.get("exhausted"):
                break
            failures.append(row["error"])
        return failures

    def get_attempts(self, wf_id: int) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT a.*, s.name AS step FROM attempts a JOIN steps s ON s.id = a.step_id"
                             " WHERE a.workflow_id = ? ORDER BY a.id", (wf_id,)).fetchall()
        return _rows(rows)

    # ---------------------------------------------------------------- implementation-loop iterations
    def open_iteration(self, wf_id: int) -> dict:
        """Return the open iteration, or start iteration n+1 in phase CODING."""
        with self.tx(wf_id) as c:
            row = c.execute("SELECT * FROM iterations WHERE workflow_id = ? ORDER BY n DESC LIMIT 1",
                            (wf_id,)).fetchone()
            if row is not None and row["status"] in ITERATION_OPEN:
                return _required(row, f"iteration of workflow {wf_id}")
            n = (row["n"] if row else 0) + 1
            c.execute("INSERT INTO iterations(workflow_id, n, status, started_at) VALUES (?,?,?,?)",
                      (wf_id, n, IT.CODING, _now()))
            self._event(c, wf_id, "info", "coding", "orchestrator", f"Iteration {n} started",
                        {"iteration": n})
            return _required(c.execute("SELECT * FROM iterations WHERE workflow_id = ? AND n = ?", (wf_id, n)).fetchone(),
                             f"iteration {n} of workflow {wf_id}")

    def current_iteration(self, wf_id: int) -> dict | None:
        with self._conn() as c:
            return _row(c.execute("SELECT * FROM iterations WHERE workflow_id = ? ORDER BY n DESC LIMIT 1",
                                  (wf_id,)).fetchone())

    def get_iterations(self, wf_id: int) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM iterations WHERE workflow_id = ? ORDER BY n", (wf_id,)).fetchall()
        return _rows(rows)

    def update_iteration(self, wf_id: int, n: int, *, status: str | None = None, **fields: Any) -> None:
        """Update an iteration; a status change is validated against ITERATION_TRANSITIONS."""
        with self.tx(wf_id) as c:
            self._update_iteration(c, wf_id, n, status, fields)

    def _update_iteration(self, c: sqlite3.Connection, wf_id: int, n: int, status: str | None,
                          fields: dict[str, Any]) -> None:
        row = c.execute("SELECT status FROM iterations WHERE workflow_id = ? AND n = ?", (wf_id, n)).fetchone()
        if row is None:
            raise KeyError(f"iteration {n} of workflow {wf_id} not found")
        if status is not None and status != row["status"]:
            check_iteration_transition(row["status"], status)
            fields["status"] = status
            if status not in ITERATION_OPEN:
                fields.setdefault("finished_at", _now())
            self._event(c, wf_id, "info", None, "orchestrator",
                        f"Iteration {n}: {row['status']} -> {status}", {"iteration": n, "to": status})
        if not fields:
            return
        cols = ", ".join(f'"{k}" = ?' for k in fields)
        vals = [json.dumps(v) if k in JSON_COLUMNS else v for k, v in fields.items()]
        c.execute(f"UPDATE iterations SET {cols} WHERE workflow_id = ? AND n = ?", (*vals, wf_id, n))

    def close_open_iteration(self, wf_id: int, status: str, reason: str) -> None:
        with self.tx(wf_id) as c:
            self._close_open_iteration(c, wf_id, status, reason)

    def _close_open_iteration(self, c: sqlite3.Connection, wf_id: int, status: str, reason: str) -> None:
        row = c.execute("SELECT n, status FROM iterations WHERE workflow_id = ? ORDER BY n DESC LIMIT 1",
                        (wf_id,)).fetchone()
        if row is None or row["status"] not in ITERATION_OPEN:
            return
        try:
            check_iteration_transition(row["status"], status)
        except IllegalTransition:
            status = IT.FAILED  # every open phase may fail
        self._update_iteration(c, wf_id, row["n"], status, {"decision": status, "decision_reason": reason})

    def add_review(self, wf_id: int, iteration: int, review: dict, *,
                   settle: Callable[[sqlite3.Connection], str | None] | None = None,
                   evidence: tuple[str, str, str] | None = None, given: dict | None = None) -> int:
        """A panel review becomes reusable only when its charge and evidence have committed. `given` identifies what the
        reviewer was shown (candidate commit and input digest). Returns the review's id."""
        with self.tx(wf_id) as c:
            if review.get("llm_call_id") is not None:
                self._scope(c, "llm_calls", review["llm_call_id"])
            cur = c.execute("INSERT INTO reviews(workflow_id, iteration, reviewer, adapter, provider, model, simulated,"
                      " verdict, summary, findings, input_tokens, output_tokens, cost_usd, seconds, error, created_at,"
                      " execution, model_digest, llm_call_id, checks, analysis)"
                      " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (wf_id, iteration, review["reviewer"], review["adapter"], review["provider"], review["model"],
                       int(review["simulated"]), review["verdict"], review.get("summary", ""),
                       json.dumps(review.get("findings", [])), review.get("input_tokens"),
                       review.get("output_tokens"), review.get("cost_usd"), review.get("seconds", 0.0),
                       redact(review["error"]) if isinstance(review.get("error"), str) else review.get("error"),
                       _now(),
                       review.get("execution") or ("simulated" if review["simulated"] else "real"),
                       review.get("model_digest"), review.get("llm_call_id"), json.dumps(review.get("checks", [])),
                       review.get("analysis", "")))

            call_id = settle(c) if settle else None
            if evidence:
                step, title, content = evidence
                data = {"iteration": iteration, "verdict": review["verdict"], "simulated": review["simulated"],
                        "review_id": _rowid(cur), "call_id": call_id, **(given or {})}
                c.execute("INSERT INTO evidence(workflow_id, step, kind, title, content, data, created_at)"
                          " VALUES (?,?,?,?,?,?,?)", (wf_id, step, "review", title, content, json.dumps(data), _now()))
            return _rowid(cur)

    def get_reviews(self, wf_id: int, iteration: int | None = None) -> list[dict]:
        q, args = "SELECT * FROM reviews WHERE workflow_id = ?", [wf_id]
        if iteration is not None:
            q, args = q + " AND iteration = ?", args + [iteration]
        with self._conn() as c:
            rows = c.execute(q + " ORDER BY id", args).fetchall()
        out = _rows(rows)
        for r in out:
            r["simulated"] = bool(r["simulated"])
        return out

    # ---------------------------------------------------------------- agent observability
    _LLM_COLS = ["workflow_id", "iteration", "step", "role", "provider", "execution", "model", "served_model",
                 "model_digest", "model_details", "base_url", "purpose", "status", "error", "started_at", "finished_at",
                 "runtime_seconds", "load_seconds", "eval_seconds", "input_tokens", "output_tokens", "done_reason",
                 "prompt_sha256", "response_sha256", "prompt", "response", "call_id"]

    def add_llm_call(self, rec: dict) -> int:
        with self.tx(rec["workflow_id"]) as c:
            return self.insert_llm_call(c, rec)

    def insert_llm_call(self, c: sqlite3.Connection, rec: dict) -> int:
        """Insert a call record inside the caller's transaction (see `llm.Recorder._close`)."""
        self.check_scope(rec["workflow_id"])
        cols = [k for k in self._LLM_COLS if k in rec]
        rec = {**rec, "error": redact(rec["error"])} if isinstance(rec.get("error"), str) else rec
        vals = [json.dumps(rec[k]) if k in JSON_COLUMNS else rec[k] for k in cols]
        return _rowid(c.execute(f"INSERT INTO llm_calls({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                vals))

    def get_llm_calls(self, wf_id: int, with_text: bool = False) -> list[dict]:
        cols = "*" if with_text else ", ".join(c for c in ["id", *self._LLM_COLS] if c not in ("prompt", "response"))
        with self._conn() as c:
            rows = c.execute(f"SELECT {cols} FROM llm_calls WHERE workflow_id = ? ORDER BY id", (wf_id,)).fetchall()
        return _rows(rows)

    def get_llm_call(self, call_id: int) -> dict | None:
        with self._conn() as c:
            return _row(c.execute("SELECT * FROM llm_calls WHERE id = ?", (call_id,)).fetchone())

    def add_tool_call(self, wf_id: int, iteration: int | None, step: str, role: str, tool: str, args: dict,
                      ok: bool, result: str, seconds: float, llm_call_id: int | None = None) -> None:
        with self.tx(wf_id) as c:
            c.execute("INSERT INTO tool_calls(workflow_id, iteration, step, role, llm_call_id, tool, args, ok, result,"
                      " seconds, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (wf_id, iteration, step, role, llm_call_id, tool, json.dumps(args), int(ok), result[:4000],
                       seconds, _now()))

    def get_tool_calls(self, wf_id: int) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM tool_calls WHERE workflow_id = ? ORDER BY id", (wf_id,)).fetchall()
        out = _rows(rows)
        for r in out:
            r["ok"] = bool(r["ok"])
        return out

    def add_test_run(self, wf_id: int, rec: dict) -> int:
        with self.tx(wf_id) as c:
            return _rowid(c.execute("INSERT INTO test_runs(workflow_id, iteration, step, purpose, command, commit_sha, exit_code,"
                      " timed_out, passed, failed, errors, summary, seconds, output_tail, created_at, backend, image,"
                      " attempt_row, role) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (wf_id, rec.get("iteration"), rec["step"], rec["purpose"], rec["command"], rec.get("commit_sha"),
                       rec["exit_code"], int(rec.get("timed_out", False)), rec.get("passed"), rec.get("failed"),
                       rec.get("errors"), rec.get("summary"), rec["seconds"], rec.get("output_tail"), _now(),
                       rec.get("backend"), rec.get("image"), rec.get("attempt_row"), rec.get("role"))))

    def get_test_runs(self, wf_id: int) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM test_runs WHERE workflow_id = ? ORDER BY id", (wf_id,)).fetchall()
        out = _rows(rows)
        for r in out:
            r["timed_out"] = bool(r["timed_out"])
        return out

    # ---------------------------------------------------------------- audit log / evidence / approvals
    @staticmethod
    def _event(c: sqlite3.Connection, wf_id: int, level: str, step: str | None, actor: str,
               message: str, data: dict | None = None) -> None:
        # the audit log is display text: secrets are redacted before they are written (M2.5)
        c.execute("INSERT INTO events(workflow_id, ts, level, step, actor, message, data) VALUES (?,?,?,?,?,?,?)",
                  (wf_id, _now(), level, step, redact(actor), redact(message), json.dumps(redact_obj(data or {}))))

    def log(self, wf_id: int, message: str, *, level: str = "info", step: str | None = None,
            actor: str = "orchestrator", data: dict | None = None) -> None:
        with self.tx(wf_id) as c:
            self._event(c, wf_id, level, step, actor, message, data)

    def get_events(self, wf_id: int, after_id: int = 0) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM events WHERE workflow_id = ? AND id > ? ORDER BY id",
                             (wf_id, after_id)).fetchall()
        return _rows(rows)

    def add_evidence(self, wf_id: int, step: str, kind: str, title: str, content: str,
                     data: dict | None = None) -> int:
        with self.tx(wf_id) as c:
            return _rowid(c.execute("INSERT INTO evidence(workflow_id, step, kind, title, content, data, created_at)"
                             " VALUES (?,?,?,?,?,?,?)",
                             (wf_id, step, kind, title, content, json.dumps(data or {}), _now())))

    def get_evidence(self, wf_id: int) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM evidence WHERE workflow_id = ? ORDER BY id", (wf_id,)).fetchall()
        return _rows(rows)

    def get_approvals(self, wf_id: int) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM approvals WHERE workflow_id = ? ORDER BY id", (wf_id,)).fetchall()
        return _rows(rows)
