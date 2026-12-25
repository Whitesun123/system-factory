"""Turn a validated v2 configuration into the options and budget of one workflow. Contacts nothing.

Only what this release implements can be activated. A setting that would change where data goes, what is spent or what
a server does is refused when it is not implemented; a routing preference that is merely not acted on yet is listed as
inactive on the workflow, so nobody mistakes a configured fallback for a working one."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..llm import CLOUD_MODEL, cloud_model
from .config.load import ConfigError, credential, from_snapshot, snapshot
from .config.schema import WorkflowConfig

RUNTIME = "v2"
CODER = "model"
REVIEWERS: Mapping[str, str] = {"reviewer-a": "reviewer_a", "reviewer-b": "reviewer_b"}
WORK_ROLES = ("coder", "reviewer_a", "reviewer_b")
ACTIVE_ROLES = (*WORK_ROLES, "planner", "qa")  # without an assignment, planner and tester stay deterministic
# options a caller may still add to a configured workflow: labelled demos and ablations, never a target or a backend
CALLER_OPTIONS = frozenset({"coder_feedback", "faults", "throttle_ms"})


@dataclass(frozen=True)
class Activation:
    runtime: str
    defaults: dict[str, Any]
    budget: dict[str, Any]
    inactive: tuple[str, ...]
    proposers: tuple[str, ...] = ()  # labels of the planner and tester models in use
    cloud_roles: frozenset[str] = frozenset()  # their requests, with source code, go to a cloud provider


def activate(config: WorkflowConfig, environ: Mapping[str, str]) -> Activation:
    record = snapshot(config)
    budget = _budget(config)
    if config.mode == "simulated":
        return Activation("simulated", {"runtime": "simulated", "v2": record}, budget, ())
    _refuse_unimplemented(config)
    for provider in config.providers:
        credential(provider, environ)  # a missing secret is found now, not after the first step
    cloud = {p.id for p in config.providers if p.locality == "cloud"}
    models = {a.role: a.primary.model_id for a in config.assignments if a.role in WORK_ROLES}
    return Activation(RUNTIME, {
        "runtime": RUNTIME, "coder": CODER, "reviewers": list(REVIEWERS), "allow_simulated_reviewers": False,
        "execution": config.execution, "require_isolation": True, "models": models,
        "coder_max_turns": config.limits.max_coder_turns, "v2": record}, budget, _inactive(config),
        tuple(f"{a.role}:{a.primary.model_id}" for a in config.assignments if a.role in ("planner", "qa")),
        frozenset(a.role for a in config.assignments if a.primary.provider_id in cloud))


STEP_ROLES: Mapping[str, tuple[str, ...]] = {"coding": ("coder",), "review": ("reviewer_a", "reviewer_b"),
                                             "plan": ("planner",), "reproduce": ("qa",)}
PROPOSAL_SECONDS = 240  # these steps have short limits of their own; with a model they also wait for its replies


def load_allowance(options: Mapping[str, Any], step: str) -> int:
    """Seconds a step gets beside its own limit because System Factory may have to load the model of each of its roles,
    and because planning and testing ask a model at all. The workflow's own time limits are not extended."""
    if step not in STEP_ROLES or options.get("v2") is None:
        return 0
    try:
        config = from_snapshot(options["v2"])
    except ConfigError:
        return 0  # the step itself reports a damaged record
    managed = {p.id: p.load_timeout_seconds for p in config.providers if p.manage_models}
    asks = step in ("plan", "reproduce") and any(a.role in STEP_ROLES[step] for a in config.assignments)
    return (PROPOSAL_SECONDS if asks else 0) + sum(
        max(managed.get(t.provider_id, 0) for t in (a.primary, *a.shortlist, *(x.target for x in a.alternatives)))
        for a in config.assignments if a.role in STEP_ROLES[step])


def _refuse_unimplemented(config: WorkflowConfig) -> None:
    problems = []
    for p in config.providers:
        if p.locality == "cloud" and p.vendor is None:
            problems.append(f"provider {p.id}: a cloud provider must be one of the catalog (kind cloud with its vendor)")
        if p.manage_models and p.kind != "basalt":
            problems.append(f"provider {p.id}: model lifecycle control exists for Basalt only (manage_models)")
    cloud = any(p.locality == "cloud" for p in config.providers)
    if (config.allow_cloud or config.allow_paid) and not cloud:
        problems.append("allow_cloud and allow_paid have no cloud provider to apply to")
    if cloud and not config.allow_paid:
        problems.append("every cloud provider charges for its replies: allow_paid and cost limits are required")
    if config.resources.device_slots != 1:
        problems.append("device_slots: only one generation at a time is supported")
    ollama = {p.id for p in config.providers if p.kind == "ollama"}
    for name in sorted({t.model_id for a in config.assignments for t in a.targets
                        if t.provider_id in ollama and cloud_model(t.model_id)}):
        problems.append(f"model {name} {CLOUD_MODEL}")
    if problems:
        raise ConfigError("this configuration cannot be activated: " + "; ".join(problems))


def _inactive(config: WorkflowConfig) -> tuple[str, ...]:
    out = []
    for a in config.assignments:
        if a.role not in ACTIVE_ROLES:
            out.append(f"inactive:{a.role}-model")  # this role is deterministic today
            continue
        if a.escalation:
            out.append(f"inactive:{a.role}-escalation")
    return tuple(out)


def _budget(config: WorkflowConfig) -> dict[str, Any]:
    n = config.limits
    return {"max_wall_seconds": n.wall_seconds, "max_loop_seconds": n.loop_seconds,
            "max_iterations": n.max_iterations, "max_candidate_evals": n.max_candidates,
            "max_test_runs": n.max_test_runs, "max_llm_tokens": n.max_tokens,
            "max_cost_usd": n.max_cost_microusd / 1_000_000, "stall_window": n.stall_window,
            **({"max_month_cost_usd": n.max_month_cost_microusd / 1_000_000} if config.allow_paid else {})}
