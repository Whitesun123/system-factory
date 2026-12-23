"""Basalt: the compatible chat format, its own discovery, and loading and unloading when the operator permits it (D71).

Discovery reads /health and the model list only. Without `manage_models` no control route is called, and a model that
is not loaded is not requested, because a request would start a load or a swap.

From the server source of 0.10.0, not yet seen live: a load answers when the model is ready or has failed; a caller that
leaves does not stop it; one model is held for each GPU and a load ends the one before it, whoever asked for that one;
an unload never interrupts a request (409)."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ... import llm
from ..contracts import ModelRef
from .base import now, text
from .chat_completions import CompatibleAdapter
from .ports import Capabilities, Inventory, LifecycleReply, Residency
from .transport import check_status

MAX_DETAIL = 300


class BasaltAdapter(CompatibleAdapter):
    @property
    def requires_loaded(self) -> bool:
        return True

    @property
    def manages(self) -> bool:
        return self.endpoint.manage_models

    @property
    def root(self) -> str:
        """Where /health, /slots and /metrics are."""
        return self.endpoint.origin + self.endpoint.api_prefix.removesuffix("/v1")

    def read(self, path: str, *, timeout: float) -> Any:
        """One passive status route as JSON, or None. The caller picks fields by name (see `basalt_telemetry`)."""
        r = self._get(self.root + path, timeout)
        return r.json() if r.status in (200, 503) else None

    def discover(self, *, timeout: float) -> Inventory:
        try:
            health = self._get(self.root + "/health", timeout)
            if health.status == 503:
                return self._inventory("loading", detail="the server is starting or loading a model")
            check_status(health, what=self.base_url)
        except llm.ModelNotFound:
            return self._inventory("unknown", detail="no /health route: this is not a Basalt server")
        except llm.ProviderError as e:
            return self._failed_inventory(e)
        body = health.json()
        if not isinstance(body, dict) or body.get("service") != "basalt":
            return self._inventory("unknown", detail="/health did not identify a Basalt server")
        return super().discover(timeout=timeout)

    def _capabilities(self, row: dict) -> Capabilities:
        started = llm._count(row, "created")
        return Capabilities(model=ModelRef(self.provider_id, row["id"]), observed_at=now(), source="observed",
                            residency=_residency(row), context_tokens=llm._count(row, "context_length") or None,
                            asleep=row.get("asleep") is True, server_run=str(started) if started else None)

    # ---- control routes: only with the operator's permission
    def load(self, model: str, *, timeout: float, should_stop: Callable[[], None] | None) -> LifecycleReply:
        return self._control("/load", model, ("loaded",), timeout, should_stop)

    def unload(self, model: str, *, timeout: float, should_stop: Callable[[], None] | None) -> LifecycleReply:
        return self._control("/unload", model, ("unloaded", "not loaded"), timeout, should_stop)

    def _control(self, route: str, model: str, done: tuple[str, ...], timeout: float,
                 should_stop: Callable[[], None] | None) -> LifecycleReply:
        if not self.manages:
            raise llm.AccessRefused(f"provider {self.provider_id}: manage_models is off; no model is loaded or unloaded",
                                    sent=False)
        r = self._post(self.base_url + route, {"model": model}, timeout, should_stop)
        body = r.json()
        status = body.get("status") if isinstance(body, dict) else None
        if r.status == 200 and status in done:
            return LifecycleReply("done")
        error = body.get("error") if isinstance(body, dict) else None
        said = text(error.get("message")) if isinstance(error, dict) else None
        detail = llm.redact(said or (status if isinstance(status, str) else "") or f"HTTP {r.status}")[:MAX_DETAIL]
        return LifecycleReply("busy" if r.status == 409 else "refused", detail)


def _residency(row: dict) -> Residency:
    if row.get("asleep") is True:
        return "unloaded"
    status = row.get("status")
    value = status.get("value") if isinstance(status, dict) else None
    known: dict[Any, Residency] = {"loaded": "loaded", "loading": "loading", "starting": "loading",
                                   "unloaded": "unloaded", "failed": "failed"}
    return known.get(value, "unknown") if isinstance(value, str) else "unknown"
