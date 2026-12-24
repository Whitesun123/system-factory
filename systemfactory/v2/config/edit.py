"""Change the operator's configuration from the dashboard, within what the operator already allowed.

An edit chooses among the targets that the file already names, orders the fallbacks, picks the profile and sets the local
limits. It cannot add or change a provider, an address, a credential reference, a model, who receives source code, the
cost limit, or anything about cloud and paid access: those are changed in the file, by the person who runs the server.
The result passes the same validation and activation check as a file, and only workflows submitted later use it."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..activation import activate
from ..contracts import FallbackReason, Profile, Role
from .load import ConfigError, digest, load, parse
from .schema import Assignment, Limits, Target, WorkflowConfig

FIXED_LIMITS = frozenset({"max_cost_microusd"})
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


class ConfigEdit(_Edit):
    base_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    profile: Profile
    roles: list[RoleEdit] = Field(max_length=6)
    limits: dict[str, int] = Field(default_factory=dict, max_length=len(EDITABLE_LIMITS))


def target_id(target: Target) -> str:
    """Names one target with all its limits: the same model with another context is another target."""
    return hashlib.sha256(json.dumps(target.model_dump(mode="json"), sort_keys=True).encode()).hexdigest()[:16]


def known_targets(config: WorkflowConfig) -> dict[str, Target]:
    return {target_id(t): t for a in config.assignments for t in a.targets}


def apply(config: WorkflowConfig, edit: ConfigEdit) -> WorkflowConfig:
    """The edited configuration, validated like a file. Raises ConfigError with every rule it breaks."""
    if edit.base_sha256 != digest(config):
        raise EditConflict("the configuration changed since this page read it; nothing was saved")
    known, wanted = known_targets(config), {r.role: r for r in edit.roles}
    if len(wanted) != len(edit.roles) or set(wanted) != {a.role for a in config.assignments}:
        raise ConfigError("an edit names each configured role once; roles are added or removed in the file")
    _check_limits(edit.limits, config.limits)

    def pick(ident: str) -> dict[str, Any]:
        if ident not in known:
            raise ConfigError(f"target {ident} is not in the configuration; new models are added in the file")
        return known[ident].model_dump(mode="json", exclude_unset=True)

    content = config.model_dump(mode="json", exclude_unset=True)
    assignments = []
    for a, stored in zip(config.assignments, content["assignments"], strict=True):
        change, primary = wanted[a.role], known.get(wanted[a.role].primary)
        shortlist = [a.primary if t == primary else t for t in a.shortlist]  # a promoted target swaps places
        assignments.append({
            **stored, "primary": pick(change.primary),
            **({"shortlist": [t.model_dump(mode="json", exclude_unset=True) for t in shortlist]} if shortlist else {}),
            "alternatives": [{"target": pick(f.target), "reasons": list(dict.fromkeys(f.reasons))} for f in change.fallbacks]})
    limits = {**content.get("limits", {}), **{k: v for k, v in edit.limits.items() if v != getattr(config.limits, k)}}
    return parse(json.dumps({**content, "profile": edit.profile, "assignments": assignments, "limits": limits}))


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
    out += [(f"limits: {k}", str(getattr(before.limits, k)), str(getattr(after.limits, k))) for k in EDITABLE_LIMITS]
    kept = known_targets(after)
    out += [("no longer in the file", _name(t), "removed; it can only be added again in the file")
            for ident, t in known_targets(before).items() if ident not in kept]
    return [{"field": f.replace("_", " "), "before": a, "after": b} for f, a, b in out if a != b]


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
