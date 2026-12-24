"""Comparison records kept separate from historical evaluation artifacts."""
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
    subject: str  # a reviewer, `panel` for the decision of all reviewers together, or `workflow`
    target: ModelRef | None  # None when no model was asked
    repetition: int


@dataclass(frozen=True, slots=True)
class Result:
    trial: Trial
    execution: Execution
    status: Literal["completed", "error", "skipped"]
    reason: str | None
    raw: Decision | None  # what the reviewers said
    verified: Decision | None  # what the pipeline decided after running their checks
    oracle_passed: bool | None
    usage: Usage
    elapsed_seconds: float | None
    evidence_ref: str | None


class ResultSink(Protocol):
    def append(self, result: Result) -> None: ...
