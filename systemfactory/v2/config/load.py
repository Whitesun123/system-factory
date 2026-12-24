"""Trusted loading of a v2 configuration file, its immutable snapshot, and credential references.

A configuration comes from the host operator (the CLI), never from an HTTP client. It holds the NAME of an environment
variable, never a secret. Every message this module produces is safe to log: validation errors name the field and the
rule, not the value, because a mistyped file may hold a secret in the wrong place."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from . import keys
from .cloud import vendors
from .schema import Provider, WorkflowConfig

MAX_CONFIG_BYTES = 1024 * 1024


class ConfigError(ValueError):
    """The configuration cannot be used. Nothing was created or contacted."""


def parse(text: str) -> WorkflowConfig:
    try:
        json.loads(text, object_pairs_hook=_no_duplicates)
    except json.JSONDecodeError as e:
        raise ConfigError(f"not valid JSON (line {e.lineno}, column {e.colno})") from None
    try:
        return WorkflowConfig.model_validate_json(text)
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(str(p) for p in err['loc']) or 'configuration'}: {err['msg']}"
                             for err in e.errors(include_input=False, include_url=False, include_context=False))
        raise ConfigError(f"invalid configuration: {problems}") from None


def load(path: Path) -> WorkflowConfig:
    try:
        with open(path, "rb") as f:
            raw = f.read(MAX_CONFIG_BYTES + 1)
    except OSError as e:
        raise ConfigError(f"cannot read the configuration file: {e.strerror}") from None
    if len(raw) > MAX_CONFIG_BYTES:
        raise ConfigError(f"the configuration file is larger than {MAX_CONFIG_BYTES} bytes")
    try:
        return parse(raw.decode("utf-8-sig"))
    except UnicodeDecodeError:
        raise ConfigError("the configuration file is not UTF-8") from None


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """JSON silently keeps the last of two equal keys: refuse, so what was reviewed is what runs."""
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ConfigError("the configuration repeats a key within one object")
        out[key] = value
    return out


def digest(config: WorkflowConfig) -> str:
    return _digest(config.model_dump(mode="json"))


def _digest(content: Any) -> str:
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def snapshot(config: WorkflowConfig) -> dict[str, Any]:
    """The record a workflow stores. A resumed workflow runs from it, never from the file as it is later."""
    return {"sha256": digest(config), "config": config.model_dump(mode="json")}


def from_snapshot(record: Any) -> WorkflowConfig:
    if not isinstance(record, dict) or "config" not in record:
        raise ConfigError("the workflow has no v2 configuration snapshot")
    # over the content as stored: a field added to the schema since then must not make the record unusable
    if _digest(record["config"]) != record.get("sha256"):
        raise ConfigError("the stored v2 configuration does not match its recorded digest")
    return parse(json.dumps(record["config"]))


def credential(provider: Provider, environ: Mapping[str, str]) -> str | None:
    """Resolve a credential reference at the moment of use. The value is never stored, logged or exported."""
    if provider.credential_env is None:
        return _saved_key(provider)
    value = environ.get(provider.credential_env, "")
    if not value:
        raise ConfigError(f"provider {provider.id}: environment variable {provider.credential_env} is not set")
    if not value.isascii() or any(c.isspace() or not c.isprintable() for c in value):
        raise ConfigError(f"provider {provider.id}: {provider.credential_env} does not hold a usable header value")
    return value


def _saved_key(provider: Provider) -> str | None:
    if provider.vendor is None:
        return None
    try:
        key = keys.current().read(provider.vendor)
    except keys.KeyStoreError as e:
        raise ConfigError(f"provider {provider.id}: {e}") from e
    if key is None:
        raise ConfigError(f"provider {provider.id}: no API key for {vendors()[provider.vendor].name} is saved")
    return key


def credential_source(provider: Provider) -> str | None:
    """Where the credential comes from, in words. Never the credential."""
    if provider.credential_env:
        return f"from {provider.credential_env}"
    return "saved key" if provider.vendor else None


def summary(config: WorkflowConfig) -> dict[str, Any]:
    """What an operator needs to check before activation. No secret can be in it: the schema has no field for one."""
    return {
        "sha256": digest(config), "mode": config.mode, "profile": config.profile,
        "providers": [{"id": p.id, "kind": p.kind, "locality": p.locality, "endpoint": p.origin + p.api_prefix,
                       "credential": credential_source(p) or "none",
                       "receives_source": p.id in config.data.source_to} for p in config.providers],
        "roles": {a.role: {"target": a.primary.label, "context_limit": a.primary.context_limit,
                           "max_output_tokens": a.primary.max_output_tokens,
                           "shortlist": [t.label for t in a.shortlist],
                           "fallback": [{"target": t.target.label, "reasons": list(t.reasons)}
                                        for t in a.alternatives],
                           "escalation": [t.label for t in a.escalation.targets] if a.escalation else []}
                  for a in config.assignments},
        "models": [t.label for t in config.models],
        "limits": config.limits.model_dump(mode="json"),
    }
