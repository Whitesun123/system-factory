"""What every v2 adapter shares: a configured endpoint, a credential held only in memory, and an injected transport."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ...llm import AccessRefused, InferenceTimeout, ProviderError, ProviderUnavailable
from ..config.schema import Provider as Endpoint
from ..contracts import Execution
from .ports import Capabilities, Inventory, InventoryStatus
from .transport import HttpTransport, Response, Transport


@dataclass(frozen=True)
class HttpAdapter:
    endpoint: Endpoint
    transport: Transport = field(default_factory=HttpTransport)
    credential: str | None = field(default=None, repr=False)
    execution: Execution = "real-local"

    @property
    def requires_loaded(self) -> bool:
        """Whether a request for a model that is not resident would make the server load or swap models."""
        return False

    @property
    def manages(self) -> bool:
        """Whether models are loaded and unloaded here on the operator's permission."""
        return False

    @property
    def provider_id(self) -> str:
        return self.endpoint.id

    @property
    def kind(self) -> str:
        return self.endpoint.kind

    @property
    def base_url(self) -> str:
        return self.endpoint.origin + self.endpoint.api_prefix

    @property
    def timeout(self) -> float:
        return float(self.endpoint.timeout_seconds)

    def _headers(self) -> Mapping[str, str]:
        return {"Authorization": f"Bearer {self.credential}"} if self.credential else {}

    def _get(self, url: str, timeout: float) -> Response:
        return self._clean(self.transport.get(url, headers=self._headers(), timeout=timeout))

    def _post(self, url: str, body: dict, timeout: float, should_stop: Callable[[], None] | None) -> Response:
        return self._clean(self.transport.post(url, body, headers=self._headers(), timeout=timeout,
                                               should_stop=should_stop))

    def _clean(self, r: Response) -> Response:
        """A server may repeat the credential it was sent ("incorrect key: ..."). It stops here, before any record."""
        if not self.credential or self.credential not in r.text:
            return r
        return Response(r.status, r.text.replace(self.credential, "<redacted:credential>"))

    def _inventory(self, status: InventoryStatus, models: tuple[Capabilities, ...] = (),
                   detail: str | None = None) -> Inventory:
        return Inventory(self.provider_id, now(), status, models, detail)

    def _failed_inventory(self, error: ProviderError) -> Inventory:
        """An unavailable service is reported as such, never as an empty list of models."""
        if isinstance(error, AccessRefused):
            return self._inventory("unauthorized", detail=str(error))
        if isinstance(error, (ProviderUnavailable, InferenceTimeout)):
            return self._inventory("unavailable", detail=str(error))
        return self._inventory("unknown", detail=str(error))


def now() -> datetime:
    return datetime.now(timezone.utc)


def rows(body: Any, key: str) -> list[dict] | None:
    """The list of objects under `key`, or None when the reply does not have that shape."""
    items = body.get(key) if isinstance(body, dict) else None
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else None


def text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None
