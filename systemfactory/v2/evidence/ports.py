from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from ..agents.ports import Review
from ..contracts import Artifact, Role

EvidenceState = Literal[
    "deterministic", "confirmed", "unsupported", "conflicting", "unverified", "invalid", "passed",
]


@dataclass(frozen=True, slots=True)
class Receipt:
    """One check and its result. `None` means not known or not applicable, never "fine"."""
    check_id: str
    step: str
    iteration: int
    source: str  # the reviewer, the tester, or the step that ran a stored check again
    review_id: int | None
    state: EvidenceState
    call: str | None
    expected: str | None
    requirement_ref: str | None  # see `requirements_index`; None: not traceable to any requirement
    reason: str | None
    commit: str | None  # the candidate the check ran on
    backend: str | None
    image: str | None
    exit_code: int | None
    timed_out: bool
    test_run_ids: tuple[int, ...]  # empty: the check was refused and never ran


@dataclass(frozen=True, slots=True)
class GateRecord:
    artifact: Artifact
    result: Literal["SUCCESS", "FAILED", "inconclusive"]
    receipt_ids: tuple[str, ...]
    inspected_roles: tuple[Role, ...]
    reasons: tuple[str, ...]


class Verifier(Protocol):
    def verify(self, artifact: Artifact, reviews: tuple[Review, ...]) -> tuple[Receipt, ...]: ...

    def recheck(self, artifact: Artifact, receipts: tuple[Receipt, ...]) -> GateRecord: ...


class EvidenceArchive(Protocol):
    def record(self, receipt: Receipt) -> None: ...

    def seal(self, gate: GateRecord) -> str:
        """Persist the verified snapshot and return its immutable reference."""
        ...

    def export(self, workflow_id: int, schema_version: int) -> bytes:
        """Build a sanitized archive using stored evidence without contacting providers."""
        ...
