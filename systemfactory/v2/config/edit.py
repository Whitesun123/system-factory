"""Change the operator's configuration from the dashboard, within what the operator already allowed.

An edit chooses among the targets that the file already names, orders the fallbacks, picks the profile and sets the local
limits. It can also switch on cloud providers of the built-in catalog, together with the consent to send them source code
and with spending limits (see `config.cloud`). It cannot name an address, a credential reference or a model of its own:
those are changed in the file, by the person who runs the server.
The result passes the same validation and activation check as a file, and only workflows submitted later use it."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ...ledger import PaidTerms
from ..activation import activate
from ..contracts import FallbackReason, Profile, Role
from .load import ConfigError, digest, load, parse
from .cloud import Vendor, vendors
from .schema import Assignment, Limits, Price, Provider, Target, WorkflowConfig

FIXED_LIMITS = frozenset({"max_cost_microusd", "max_month_cost_microusd"})  # part of `CloudEdit`
MAX_COST_MICROUSD = 1_000_000_000
EDITABLE_LIMITS = tuple(name for name in Limits.model_fields if name not in FIXED_LIMITS)
MAX_LIMIT = 100_000_000
REPLACE_ATTEMPTS, REPLACE_WAIT_SECONDS = 5, 0.05  # Windows refuses to replace a file while another program reads it


class EditConflict(ValueError):
    """The configuration is not the one the edit was made from."""


class EditFailed(OSError):
    """The file could not be written. Nothing was saved, and the message names no path."""


class _Edit(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FallbackEdit(_Edit):
    target: str = Field(max_length=64)
    reasons: list[FallbackReason] = Field(min_length=1, max_length=3)


class RoleEdit(_Edit):
    role: Role
    primary: str = Field(max_length=64)
    fallbacks: list[FallbackEdit] = Field(default_factory=list, max_length=10)


class CloudEdit(_Edit):
    """Which cloud providers may be used, and on what terms. An empty list ends the consent."""
    vendors: list[Vendor] = Field(max_length=10)
    share_source: bool = False
    max_cost_microusd: int = Field(ge=0, le=MAX_COST_MICROUSD)
    max_month_cost_microusd: int = Field(ge=0, le=MAX_COST_MICROUSD)


class ConfigEdit(_Edit):
    base_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    profile: Profile
    roles: list[RoleEdit] = Field(max_length=6)
    limits: dict[str, int] = Field(default_factory=dict, max_length=len(EDITABLE_LIMITS))
    cloud: CloudEdit | None = None  # None leaves everything about cloud providers as it is


def target_id(target: Target) -> str:
    """Names one target with all its limits: the same model with another context is another target. With another price
    it is the same one."""
    return hashlib.sha256(json.dumps(target.model_dump(mode="json", exclude={"price"}), sort_keys=True).encode()
                          ).hexdigest()[:16]


def known_targets(config: WorkflowConfig) -> dict[str, Target]:
    """Every model the file names, used by a role or not."""
    return {target_id(t): t for t in (*(t for a in config.assignments for t in a.targets), *config.models)}


def cloud_provider(config: WorkflowConfig, vendor: str) -> Provider | None:
    return next((p for p in config.providers if p.vendor == vendor), None)


def catalog_targets(config: WorkflowConfig, vendor: str) -> dict[str, Target]:
    """The catalog's models of one provider, whether it is switched on or not."""
    v, known = vendors()[vendor], cloud_provider(config, vendor)
    targets = (Target(provider_id=known.id if known else vendor, model_id=m.model_id, context_limit=m.context_limit,
                      max_output_tokens=m.max_output_tokens, json_schema="supported",
                      price=Price(input_microusd=m.input_microusd, output_microusd=m.output_microusd,
                                  source=v.price_source, checked_on=v.checked_on)) for m in v.models)
    return {target_id(t): t for t in targets}


def _catalog(config: WorkflowConfig, providers: Iterable[Mapping[str, Any]]) -> dict[str, Target]:
    return {k: t for p in providers if p.get("vendor") for k, t in catalog_targets(config, p["vendor"]).items()}


def _dump(target: Target) -> dict[str, Any]:
    return target.model_dump(mode="json", exclude_unset=True)


def apply(config: WorkflowConfig, edit: ConfigEdit) -> WorkflowConfig:
    """The edited configuration, validated like a file. Raises ConfigError with every rule it breaks."""
    if edit.base_sha256 != digest(config):
        raise EditConflict("the configuration changed since this page read it; nothing was saved")
    content = _with_cloud(config, config.model_dump(mode="json", exclude_unset=True), edit.cloud)
    in_use = {p["id"]: p["locality"] for p in content.get("providers", ())}
    offered = _catalog(config, content.get("providers", ()))
    # the catalog last: a model it offers is saved with the catalog's present price
    known, wanted = {**known_targets(config), **offered}, {r.role: r for r in edit.roles}
    if len(wanted) != len(edit.roles) or set(wanted) != {a.role for a in config.assignments}:
        raise ConfigError("an edit names each configured role once; roles are added or removed in the file")
    _check_limits(edit.limits, config.limits)

    def pick(ident: str) -> Target:
        if ident not in known:
            raise ConfigError(f"target {ident} is not in the configuration; new models are added in the file")
        if known[ident].provider_id not in in_use:
            raise ConfigError(f"{known[ident].label} is still chosen for a role, but its provider is switched off; choose "
                              "another model for that role")
        return known[ident]

    assignments = [_assigned(a, stored, pick(wanted[a.role].primary),
                             [(pick(f.target), f.reasons) for f in wanted[a.role].fallbacks], in_use, known)
                   for a, stored in zip(config.assignments, content["assignments"], strict=True)]
    used = {json.dumps(t, sort_keys=True) for a in assignments for t in _named(a)}
    spare = [_dump(t) for ident, t in known_targets(config).items() if t.provider_id in in_use and ident not in offered]
    content["models"] = [t for t in spare if json.dumps(t, sort_keys=True) not in used]
    if not content["models"]:
        del content["models"]
    limits = {**content.get("limits", {}), **{k: v for k, v in edit.limits.items() if v != getattr(config.limits, k)}}
    return parse(json.dumps({**content, "profile": edit.profile, "assignments": assignments, "limits": limits}))


def _assigned(a: Assignment, stored: dict[str, Any], primary: Target, fallbacks: list[tuple[Target, list[FallbackReason]]],
              locality: Mapping[str, str], known: Mapping[str, Target]) -> dict[str, Any]:
    """One role after the edit. Other starting or escalation targets stay only while they are where the new model is:
    a role never changes between this machine and the cloud by itself."""
    def beside(targets: Iterable[Target]) -> list[dict[str, Any]]:
        return [_dump(known[target_id(t)]) for t in targets
                if t.key != primary.key and locality.get(t.provider_id) == locality[primary.provider_id]]

    # a promoted target swaps places with the former model
    shortlist = beside(a.primary if t.key == primary.key else t for t in a.shortlist)
    larger = beside(a.escalation.targets) if a.escalation else []
    kept = {k: v for k, v in stored.items() if k not in ("shortlist", "escalation")}
    return {**kept, "primary": _dump(primary), **({"shortlist": shortlist} if shortlist else {}),
            **({"escalation": {**stored["escalation"], "targets": larger}} if larger else {}),
            "alternatives": [{"target": _dump(t), "reasons": list(dict.fromkeys(why))} for t, why in fallbacks]}


def _named(assignment: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [assignment["primary"], *assignment.get("shortlist", ()), *(x["target"] for x in assignment["alternatives"]),
            *((assignment.get("escalation") or {}).get("targets", ()))]


def _with_cloud(config: WorkflowConfig, content: dict[str, Any], edit: CloudEdit | None) -> dict[str, Any]:
    """The configuration with exactly the named cloud providers. Being named, receiving source code and being paid
    belong together: there is no cloud provider without consent and limits."""
    if edit is None:
        return content
    wanted = list(dict.fromkeys(edit.vendors))
    if wanted and not edit.share_source:
        raise ConfigError("a cloud provider needs your consent to receive issue texts, source code, changes and test output")
    if wanted and not (edit.max_cost_microusd and edit.max_month_cost_microusd):
        raise ConfigError("set a spending limit for one workflow and for a month")
    kept = [p for p, model in zip(content.get("providers", []), config.providers, strict=True)
            if model.vendor is None or model.vendor in wanted]
    added = [{"id": v, "kind": "cloud", "vendor": v, "locality": "cloud", "origin": vendors()[v].origin,
              "api_prefix": vendors()[v].api_prefix} for v in wanted if cloud_provider(config, v) is None]
    if {p["id"] for p in added} & {p["id"] for p in kept}:
        raise ConfigError("the file already uses this provider's name for something else")
    providers = [*kept, *added]
    data, ids = content.get("data", {}), {p["id"] for p in providers}
    cloud = [p["id"] for p in providers if p.get("vendor")]  # the ones the consent named
    others = [i for i in config.data.source_to if i in ids and i not in cloud]
    limits = {**content.get("limits", {}), **({"max_cost_microusd": edit.max_cost_microusd,
                                               "max_month_cost_microusd": edit.max_month_cost_microusd} if cloud else {})}
    return {**content, "providers": providers, "data": {**data, "source_to": [*others, *cloud]}, "limits": limits,
            "allow_cloud": any(p["locality"] == "cloud" for p in providers), "allow_paid": bool(cloud)}


def _check_limits(limits: Mapping[str, int], now: Limits) -> None:
    for name, value in limits.items():
        if name not in EDITABLE_LIMITS:
            raise ConfigError(f"limits.{name} cannot be changed here")
        if value != getattr(now, name) and not 1 <= value <= MAX_LIMIT:
            raise ConfigError(f"limits.{name}: use a whole number from 1 to {MAX_LIMIT}")


def changes(before: WorkflowConfig, after: WorkflowConfig) -> list[dict[str, str]]:
    """What a person is about to change, in words."""
    out: list[tuple[str, str, str]] = [("Profile", before.profile, after.profile)]
    for old, new in zip(before.assignments, after.assignments, strict=True):
        out.append((f"{old.role}: model", _name(old.primary), _name(new.primary)))
        out.append((f"{old.role}: fallbacks", _fallbacks(old), _fallbacks(new)))
        out.append((f"{old.role}: other starting models", _names(old.shortlist), _names(new.shortlist)))
        out.append((f"{old.role}: larger models", _names(old.escalation.targets if old.escalation else ()),
                    _names(new.escalation.targets if new.escalation else ())))
    out.append(("Cloud providers that receive source code", _clouds(before), _clouds(after)))
    if after.allow_paid:
        out += [(name, _usd(getattr(before.limits, k)), _usd(getattr(after.limits, k)))
                for name, k in (("Spending limit for one workflow", "max_cost_microusd"),
                                ("Spending limit for a month", "max_month_cost_microusd"))]
    out += [(f"limits: {k}", str(getattr(before.limits, k)), str(getattr(after.limits, k))) for k in EDITABLE_LIMITS]
    prices, catalog = known_targets(before), _catalog(before, [p.model_dump() for p in before.providers])
    out += [(f"price of {t.label}", _price(prices[k]), _price(t)) for k, t in known_targets(after).items() if k in prices]
    out += [(f"provider {p.id}: its own settings in the file", _own(p), "removed; they can only be added again in the file")
            for p in before.providers if _own(p) and p.id not in {x.id for x in after.providers}]
    kept = known_targets(after)
    out += [("no longer in the file", _name(t), "removed; it can only be added again in the file")
            for ident, t in known_targets(before).items() if ident not in kept and ident not in catalog]
    return [{"field": f.replace("_", " "), "before": a, "after": b} for f, a, b in out if a != b]


def _names(targets: tuple[Target, ...]) -> str:
    return ", ".join(t.label for t in targets) or "none"


def _clouds(config: WorkflowConfig) -> str:
    return ", ".join(vendors()[p.vendor].name for p in config.providers if p.vendor) or "none"


def _usd(microusd: int) -> str:
    return f"${microusd // 1_000_000}.{f'{microusd % 1_000_000:06d}'.rstrip('0'):0<2}"


def _price(t: Target) -> str:
    return f"{_usd(t.price.input_microusd)} in, {_usd(t.price.output_microusd)} out" if t.price else "none"


def _own(p: Provider) -> str:
    """What a person wrote for a cloud provider that switching it on again does not bring back."""
    if not p.vendor:
        return ""
    standard = {"kind", "vendor", "locality", "origin", "api_prefix"} | ({"id"} if p.id == p.vendor else set())
    own = p.model_dump(mode="json", exclude_unset=True, exclude=standard)
    return ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in own.items())


def _fallbacks(a: Assignment) -> str:
    return ", ".join(f"{_name(x.target)} when {' or '.join(x.reasons)}" for x in a.alternatives) or "none"


def _name(t: Target) -> str:
    return f"{t.label}, context {t.context_limit}, output {t.max_output_tokens}"


class ConfigStore:
    """The configuration in use and the file it came from. Everyone who starts something reads `current`."""

    def __init__(self, config: WorkflowConfig | None, path: Path | None = None, history: Path | None = None):
        self._config, self.path, self.history = config, path.resolve() if path else None, history
        self._given = path.absolute() if path else None  # a link may lead somewhere else later
        self._lock = threading.Lock()

    @property
    def current(self) -> WorkflowConfig | None:
        return self._config

    def paid_terms(self) -> PaidTerms | None:
        """What applies to paid requests now, also of workflows that were started on other terms."""
        c = self._config
        if c is None:
            return None
        allowed = frozenset(str(p.vendor) for p in c.providers if p.vendor and c.allow_paid and p.id in c.data.source_to)
        return PaidTerms(allowed, c.limits.max_cost_microusd, c.limits.max_month_cost_microusd)

    @property
    def not_editable(self) -> str | None:
        if self._config is None:
            return "No configuration is loaded."
        return None if self.path else "The server was not started from a configuration file."

    def check(self, edit: ConfigEdit) -> tuple[WorkflowConfig, WorkflowConfig]:
        """(current, edited). Validates and checks activation; writes nothing and contacts nothing."""
        config = self._config
        if config is None or self.not_editable:
            raise ConfigError(self.not_editable or "no configuration is loaded")
        edited = apply(config, edit)
        activate(edited, os.environ)
        return config, edited

    def save(self, edit: ConfigEdit) -> WorkflowConfig:
        with self._lock:
            before, edited = self.check(edit)
            assert self.path is not None and self._given is not None
            if self._given.resolve() != self.path or digest(load(self.path)) != digest(before):
                raise EditConflict("the file was changed outside the dashboard; restart the server to use it. "
                                   "Nothing was saved")
            try:
                if self.history is not None:
                    _write(self.history / f"{digest(before)[:16]}.json", before)
                _write(self.path, edited)
            except OSError as e:
                raise EditFailed("The configuration file could not be written; it may be read-only or open in another "
                                 "program. Nothing was saved") from e
            self._config = edited
            return edited


def set_execution(path: Path, execution: str, history: Path) -> bool:
    """The protection chosen in the setup window. The version before it is kept, as after every other change."""
    before = load(path)
    if before.execution == execution:
        return False
    after = WorkflowConfig.model_validate_json(
        json.dumps({**before.model_dump(mode="json", exclude_unset=True), "execution": execution}))
    _write(history / f"{digest(before)[:16]}.json", before)
    _write(path, after)
    return True


def _write(path: Path, config: WorkflowConfig) -> None:
    """Whole or not at all: a reader never finds half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(config.model_dump(mode="json", exclude_unset=True), indent=2) + "\n")
            f.flush()
            os.fsync(f.fileno())
        if path.exists():
            shutil.copymode(path, temporary)  # a temporary file is private; the original may not have been
        _replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _replace(temporary: str, path: Path) -> None:
    for attempt in range(1, REPLACE_ATTEMPTS + 1):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if attempt == REPLACE_ATTEMPTS:
                raise
            time.sleep(REPLACE_WAIT_SECONDS)
