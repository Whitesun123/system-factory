"""Native Ollama adapter: version, tags and running models for discovery, /api/chat for generation.

The request and reply encoding is shared with the v1 client (`systemfactory.llm`), so digests, token counters and
native timings mean the same thing in both."""
from __future__ import annotations

import re
from collections.abc import Callable

from ... import llm
from ..contracts import ModelRef, Observation
from .base import HttpAdapter, now, rows, text
from .ports import Capabilities, ChatRequest, Inventory
from .transport import check_status


class OllamaAdapter(HttpAdapter):
    def discover(self, *, timeout: float) -> Inventory:
        try:
            version = self._get(self.base_url + "/api/version", timeout)
            check_status(version, what=self.base_url)
            tags = self._get(self.base_url + "/api/tags", timeout)
            check_status(tags, what=self.base_url)
        except llm.ProviderError as e:
            return self._failed_inventory(e)
        listed = rows(tags.json(), "models")
        if listed is None:
            return self._inventory("unknown", detail="/api/tags did not return a list of models")
        body = version.json()
        number = text(body.get("version")) if isinstance(body, dict) else None
        running = self._running(timeout)
        return self._inventory("ready", tuple(
            self._capabilities(m, running, _schema_support(number)) for m in listed if text(m.get("name"))),
            f"ollama {number}" if number else None)

    def _running(self, timeout: float) -> frozenset[str] | None:
        try:
            r = self._get(self.base_url + "/api/ps", timeout)
        except llm.ProviderError:
            return None  # residency stays unknown
        listed = rows(r.json(), "models") if r.status == 200 else None
        return None if listed is None else frozenset(str(m.get("name")) for m in listed)

    def _capabilities(self, row: dict, running: frozenset[str] | None, schema: Observation) -> Capabilities:
        details = row.get("details") if isinstance(row.get("details"), dict) else {}
        return Capabilities(
            model=ModelRef(self.provider_id, row["name"], digest=text(row.get("digest")),
                           quantization=text((details or {}).get("quantization_level"))),
            observed_at=now(), source="observed",
            residency="unknown" if running is None else "loaded" if row["name"] in running else "unloaded",
            architecture=text((details or {}).get("family")), parameters=text((details or {}).get("parameter_size")),
            json_schema=schema, usage="supported", cancellation="supported",
            runs_elsewhere=llm.cloud_model(row["name"], row))

    def chat(self, request: ChatRequest, *, timeout: float,
             should_stop: Callable[[], None] | None = None) -> llm.ChatResult:
        target = request.target
        body = llm.ollama_body(target.model_id, request.wire_messages(), schema=request.schema, keep_alive=target.keep_alive,
                               options={"temperature": request.temperature, "seed": request.seed,
                                        "num_ctx": target.context_limit, "num_predict": target.max_output_tokens})
        what = f"model '{target.model_id}' at {self.base_url}"
        r = self._post(self.base_url + "/api/chat", body, timeout, should_stop)
        check_status(r, what=what)
        return llm.ollama_result(r.json(), what=what)


def _schema_support(version: str | None) -> Observation:
    """Structured outputs with a JSON schema arrived in Ollama 0.5; an older server ignores the constraint."""
    m = re.match(r"(\d+)\.(\d+)", version or "")
    if m is None:
        return "unknown"
    major, minor = int(m.group(1)), int(m.group(2))
    return "unknown" if (major, minor) == (0, 0) else "supported" if (major, minor) >= (0, 5) else "unsupported"
