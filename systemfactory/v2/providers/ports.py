"""One provider request per dispatch. Adapters never choose another target and never retry.

Failures are the typed `systemfactory.llm.ProviderError` family, whose `sent` flag says whether the request may have
reached a model. The recorder (`systemfactory.llm.Recorder.dispatch`) is the only caller of `chat` in a workflow."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from ...llm import ChatResult
from ..config.schema import Provider as Endpoint
from ..config.schema import Target
from ..contracts import Execution, MeasuredFootprint, ModelRef, Observation

Residency = Literal["loaded", "loading", "unloaded", "failed", "unknown"]
InventoryStatus = Literal["ready", "loading", "unavailable", "unauthorized", "unknown"]


@dataclass(frozen=True, slots=True)
class Capabilities:
    model: ModelRef
    observed_at: datetime
    source: Literal["declared", "documented", "observed", "fixture"]
    residency: Residency = "unknown"
    context_tokens: int | None = None
    json_schema: Observation = "unknown"
    usage: Observation = "unknown"
    lifecycle: Observation = "unknown"
    cancellation: Observation = "unknown"
    runs_elsewhere: bool = False  # the server says it forwards this model to another host
    architecture: str | None = None  # as the server names it, for display
    parameters: str | None = None    # the server's own figure, such as "7.2B"
    asleep: bool = False             # not on the GPU, but its process and memory are still there
    server_run: str | None = None    # tells one run of the server from the next
    footprint: MeasuredFootprint | None = None  # None: unknown, which never authorizes co-residency (D19)


@dataclass(frozen=True, slots=True)
class Inventory:
    provider_id: str
    observed_at: datetime
    status: InventoryStatus
    models: tuple[Capabilities, ...]
    safe_detail: str | None = None


@dataclass(frozen=True, slots=True)
class Message:
    role: Literal["system", "user", "assistant", "tool"]
    content: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class ChatRequest:
    target: Target
    messages: tuple[Message, ...]
    schema: dict | None = None
    seed: int = 7
    temperature: float = 0

    def wire_messages(self) -> list[dict]:
        return [{"role": m.role, "content": m.content} for m in self.messages]


class Provider(Protocol):
    @property
    def endpoint(self) -> Endpoint: ...

    @property
    def provider_id(self) -> str: ...

    @property
    def kind(self) -> str: ...

    @property
    def execution(self) -> Execution: ...

    @property
    def base_url(self) -> str: ...

    @property
    def timeout(self) -> float: ...

    @property
    def requires_loaded(self) -> bool: ...

    @property
    def manages(self) -> bool: ...

    def discover(self, *, timeout: float) -> Inventory:
        """Passive metadata only. An unavailable service is distinguished from an empty inventory."""
        ...

    def chat(self, request: ChatRequest, *, timeout: float,
             should_stop: Callable[[], None] | None = None) -> ChatResult: ...


@dataclass(frozen=True, slots=True)
class LifecycleReply:
    """The server's own answer to a load or unload. No answer at all is an exception: then nobody knows."""
    outcome: Literal["done", "busy", "refused"]
    detail: str | None = None


class Lifecycle(Protocol):
    """A server whose models may be changed. Only `resources.lifecycle` calls this, while holding the device slot."""
    @property
    def endpoint(self) -> Endpoint: ...

    @property
    def base_url(self) -> str: ...

    def discover(self, *, timeout: float) -> Inventory: ...

    def load(self, model: str, *, timeout: float, should_stop: Callable[[], None] | None) -> LifecycleReply: ...

    def unload(self, model: str, *, timeout: float, should_stop: Callable[[], None] | None) -> LifecycleReply: ...
