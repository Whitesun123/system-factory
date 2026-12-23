"""Values shared by the context fit, the router and the call service."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..config.schema import Target
from ..contracts import Complexity, FallbackReason, Profile
from ..providers.ports import Message


@dataclass(frozen=True, slots=True)
class ContextPlan:
    messages: tuple[Message, ...]
    input_bound: int
    output_bound: int
    omitted_refs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Assessment:
    complexity: Complexity
    factors: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Excluded:
    target: Target
    why: str


@dataclass(frozen=True, slots=True)
class Route:
    """One decision and everything it was based on. `replaces` is set only after a provider failure."""
    target: Target
    profile: Profile
    assessment: Assessment | None
    reasons: tuple[str, ...]
    excluded: tuple[Excluded, ...] = ()
    replaces: Target | None = None
    failure: FallbackReason | None = None

    def record(self) -> dict[str, Any]:
        return {"target": self.target.label, "profile": self.profile,
                "complexity": self.assessment.complexity if self.assessment else None,
                "factors": list(self.assessment.factors) if self.assessment else [],
                "reasons": list(self.reasons),
                "excluded": [{"target": e.target.label, "why": e.why} for e in self.excluded],
                "replaces": self.replaces.label if self.replaces else None, "failure": self.failure}


Problem = Callable[[Target], str | None]  # why a target cannot take this request, or None when it can
