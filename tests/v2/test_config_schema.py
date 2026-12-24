"""M1.2 v2 configuration: JSON parsing, cross-field rules and schema regeneration. Structure only, no loader."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from systemfactory.v2.config.__main__ import SCHEMA_PATH, schema_text
from systemfactory.v2.config.schema import WorkflowConfig

EXAMPLE = Path(SCHEMA_PATH).with_name("simulation.example.json")


def _assignment(role: str, provider: str = "local", model: str = "model-a", **extra: Any) -> dict:
    return {"role": role, "primary": _target(provider, model), **extra}


def _target(provider: str = "local", model: str = "model-a", **extra: Any) -> dict:
    return {"provider_id": provider, "model_id": model, "context_limit": 8192, "max_output_tokens": 512, **extra}


def _real(**overrides: Any) -> dict:
    cfg = {"schema_version": 2, "mode": "real",
           "providers": [{"id": "local", "kind": "basalt", "locality": "local", "origin": "http://127.0.0.1:8080",
                          "api_prefix": "/v1"}],
           "data": {"source_to": ["local"]},
           "assignments": [_assignment(r) for r in ("coder", "reviewer_a", "reviewer_b")]}
    cfg.update(overrides)
    return cfg


def _parse(cfg: dict) -> WorkflowConfig:
    return WorkflowConfig.model_validate_json(json.dumps(cfg))


def test_committed_schema_matches_the_model():
    assert SCHEMA_PATH.read_text(encoding="utf-8") == schema_text()


def test_simulation_example_parses_with_zero_spend_and_docker():
    cfg = WorkflowConfig.model_validate_json(EXAMPLE.read_text(encoding="utf-8"))
    assert (cfg.mode, cfg.execution, cfg.limits.max_cost_microusd, cfg.resources.device_slots) == (
        "simulated", "docker", 0, 1)
    assert cfg.providers == () and cfg.assignments == ()


def test_real_config_parses_and_is_immutable():
    cfg = _parse(_real())
    assert {a.role for a in cfg.assignments} == {"coder", "reviewer_a", "reviewer_b"}
    with pytest.raises(ValidationError):
        cfg.mode = "simulated"  # type: ignore[misc]


def test_two_reviewer_roles_may_share_one_model():
    cfg = _parse(_real(assignments=[_assignment("coder", model="c"), _assignment("reviewer_a", model="same"),
                                    _assignment("reviewer_b", model="same")]))
    assert cfg.assignments[1].primary == cfg.assignments[2].primary


def _mutate(path: str, value: Any) -> dict:
    cfg = _real()
    target: Any = cfg
    *parents, leaf = path.split(".")
    for key in parents:
        target = target[int(key)] if key.isdigit() else target[key]
    if leaf.isdigit():
        target[int(leaf)] = value
    else:
        target[leaf] = value
    return cfg


@pytest.mark.parametrize("cfg, message", [
    ({**_real(), "mode": "simulated"}, "simulation cannot enable inference"),
    ({**_real(), "assignments": [_assignment("coder"), _assignment("reviewer_a")]}, "requires a coder and two reviewer"),
    ({**_real(), "assignments": [_assignment("coder")] + [_assignment("reviewer_a")] * 2}, "must be unique"),
    ({**_real(), "providers": _real()["providers"] * 2}, "must be unique"),
    ({**_real(), "allow_paid": True}, "positive cost limit"),
    (_mutate("assignments.0.primary.max_output_tokens", 8192), "room for input"),
    (_mutate("assignments.0.primary.provider_id", "missing"), "unknown primary provider"),
    (_mutate("providers.0.locality", "cloud"), "cloud endpoints require permission"),
    (_mutate("providers.0.kind", "cloud"), "names its vendor"),
    (_mutate("assignments.0.alternatives", [{"target": _target(),
                                             "reasons": ["unavailable"]}]), "duplicate fallback"),
    (_mutate("assignments.0.alternatives", [{"target": _target("nope", "b"),
                                             "reasons": ["unavailable"]}]), "unknown fallback provider"),
])
def test_cross_field_rules(cfg, message):
    with pytest.raises(ValidationError, match=message):
        _parse(cfg)


@pytest.mark.parametrize("path, value", [
    ("providers.0.origin", "http://user:pw@127.0.0.1:8080"),   # credentials
    ("providers.0.origin", "http://127.0.0.1:8080/v1"),        # path belongs in api_prefix
    ("providers.0.origin", "ftp://127.0.0.1"),
    ("providers.0.api_prefix", "v1"),
    ("providers.0.credential_env", "lower_case"),
    ("providers.0.id", "-bad"),
    ("assignments.0.primary.model_id", "has space"),
    ("assignments.0.alternatives", [{"target": _target(model="b"), "reasons": ["timeout"]}]),
    ("assignments.0.primary.context_limit", "8192"),                    # strict: no string coercion
    ("schema_version", 1),
    ("execution", "local"),                                     # v2 configuration has no host execution mode
])
def test_structural_rejections(path, value):
    with pytest.raises(ValidationError):
        _parse(_mutate(path, value))


def test_unknown_fields_are_rejected_everywhere():
    for cfg in ({**_real(), "extra": 1}, _mutate("providers.0.token", "secret"), _mutate("limits", {"max_usd": 1})):
        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            _parse(cfg)


def test_cloud_requires_https_and_explicit_permission():
    cloud = {"id": "remote", "kind": "cloud", "locality": "cloud", "vendor": "anthropic",
             "origin": "https://api.anthropic.com", "api_prefix": "/v1", "credential_env": "REMOTE_KEY"}
    with pytest.raises(ValidationError, match="require permission"):
        _parse(_real(providers=[*_real()["providers"], cloud]))
    with pytest.raises(ValidationError, match="a key is never sent anywhere else"):
        _parse(_real(providers=[*_real()["providers"], {**cloud, "origin": "http://api.anthropic.com"}], allow_cloud=True))
    compatible = {k: v for k, v in cloud.items() if k != "vendor"} | {"kind": "openai_compatible",
                                                                      "origin": "http://api.example.invalid"}
    with pytest.raises(ValidationError, match="require permission"):
        _parse(_real(providers=[*_real()["providers"], compatible], allow_cloud=True))
    assert _parse(_real(providers=[*_real()["providers"], cloud], allow_cloud=True)).allow_cloud


def test_fallback_cannot_change_locality():
    cfg = _real(allow_cloud=True, providers=[*_real()["providers"], {
        "id": "remote", "kind": "openai_compatible", "locality": "cloud", "origin": "https://api.example.invalid"}])
    cfg = copy.deepcopy(cfg)
    cfg["assignments"][0]["alternatives"] = [{"target": _target("remote", "m"),
                                              "reasons": ["unavailable"]}]
    with pytest.raises(ValidationError, match="change of locality"):
        _parse(cfg)


def test_python_lists_are_refused_in_strict_mode_so_loaders_must_parse_json():
    # Documented consequence of strict=True: a future loader passes JSON text, not decoded Python lists.
    with pytest.raises(ValidationError):
        WorkflowConfig.model_validate(_real())
