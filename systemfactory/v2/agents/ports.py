from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

from ..contracts import Artifact


@dataclass(frozen=True, slots=True)
class Task:
    workflow_id: int
    base_commit: str
    issue_ref: str
    requirement_refs: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Plan:
    targets: tuple[str, ...]
    criteria: tuple[str, ...]
    risks: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Edit:
    path: str
    search: str = field(repr=False)
    replacement: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class Check:
    function: str
    call: str
    expected: str
    requirement_ref: str | None


@dataclass(frozen=True, slots=True)
class Finding:
    title: str
    path: str | None
    line: int | None
    check: Check | None


@dataclass(frozen=True, slots=True)
class Review:
    reviewer: Literal["reviewer_a", "reviewer_b"]
    artifact: Artifact
    verdict: Literal["approve", "request_changes"]
    findings: tuple[Finding, ...]
    checks: tuple[Check, ...]


class Planner(Protocol):
    def propose(self, task: Task) -> Plan: ...


class Coder(Protocol):
    def propose(self, task: Task, plan: Plan, checkpoint: str, feedback_refs: tuple[str, ...]) -> tuple[Edit, ...]: ...


class Reviewer(Protocol):
    def inspect(self, artifact: Artifact, bundle_ref: str) -> Review: ...


class QualityAssurance(Protocol):
    def propose_checks(self, task: Task, plan: Plan) -> tuple[Check, ...]: ...
