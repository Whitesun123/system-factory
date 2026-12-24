"""Ordinary chat with a configured local model. It has no tools: nothing a person or a model writes here is executed.

A chat request uses the same endpoint checks, GPU slot and memory floors as a workflow call. When no model can answer,
the message says so; nothing answers in its place."""
from __future__ import annotations

import queue
import threading
import time
from collections.abc import Iterator
from typing import Any

from ... import llm
from ...evidence import Sanitizer
from ...redaction import redact
from ..config.edit import ConfigStore
from ..config.load import ConfigError
from ..config.schema import Target, WorkflowConfig
from ..providers.base import HttpAdapter
from ..providers.ports import ChatRequest, Message
from ..providers.service import connect, prepare
from ..providers.streaming import Delta, Stop, elapsed, stream_chat
from ..resources.device import DeviceError, DeviceSlot
from ..resources.model_activity import ModelActivity
from ..resources.watch import Watch, watch_request
from ..routing.context import ContextOverflow, plan
from .conversations import Conversations

SYSTEM = ("You are the chat assistant of System Factory, a local tool for software work. You cannot run code, read "
          "files or start workflows from this chat. Say so when asked, and answer from the conversation only.")
SAVE_SECONDS = 1.0
JOIN_SECONDS = 2.0


class ChatBusy(ValueError):
    pass


class Chat:
    def __init__(self, conversations: Conversations, config: ConfigStore,
                 models: ModelActivity | None = None):
        self.conversations, self.store, self.models = conversations, config, models or ModelActivity()
        self._clean = Sanitizer(conversations.path.parent)
        self._running: dict[str, Stop] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._lock = threading.Lock()

    @property
    def config(self) -> WorkflowConfig | None:
        return self.store.current

    def target(self, role: str) -> Target:
        """Only a target the operator configured. A client names the role, never an endpoint or a model."""
        if self.config is None:
            raise ConfigError("no model is configured: start the server with --config FILE")
        for a in self.config.assignments:
            if a.role == role:
                return a.primary
        raise ConfigError(f"the configuration assigns no model to {role}")

    def send(self, ident: str, text: str, role: str, attachments: tuple[str, ...]) -> Iterator[dict[str, Any]]:
        """Store the question, then stream the answer. The answer is completed and stored even if nobody listens."""
        stop = Stop()
        with self._lock:
            if ident in self._running:
                raise ChatBusy("this conversation is still being answered")
            self._running[ident] = stop
        try:
            question = self.conversations.add_message(ident, "user", text, attachments=attachments)
            answer = self.conversations.add_message(ident, "assistant", "", status="streaming", target=role)
        except BaseException:
            self._finish(ident)
            raise
        out: queue.SimpleQueue[dict[str, Any] | None] = queue.SimpleQueue()
        thread = threading.Thread(target=self._answer, args=(ident, answer, role, stop, out), daemon=True, name="sf-chat")
        with self._lock:
            self._threads[ident] = thread
        thread.start()

        def follow() -> Iterator[dict[str, Any]]:
            yield {"type": "started", "question": question, "answer": answer}
            while (item := out.get()) is not None:
                yield item

        return follow()

    def stop(self, ident: str) -> bool:
        with self._lock:
            stop = self._running.get(ident)
        if stop is None:
            return False
        stop()
        return True

    def stop_all(self) -> None:
        with self._lock:
            running, threads = list(self._running.values()), list(self._threads.values())
        for stop in running:
            stop()
        deadline = time.monotonic() + JOIN_SECONDS
        for thread in threads:  # what was already received is stored before the process ends
            thread.join(max(deadline - time.monotonic(), 0))

    def _finish(self, ident: str) -> None:
        with self._lock:
            self._running.pop(ident, None)
            self._threads.pop(ident, None)

    def _answer(self, ident: str, answer: int, role: str, stop: Stop, out: queue.SimpleQueue) -> None:
        parts: list[str] = []
        fields: dict[str, Any] = {}
        started = time.monotonic()
        try:
            saved, cut = started, False
            for item in self._generate(ident, answer, role, stop):
                if item["type"] == "text":
                    if not parts:
                        fields["first_token_seconds"] = elapsed(started)
                    parts.append(item["text"])
                    if time.monotonic() - saved > SAVE_SECONDS:
                        saved = time.monotonic()
                        self.conversations.update_message(answer, content=_whole(parts))
                elif item["type"] == "discard":  # it was reasoning after all
                    parts.clear()
                    fields.pop("first_token_seconds", None)
                elif item["type"] == "end":
                    fields.update(item["usage"])
                    cut = item["cut"]
                    continue
                out.put(item)
            fields.update(status="failed" if not parts else "cut_off" if cut else "complete", error=None if parts else "the model sent no text")
        except Exception as e:  # noqa: BLE001  whatever happened is stored on the message, never hidden
            stopped = stop.requested.is_set() and not stop.timed_out
            fields.update(status="stopped" if stopped else "failed",
                          error=None if stopped else self._clean.text(f"{type(e).__name__}: {e}"))
        finally:
            fields.update(content=_whole(parts), seconds=elapsed(started))
            try:
                self.conversations.update_message(answer, **fields)
            finally:
                self._finish(ident)
                out.put({"type": "done", "answer": answer, **{k: v for k, v in fields.items() if k != "content"}})
                out.put(None)

    def _generate(self, ident: str, answer: int, role: str, stop: Stop) -> Iterator[dict[str, Any]]:
        target = self.target(role)
        assert self.config is not None
        endpoint = next(p for p in self.config.providers if p.id == target.provider_id)
        if endpoint.locality != "local":
            raise ConfigError(f"{target.model_id} is a paid cloud model. Chat has no spending limit yet, so it uses local "
                              "models only; choose a role with a local model")
        adapter = connect(endpoint)
        if not isinstance(adapter, HttpAdapter):
            raise ConfigError(f"provider {endpoint.id} cannot stream")
        turns = [Message("system", SYSTEM), *(Message("assistant" if t["role"] == "assistant" else "user", t["content"])
                                              for t in self.conversations.transcript(ident))]
        try:
            context = plan(turns, None, target, required=frozenset({0, len(turns) - 1}))
        except ContextOverflow as e:
            raise ValueError(str(e)) from e
        call = prepare(adapter, target, context, schema=None, seed=7, resources=self.config.resources, models=self.models)
        yield {"type": "status", "status": "checking", "model": target.model_id, "context_limit": target.context_limit, "omitted": len(context.omitted_refs)}
        call.identify(5.0)

        def check() -> None:
            if stop.requested.is_set():
                raise llm.ProviderError("stopped while waiting", sent=False)

        yield {"type": "status", "status": "waiting"}
        try:
            grant = DeviceSlot().acquire({"call_id": f"chat:{ident[:8]}:{answer}", "model": target.model_id,
                                          "base_url": redact(adapter.base_url)}, timeout=call.slot_wait or adapter.timeout, check=check,
                                         settles=call.settles)
        except DeviceError as e:
            raise llm.CapacityUncertain(str(e), sent=False) from e
        known, why, confirmed = False, "chat interrupted", None
        try:
            call.admit(float(endpoint.load_timeout_seconds), check)
            check()
            yield {"type": "status", "status": "generating"}
            confirmed = False
            self.models.observe(target.provider_id, target.model_id, "requested", source="chat request, no answer yet")
            reasoning = False
            answer_parts = stream_chat(adapter, ChatRequest(target, context.messages), timeout=adapter.timeout, stop=stop)
            for d in _watched(answer_parts, watch_request(adapter, target.model_id, self.models)):
                if not confirmed:  # a model that answers is loaded; before its first word nobody has said so
                    confirmed = True
                    self.models.observe(target.provider_id, target.model_id, "loaded", source="first part of a chat answer")
                if d.kind == "text":
                    yield {"type": "text", "text": d.text}
                elif d.kind == "discard":
                    yield {"type": "discard"}
                elif d.kind == "reasoning" and not reasoning:
                    reasoning = True
                    yield {"type": "status", "status": "reasoning"}
                elif d.kind == "end":
                    known = True
                    yield {"type": "end", "cut": d.done_reason == "length", "usage": {"model": d.model, "input_tokens": d.input_tokens,
                                                    "output_tokens": d.output_tokens}}
        except llm.ProviderError as e:
            known, why = not e.sent, str(e)
            raise
        finally:
            if confirmed is False:  # asked, and nothing came back
                self.models.observe(target.provider_id, target.model_id, "unknown", source="the chat request ended without an answer")
            if confirmed is not None:
                call.done()
            grant.release(completion_known=known, reason=redact(why))


def _watched(parts: Iterator[Delta], watch: Watch) -> Iterator[Delta]:
    with watch:
        yield from parts


def _whole(parts: list[str]) -> str:
    """The text so far. A character split over two chunks is joined; half a character cannot be stored."""
    return "".join(parts).encode("utf-16", "surrogatepass").decode("utf-16", "replace")
