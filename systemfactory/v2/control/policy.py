"""Effective workflow policy: one validated decision about runtime, roles and execution trust, made at submission.

The v1 entry points merge caller options over runtime defaults. This module checks the merged request before any
work is created and returns an immutable record that the workflow stores. It performs no I/O: callers supply the
reviewer classification and the fixture evidence.

Rules (see docs/v2/DECISIONS.md D03, D04 and D14):
- The runtime decides the coder. A simulated runtime never dispatches a model; a real runtime never runs a
  simulated coder. Unknown coders and reviewers are rejected.
- Reviewer names are unique. Simulated top-up is allowed only for an all-simulated panel in the simulated runtime,
  so a requested real reviewer is never replaced by a simulation.
- Execution is untrusted unless every executed input is a known fixture: a built-in sample on the managed demo
  repository with no model output, or an explicit declaration by a Python caller. Untrusted execution requires the
  Docker backend with isolation, or the one built into Windows where the person chose it for the desktop program (D110).
  A request cannot choose it, and an override that contradicts this is an error, never a downgrade.
- The Python-only declaration is the caller's statement that every executed input is a fixture. It is refused when
  any role is a real model (M1.6): model-generated code, checks and probes always run in the container, whoever
  submits the workflow. Test doubles for model roles therefore run in Docker too.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any, Literal, cast, get_args
from urllib.parse import urlsplit

POLICY_VERSION = 1

Trust = Literal["trusted-fixture", "untrusted"]
Backend = Literal["local", "docker", "appcontainer"]
RoleExecution = Literal["simulated", "real-local", "real-cloud", "real-external"]
ROLE_EXECUTIONS: frozenset[str] = frozenset(get_args(RoleExecution))

SIMULATED_CODERS = frozenset({"simulated-repair", "simulated-stubborn"})
REAL_CODERS: Mapping[str, RoleExecution] = {"ollama": "real-local", "model": "real-local"}
RUNTIME_MODE: Mapping[str, Literal["simulated", "real"]] = {"simulated": "simulated", "ollama": "real", "v2": "real"}
# adapters that read their target from a stored v2 configuration exist only in the runtime that has one
CONFIGURED_ADAPTERS = frozenset({"model", "reviewer-a", "reviewer-b"})
ISOLATED_BACKENDS = frozenset({"docker", "appcontainer"})
BACKENDS = ISOLATED_BACKENDS | {"local"}
MODEL_KEYS = frozenset({"coder", "reviewer_a", "reviewer_b"})
REVIEWER_MODEL_KEY = {"ollama-a": "reviewer_a", "ollama-b": "reviewer_b",
                      "reviewer-a": "reviewer_a", "reviewer-b": "reviewer_b"}

KNOWN_OPTIONS = frozenset({
    "runtime", "coder", "coder_feedback", "coder_max_turns", "reviewers", "allow_simulated_reviewers",
    "ollama_url", "llm_timeout", "models", "execution", "require_isolation", "faults", "throttle_ms",
})
RESERVED_OPTIONS = frozenset({"policy", "v2"})


class PolicyError(ValueError):
    """The requested combination is unknown, contradictory or unsafe. Nothing was created."""


@dataclass(frozen=True, slots=True)
class RoleAssignment:
    role: Literal["coder", "reviewer"]
    adapter: str
    execution: RoleExecution
    model: str | None = None

    def to_record(self) -> dict[str, Any]:
        return {"role": self.role, "adapter": self.adapter, "execution": self.execution, "model": self.model}


@dataclass(frozen=True, slots=True)
class EffectivePolicy:
    runtime: str
    mode: Literal["simulated", "real", "mixed"]
    coder: RoleAssignment
    reviewers: tuple[RoleAssignment, ...]
    reviewer_top_up: bool
    trust: Trust
    trust_basis: str
    backend: Backend
    require_isolation: bool
    labels: tuple[str, ...]
    config_sha256: str | None = None  # the v2 configuration the workflow is bound to

    def to_record(self) -> dict[str, Any]:
        record = {
            "version": POLICY_VERSION, "runtime": self.runtime, "mode": self.mode,
            "coder": self.coder.to_record(), "reviewers": [r.to_record() for r in self.reviewers],
            "reviewer_top_up": self.reviewer_top_up, "trust": self.trust, "trust_basis": self.trust_basis,
            "execution": {"backend": self.backend, "require_isolation": self.require_isolation},
            "labels": list(self.labels),
        }
        return record if self.config_sha256 is None else {**record, "config_sha256": self.config_sha256}

    def apply(self, merged: Mapping[str, Any]) -> dict[str, Any]:
        """Return new workflow options whose policy-controlled keys carry the validated values."""
        return {
            **merged, "runtime": self.runtime, "coder": self.coder.adapter,
            "reviewers": [r.adapter for r in self.reviewers], "allow_simulated_reviewers": self.reviewer_top_up,
            "execution": self.backend, "require_isolation": self.require_isolation, "policy": self.to_record(),
        }


@dataclass(frozen=True, slots=True)
class Request:
    """Inputs to the policy decision. `requested` holds only what the caller supplied."""
    runtime: str
    requested: Mapping[str, Any]
    defaults: Mapping[str, Any]
    host_reviewers: tuple[str, ...]
    host_execution: str
    min_reviewers: int
    builtin_fixture: bool
    declared_trust: str | None = None
    isolation: str = "docker"  # the host's choice for untrusted code
    cloud_roles: frozenset[str] = frozenset()  # by the configuration: these model roles are asked in the cloud
    inactive: tuple[str, ...] = ()  # configured features this release does not act on, and models that propose: labels


def resolve(request: Request, classify_reviewer: Callable[[str], str | None]) -> EffectivePolicy:
    mode = RUNTIME_MODE.get(request.runtime)
    if mode is None:
        raise PolicyError(f"unknown runtime {request.runtime!r} (expected simulated or ollama)")
    req = request.requested
    _check_keys(req)
    _check_values(req)
    merged = merge_options(request.defaults, req)
    models = merged.get("models") or {}

    coder = _coder(mode, str(merged.get("coder", "simulated-repair")), models)
    reviewers, top_up = _reviewers(mode, request, merged, classify_reviewer, models)
    coder, reviewers = _located(coder, request.cloud_roles), tuple(_located(r, request.cloud_roles) for r in reviewers)
    real_roles = [r.adapter for r in (coder, *reviewers) if r.execution != "simulated"]
    trust, basis = _trust(request, real_roles)
    backend, isolation = _execution(trust, req, request.defaults, request.host_execution, request.isolation)
    executions = {r.execution == "simulated" for r in (coder, *reviewers)}
    effective_mode: Literal["simulated", "real", "mixed"] = (
        "mixed" if len(executions) > 1 else ("simulated" if executions == {True} else "real"))
    _check_adapters(request.runtime, coder, reviewers)
    labels = (*_labels(merged, request.declared_trust), *request.inactive)
    return EffectivePolicy(request.runtime, effective_mode, coder, reviewers, top_up, trust, basis, backend,
                           isolation, labels, (merged.get("v2") or {}).get("sha256"))


def _located(role: RoleAssignment, cloud: frozenset[str]) -> RoleAssignment:
    key = "coder" if role.role == "coder" else REVIEWER_MODEL_KEY.get(role.adapter)
    return replace(role, execution="real-cloud") if role.execution == "real-local" and key in cloud else role


def _check_adapters(runtime: str, coder: RoleAssignment, reviewers: tuple[RoleAssignment, ...]) -> None:
    for role in (coder, *reviewers):
        if (role.adapter in CONFIGURED_ADAPTERS) != (runtime == "v2"):
            raise PolicyError(f"adapter {role.adapter!r} cannot be used with runtime {runtime!r}: a v2 configuration "
                              "assigns every model role, and only it can")


def merge_options(defaults: Mapping[str, Any], requested: Mapping[str, Any]) -> dict[str, Any]:
    """Caller options over runtime defaults; `models` merges per role so unchanged roles keep their disclosure."""
    merged = {**defaults, **requested}
    if isinstance(defaults.get("models"), Mapping) and isinstance(requested.get("models"), Mapping):
        merged["models"] = {**defaults["models"], **requested["models"]}
    return merged


def _check_keys(req: Mapping[str, Any]) -> None:
    reserved = sorted(RESERVED_OPTIONS & set(req))
    if reserved:
        raise PolicyError(f"option(s) {', '.join(reserved)} are computed by System Factory and cannot be supplied")
    unknown = sorted(set(req) - KNOWN_OPTIONS)
    if unknown:
        raise PolicyError(f"unknown workflow option(s): {', '.join(unknown)}")


def _check_values(req: Mapping[str, Any]) -> None:
    for key in ("coder_feedback", "allow_simulated_reviewers", "require_isolation"):
        if key in req and not isinstance(req[key], bool):
            raise PolicyError(f"option {key} must be true or false")
    if "coder" in req and not isinstance(req["coder"], str):
        raise PolicyError("option coder must be a name")
    if "execution" in req and req["execution"] not in BACKENDS:
        raise PolicyError(f"unknown execution backend {req['execution']!r} (expected local or docker)")
    if "reviewers" in req:
        names = req["reviewers"]
        if not isinstance(names, (list, tuple)) or not all(isinstance(n, str) and n.strip() for n in names):
            raise PolicyError("option reviewers must be a list of adapter names")
    if "faults" in req:
        faults = req["faults"]
        if not isinstance(faults, Mapping) or not all(
                isinstance(k, str) and _is_int(v) and v >= 0 for k, v in faults.items()):
            raise PolicyError("option faults must map step names to non-negative counts")
    if "throttle_ms" in req and not (_is_int(req["throttle_ms"]) and req["throttle_ms"] >= 0):
        raise PolicyError("option throttle_ms must be a non-negative integer")
    if "coder_max_turns" in req and not (_is_int(req["coder_max_turns"]) and req["coder_max_turns"] > 0):
        raise PolicyError("option coder_max_turns must be a positive integer")
    if "llm_timeout" in req and not (_is_number(req["llm_timeout"]) and req["llm_timeout"] > 0):
        raise PolicyError("option llm_timeout must be a positive number of seconds")
    if "models" in req:
        _check_models(req["models"])
    if "ollama_url" in req:
        _check_url(req["ollama_url"])


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_models(models: Any) -> None:
    if not isinstance(models, Mapping) or not set(models) <= MODEL_KEYS:
        raise PolicyError(f"option models may only name {', '.join(sorted(MODEL_KEYS))}")
    for key, value in models.items():
        if not isinstance(value, str) or not value or any(c.isspace() for c in value):
            raise PolicyError(f"model for {key} must be a non-empty identifier without spaces")


def _check_url(url: Any) -> None:
    if not isinstance(url, str):
        raise PolicyError("option ollama_url must be a URL")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise PolicyError("option ollama_url must be an http(s) URL with a host")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise PolicyError("option ollama_url must not contain credentials, a query or a fragment")


def _coder(mode: str, name: str, models: Mapping[str, str]) -> RoleAssignment:
    if name in SIMULATED_CODERS:
        if mode == "real":
            raise PolicyError(f"coder {name!r} is a simulation but the runtime is real; use runtime=simulated")
        return RoleAssignment("coder", name, "simulated")
    if name in REAL_CODERS:
        if mode == "simulated":
            raise PolicyError(f"coder {name!r} performs real inference but the runtime is simulated; "
                              "use runtime=ollama")
        return RoleAssignment("coder", name, REAL_CODERS[name], models.get("coder"))
    known = ", ".join(sorted({*SIMULATED_CODERS, *REAL_CODERS}))
    raise PolicyError(f"unknown coder {name!r} (expected one of {known})")


def _reviewers(mode: str, request: Request, merged: Mapping[str, Any],
               classify: Callable[[str], str | None],
               models: Mapping[str, str]) -> tuple[tuple[RoleAssignment, ...], bool]:
    # An empty list means "the default panel": the runtime's own panel, and the host setting only for simulation.
    # The real runtime must never fall back to the host list, which defaults to simulated reviewers.
    fallback = request.defaults.get("reviewers") or (request.host_reviewers if mode == "simulated" else ())
    names = [n.strip() for n in (request.requested.get("reviewers") or fallback)]
    if not names:
        raise PolicyError("no reviewer adapters are configured")
    duplicates = sorted({n for n in names if names.count(n) > 1})
    if duplicates:
        raise PolicyError(f"reviewer adapter(s) named more than once: {', '.join(duplicates)}; independent reviews "
                          "need distinct roles (two roles may still share one disclosed model)")
    assigned = []
    for name in names:
        execution = classify(name)
        if execution is None:
            raise PolicyError(f"unknown reviewer adapter {name!r}")
        if execution not in ROLE_EXECUTIONS:
            raise PolicyError(f"reviewer adapter {name!r} reported an unknown execution kind {execution!r}")
        model = models.get(REVIEWER_MODEL_KEY[name]) if name in REVIEWER_MODEL_KEY else None
        assigned.append(RoleAssignment("reviewer", name, cast(RoleExecution, execution), model))
    all_simulated = all(r.execution == "simulated" for r in assigned)
    permitted = mode == "simulated" and all_simulated
    asked = request.requested.get("allow_simulated_reviewers")
    if asked is True and not permitted:
        raise PolicyError("simulated reviewer top-up is only permitted for an all-simulated panel in the simulated "
                          "runtime; name every reviewer explicitly instead")
    top_up = permitted and merged.get("allow_simulated_reviewers", True) is not False
    if not top_up and len(assigned) < request.min_reviewers:
        raise PolicyError(f"{len(assigned)} reviewer(s) named but {request.min_reviewers} independent reviews are "
                          "required and no simulated substitute is permitted")
    return tuple(assigned), top_up


def _trust(request: Request, real_roles: list[str]) -> tuple[Trust, str]:
    declared = request.declared_trust
    if declared not in (None, "untrusted", "trusted-fixture"):
        raise PolicyError(f"unknown trust declaration {declared!r}")
    if declared == "trusted-fixture" and real_roles:
        raise PolicyError(f"a trusted-fixture declaration cannot cover model-generated output ({', '.join(real_roles)}"
                          "): model roles always execute in the Docker sandbox")
    if declared == "trusted-fixture":
        return "trusted-fixture", "declared by the Python caller: every executed input is a trusted fixture"
    if declared is None and request.builtin_fixture and not real_roles:
        return "trusted-fixture", "built-in sample issue on the managed demo repository, no model output executes"
    if real_roles:
        return "untrusted", f"model output from {', '.join(real_roles)} is executed"
    if declared == "untrusted":
        return "untrusted", "declared untrusted by the caller"
    return "untrusted", "issue or repository is not a built-in fixture"


def _execution(trust: Trust, req: Mapping[str, Any], defaults: Mapping[str, Any],
               host_execution: str, host_isolation: str) -> tuple[Backend, bool]:
    asked_backend, asked_isolation = req.get("execution"), req.get("require_isolation")
    if asked_backend == "appcontainer" and host_isolation != "appcontainer":
        raise PolicyError("the protection built into Windows is chosen in the setup window, not by a request")
    if trust == "untrusted":
        if asked_backend == "local" or asked_isolation is False:
            raise PolicyError("untrusted execution requires the docker backend with isolation; a local or "
                              "unisolated override is refused (declare a trusted fixture only for test doubles)")
        chosen = asked_backend or host_isolation
        if chosen not in ISOLATED_BACKENDS:
            raise PolicyError(f"untrusted code cannot run on {chosen!r}")
        return chosen, True  # type: ignore[return-value]
    backend = asked_backend or defaults.get("execution") or host_execution
    if backend not in BACKENDS:
        raise PolicyError(f"unknown execution backend {backend!r} (expected local or docker)")
    isolation = asked_isolation if asked_isolation is not None else bool(defaults.get("require_isolation", False))
    if isolation and backend not in ISOLATED_BACKENDS:
        raise PolicyError("require_isolation needs the docker backend, or the one built into Windows")
    return backend, isolation  # type: ignore[return-value]


def _labels(merged: Mapping[str, Any], declared_trust: str | None) -> tuple[str, ...]:
    labels = []
    if merged.get("coder") == "simulated-stubborn":
        labels.append("test-double:stubborn-coder")
    if merged.get("coder_feedback") is False:
        labels.append("ablation:coder-feedback-withheld")
    if any((merged.get("faults") or {}).values()):
        labels.append("demo:fault-injection")
    if merged.get("throttle_ms"):
        labels.append("demo:throttle")
    if declared_trust == "trusted-fixture":
        labels.append("trusted-fixture:declared")
    return tuple(labels)
