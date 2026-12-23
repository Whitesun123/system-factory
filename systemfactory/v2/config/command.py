"""`python -m systemfactory config check|legacy|discover`. Only `discover` opens a connection, and only for metadata."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from ...config import Settings
from ..activation import activate
from ..providers.service import connect
from .legacy import preview
from .load import ConfigError, load, summary
from .schema import WorkflowConfig

DISCOVERY_SECONDS = 5.0


def run(action: str, file: str | None, settings: Settings, max_output_tokens: int | None) -> int:
    try:
        if action == "legacy":
            return _legacy(settings, max_output_tokens)
        if file is None:
            raise ConfigError(f"config {action} needs a file")
        config = load(Path(file))
        return _check(config) if action == "check" else _discover(config)
    except ConfigError as e:
        print(e, file=sys.stderr)
        return 1


def _show(value: Any) -> None:
    print(json.dumps(value, indent=2))


def _legacy(settings: Settings, max_output_tokens: int | None) -> int:
    result = preview(settings, max_output_tokens=max_output_tokens)
    for line in (*(f"unresolved: {u}" for u in result.unresolved), *(f"note: {n}" for n in result.notes)):
        print(line, file=sys.stderr)
    if result.config is None:
        return 1
    _show(result.config.model_dump(mode="json", exclude_none=True))
    return 0


def _check(config: WorkflowConfig) -> int:
    _show({**summary(config), "not_acted_on_yet": list(activate(config, os.environ).inactive)})
    return 0


def _discover(config: WorkflowConfig) -> int:
    activate(config, os.environ)  # an endpoint that could not be used is not contacted either
    ready = True
    for endpoint in config.providers:
        found = connect(endpoint).discover(timeout=DISCOVERY_SECONDS)
        ready = ready and found.status == "ready"
        _show({"provider": found.provider_id, "status": found.status, "detail": found.safe_detail,
               "models": [{"id": m.model.model_id, "digest": m.model.digest, "quantization": m.model.quantization,
                           "context_tokens": m.context_tokens, "residency": m.residency,
                           "json_schema": m.json_schema} for m in found.models]})
    return 0 if ready else 1
