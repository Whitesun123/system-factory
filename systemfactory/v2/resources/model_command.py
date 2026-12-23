"""`python -m systemfactory models status|load|unload --config FILE`: the same rules as an automatic change."""
from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from ... import llm
from ..activation import activate
from ..config.load import ConfigError, load
from ..config.schema import WorkflowConfig
from ..providers.service import connect, manager_for, verifier
from .device import DeviceError, DeviceSlot
from .register import RegisterDamaged

SLOT_SECONDS = 30.0
STATUS_SECONDS = 5.0


def run(action: str, file: Path, role: str | None) -> int:
    try:
        config = load(file)
        activate(config, os.environ)
        result = _status(config) if action == "status" else _load(config, role) if action == "load" else _unload(config)
    except (ConfigError, DeviceError, RegisterDamaged, llm.ProviderError, LookupError) as e:
        print(llm.redact(str(e)), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


def _status(config: WorkflowConfig) -> list[dict[str, Any]]:
    out = []
    for p in config.providers:
        adapter = connect(p)
        found, known = adapter.discover(timeout=STATUS_SECONDS), DeviceSlot().models.server(adapter.base_url)
        out.append({"provider": p.id, "managed": adapter.manages, "status": found.status, "detail": found.safe_detail,
                    "models": [{"id": m.model.model_id, "state": m.residency, "asleep": m.asleep,
                                "loaded_by_system_factory": known.owns(m.model.model_id, m.server_run)}
                               for m in found.models],
                    "unfinished_change": asdict(known.pending) if known.pending else None})
    return out


def _load(config: WorkflowConfig, role: str | None) -> dict[str, Any]:
    target = next((a.primary for a in config.assignments if a.role == role), None)
    if target is None:
        raise ConfigError("models load needs --role with a role that the configuration assigns a model to")
    endpoint = next(p for p in config.providers if p.id == target.provider_id)
    adapter = connect(endpoint)
    manager = manager_for(adapter, config.resources, None)
    with _Held(adapter.base_url, target.model_id):
        return {"model": target.label, **manager.make_ready(
            target, verifier(target, needs_schema=False), timeout=float(endpoint.load_timeout_seconds),
            should_stop=lambda: None)}


def _unload(config: WorkflowConfig) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for p in config.providers:
        if p.manage_models:
            adapter = connect(p)
            with _Held(adapter.base_url, None):
                out[p.id] = {"unloaded": manager_for(adapter, config.resources, None).release(
                    timeout=float(p.load_timeout_seconds), should_stop=lambda: None)}
    return out


class _Held:
    """The device slot for the length of one command."""

    def __init__(self, base_url: str, model: str | None):
        self._call = {"call_id": f"command:{os.getpid()}:{int(time.time())}", "model": model, "base_url": base_url}

    def __enter__(self) -> None:
        self._grant = DeviceSlot().acquire(self._call, timeout=SLOT_SECONDS, check=lambda: None,
                                           settles=self._call["base_url"])

    def __exit__(self, *exc: object) -> None:
        self._grant.release(completion_known=True)  # no generation ran; an open change has its own record
