from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from ..contracts import Execution, ModelRef, Usage

Decision = Literal["approve", "block", "escalate", "error"]


@dataclass(frozen=True, slots=True)
class Trial:
    run_id: str
    case_id: str
    case_sha256: str
    configuration_sha256: str
    target: ModelRef | None
    repetition: int


@dataclass(frozen=True, slots=True)
class Result:
    trial: Trial
    execution: Execution
    status: Literal["completed", "error", "skipped"]
    reason: str | None
    raw: Decision | None
    verified: Decision | None
    oracle_passed: bool | None
    usage: Usage
    elapsed_seconds: float | None
    evidence_ref: str | None


class ResultSink(Protocol):
    def append(self, result: Result) -> None: ...
