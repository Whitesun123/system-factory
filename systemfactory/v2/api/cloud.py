"""Cloud providers on the Configuration page: what can be chosen, and saving, removing and testing API keys.

A key goes in and never comes out: no answer contains it, or a part of it. Testing one asks the provider for its list of
models, which is free, because a person pressed the button."""
from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, SecretStr

from ...evidence import Sanitizer
from ...ledger import Ledger
from ..config import keys
from ..config.cloud import CloudVendor, Vendor, vendors
from ..config.edit import ConfigStore, catalog_targets, cloud_provider
from ..config.load import ConfigError
from ..config.schema import Provider, WorkflowConfig
from ..providers.service import connect

Guard = Callable[..., Any]
CHECK_SECONDS = 10.0


class KeyIn(BaseModel):
    key: SecretStr


def view(config: WorkflowConfig, ledger: Ledger) -> dict[str, Any]:
    return {"keys_unavailable": keys.current().unavailable, "spent_month_microusd": ledger.month_microusd(),
            "max_cost_microusd": config.limits.max_cost_microusd,
            "max_month_cost_microusd": config.limits.max_month_cost_microusd,
            "vendors": [_vendor(config, v) for v in vendors().values()]}


def _vendor(config: WorkflowConfig, v: CloudVendor) -> dict[str, Any]:
    provider, problem = cloud_provider(config, v.id), None
    try:
        key = _key(v.id, provider)
    except keys.KeyStoreError as e:
        key, problem = None, str(e)
    return {"id": v.id, "name": v.name, "endpoint": v.origin + v.api_prefix, "keys_at": v.keys_at, "key": key,
            "variable": provider.credential_env if provider else None,
            "problem": problem, "enabled": provider is not None, "price_source": v.price_source, "checked_on": v.checked_on,
            "models": [{"id": k, "provider": t.provider_id, "model": t.model_id, "variant": None, "quantization": None,
                        "context_limit": t.context_limit, "max_output_tokens": t.max_output_tokens,
                        "price": t.price.model_dump() if t.price else None}
                       for k, t in catalog_targets(config, v.id).items()]}


def _key(vendor: str, provider: Provider | None) -> str | None:
    """Where the key is: `environment`, `saved` or None."""
    if provider is not None and provider.credential_env:
        return "environment" if os.environ.get(provider.credential_env) else None
    return "saved" if keys.current().read(vendor) else None


def _test(vendor: str, config: WorkflowConfig) -> dict[str, Any]:
    v = vendors()[vendor]
    provider = cloud_provider(config, vendor) or Provider(
        id=vendor, kind="cloud", vendor=vendor, locality="cloud",  # type: ignore[arg-type]
        origin=v.origin, api_prefix=v.api_prefix)
    found = connect(provider).discover(timeout=CHECK_SECONDS)
    offered = {c.model.model_id for c in found.models}
    ok = found.status == "ready"
    said = Sanitizer(Path.cwd()).text(found.safe_detail or "")
    status = re.search(r"HTTP \d{3}", said)  # the text of a refusal may repeat a part of the key
    return {"ok": ok, "detail": f"{v.name} refused the request ({status[0]})." if status else said or None,
            "missing": [m.model_id for m in v.models if m.model_id not in offered] if ok else []}


def install(api: APIRouter, store: ConfigStore, guard: Guard) -> None:
    def config() -> WorkflowConfig:
        if store.current is None:
            raise ConfigError("no configuration is loaded")
        return store.current

    @api.put("/configuration/keys/{vendor}", status_code=204)
    def save(vendor: Vendor, body: KeyIn) -> None:
        guard(lambda: keys.current().write(vendor, keys.usable(body.key.get_secret_value())))

    @api.delete("/configuration/keys/{vendor}", status_code=204)
    def remove(vendor: Vendor) -> None:
        def work() -> None:
            provider = cloud_provider(store.current, vendor) if store.current else None
            if provider is not None and not provider.credential_env:
                raise ConfigError(f"{vendors()[vendor].name} is in use; switch it off and save first")
            keys.current().delete(vendor)
        guard(work)

    @api.post("/configuration/keys/{vendor}/test")
    def test(vendor: Vendor) -> dict[str, Any]:
        return guard(lambda: _test(vendor, config()))
