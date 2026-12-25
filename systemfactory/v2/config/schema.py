"""v2 configuration, version 2. Structural checks only: loading is in `load`, activation in `systemfactory.v2.activation`."""
from __future__ import annotations

import ipaddress
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, PositiveFloat, PositiveInt, model_validator

from ..contracts import Complexity, EscalationTrigger, FallbackReason, MeasuredFootprint, Observation, Profile, Role
from .cloud import Vendor, vendors

Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}$")]
Origin = Annotated[str, Field(pattern=r"^https?://([a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])(:[0-9]{1,5})?$")]
MAX_PORT = 65535


class SettingsModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Provider(SettingsModel):
    id: Identifier
    kind: Literal["ollama", "basalt", "openai_compatible", "cloud"]
    vendor: Vendor | None = None  # for kind cloud: which provider of the catalog
    locality: Literal["local", "cloud"]
    origin: Origin
    api_prefix: str = Field(default="", pattern=r"^(/[A-Za-z0-9_-]+)*$")
    credential_env: str | None = Field(default=None, pattern=r"^[A-Z_][A-Z0-9_]*$")
    manage_models: bool = False  # may load models here, and unload the ones it loaded itself (D71)
    load_timeout_seconds: PositiveInt = 600
    unload_idle_seconds: PositiveInt | None = None
    timeout_seconds: PositiveInt = 300

    @property
    def scope(self) -> Literal["loopback", "private", "public"]:
        """Where the origin points, from its text alone. A host name could resolve anywhere, so it counts as public."""
        host = (urlsplit(self.origin).hostname or "").rstrip(".")
        if host.lower() == "localhost":
            return "loopback"
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            return "public"
        if isinstance(address, ipaddress.IPv6Address) and (address.ipv4_mapped or address.sixtofour or address.teredo):
            return "public"  # carries an IPv4 destination that this text would hide
        if address.is_loopback:
            return "loopback"
        usable = address.is_private and not (address.is_unspecified or address.is_link_local or address.is_reserved)
        return "private" if usable else "public"

    @model_validator(mode="after")
    def check_endpoint(self) -> Provider:
        port = self.origin.rsplit(":", 1)[-1]
        if port.isdigit() and not 1 <= int(port) <= MAX_PORT:
            raise ValueError("the origin port is out of range")
        parts = self.api_prefix.split("/")[1:]
        if self.kind == "ollama" and parts and parts[-1] in ("api", "v1"):
            raise ValueError("the Ollama adapter adds /api itself; leave it out of api_prefix")
        if len(parts) != len(set(parts)) or parts[-2:] == ["chat", "completions"]:
            raise ValueError("api_prefix repeats a segment or names the chat route itself")
        if self.kind == "basalt" and parts[-1:] != ["v1"]:
            raise ValueError("a Basalt api_prefix ends with /v1")
        if (self.locality == "local" and self.credential_env and self.origin.startswith("http://")
                and self.scope != "loopback"):  # cloud endpoints need HTTPS in any case, checked by WorkflowConfig
            raise ValueError("a credential is only sent over HTTPS or to this machine")
        if self.unload_idle_seconds is not None and not self.manage_models:
            raise ValueError("unload_idle_seconds needs manage_models")
        if self.manage_models and self.locality == "local" and self.scope != "loopback":
            raise ValueError("manage_models needs a server on this machine: the memory check reads this machine's GPU")
        self._check_vendor()
        return self

    def _check_vendor(self) -> None:
        if (self.kind == "cloud") != (self.vendor is not None):
            raise ValueError("a cloud provider names its vendor, and only a cloud provider does")
        if self.vendor is not None:
            known = vendors()[self.vendor]
            if (self.origin, self.api_prefix) != (known.origin, known.api_prefix):
                raise ValueError(f"the address of {known.name} is {known.origin}{known.api_prefix}; a key is never sent "
                                 "anywhere else")


class Price(SettingsModel):
    """List price for a million tokens in millionths of a US dollar. `source` names the page it was read from: a guess
    does not belong here, because admission relies on it."""
    input_microusd: PositiveInt
    output_microusd: PositiveInt
    source: str = Field(min_length=1, max_length=200)
    checked_on: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")

    def cost(self, input_tokens: int, output_tokens: int) -> int:
        """Rounded up once, in whole numbers. Tokens that the provider read from a cache count at the full price."""
        return -(-(input_tokens * self.input_microusd + output_tokens * self.output_microusd) // 1_000_000)

    @property
    def version(self) -> str:
        return f"{self.checked_on}:{self.input_microusd}/{self.output_microusd}"


class Footprint(SettingsModel):
    """Measured memory of one loaded target. `source` names the measurement; a guess does not belong here."""
    weights_mib: PositiveInt
    kv_cache_mib: PositiveInt
    runtime_overhead_mib: NonNegativeInt
    source: str = Field(min_length=1, max_length=200)

    def measured(self, context_tokens: int, quantization: str | None) -> MeasuredFootprint:
        return MeasuredFootprint(self.weights_mib, self.kv_cache_mib, self.runtime_overhead_mib, context_tokens,
                                 quantization, self.source)


class Measurement(SettingsModel):
    """Results of one target on tasks of one complexity. `suite` names a versioned task set; a guess does not belong
    here, and figures are only compared within one suite."""
    suite: str = Field(min_length=1, max_length=200)
    complexity: Complexity
    cases: PositiveInt
    correct: NonNegativeInt
    false_approvals: NonNegativeInt
    median_seconds: PositiveFloat = Field(allow_inf_nan=False)

    @model_validator(mode="after")
    def check_counts(self) -> Measurement:
        if self.correct + self.false_approvals > self.cases:
            raise ValueError("a case is correct or falsely approved, not both")
        return self


class Target(SettingsModel):
    """One model as it is to be served. Limits belong here: two targets of one role rarely share them (D20)."""
    provider_id: Identifier
    model_id: str = Field(min_length=1, max_length=256, pattern=r"^\S+$")
    digest: str | None = Field(default=None, pattern=r"^(sha256:)?[0-9a-fA-F]{12,64}$")
    variant: Identifier | None = None
    quantization: Identifier | None = None
    context_limit: PositiveInt
    max_output_tokens: PositiveInt
    json_schema: Observation = "unknown"
    min_bytes_per_token: float = Field(default=1.0, ge=1.0, le=8.0)
    keep_alive: str | None = Field(default=None, pattern=r"^(-1|[0-9]+(ms|s|m|h)?)$")
    footprint: Footprint | None = None
    # measured on this machine, like the footprint: the system RAM that a load takes, and how long a load lasts
    load_ram_mib: PositiveInt | None = None
    load_seconds: PositiveFloat | None = Field(default=None, allow_inf_nan=False)
    suits: tuple[Complexity, ...] = Field(default=("low", "medium", "high"), min_length=1)
    measurements: tuple[Measurement, ...] = ()
    price: Price | None = None  # required for a cloud provider, absent for a local one

    @property
    def key(self) -> tuple[str, str, str | None, str | None]:
        return self.provider_id, self.model_id, self.variant, self.quantization

    @property
    def label(self) -> str:
        extra = ", ".join(v for v in (self.variant, self.quantization) if v)
        return f"{self.provider_id}/{self.model_id}" + (f" ({extra})" if extra else "")

    def identity(self) -> dict[str, str | None]:
        return {"provider_id": self.provider_id, "model_id": self.model_id, "digest": self.digest,
                "variant": self.variant, "quantization": self.quantization}

    @model_validator(mode="after")
    def check_limits(self) -> Target:
        if self.max_output_tokens >= self.context_limit:
            raise ValueError("context must leave room for input")
        if len({(m.suite, m.complexity) for m in self.measurements}) != len(self.measurements):
            raise ValueError("a suite is measured once per complexity")
        return self


class Alternative(SettingsModel):
    """Another target after a provider failure."""
    target: Target
    reasons: tuple[FallbackReason, ...] = Field(min_length=1)


class Escalation(SettingsModel):
    """Larger targets after a signal of the task itself. Absent means off (D21)."""
    targets: tuple[Target, ...] = Field(min_length=1)
    triggers: tuple[EscalationTrigger, ...] = Field(min_length=1)


class Assignment(SettingsModel):
    role: Role
    primary: Target
    shortlist: tuple[Target, ...] = ()  # the profile may start with one of these instead of the primary
    alternatives: tuple[Alternative, ...] = ()
    escalation: Escalation | None = None

    @property
    def targets(self) -> tuple[Target, ...]:
        return (self.primary, *self.shortlist, *(a.target for a in self.alternatives),
                *(self.escalation.targets if self.escalation else ()))


class DataPolicy(SettingsModel):
    """Which providers may receive issue text, source code, diffs and test output. Empty means none."""
    source_to: tuple[Identifier, ...] = ()
    allow_private_network: bool = False


class Limits(SettingsModel):
    wall_seconds: PositiveInt = 900
    loop_seconds: PositiveInt = 600
    max_iterations: PositiveInt = 4
    max_candidates: PositiveInt = 400
    max_test_runs: PositiveInt = 800
    max_coder_turns: PositiveInt = 6
    max_tokens: PositiveInt = 600_000
    max_cost_microusd: NonNegativeInt = 0
    max_month_cost_microusd: NonNegativeInt = 0  # of all workflows together, in one calendar month (UTC)
    stall_window: PositiveInt = 2


class Resources(SettingsModel):
    device_slots: PositiveInt = 1
    max_snapshot_age_seconds: PositiveInt = 10
    min_free_vram_mib: NonNegativeInt | None = None
    min_available_ram_mib: NonNegativeInt | None = None


class WorkflowConfig(SettingsModel):
    schema_version: Literal[2]
    mode: Literal["simulated", "real"]
    profile: Profile = "balanced"
    execution: Literal["docker", "appcontainer"] = "docker"  # how model-written code is locked in
    providers: tuple[Provider, ...] = ()
    assignments: tuple[Assignment, ...] = ()
    models: tuple[Target, ...] = ()  # may be chosen for a role, but no role uses them now
    data: DataPolicy = Field(default_factory=DataPolicy)
    limits: Limits = Field(default_factory=Limits)
    resources: Resources = Field(default_factory=Resources)
    allow_cloud: bool = False
    allow_paid: bool = False

    @model_validator(mode="after")
    def check_references(self) -> WorkflowConfig:
        providers = {p.id: p for p in self.providers}
        roles = {a.role for a in self.assignments}
        if len(providers) != len(self.providers) or len(roles) != len(self.assignments):
            raise ValueError("provider IDs and assigned roles must be unique")
        if self.mode == "simulated" and (providers or roles or self.allow_cloud or self.allow_paid):
            raise ValueError("simulation cannot enable inference")
        if self.mode == "real" and not {"coder", "reviewer_a", "reviewer_b"} <= roles:
            raise ValueError("real mode requires a coder and two reviewer assignments")
        if self.allow_paid and not (self.limits.max_cost_microusd and self.limits.max_month_cost_microusd):
            raise ValueError("paid access requires a positive cost limit for one workflow and for a month")
        self._check_providers(providers)
        for assignment in self.assignments:
            self._check_assignment(assignment, providers)
        for target in (*(t for a in self.assignments for t in a.targets), *self.models):
            self._check_price(target, providers)
        return self

    def _check_price(self, target: Target, providers: dict[str, Provider]) -> None:
        provider = providers.get(target.provider_id)
        if provider is None:
            raise ValueError(f"model {target.model_id} names an unknown provider")
        if provider.locality == "cloud" and target.price is None:
            raise ValueError(f"{target.label}: a cloud model needs its price, or no cost limit could hold")
        if provider.locality == "local" and target.price is not None:
            raise ValueError(f"{target.label}: a local model has no price")

    def _check_providers(self, providers: dict[str, Provider]) -> None:
        if len({(p.origin.lower(), p.api_prefix) for p in self.providers}) != len(self.providers):
            raise ValueError("two providers name the same endpoint")
        if not set(self.data.source_to) <= set(providers):
            raise ValueError("data.source_to names an unknown provider")
        for p in self.providers:
            if p.kind == "cloud" and p.locality != "cloud":
                raise ValueError("cloud adapter requires cloud locality")
            if p.locality == "cloud" and (
                not self.allow_cloud or not p.origin.startswith("https://") or p.manage_models
            ):
                raise ValueError("cloud endpoints require permission, HTTPS and unmanaged lifecycle")
            if p.locality == "local" and p.scope == "public":
                raise ValueError("a local endpoint must be this machine or a private address, not a public address "
                                 "or a host name")
            if p.locality == "local" and p.scope == "private" and not self.data.allow_private_network:
                raise ValueError("an endpoint on the private network requires data.allow_private_network")

    def _check_assignment(self, assignment: Assignment, providers: dict[str, Provider]) -> None:
        primary = providers.get(assignment.primary.provider_id)
        if primary is None:
            raise ValueError("unknown primary provider")
        for target in assignment.targets:
            provider = providers.get(target.provider_id)
            if provider is None or provider.locality != primary.locality:
                raise ValueError("unknown fallback provider or change of locality")
            if provider.id not in self.data.source_to:
                raise ValueError(f"provider {provider.id} is assigned a role but data.source_to does not allow it "
                                 "to receive source")
            if target.keep_alive is not None and provider.kind != "ollama":
                raise ValueError("keep_alive applies to Ollama targets only")
        fallback = [assignment.primary.key, *(a.target.key for a in assignment.alternatives)]
        ladder = [assignment.primary.key, *(t.key for t in (assignment.escalation.targets
                                                            if assignment.escalation else ()))]
        starts = [t.key for t in (assignment.primary, *assignment.shortlist)]
        if len(set(starts)) != len(starts):
            raise ValueError("duplicate shortlist target")
        if len(set(fallback)) != len(fallback) or len(set(ladder)) != len(ladder):
            raise ValueError("duplicate fallback or escalation target")
