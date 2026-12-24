"""The one way a role asks a model something, for v1 (`runtime=ollama`) and v2 (a stored configuration) workflows.

A session is bound to the workflow's admitted configuration and to the step's recorder. Both kinds end in
`Recorder.dispatch`: reserve, check the target, take the generation slot, send once, settle. A role never sees an
endpoint or a credential. For v2 the router chooses among the targets configured for the role; every choice and every
switch is recorded before anything is sent."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from .llm import (ChatResult, InvalidModelOutput, ModelNotFound, ProviderError, ProviderUnavailable, RateLimited,
                  Recorder, parse_json)
from .v2.config.load import ConfigError, from_snapshot
from .v2.config.schema import Assignment, Resources, Target, WorkflowConfig
from .v2.contracts import FallbackReason, Profile
from .v2.providers.cloud import strict
from .v2.providers.ports import Message, Provider
from .v2.providers.service import connect, prepare
from .v2.resources.device import DeviceSlot
from .v2.resources.register import RegisterDamaged
from .v2.routing.context import ContextOverflow, plan
from .v2.routing.ports import Problem, Route
from .v2.routing.router import TaskFacts, assess, fallback, select


DECLINED = frozenset({"refusal", "schema_enforcement_failed", "content_filter", "error"})


class Session(Protocol):
    @property
    def model(self) -> str: ...

    @property
    def provider(self) -> str: ...

    def ask(self, messages: list[dict], *, schema: dict, purpose: str, seed: int | None = None,
            required: frozenset[int] | None = None) -> tuple[ChatResult, dict]: ...


@dataclass(frozen=True)
class LegacySession:
    """v1: the Ollama client and environment settings, unchanged. The server truncates what does not fit."""
    recorder: Recorder
    client: Any
    model: str
    timeout: float | None = None
    provider: str = "ollama"

    def ask(self, messages: list[dict], *, schema: dict, purpose: str, seed: int | None = None,
            required: frozenset[int] | None = None) -> tuple[ChatResult, dict]:
        return self.recorder.chat(self.client, self.model, messages, schema=schema, purpose=purpose,
                                  timeout=self.timeout, options=None if seed is None else {"seed": seed})


@dataclass
class TargetSession:
    """v2: one role during one step. The route is chosen with the first request and kept for the conversation; only a
    provider failure the operator listed moves it, and only while the failed request provably never ran."""
    recorder: Recorder
    adapters: Mapping[str, Provider]
    assignment: Assignment
    profile: Profile = "balanced"
    resources: Resources = field(default_factory=Resources)
    facts: TaskFacts | None = None
    route: Route | None = field(default=None, init=False)

    @property
    def target(self) -> Target:
        return self.route.target if self.route else self.assignment.primary

    @property
    def model(self) -> str:
        return self.target.model_id

    @property
    def provider(self) -> str:
        return self.adapters[self.target.provider_id].kind

    def ask(self, messages: list[dict], *, schema: dict, purpose: str, seed: int | None = None,
            required: frozenset[int] | None = None) -> tuple[ChatResult, dict]:
        wire = [Message(m["role"], m["content"]) for m in messages]
        if self.assignment.primary.price is not None:
            schema = strict(schema)  # as it is sent, so that the reserved price covers it

        def problem(target: Target) -> str | None:
            try:
                plan(wire, schema, target, required=required)
            except ContextOverflow as e:
                return str(e)
            return None

        route = self.route or self._start(problem)
        if route is None:  # no candidate can take it: say what the primary target lacks
            plan(wire, schema, self.assignment.primary, required=required)
            raise ContextOverflow("no configured target can take this request; nothing was sent")
        tried = {route.target.key}
        while True:
            context = plan(wire, schema, route.target, required=required)
            call = prepare(self.adapters[route.target.provider_id], route.target, context, schema=schema,
                           seed=7 if seed is None else seed, resources=self.resources, route=route.record(),
                           models=self.recorder.models)
            try:
                return self.recorder.dispatch(call, purpose=purpose)
            except ProviderError as e:
                reason = switch_reason(e)
                following = fallback(self.assignment, route, reason, tried, problem) if reason else None
                if following is None:
                    raise
            tried.add(following.target.key)
            route = self._take(following)

    def _start(self, problem: Problem) -> Route | None:
        route = select(self.assignment, self.profile, assess(self.facts) if self.facts else None, problem,
                       self._loaded() if self.assignment.shortlist else None)
        return self._take(route) if route else None

    def _loaded(self) -> set[tuple[str, str]] | None:
        """Our loaded models by the shared register, or None when it cannot be read or a candidate's server is not
        managed: what is loaded there is unknown. A model that somebody else loaded is not known here either. Only a
        ranking depends on it: before a request is sent the server itself is asked."""
        starts = {t.provider_id for t in (self.assignment.primary, *self.assignment.shortlist)}
        managed = {k: a.base_url for k, a in self.adapters.items() if k in starts and a.manages}
        if len(managed) < len(starts):
            return None
        register = DeviceSlot().models
        try:
            return {(k, model) for k, url in managed.items() for model in register.server(url).owned}
        except RegisterDamaged:
            return None

    def _take(self, route: Route) -> Route:
        """Record the decision where people see it, before the request it leads to."""
        rec = self.recorder
        if rec.ledger is not None and (route.replaces or self.assignment.shortlist):
            change = (f"switched from {route.replaces.label} ({route.failure}) to" if route.replaces else "starts with")
            rec.store.log(rec.wf_id, f"Model route for {rec.role}: {change} {route.target.label}: "
                          f"{'; '.join(route.reasons)}", level="warning" if route.replaces else "info",
                          step=rec.step, actor="router", data=route.record())
        self.route = route
        return route


def switch_reason(e: ProviderError) -> FallbackReason | None:
    """The configured name of a failure after which another target may be asked. A request that may have run is never
    repeated elsewhere, and a wrong identity, a refusal or an uncertain device is for a person."""
    if isinstance(e, ModelNotFound):
        return "model_missing"
    if e.sent:
        return None
    if isinstance(e, RateLimited):
        return "rate_limited"
    return "unavailable" if isinstance(e, ProviderUnavailable) else None


def stored_config(options: Mapping[str, Any]) -> WorkflowConfig | None:
    """The workflow's own v2 configuration, or None for a v1 workflow. A damaged snapshot raises ConfigError."""
    return from_snapshot(options["v2"]) if options.get("v2") is not None else None


def target_session(config: WorkflowConfig, role: str, recorder: Recorder,
                   facts: TaskFacts | None = None) -> TargetSession:
    assignment = next((a for a in config.assignments if a.role == role), None)
    if assignment is None:
        raise ConfigError(f"the stored configuration assigns no model to {role}")
    used = {t.provider_id for t in assignment.targets}
    adapters = {p.id: connect(p) for p in config.providers if p.id in used}
    return TargetSession(recorder, adapters, assignment, config.profile, config.resources, facts)


def coder_session(options: Mapping[str, Any], recorder: Recorder, legacy_model: str | None,
                  legacy_client: Callable[[], Any], facts: TaskFacts | None = None) -> Session:
    config = stored_config(options)
    if config is not None:
        return target_session(config, "coder", recorder, facts)
    return LegacySession(recorder, legacy_client(), legacy_model or "", options.get("llm_timeout"))


def parse_reply(reply: ChatResult) -> dict:
    """The reply as a JSON object. One that stopped at the output limit is incomplete whatever it parses to."""
    reason = reply.raw_meta.get("done_reason")
    if reason == "length":
        raise InvalidModelOutput("the reply was cut off at the output limit")
    if reason in DECLINED:
        raise InvalidModelOutput(f"the provider ended the reply early ({reason})")
    return parse_json(reply.content)
