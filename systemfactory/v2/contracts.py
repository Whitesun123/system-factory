"""Common immutable values. All persisted instants are UTC and all durations are seconds."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

Role = Literal["router", "planner", "coder", "reviewer_a", "reviewer_b", "qa"]
Profile = Literal["economy", "balanced", "quality"]
Execution = Literal["real-local", "real-cloud", "simulated", "fixture", "replay"]
FailureKind = Literal[
    "unavailable", "model_missing", "timeout", "rate_limited", "refused", "invalid_output",
    "identity_mismatch", "unsupported", "cancelled", "budget", "internal",
]
FallbackReason = Literal["unavailable", "model_missing", "rate_limited"]
EscalationTrigger = Literal["stalled", "invalid_output", "high_complexity"]  # task signals, never provider failures
Complexity = Literal["low", "medium", "high"]
Observation = Literal["supported", "unsupported", "unknown"]


@dataclass(frozen=True, slots=True)
class ModelRef:
    provider_id: str
    model_id: str
    digest: str | None = None
    variant: str | None = None
    quantization: str | None = None


@dataclass(frozen=True, slots=True)
class MeasuredFootprint:
    """Measured memory of one loaded model at one context size and quantization. Any None means unknown."""
    weights_mib: int | None
    kv_cache_mib: int | None
    runtime_overhead_mib: int | None
    context_tokens: int | None = None
    quantization: str | None = None
    source: str | None = None

    @property
    def total_mib(self) -> int | None:
        parts = (self.weights_mib, self.kv_cache_mib, self.runtime_overhead_mib)
        return None if any(p is None for p in parts) else sum(p for p in parts if p is not None)


def fits_together(footprints: Iterable[MeasuredFootprint | None], budget_mib: int) -> bool:
    """Whether these models may be resident at once. An unknown footprint never fits (D19)."""
    totals = [f.total_mib if f is not None else None for f in footprints]
    return all(t is not None for t in totals) and sum(t or 0 for t in totals) <= budget_mib


@dataclass(frozen=True, slots=True)
class Attempt:
    workflow_id: int
    iteration: int | None
    role: Role
    attempt_id: int
    call_id: str
    lease_generation: int
    deadline_utc: datetime


@dataclass(frozen=True, slots=True)
class Artifact:
    project_id: str
    base_commit: str
    candidate_commit: str
    diff_sha256: str
    policy_sha256: str


@dataclass(frozen=True, slots=True)
class Usage:
    """None means unreported. Zero must be supported by evidence."""
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_microusd: int | None = None
    rate_version: str | None = None
    load_seconds: float | None = None
    decode_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class Reservation:
    call_id: str
    input_bound: int
    output_bound: int
    cost_bound_microusd: int
    rate_version: str | None
