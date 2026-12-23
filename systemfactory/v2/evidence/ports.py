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
    check_id: str
    artifact: Artifact
    source: Role
    state: EvidenceState
    requirement_ref: str | None
    output_ref: str | None
    backend: Literal["docker", "trusted-fixture"] | None
    image_digest: str | None
    exit_code: int | None
    timed_out: bool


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
