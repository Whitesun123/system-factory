"""Build the one recorded call for a configured target. Sending, reserving and settling belong to the recorder.

Before anything is sent the target is compared with what the endpoint reports: a missing model, another digest or
quantization, a smaller context or an unsupported schema refuses the call. So does a model that is not loaded, unless the operator
lets System Factory load it there: then `admit` does so while the caller holds the slot. After the reply
the served model must be exactly the requested one: an absent name is reported as absent, never filled in."""
from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from typing import Any, cast

from ... import llm
from ..config.load import credential
from ..config.schema import Provider as Endpoint
from ..config.schema import Resources, Target
from ..resources import monitor
from ..resources.admission import shortage
from ..resources.device import DeviceSlot
from ..resources.lifecycle import ModelManager, unsettled
from ..resources.model_activity import ModelActivity
from ..resources.watch import watch_request
from ..routing.ports import ContextPlan
from .basalt import BasaltAdapter
from .chat_completions import CompatibleAdapter
from .cloud import AnthropicAdapter, CloudAdapter
from .ollama import OllamaAdapter
from .ports import Capabilities, ChatRequest, Inventory, Lifecycle, Provider
from .transport import HttpTransport, Transport

ADAPTERS: Mapping[str, Callable[[Endpoint, Transport, str | None], Provider]] = {
    "ollama": OllamaAdapter, "basalt": BasaltAdapter, "openai_compatible": CompatibleAdapter}
CLOUD_ADAPTERS: Mapping[str, Callable[[Endpoint, Transport, str | None], Provider]] = {
    "anthropic": AnthropicAdapter, "openai": CloudAdapter, "google": CloudAdapter, "mistral": CloudAdapter}


def connect(endpoint: Endpoint, *, environ: Mapping[str, str] | None = None,
            transport: Transport | None = None) -> Provider:
    """The adapter for one configured endpoint. Opens no connection."""
    adapter = ADAPTERS.get(endpoint.kind) if endpoint.locality == "local" else CLOUD_ADAPTERS.get(endpoint.vendor or "")
    if adapter is None:
        raise LookupError(f"provider {endpoint.id}: no verified adapter for kind {endpoint.kind} "
                          f"with {endpoint.locality} locality")
    return adapter(endpoint, transport or HttpTransport(), credential(endpoint, os.environ if environ is None
                                                                      else environ))


def manager_for(provider: Provider, limits: Resources, models: ModelActivity | None) -> ModelManager:
    if not provider.manages:
        raise llm.AccessRefused(f"provider {provider.provider_id}: manage_models is off; no model is loaded or unloaded",
                                sent=False)
    return ModelManager(cast(Lifecycle, provider), DeviceSlot().models, limits, models)


def slot_wait(provider: Provider) -> float | None:
    """The slot can be held for a generation and a load. None: the call's own time limit is enough."""
    return provider.timeout + provider.endpoint.load_timeout_seconds if provider.manages else None


def verifier(target: Target, *, needs_schema: bool) -> Callable[[Inventory], Capabilities]:
    """Checks that the server has the configured model, loaded or not."""
    def verify(inventory: Inventory) -> Capabilities:
        seen = observed(inventory, target, needs_schema=needs_schema, requires_loaded=False, must_list=True)
        assert seen is not None  # must_list: a server without a model list raises
        return seen
    return verify


def prepare(provider: Provider, target: Target, context: ContextPlan, *, schema: dict | None,
            seed: int, resources: Resources | None = None,
            route: Mapping[str, Any] | None = None, models: ModelActivity | None = None) -> llm.PreparedCall:
    request = ChatRequest(target, context.messages, schema, seed)
    planned = {"target": target.identity(), "provider_id": provider.provider_id,
               "context": {"limit": target.context_limit, "input_bound": context.input_bound,
                           "output_bound": context.output_bound, "omitted": list(context.omitted_refs)},
               **({"route": dict(route)} if route else {})}

    residency: list[str] = []  # as observed for this call, just before it asks for the slot

    limits = resources or Resources()
    manager = manager_for(provider, limits, models) if provider.manages else None
    verify = verifier(target, needs_schema=schema is not None)
    cloud = provider.execution == "real-cloud"

    def identify(timeout: float) -> dict[str, Any]:
        found = provider.discover(timeout=timeout)
        if manager is not None and found.status not in ("ready", "loading") and manager.unfinished():
            raise unsettled(found)
        if manager is not None:  # what is loaded, and what is still loading, is dealt with while holding the slot
            seen = None if found.status == "loading" else verify(found)
        else:
            seen = observed(found, target, needs_schema=schema is not None,
                            requires_loaded=provider.requires_loaded, must_list=provider.kind == "ollama" or cloud)
        residency[:] = [seen.residency] if seen else []
        return {"digest": seen.model.digest if seen else None, "details": {**planned, "observed": _record(seen)}}

    def send(timeout: float, should_stop: Callable[[], None]) -> llm.ChatResult:
        with watch_request(provider, target.model_id, models):
            return provider.chat(request, timeout=timeout, should_stop=should_stop)

    def admit(timeout: float, should_stop: Callable[[], None]) -> dict[str, Any] | None:
        if manager is not None:  # the memory floors apply to the load; a loaded model has its memory already
            return manager.make_ready(target, verify, timeout=timeout, should_stop=should_stop)
        problem = shortage(limits, monitor.sample, loaded=residency == ["loaded"])
        if problem:
            raise llm.ProviderUnavailable(f"{target.label}: {problem}; nothing was sent", sent=False)
        return None

    return llm.PreparedCall(
        provider=provider.kind, execution=provider.execution, base_url=provider.base_url, model=target.model_id,
        messages=request.wire_messages(), schema=schema, timeout=provider.timeout,
        options={"num_ctx": target.context_limit, "num_predict": target.max_output_tokens,
                 **({} if cloud else {"seed": seed, "temperature": request.temperature})}, price=target.price,
        input_bound=context.input_bound, output_bound=context.output_bound, identify=identify, send=send, admit=admit,
        details=planned, settles=provider.base_url if manager else None, slot_wait=slot_wait(provider),
        done=(lambda: manager.used(target.model_id)) if manager else (lambda: None))


def observed(inventory: Inventory, target: Target, *, needs_schema: bool,
             requires_loaded: bool, must_list: bool = False) -> Capabilities | None:
    """The endpoint's own description of the target, or None when it publishes no model list. Raises before any
    dispatch when the target is absent or is not what the configuration names."""
    where = f"{target.label} at provider {inventory.provider_id}"
    if needs_schema and target.json_schema == "unsupported":
        raise llm.UnsupportedRequest(f"{where}: this role needs a JSON schema, which the target is declared not to "
                                     "support", sent=False)
    if inventory.status == "unauthorized":
        raise llm.AccessRefused(f"{where}: {inventory.safe_detail}", sent=False)
    if inventory.status in ("unavailable", "loading"):
        raise llm.ProviderUnavailable(f"{where}: {inventory.status}: {inventory.safe_detail}", sent=False)
    if inventory.status == "unknown":
        if target.digest or target.quantization or requires_loaded or must_list:
            raise llm.IdentityMismatch(f"{where}: cannot be verified: {inventory.safe_detail}", sent=False)
        return None
    found = [c for c in inventory.models if c.model.model_id == target.model_id]
    if not found:
        raise llm.ModelNotFound(f"{where}: the provider does not list this model", sent=False)
    if len(found) > 1:
        raise llm.IdentityMismatch(f"{where}: the provider lists this name {len(found)} times", sent=False)
    seen = found[0]
    if seen.runs_elsewhere:
        raise llm.AccessRefused(f"{where}: {llm.CLOUD_MODEL}", sent=False)
    _same_identity(seen, target, where)
    if seen.context_tokens is not None and seen.context_tokens < target.context_limit:
        raise llm.UnsupportedRequest(f"{where}: configured for {target.context_limit} context tokens, the provider "
                                     f"offers {seen.context_tokens}", sent=False)
    if needs_schema and seen.json_schema == "unsupported":
        raise llm.UnsupportedRequest(f"{where}: this server does not enforce a JSON schema", sent=False)
    if requires_loaded and seen.residency in ("unloaded", "loading", "failed"):
        raise llm.ProviderUnavailable(f"{where}: the model is {seen.residency}; System Factory does not load models "
                                      "on this provider (manage_models is off)", sent=False)
    return seen


def _same_identity(seen: Capabilities, target: Target, where: str) -> None:
    if target.digest is not None and _hex(seen.model.digest) != _hex(target.digest):
        raise llm.IdentityMismatch(f"{where}: pinned to {target.digest}, the provider reports "
                                   f"{seen.model.digest or 'no digest'}", sent=False)
    reported = seen.model.quantization
    if target.quantization and reported and reported.casefold() != target.quantization.casefold():
        raise llm.IdentityMismatch(f"{where}: the provider reports quantization {reported}", sent=False)


def _hex(value: str | None) -> str | None:
    return value.removeprefix("sha256:").lower() if value else None


def _record(seen: Capabilities | None) -> dict[str, Any] | None:
    """What was observed before the call. A quantization nobody reported stays None: the configured one is a claim."""
    if seen is None:
        return None
    return {"digest": seen.model.digest, "quantization": seen.model.quantization, "residency": seen.residency,
            "context_tokens": seen.context_tokens, "json_schema": seen.json_schema}
