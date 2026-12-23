"""The model reviewers on the targets a v2 configuration assigns to them (`reviewer-a`, `reviewer-b`)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .inference import TargetSession, stored_config, target_session
from .llm import Recorder
from .reviewers import REVIEWER_FOCUS, OllamaReviewer, ReviewerBlocked, ReviewerError, Tools
from .v2.activation import REVIEWERS
from .v2.config.load import ConfigError
from .v2.config.schema import WorkflowConfig
from .v2.routing.router import TaskFacts


class TargetReviewer(OllamaReviewer):
    """The prompt, checks and vetting of the v1 model reviewer; only the target differs. It contacts the endpoint
    through the recorded call alone, so `available` states what is configured, not what is reachable."""

    def __init__(self, name: str, options: Mapping[str, Any]):
        self.name, self.role = name, REVIEWERS[name]
        try:
            self.config = _stored(options)
        except ConfigError as e:
            raise ReviewerError(f"reviewer '{name}': {e}") from e
        target = next(a.primary for a in self.config.assignments if a.role == self.role)
        self.model = target.model_id
        self.provider = next(p.kind for p in self.config.providers if p.id == target.provider_id)
        self.label, self.focus, self.instructions = REVIEWER_FOCUS[f"ollama-{name[-1]}"]
        self.technique = f"LLM review ({self.focus}) via {self.provider}"
        self.recorder: Recorder | None = None
        self.facts: TaskFacts | None = None
        self.session: TargetSession | None = None

    def review(self, bundle: dict, tools: Tools) -> dict:
        targets = bundle["plan"].get("target_files") or bundle["files_after"]
        self.facts = TaskFacts(len(targets), revision=bundle["iteration"] > 1,
                               has_example=bool(bundle["tests"])) if targets else None
        try:
            return super().review(bundle, tools)
        finally:
            if self.session is not None:  # after a recorded switch the review names who was really asked
                self.model, self.provider = self.session.model, self.session.provider
                self.technique = f"LLM review ({self.focus}) via {self.provider}"

    def _session(self, recorder: Recorder) -> TargetSession:
        try:
            self.session = target_session(self.config, self.role, recorder, self.facts)
        except ConfigError as e:  # e.g. the credential is no longer set
            raise ReviewerBlocked(str(e)) from e
        return self.session

    def available(self) -> tuple[bool, str]:
        return True, "configured"


def _stored(options: Mapping[str, Any]) -> WorkflowConfig:
    config = stored_config(options)
    if config is None:
        raise ConfigError("the workflow has no v2 configuration")
    return config
