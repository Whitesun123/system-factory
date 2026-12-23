"""Read-only mapping of the v1 environment settings to a v2 configuration. It activates nothing.

The result is a preview: what maps exactly becomes a configuration the operator can save and edit; what v2 cannot
express, or v1 never stated, is listed as unresolved instead of being guessed."""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from pydantic import ValidationError

from ...config import Settings
from .schema import Assignment, DataPolicy, Limits, Provider, Target, WorkflowConfig

PROVIDER_ID = "ollama"
LEGACY_PANEL = ["ollama-a", "ollama-b"]
DEFAULT_CONTEXT, DEFAULT_KEEP_ALIVE, DEFAULT_TIMEOUT = "12288", "10m", "300"


@dataclass(frozen=True)
class Preview:
    config: WorkflowConfig | None  # None while anything required is unresolved
    unresolved: tuple[str, ...]
    notes: tuple[str, ...]


def preview(settings: Settings, *, max_output_tokens: int | None = None,
            environ: Mapping[str, str] | None = None) -> Preview:
    env = os.environ if environ is None else environ
    if settings.runtime == "simulated":
        return Preview(WorkflowConfig(schema_version=2, mode="simulated", limits=_limits(settings)), (),
                       ("v1 simulated runtime: no provider or model is assigned",))
    if settings.runtime != "ollama":
        return Preview(None, (f"SF_RUNTIME={settings.runtime!r} is not a known runtime",), ())
    unresolved, notes = [], ["the paid budget is not carried over: v2 defaults to zero spend"]
    if max_output_tokens is None:
        unresolved.append("max_output_tokens: v1 let a reply use the whole context window; choose an output limit")
    if "SF_REVIEWERS" in env and settings.reviewers != LEGACY_PANEL:
        unresolved.append("SF_REVIEWERS: the v1 real runtime ignores this list and custom reviewers have no v2 "
                          "adapter; unset it or assign reviewer_a and reviewer_b explicitly")
    if any(k.startswith("SF_REVIEWER_CMD_") for k in env):
        notes.append("command reviewers are not imported: v2 configuration never holds a shell command")
    if env.get("SF_ALLOW_PAID_INFERENCE"):
        notes.append("SF_ALLOW_PAID_INFERENCE is not imported: v2 needs its own destination and spending consent")
    url = urlsplit(settings.ollama_url.rstrip("/"))
    if url.username or url.password or url.query or url.fragment:
        unresolved.append("SF_OLLAMA_URL: remove the credentials, query or fragment; use credential_env")
    if unresolved or max_output_tokens is None:
        return Preview(None, tuple(unresolved), tuple(notes))
    try:
        config = _config(settings, f"{url.scheme}://{url.netloc}", url.path, max_output_tokens, env)
    except ValidationError as e:
        problems = tuple(f"{'.'.join(str(p) for p in err['loc']) or 'configuration'}: {err['msg']}"
                         for err in e.errors(include_input=False, include_url=False, include_context=False))
        return Preview(None, problems, tuple(notes))
    except ValueError:
        return Preview(None, ("SF_OLLAMA_NUM_CTX and SF_OLLAMA_TIMEOUT must be whole numbers",), tuple(notes))
    return Preview(config, (), tuple(notes))


def _config(settings: Settings, origin: str, prefix: str, max_output: int, env: Mapping[str, str]) -> WorkflowConfig:
    context = int(env.get("SF_OLLAMA_NUM_CTX", DEFAULT_CONTEXT))
    keep_alive = env.get("SF_OLLAMA_KEEP_ALIVE", DEFAULT_KEEP_ALIVE)

    def target(model: str) -> Target:
        return Target(provider_id=PROVIDER_ID, model_id=model, context_limit=context, max_output_tokens=max_output,
                      keep_alive=keep_alive)

    return WorkflowConfig(
        schema_version=2, mode="real", limits=_limits(settings), data=DataPolicy(source_to=(PROVIDER_ID,)),
        providers=(Provider(id=PROVIDER_ID, kind="ollama", locality="local", origin=origin, api_prefix=prefix,
                            timeout_seconds=int(env.get("SF_OLLAMA_TIMEOUT", DEFAULT_TIMEOUT))),),
        assignments=(Assignment(role="coder", primary=target(settings.coder_model)),
                     Assignment(role="reviewer_a", primary=target(settings.reviewer_a_model)),
                     Assignment(role="reviewer_b", primary=target(settings.reviewer_b_model))))


def _limits(settings: Settings) -> Limits:
    b = settings.default_budget
    return Limits(wall_seconds=b["max_wall_seconds"], loop_seconds=b["max_loop_seconds"],
                  max_iterations=b["max_iterations"], max_candidates=b["max_candidate_evals"],
                  max_test_runs=b["max_test_runs"], max_tokens=b["max_llm_tokens"], max_cost_microusd=0,
                  stall_window=b["stall_window"], max_coder_turns=settings.coder_max_turns)
