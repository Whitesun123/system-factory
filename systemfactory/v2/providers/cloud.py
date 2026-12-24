"""Adapters for the cloud providers of the catalog. Every reply costs money, so the recorder reserves its highest
possible price before anything is sent.

One request, one answer: no retry, no other model, no tools, no stored conversation. The model's reasoning is neither
read nor kept. Sampling settings are not sent, because current models refuse them; the record says so by not naming
them. Written from the providers' documentation and tested with scripted replies: no live request has been made yet."""
from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ... import llm
from ..contracts import Execution, ModelRef
from .base import HttpAdapter, now, rows, text
from .ports import Capabilities, ChatRequest, Inventory
from .transport import Response, check_status

ANTHROPIC_VERSION = "2026-10-21"
SCHEMA_NAME = "reply"
RELEASE = re.compile(r"-[0-9][0-9-]{3,}")  # a provider may add the date of the release it served to the name we asked for
STOPS = {"end_turn": "stop", "stop_sequence": "stop", "max_tokens": "length", "model_context_window_exceeded": "length",
         "model_length": "length"}


def strict(schema: Mapping[str, Any]) -> dict[str, Any]:
    """The same schema as the providers enforce it: an object lists every key as required and allows no other. A key
    that was optional may then be null, which the roles read as absent."""
    out = dict(schema)
    if "items" in out:
        out["items"] = strict(out["items"])
    if out.get("type") == "object":
        needed, properties = out.get("required", ()), out.get("properties", {})
        out["properties"] = {k: strict(v) if k in needed else {"anyOf": [strict(v), {"type": "null"}]}
                             for k, v in properties.items()}
        out["required"], out["additionalProperties"] = list(properties), False
    return out


def check_cloud_status(r: Response, *, what: str) -> None:
    """Like `check_status`. 402 and 529 are also answered instead of running the request."""
    if r.status == 402:
        raise llm.AccessRefused(f"{what} returned HTTP 402: {llm.redact(r.text[:300])}", sent=False)
    if r.status == 529:
        raise llm.RateLimited(f"{what} is overloaded (HTTP 529)", sent=False)
    check_status(r, what=what)


@dataclass(frozen=True)
class CloudAdapter(HttpAdapter):
    """The chat format that OpenAI, Google and Mistral share."""
    execution: Execution = "real-cloud"

    @property
    def kind(self) -> str:
        return self.endpoint.vendor or self.endpoint.kind

    @property
    def models_url(self) -> str:
        return self.base_url + "/models"

    def discover(self, *, timeout: float) -> Inventory:
        """The model list, which costs nothing and shows whether the key is accepted."""
        try:
            r = self._get(self.models_url, timeout)
            check_cloud_status(r, what=self.base_url)
        except llm.ProviderError as e:
            return self._failed_inventory(e)
        body = r.json()
        listed = rows({"data": body} if isinstance(body, list) else body, "data")
        if listed is None:
            return self._inventory("unknown", detail="the model list did not have the expected shape")
        found = {c.model.model_id: c for c in (self._capabilities(m) for m in listed if text(m.get("id")))}
        return self._inventory("ready", tuple(found.values()))

    def _capabilities(self, row: dict) -> Capabilities:
        limit = llm._count(row, "max_input_tokens") or llm._count(row, "max_context_length")
        return Capabilities(ModelRef(self.provider_id, row["id"].removeprefix("models/")), now(), "observed",
                            context_tokens=limit or None)

    def chat(self, request: ChatRequest, *, timeout: float,
             should_stop: Callable[[], None] | None = None) -> llm.ChatResult:
        path, body = self._request(request)
        what, started = f"model '{request.target.model_id}' at {self.base_url}", time.monotonic()
        r = self._post(self.base_url + path, body, timeout, should_stop)
        check_cloud_status(r, what=what)
        answer = r.json()
        if not isinstance(answer, dict):
            raise llm.ProviderError(f"{what} returned a reply that is not a JSON object")
        return self._result(answer, request.target.model_id, time.monotonic() - started)

    def _request(self, request: ChatRequest) -> tuple[str, dict[str, Any]]:
        limit = "max_completion_tokens" if self.endpoint.vendor == "openai" else "max_tokens"
        body: dict[str, Any] = {"model": request.target.model_id, "messages": request.wire_messages(), "stream": False,
                                limit: request.target.max_output_tokens}
        if request.schema is not None:
            body["response_format"] = {"type": "json_schema", "json_schema": {
                "name": SCHEMA_NAME, "strict": True, "schema": strict(request.schema)}}
        return "/chat/completions", body

    def _result(self, body: dict, wanted: str, seconds: float) -> llm.ChatResult:
        choice = (rows(body, "choices") or [{}])[0]
        message = choice.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            content = _text_of(content)
        usage = body.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        asked, written = llm._count(usage, "prompt_tokens"), llm._count(usage, "completion_tokens")
        total = llm._count(usage, "total_tokens")
        if asked is not None and written is not None and total is not None:
            written = max(written, total - asked)  # some leave hidden reasoning out of the reply's count but charge it
        return _reply(content, body, wanted, seconds, (asked, written), text(choice.get("finish_reason")))


@dataclass(frozen=True)
class AnthropicAdapter(CloudAdapter):
    """Anthropic's Messages API."""

    @property
    def models_url(self) -> str:
        return super().models_url + "?limit=1000"

    def _headers(self) -> Mapping[str, str]:
        return {"anthropic-version": ANTHROPIC_VERSION, **({"x-api-key": self.credential} if self.credential else {})}

    def _request(self, request: ChatRequest) -> tuple[str, dict[str, Any]]:
        wire = request.wire_messages()
        system = "\n\n".join(m["content"] for m in wire if m["role"] == "system")
        body: dict[str, Any] = {"model": request.target.model_id, "max_tokens": request.target.max_output_tokens,
                                "messages": [m for m in wire if m["role"] != "system"],
                                **({"system": system} if system else {})}
        if request.schema is not None:
            body["output_config"] = {"format": {"type": "json_schema", "schema": strict(request.schema)}}
        return "/messages", body

    def _result(self, body: dict, wanted: str, seconds: float) -> llm.ChatResult:
        content = _text_of(body.get("content"))
        usage = body.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        asked = llm._count(usage, "input_tokens")
        if asked is not None:  # what went through a cache is counted beside it
            asked += sum(llm._count(usage, k) or 0 for k in ("cache_creation_input_tokens", "cache_read_input_tokens"))
        return _reply(content, body, wanted, seconds, (asked, llm._count(usage, "output_tokens")), text(body.get("stop_reason")))


def _text_of(parts: Any) -> str:
    """The text of a reply that comes in parts. Hidden reasoning is left out."""
    return "".join(p["text"] for p in parts if isinstance(p, dict) and p.get("type") == "text" and text(p.get("text"))
                   ) if isinstance(parts, list) else ""


def _reply(content: Any, body: dict, wanted: str, seconds: float, usage: tuple[int | None, int | None],
           reason: str | None) -> llm.ChatResult:
    served = text(body.get("model"))
    name = served.removeprefix("models/") if served else None
    release = name is not None and name.startswith(wanted) and RELEASE.fullmatch(name[len(wanted):]) is not None
    return llm.ChatResult(content=content if isinstance(content, str) else "", model=wanted if release else name,
                          input_tokens=usage[0], output_tokens=usage[1], total_seconds=seconds, load_seconds=None,
                          eval_seconds=None, raw_meta={"done_reason": STOPS.get(reason or "", reason),
                                                       **({"release": name} if release else {})})
