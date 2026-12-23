from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from ..contracts import Artifact, Attempt, Reservation, Usage


@dataclass(frozen=True, slots=True)
class Ownership:
    workflow_id: int
    owner: str
    generation: int
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class HumanDecision:
    decision_id: str
    workflow_id: int
    expected_version: int
    actor: str
    action: Literal["approve", "reject"]
    comment: str
    artifact: Artifact | None  # Required for code decisions. Support uses the draft reference.
    gate_or_draft_ref: str


class BudgetLedger(Protocol):
    def reserve(self, attempt: Attempt, bound: Reservation) -> None:
        """Atomically refuse an overrun or durably reserve this call before dispatch."""
        ...

    def settle(
        self, call_id: str, usage: Usage, outcome: Literal["settled", "unsent", "uncertain"]
    ) -> None:
        """Idempotent by call ID. Uncertain spend retains its reservation."""
        ...


class Clock(Protocol):
    def now_utc(self) -> datetime: ...

    def monotonic_seconds(self) -> float: ...


class WorkflowControl(Protocol):
    def renew(self, ownership: Ownership) -> Ownership: ...

    def request_cancel(self, workflow_id: int, actor: str) -> None: ...

    def decide(self, command: HumanDecision) -> None:
        """Check eligibility and artifact, then persist outcome and audit in one transaction."""
        ...
