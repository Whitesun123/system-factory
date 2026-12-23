"""Streamed replies for ordinary chat. Workflows never use this: a role's reply is judged whole, not as it arrives.

One request, one connection, no retry and no other target. Model reasoning (a separate field or a <think> block) is
dropped here: it is neither shown nor stored, only the fact that the model is reasoning is reported."""
from __future__ import annotations

import http.client
import json
import queue
import threading
import time
import urllib.parse
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, Literal

from ... import llm
from .base import HttpAdapter, rows, text
from .ports import ChatRequest
from .transport import Response, check_status

MAX_LINE_BYTES = 1024 * 1024
OPEN, CLOSE = "<think>", "</think>"
POLL_SECONDS = 0.1


@dataclass(frozen=True, slots=True)
class Delta:
    kind: Literal["text", "reasoning", "discard", "end"]
    text: str = ""
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    done_reason: str | None = None


class Stop:
    """Lets another thread end a request that is blocked waiting for the server."""

    def __init__(self) -> None:
        self.requested = threading.Event()
        self.timed_out = False
        self._lock = threading.Lock()
        self._sock: Any = None

    def __call__(self) -> None:
        with self._lock:
            self.requested.set()
            if self._sock is not None:
                llm._abort(self._sock)

    def watch(self, sock: Any) -> bool:
        """False when the stop came first: nothing may be sent."""
        with self._lock:
            self._sock = sock
            return not self.requested.is_set()

    def close(self) -> None:
        """End the connection without calling it a stop: the reply is complete or was refused."""
        with self._lock:
            if self._sock is not None:
                llm._abort(self._sock)

    def expire(self) -> None:
        self.timed_out = True
        self()


def stream_chat(adapter: HttpAdapter, request: ChatRequest, *, timeout: float, stop: Stop) -> Iterator[Delta]:
    native = adapter.kind == "ollama"
    target = request.target
    if native:
        body = {**llm.ollama_body(target.model_id, request.wire_messages(), schema=None, keep_alive=target.keep_alive,
                                  options={"temperature": request.temperature, "seed": request.seed,
                                           "num_ctx": target.context_limit, "num_predict": target.max_output_tokens}),
                "stream": True}
    else:
        body = {"model": target.model_id, "messages": request.wire_messages(), "stream": True,
                "stream_options": {"include_usage": True}, "max_tokens": target.max_output_tokens,
                "temperature": request.temperature, "seed": request.seed}
    url = adapter.base_url + ("/api/chat" if native else "/chat/completions")
    timer = threading.Timer(max(timeout, 0.05), stop.expire)
    timer.daemon = True
    timer.start()
    try:
        yield from _checked(_decode(_pumped(_lines(adapter, url, body, stop), stop), native), target.model_id)
    except (OSError, http.client.HTTPException) as e:
        if stop.timed_out:
            raise llm.InferenceTimeout(f"{url} did not finish within {timeout:.0f}s") from e
        if stop.requested.is_set():
            raise llm.ProviderError("stopped") from e
        raise llm.ProviderUnavailable(f"{url}: connection lost during the reply: {type(e).__name__}") from e
    finally:
        timer.cancel()


def _pumped(lines: Iterator[bytes], stop: Stop) -> Iterator[bytes]:
    """Read on a helper thread: on Windows, closing a socket does not wake a read that waits for a silent server."""
    if stop.requested.is_set():
        raise llm.ProviderError("stopped before sending", sent=False)
    out: queue.SimpleQueue[bytes | BaseException | None] = queue.SimpleQueue()

    def read() -> None:
        try:
            for line in lines:
                out.put(line)
            out.put(None)
        except BaseException as e:  # noqa: BLE001  handed to the caller, which raises it
            out.put(e)

    threading.Thread(target=read, daemon=True, name="sf-chat-read").start()
    try:
        while True:
            try:
                item = out.get(timeout=POLL_SECONDS)
            except queue.Empty:
                if stop.requested.is_set():
                    raise OSError("abandoned") from None
                continue
            if item is None:
                return
            if isinstance(item, BaseException):
                raise item
            yield item
    finally:
        stop.close()


def _lines(adapter: HttpAdapter, url: str, body: dict, stop: Stop) -> Iterator[bytes]:
    parts = urllib.parse.urlsplit(url)
    cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    conn = cls(parts.hostname or "", parts.port, timeout=llm.CONNECT_SECONDS)
    try:
        try:
            conn.connect()
        except OSError as e:
            raise llm.ProviderUnavailable(f"{url} is not reachable: {type(e).__name__}", sent=False) from e
        conn.auto_open = 0  # an aborted request is never sent again
        conn.sock.settimeout(None)  # the timer and `stop` end a blocked read
        if not stop.watch(conn.sock):
            raise llm.ProviderError("stopped before sending", sent=False)
        conn.request("POST", parts.path, body=json.dumps(body).encode("utf-8"),
                     headers={**adapter._headers(), "Content-Type": "application/json"})
        reply = conn.getresponse()
        if reply.status >= 300:
            shown = adapter._clean(Response(reply.status, reply.read(2000).decode("utf-8", "replace")))
            check_status(shown, what=url)
            raise llm.ProviderError(f"{url} returned HTTP {reply.status}")
        while line := reply.readline(MAX_LINE_BYTES + 1):
            if len(line) > MAX_LINE_BYTES:
                raise llm.ProviderError(f"{url} sent an oversized line")
            yield line
        if stop.requested.is_set():  # an aborted socket can look like a normal end
            raise OSError("aborted")
    finally:
        conn.close()


def _decode(lines: Iterator[bytes], native: bool) -> Iterator[Delta]:
    model = reason = None
    counts: tuple[int | None, int | None] = (None, None)
    ended = False
    for raw in lines:
        line = raw.strip()
        if not native:
            if not line.startswith(b"data:"):
                continue
            line = line[5:].strip()
            if line == b"[DONE]":
                ended = True
                break
        if not line:
            continue
        try:
            item = json.loads(line)
        except (ValueError, RecursionError) as e:
            raise llm.ProviderError("the server sent a stream that is not JSON") from e
        if not isinstance(item, dict):
            raise llm.ProviderError("the server sent a stream that is not JSON objects")
        if item.get("error"):
            raise llm.ProviderError(f"the server reported an error: {llm.redact(str(item['error'])[:300])}")
        model = text(item.get("model")) or model
        choice = {} if native else (rows(item, "choices") or [{}])[0]
        message = item.get("message") if native else choice.get("delta")
        message = message if isinstance(message, dict) else {}
        if text(message.get("thinking")) or text(message.get("reasoning_content")) or text(message.get("reasoning")):
            yield Delta("reasoning", model=model)
        if content := text(message.get("content")):
            yield Delta("text", content, model)
        reason = text(item.get("done_reason") if native else choice.get("finish_reason")) or reason
        usage = item if native else item.get("usage")
        if isinstance(usage, dict):
            names = ("prompt_eval_count", "eval_count") if native else ("prompt_tokens", "completion_tokens")
            found = llm._count(usage, names[0]), llm._count(usage, names[1])
            counts = found if found != (None, None) else counts
        if native and item.get("done") is True:
            ended = True
            break
    if not ended:
        raise llm.ProviderUnavailable("the server ended the reply before it was complete")
    yield Delta("end", "", model, *counts, reason)


def _checked(deltas: Iterator[Delta], wanted: str) -> Iterator[Delta]:
    """Refuse a reply from another or an unnamed model before any of it is shown, and drop reasoning.

    Reasoning is a <think> block at the very start. Some templates open it in the prompt, so that only </think> arrives:
    what came before is then taken back. The tags later in an answer are ordinary text."""
    held, thinking, begun, closed, size = "", False, False, False, 0
    for d in deltas:
        problem = llm.served_problem(wanted, d.model)
        if problem is not None:
            raise problem
        size += len(d.text)
        if size > llm.MAX_CONTENT_CHARS:
            raise llm.InvalidModelOutput(f"the reply exceeded {llm.MAX_CONTENT_CHARS} characters")
        if d.kind == "reasoning":
            yield d
            continue
        held += d.text
        last = d.kind == "end"
        if not begun and not thinking:
            start = held.lstrip()
            if start.startswith(OPEN):
                thinking, held = True, start[len(OPEN):]
            elif not last and OPEN.startswith(start):
                continue  # nothing yet, or perhaps the beginning of the tag
        if not closed and (at := held.find(CLOSE)) >= 0:
            if begun:
                yield Delta("discard")
            yield Delta("reasoning")
            thinking, closed, begun, held = False, True, False, held[at + len(CLOSE):].lstrip()
        keep = 0 if last or closed else _partial(held, CLOSE)
        shown, held = held[:len(held) - keep], held[len(held) - keep:]
        if thinking:
            yield Delta("reasoning")
        elif shown:
            begun = True
            yield Delta("text", shown, d.model)
        if d.kind == "end":
            yield d


def _partial(value: str, tag: str) -> int:
    """How many trailing characters could be the beginning of `tag`."""
    return next((n for n in range(min(len(tag) - 1, len(value)), 0, -1) if tag.startswith(value[-n:])), 0)


def elapsed(since: float) -> float:
    return round(time.monotonic() - since, 3)
