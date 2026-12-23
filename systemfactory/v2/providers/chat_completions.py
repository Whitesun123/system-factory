"""OpenAI-compatible chat encoding shared by generic endpoints and Basalt, with separate capability discovery.

A compatible response shape proves nothing about lifecycle, price or locality. Missing counters stay unknown, a missing
model identity stays missing (the caller refuses it), and a refused schema is an error: it is never dropped."""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from ... import llm
from ..contracts import ModelRef
from .base import HttpAdapter, now, rows, text
from .ports import Capabilities, ChatRequest, Inventory
from .transport import check_status

SCHEMA_NAME = "reply"


class CompatibleAdapter(HttpAdapter):
    """Any endpoint with `<origin><prefix>/chat/completions`. Discovery is the optional model list."""

    def discover(self, *, timeout: float) -> Inventory:
        try:
            r = self._get(self.base_url + "/models", timeout)
            if r.status == 404:
                return self._inventory("unknown", detail="this endpoint has no model list")
            check_status(r, what=self.base_url)
        except llm.ProviderError as e:
            return self._failed_inventory(e)
        listed = rows(r.json(), "data")
        if listed is None:
            return self._inventory("unknown", detail="the model list did not have the expected shape")
        return self._inventory("ready", tuple(self._capabilities(m) for m in listed if text(m.get("id"))))

    def _capabilities(self, row: dict) -> Capabilities:
        return Capabilities(model=ModelRef(self.provider_id, row["id"]), observed_at=now(), source="observed",
                            context_tokens=llm._count(row, "context_length") or None)

    def chat(self, request: ChatRequest, *, timeout: float,
             should_stop: Callable[[], None] | None = None) -> llm.ChatResult:
        target = request.target
        body: dict[str, Any] = {"model": target.model_id, "messages": request.wire_messages(), "stream": False,
                                "max_tokens": target.max_output_tokens, "temperature": request.temperature,
                                "seed": request.seed}
        if request.schema is not None:
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": SCHEMA_NAME, "strict": True, "schema": request.schema}}
        what = f"model '{target.model_id}' at {self.base_url}"
        t0 = time.monotonic()
        r = self._post(self.base_url + "/chat/completions", body, timeout, should_stop)
        check_status(r, what=what)
        return _result(r.json(), time.monotonic() - t0, what)


def _result(body: Any, elapsed: float, what: str) -> llm.ChatResult:
    if not isinstance(body, dict):
        raise llm.ProviderError(f"{what} returned a reply that is not a JSON object")
    choices = rows(body, "choices") or [{}]
    message = choices[0].get("message")
    content = message.get("content") if isinstance(message, dict) else None
    usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    # a reply without text was still generated: it settles with its usage and is then unusable output
    return llm.ChatResult(content=content if isinstance(content, str) else "", model=text(body.get("model")),
                          input_tokens=llm._count(usage or {}, "prompt_tokens"),
                          output_tokens=llm._count(usage or {}, "completion_tokens"),
                          total_seconds=elapsed, load_seconds=None, eval_seconds=None,
                          raw_meta={"done_reason": text(choices[0].get("finish_reason"))})
