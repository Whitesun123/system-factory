"""LLM provider layer: Ollama (local, default for real runs) and per-call evidence records.

Every inference attempt, successful or not, produces one `llm_calls` row with the exact model, its
digest, whether execution was real or simulated, timings and the token counts reported by the runtime.
Token counts are copied from the provider's response (Ollama: prompt_eval_count / eval_count); they are
never estimated, and a count the provider did not report stays None.

M2.3: when the recorder writes to the workflow store, every call is reserved in the ledger before dispatch (refused if
it would cross the budget), bounded by the earliest of the provider timeout and the step and workflow deadlines,
abortable while in flight (cancellation, deadline, lost lease), and settled exactly once: settled with the reported
usage, unsent when no inference can have happened, or uncertain (reservation kept) when it may have run.
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import math
import os
import threading
import http.client
import socket
import time
import urllib.parse
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

import logging

import httpx

from .sandbox import StepTimeout

log = logging.getLogger(__name__)

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"


NO_REPLY = "(no reply)"  # stands for an empty answer in a conversation; some providers refuse an empty message


class ProviderError(Exception):
    """`sent` is False only when the request provably never reached the provider (connection refused)."""
    status = "error"

    def __init__(self, message: str = "", *, sent: bool = True):
        super().__init__(message)
        self.sent = sent


class ProviderUnavailable(ProviderError):
    status = "unavailable"


class ModelNotFound(ProviderError):
    status = "model_missing"


class InferenceTimeout(ProviderError):
    status = "timeout"


if TYPE_CHECKING:
    from .v2.config.schema import Price
    from .v2.resources.device import Grant


class ChangeUnfinished(ProviderError):
    """A load or unload of a model was begun and its end was not seen. This server settles it at a later call; until
    then no other server may use the GPU either, so asking another target is no way out."""
    status = "unavailable"


class InvalidModelOutput(ProviderError):
    status = "invalid_output"


class IdentityMismatch(ProviderError):
    """The endpoint offers or served something other than the requested model, or does not say what it served."""
    status = "identity_mismatch"


class UnsupportedRequest(ProviderError):
    """The endpoint cannot honour the request as asked (schema, context). It is never repeated without the constraint."""
    status = "unsupported"


class AccessRefused(ProviderError):
    status = "refused"


class RateLimited(ProviderError):
    status = "rate_limited"


class CapacityUncertain(ProviderError):
    """An earlier local call may still occupy the device, and only a person can say that it does not."""
    status = "capacity_uncertain"


class BillingUncertain(ProviderError):
    """An earlier paid call of this role may have been billed without a known outcome. Asking again could pay twice."""
    status = "billing_uncertain"


# the same request would fail the same way: a human must change something before the workflow continues
NEEDS_HUMAN = (ModelNotFound, IdentityMismatch, UnsupportedRequest, AccessRefused, CapacityUncertain,
               BillingUncertain)


from .redaction import redact, redact_obj  # noqa: E402,F401  re-exported for existing importers

def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


# ------------------------------------------------------------------ Ollama
@dataclass
class ChatResult:
    content: str
    model: str | None  # None: the provider did not say which model answered
    input_tokens: int | None  # None: not reported by the provider (never estimated)
    output_tokens: int | None
    total_seconds: float
    load_seconds: float | None
    eval_seconds: float | None
    raw_meta: dict = field(default_factory=dict)


def cloud_model(name: str, row: Mapping[str, Any] | None = None) -> bool:
    """Whether a local Ollama server would forward this model to ollama.com: the name says so, or the server's own
    listing does (a copy can carry another name). Such a call sends the source off this machine."""
    tag = name.rpartition(":")[2].lower()
    return tag == "cloud" or tag.endswith("-cloud") or bool(row and (row.get("remote_host") or row.get("remote_model")))


CLOUD_MODEL = "is an Ollama cloud model: the local server would send the source to ollama.com, which is not authorized"


class OllamaClient:
    """Minimal client for the Ollama HTTP API (https://github.com/ollama/ollama/blob/main/docs/api.md)."""

    provider = "ollama"
    execution = "real-local"

    def __init__(self, base_url: str | None = None, timeout: float | None = None):
        self.base_url = (base_url or os.environ.get("SF_OLLAMA_URL") or DEFAULT_OLLAMA_URL).rstrip("/")
        self.timeout = float(timeout or os.environ.get("SF_OLLAMA_TIMEOUT", "300"))
        self._digests: dict[str, dict] = {}

    def _get(self, path: str, timeout: float = 5.0) -> dict:
        try:
            r = httpx.get(self.base_url + path, timeout=timeout)
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise ProviderUnavailable(f"Ollama not reachable at {self.base_url}: {e}") from e
        except httpx.TimeoutException as e:
            raise InferenceTimeout(f"Ollama did not answer {path} within {timeout}s") from e
        r.raise_for_status()
        return r.json()

    def version(self) -> str:
        return self._get("/api/version").get("version", "unknown")

    def models(self, timeout: float = 5.0) -> list[dict]:
        return self._get("/api/tags", timeout=timeout).get("models", [])

    def model_info(self, model: str, timeout: float = 5.0) -> dict:
        """Digest and details of an installed model, from /api/tags (cached per client). `timeout` lets a caller
        keep discovery inside its own deadline."""
        if model not in self._digests:
            for m in self.models(timeout=max(timeout, 0.05)):
                self._digests[m["name"]] = {"digest": m.get("digest"), "size": m.get("size"),
                                            "details": m.get("details", {}), "modified_at": m.get("modified_at"),
                                            "cloud": cloud_model(m["name"], m)}
        if model not in self._digests:
            raise ModelNotFound(f"model '{model}' is not installed in Ollama at {self.base_url} "
                                f"(run: ollama pull {model})")
        if self._digests[model]["cloud"]:
            raise AccessRefused(f"model '{model}' {CLOUD_MODEL}", sent=False)
        return self._digests[model]

    def status(self, models: list[str]) -> dict:
        """Availability report used by the dashboard, health endpoint and check script. Never raises."""
        out: dict[str, Any] = {"provider": "ollama", "url": self.base_url, "reachable": False, "version": None,
                               "models": {}}
        try:
            out["version"] = self.version()
            out["reachable"] = True
            installed = {m["name"]: m for m in self.models()}
            out["installed"] = sorted(installed)
            for name in models:
                m = installed.get(name)
                out["models"][name] = ({"installed": True, "digest": m.get("digest"),
                                        "parameter_size": m.get("details", {}).get("parameter_size"),
                                        "quantization": m.get("details", {}).get("quantization_level"),
                                        "family": m.get("details", {}).get("family")}
                                       if m else {"installed": False})
        except ProviderError as e:
            out["error"] = str(e)
        return out

    def chat(self, model: str, messages: list[dict], *, schema: dict | None = None, options: dict | None = None,
             timeout: float | None = None, should_stop: Callable[[], None] | None = None) -> ChatResult:
        body = ollama_body(model, messages, schema=schema,
                           keep_alive=os.environ.get("SF_OLLAMA_KEEP_ALIVE", "10m"),
                           options={"temperature": 0, "seed": 7,
                                    "num_ctx": int(os.environ.get("SF_OLLAMA_NUM_CTX", "12288")), **(options or {})})
        what = f"model '{model}' at {self.base_url}"
        r = _post(self.base_url + "/api/chat", body, timeout=timeout or self.timeout, should_stop=should_stop, what=what)
        if r.status_code == 404:
            raise ModelNotFound(f"model '{model}' not found in Ollama (run: ollama pull {model})")
        if r.status_code >= 400:
            raise ProviderError(f"Ollama returned HTTP {r.status_code}: {r.text[:300]}")
        try:
            d = r.json()
        except ValueError as e:
            raise ProviderError(f"Ollama returned a reply that is not JSON: {r.text[:200]!r}") from e
        return ollama_result(d, what=what)


def ollama_body(model: str, messages: list[dict], *, schema: dict | None, options: dict,
                keep_alive: str | None) -> dict:
    body: dict[str, Any] = {"model": model, "messages": messages, "stream": False, "options": options}
    if keep_alive is not None:
        body["keep_alive"] = keep_alive
    if schema is not None:
        body["format"] = schema  # Ollama structured outputs: constrain the reply to this JSON schema
    return body


def _seconds(d: dict[str, Any], key: str) -> float | None:
    """A duration that the server left out is unknown, not zero."""
    value = _count(d, key)
    return None if value is None else value / 1e9


def ollama_result(d: Any, *, what: str) -> ChatResult:
    """An /api/chat reply. A reply without text content was still generated and counted: it settles with its usage
    and is then unusable model output (malformed), never a crash that leaves the call open."""
    if not isinstance(d, dict):
        raise ProviderError(f"{what}: Ollama returned JSON that is not an object: {str(d)[:200]!r}")
    ns = 1e9
    message = d.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    served = d.get("model")
    return ChatResult(content=content if isinstance(content, str) else "",
                      model=served if isinstance(served, str) and served else None,
                      input_tokens=_count(d, "prompt_eval_count"), output_tokens=_count(d, "eval_count"),
                      total_seconds=(_count(d, "total_duration") or 0) / ns,
                      load_seconds=_seconds(d, "load_duration"),
                      eval_seconds=_seconds(d, "eval_duration"),
                      raw_meta={k: d.get(k) for k in ("done_reason", "created_at")})


def served_problem(requested: str, served: str | None) -> IdentityMismatch | None:
    """The served model must be the requested one. `name` and `name:latest` are one Ollama tag."""
    if served is None:
        return IdentityMismatch(f"the provider did not report which model answered the request for '{requested}'")
    if served.removesuffix(":latest") != requested.removesuffix(":latest"):
        return IdentityMismatch(f"requested model '{requested}' but the provider served '{served}'")
    return None


MAX_COUNT = 2 ** 53  # a counter beyond this is not a measurement; it is unknown, and SQLite could not store it


def _count(reply: dict, key: str) -> int | None:
    value = reply.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    return value if 0 <= value <= MAX_COUNT else None


ABORT_POLL_SECONDS = 0.2
CONNECT_SECONDS = 5.0
CLEANUP_SECONDS = 2.0
MAX_REPLY_BYTES = 32 * 1024 * 1024
MAX_CONTENT_CHARS = 1_000_000  # far beyond any output limit in use; a longer answer is charged and not used


@dataclass
class _Response:
    status_code: int
    text: str

    def json(self) -> Any:
        return json.loads(self.text)


def _mark_unsent(exc: Any) -> None:
    """Preserve the cancellation or timeout type and tell the recorder no POST began."""
    exc.sent = False


def _post(url: str, body: dict, *, timeout: float, should_stop: Callable[[], None] | None = None,
          what: str = "the provider", headers: Mapping[str, str] | None = None) -> _Response:
    """POST that stays responsive to cancellation, deadlines and lease loss for the whole request (review H4).

    The request runs on a helper thread over a socket this function owns. The caller's thread polls `should_stop` and
    a monotonic deadline; on either it shuts the socket down (SHUT_RDWR), which wakes a reader blocked in `recv` on
    Windows and Linux alike and sends the server a FIN, so it observes the disconnect and can stop generating. The
    caller records such a call as uncertain: it may already have consumed tokens."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ProviderError(f"unsupported provider URL scheme for {what}", sent=False)
    deadline = time.monotonic() + max(float(timeout), 0.0)
    cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    conn = cls(parts.hostname, parts.port, timeout=min(CONNECT_SECONDS, max(deadline - time.monotonic(), 0.05)))
    try:
        conn.connect()
    except OSError as e:  # refused, unreachable or no answer to the handshake: nothing reached a model
        conn.close()
        raise ProviderUnavailable(f"{what} is not reachable: {e}", sent=False) from e
    conn.auto_open = 0  # http.client would silently reconnect and send again after an abort closed the socket
    sock = conn.sock
    sock.settimeout(max(deadline - time.monotonic(), 0.05))  # a bound on each read, in addition to the poll
    payload = json.dumps(body).encode("utf-8")
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    box: dict[str, Any] = {}

    # A slow connect or a delayed sender must not turn a cancelled call into a POST.
    # Serialize the last permission to send with a timeout on the polling thread.
    send_lock = threading.Lock()
    stopped = sending = False

    def before_send() -> None:
        if should_stop is not None:
            should_stop()
        if time.monotonic() >= deadline:
            raise InferenceTimeout(f"{what} timed out before sending", sent=False)

    try:
        before_send()
    except BaseException as exc:
        conn.close()
        _mark_unsent(exc)
        raise

    def run() -> None:
        nonlocal sending
        try:
            before_send()
            with send_lock:
                if stopped:
                    return
                sending = True
            conn.request("POST", path, body=payload, headers={**(headers or {}), "Content-Type": "application/json"})
            resp = conn.getresponse()
            data = resp.read(MAX_REPLY_BYTES + 1)
            if len(data) > MAX_REPLY_BYTES:
                raise ProviderError(f"{what} sent a reply larger than {MAX_REPLY_BYTES} bytes")
            box["response"] = _Response(resp.status, data.decode("utf-8", "replace"))
        except BaseException as e:  # noqa: BLE001  re-raised on the caller's thread
            box["error"] = e

    worker = threading.Thread(target=contextvars.copy_context().run, args=(run,), name="sf-inference", daemon=True)
    worker.start()
    try:
        while True:
            worker.join(min(ABORT_POLL_SECONDS, max(deadline - time.monotonic(), 0.0)) or 0.01)
            if not worker.is_alive():
                break
            if time.monotonic() >= deadline:
                raise InferenceTimeout(f"{what} did not finish within {timeout:.1f}s")
            if should_stop is not None:
                should_stop()
    except BaseException as exc:
        with send_lock:
            stopped = True
            if not sending:
                _mark_unsent(exc)
            elif getattr(exc, "sent", True) is False:  # whoever stops the wait cannot know that the request had left
                exc.sent = True  # type: ignore[attr-defined]
        _abort(sock)
        worker.join(CLEANUP_SECONDS)
        if worker.is_alive():  # still blocked after shutdown: report it, the hold stays uncertain either way
            log.warning("inference request to %s was abandoned but its thread is still blocked", what)
        conn.close()
        raise
    conn.close()
    if "error" in box:
        err = box["error"]
        if not sending:
            _mark_unsent(err)
            raise err
        if isinstance(err, (socket.timeout, TimeoutError)):
            raise InferenceTimeout(f"{what} did not finish within {timeout:.1f}s") from err
        if isinstance(err, (OSError, http.client.HTTPException)):  # the connection broke after the request was sent
            raise ProviderUnavailable(f"{what}: connection lost during the request: {err}") from err
        raise err
    return box["response"]


def _abort(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass  # already closed by the peer
    try:
        sock.close()
    except OSError:
        pass


_UNPARSED = object()


def parse_json(text: str) -> dict:
    """The model's reply as a JSON object. Valid JSON that is not an object (a list, a string, a number) is invalid
    output too: every caller reads fields from it."""
    obj: object = _UNPARSED
    try:
        obj = json.loads(text)
    except (ValueError, RecursionError):  # also an over-long number, or nesting too deep to decode
        start, end = text.find("{"), text.rfind("}")
        if 0 <= start < end:
            try:
                obj = json.loads(text[start:end + 1])
            except (ValueError, RecursionError):
                pass
    if isinstance(obj, dict):
        return obj
    if obj is not _UNPARSED:
        raise InvalidModelOutput(f"model reply is JSON but not an object: {text[:200]!r}")
    raise InvalidModelOutput(f"model reply is not valid JSON: {text[:200]!r}")


@dataclass(frozen=True)
class PreparedCall:
    """One fully decided request: who is asked, exactly what is sent, and the token bounds it is reserved with.

    `identify(timeout)` reads the endpoint's own metadata (digest, details) and raises before anything is sent when
    the target is not what was configured. `send(timeout, should_stop)` performs the single request."""
    provider: str
    execution: str
    base_url: str
    model: str
    messages: list[dict]
    schema: dict | None
    timeout: float
    options: dict
    input_bound: int
    output_bound: int
    identify: Callable[[float], dict]
    send: Callable[[float, Callable[[], None]], ChatResult]
    details: dict = field(default_factory=dict)
    # While holding the device slot: memory floors, or having the model loaded within the given seconds. Raises unsent.
    admit: Callable[[float, Callable[[], None]], dict | None] = lambda timeout, should_stop: None
    done: Callable[[], None] = lambda: None  # the request is over, however it ended; the slot is still held
    settles: str | None = None  # the endpoint whose unfinished model change `admit` follows to its end
    price: Price | None = None  # None: this call costs nothing
    slot_wait: float | None = None  # how long to wait for the slot; None: the call's own limit, which it uses up


def _load_seconds(res: ChatResult, details: dict) -> float | None:
    """The provider's own figure, else what System Factory measured when it had the model loaded for this call."""
    if res.load_seconds is not None or "lifecycle" not in details:
        return res.load_seconds
    return details["lifecycle"].get("load_seconds", 0.0)


class Recorder:
    """Wraps inference calls so that every attempt is persisted as an `llm_calls` row and, for the workflow store,
    reserved and settled in the ledger (M2.3)."""

    def __init__(self, store, wf_id: int, iteration: int | None, step: str, role: str, *, attempt: int | None = None,
                 deadline: float | None = None, should_stop: Callable[[], None] | None = None,
                 attempt_row: int | None = None, models: Any = None):
        self.models = models  # where observed model states are shown (`ModelActivity`), or None
        self.store, self.wf_id, self.iteration, self.step, self.role = store, wf_id, iteration, step, role
        self.attempt, self.deadline, self.should_stop, self.attempt_row = attempt, deadline, should_stop, attempt_row
        self.calls = 0
        self.ledger = None
        if hasattr(store, "tx"):  # the workflow store; evaluation call logs keep records only
            from .ledger import Ledger
            self.ledger = Ledger(store)

    def _prefix(self) -> str:
        """The durable part of this recorder's call ids. The ordinal is allocated by the ledger (review H5)."""
        from .store import bound_lease
        lease = bound_lease()
        generation = lease.generation if lease and lease.workflow_id == self.wf_id else 0
        if self.attempt_row is not None:
            return f"wf{self.wf_id}:g{generation}:r{self.attempt_row}:{self.role}"
        return f"wf{self.wf_id}:g{generation}:{self.step}:{self.role}:i{self.iteration}:a{self.attempt}"

    def _call_id(self) -> str:
        """A call id for records without a ledger (evaluation logs)."""
        self.calls += 1
        return f"{self._prefix()}:c{self.calls}:{os.urandom(4).hex()}"

    @staticmethod
    def _bounds(options: dict | None) -> tuple[dict, int, int]:
        """The options actually sent, with the output cap made explicit, and the (input, output) token bounds.

        The input bound is the context window (the server truncates a longer prompt to it); the output bound is the
        `num_predict` the request carries, defaulting to the context window, so the reserved bound is enforced on the
        wire instead of being assumed (review H7)."""
        opts = dict(options or {})
        ctx = int(opts.get("num_ctx") or os.environ.get("SF_OLLAMA_NUM_CTX", "12288"))
        out = int(opts.get("num_predict") or 0)
        opts["num_ctx"], opts["num_predict"] = ctx, out if out > 0 else ctx
        return opts, ctx, opts["num_predict"]

    def _check_active(self) -> None:
        if self.should_stop is not None:
            self.should_stop()
        from .store import LeaseLost, bound_lease
        lease = bound_lease()
        if lease is not None and hasattr(self.store, "lease_current") and not self.store.lease_current(lease):
            raise LeaseLost(f"workflow {self.wf_id}: the lease was lost during the model call")

    def _remaining(self, limit: float, purpose: str, *, received: bool = False) -> float:
        """Cancellation, ownership and the earliest deadline, checked again at each phase of a call."""
        self._check_active()
        if self.deadline is None:
            return limit
        remaining = self.deadline - time.time()
        if remaining <= 0:
            if received:
                raise StepTimeout(f"deadline reached before the {purpose or 'model'} reply could be used")
            raise StepTimeout(f"deadline reached before the {purpose or 'model'} call was sent; nothing was sent")
        return min(limit, remaining)

    def chat(self, client: OllamaClient, model: str, messages: list[dict], *, schema: dict | None = None,
             purpose: str = "", timeout: float | None = None,
             options: dict | None = None) -> tuple[ChatResult, dict]:
        opts, in_bound, out_bound = self._bounds(options)
        return self.dispatch(PreparedCall(
            provider=client.provider, execution=client.execution, base_url=client.base_url, model=model,
            messages=messages, schema=schema, timeout=client.timeout, options=opts, input_bound=in_bound,
            output_bound=out_bound, identify=lambda t: client.model_info(model, timeout=t),
            send=lambda t, stop: client.chat(model, messages, schema=schema, timeout=t, options=opts,
                                             should_stop=stop)), purpose=purpose, timeout=timeout)

    def dispatch(self, call: PreparedCall, *, purpose: str = "", timeout: float | None = None) -> tuple[ChatResult, dict]:
        """The only path from a role to a model: reserve, identify, take the slot, send once, settle."""
        limit = self._remaining(float(timeout or call.timeout), purpose)
        prompt_text = json.dumps(call.messages, ensure_ascii=False)
        request_sha = sha256(json.dumps({"model": call.model, "messages": call.messages, "schema": call.schema,
                                         "options": call.options}, sort_keys=True, ensure_ascii=False))
        rec: dict[str, Any] = {
            "workflow_id": self.wf_id, "iteration": self.iteration, "step": self.step, "role": self.role,
            "provider": call.provider, "execution": call.execution, "model": call.model, "purpose": purpose,
            "base_url": call.base_url, "started_at": time.time(), "prompt_sha256": sha256(prompt_text),
            "prompt": redact(prompt_text, code=True), "model_digest": None, "model_details": dict(call.details),
            "request_sha256": request_sha, "num_predict": call.output_bound}
        call_id = self._reserve(call, request_sha)
        dispatched = completion_known = False
        grant: Grant | None = None
        try:
            info = call.identify(min(limit, 5.0))
            rec["model_digest"], rec["model_details"] = info.get("digest"), info.get("details", {})
            limit = self._remaining(limit, purpose)  # cancellation, lease or deadline during discovery: not sent
            if call.execution == "real-local":
                grant = self._take_slot(call, call_id, self._remaining(call.slot_wait or limit, purpose), purpose)
                rec["model_details"] = {**rec["model_details"], "device": {
                    "waited_seconds": grant.waited_seconds, "reconciled": grant.reconciled}}
                limit = self._remaining(limit if call.slot_wait else max(limit - grant.waited_seconds, 0.05), purpose)
                change = call.admit(self._remaining(math.inf, purpose), self._check_active)
                if change:
                    rec["model_details"] = {**rec["model_details"], "lifecycle": change}
            if self.ledger is not None:
                self.ledger.dispatch(call_id)  # the single right to send this call (review H5)
            limit = self._remaining(limit, purpose)  # dispatch may have waited for SQLite
            dispatched = True
            rec["model_details"] = {**rec["model_details"], "sent_at": time.time()}
            res = call.send(limit, self._check_active)
            completion_known = True
        except ProviderError as e:
            never_ran = not dispatched or isinstance(e, ModelNotFound) or not e.sent
            # an HTTP answer ends the request; a timeout or a lost connection says nothing about the server
            completion_known = never_ran or not isinstance(e, (InferenceTimeout, ProviderUnavailable))
            rec.update(status=e.status, error=str(e), finished_at=time.time())
            if never_ran:
                rec["model_details"] = {**rec["model_details"], "sent_at": None}
            self._close(call_id, rec, "unsent" if never_ran else "uncertain", str(e), best_effort=True)
            raise
        except BaseException as e:  # cancelled, deadline or lost lease while the model was generating
            dispatched = dispatched and getattr(e, "sent", True)
            completion_known = not dispatched
            rec.update(status="cancelled" if dispatched else "error", error=f"{type(e).__name__}: {e}",
                       finished_at=time.time())
            if not dispatched:
                rec["model_details"] = {**rec["model_details"], "sent_at": None}
            self._close(call_id, rec, "uncertain" if dispatched else "unsent", f"{type(e).__name__}: {e}",
                        best_effort=True)
            raise
        finally:
            if grant is not None:
                if dispatched:
                    call.done()
                grant.release(completion_known=completion_known, reason=str(rec.get("error") or "interrupted"))
        answer_sha = sha256(res.content)
        problem: ProviderError | None = served_problem(call.model, res.model)
        if len(res.content) > MAX_CONTENT_CHARS:
            problem = problem or InvalidModelOutput(f"the reply has {len(res.content)} characters, more than any "
                                                    f"configured output; the limit is {MAX_CONTENT_CHARS}")
            res = replace(res, content=res.content[:MAX_CONTENT_CHARS])
        rec.update(status=problem.status if problem else "ok", error=str(problem) if problem else None,
                   finished_at=time.time(), input_tokens=res.input_tokens, output_tokens=res.output_tokens,
                   runtime_seconds=res.total_seconds,
                   load_seconds=_load_seconds(res, rec["model_details"]), eval_seconds=res.eval_seconds,
                   response=redact(res.content, code=True), response_sha256=answer_sha,
                   served_model=res.raw_meta.get("release") or res.model,
                   done_reason=res.raw_meta.get("done_reason"))
        # the answer arrived: its known usage is recorded before deciding whether the step may still use it
        rec["id"] = self._close(call_id, rec, "settled", None, usage=(res.input_tokens, res.output_tokens),
                                cost=self._cost(call, res))
        rec["call_id"], rec["cost_microusd"] = call_id, self._cost(call, res)
        self._remaining(limit, purpose, received=True)
        if problem is not None:  # charged, recorded with the name that was served, and never used
            self.malformed(rec, str(problem))
            raise problem
        return res, rec

    @staticmethod
    def _cost(call: PreparedCall, res: ChatResult) -> int | None:
        """What the answer cost by list price. None when a paid provider did not report its tokens: then the
        reservation stays counted in full."""
        if call.price is None:
            return 0
        if res.input_tokens is None or res.output_tokens is None:
            return None
        return call.price.cost(res.input_tokens, res.output_tokens)

    def _reserve(self, call: PreparedCall, request_sha: str) -> str:
        if self.ledger is None:
            if call.price is not None:
                raise AccessRefused("a paid model is only asked where a spending limit applies; nothing was sent", sent=False)
            return self._call_id()
        terms = self.store.paid_terms() if call.price else None
        if terms is not None and call.provider not in terms.providers:
            raise AccessRefused(f"{call.provider} is switched off in the present configuration; nothing was sent", sent=False)
        open_calls = self.ledger.unresolved_paid(self.wf_id, step=self.step, role=self.role) if call.price else []
        if open_calls:
            raise BillingUncertain(f"{len(open_calls)} earlier paid call(s) of {self.role} may have been billed without a "
                                   f"known outcome ({', '.join(e['call_id'] for e in open_calls)}); check the provider's "
                                   "usage page and settle them with `ledger-resolve`", sent=False)
        from .store import bound_lease  # BudgetRefused propagates: nothing reserved, nothing sent
        lease = bound_lease()
        entry = self.ledger.reserve(None, self.wf_id, input_tokens=call.input_bound, output_tokens=call.output_bound,
                                    microusd=call.price.cost(call.input_bound, call.output_bound) if call.price else 0,
                                    rate_version=f"{call.provider}:{call.execution}:"
                                                 f"{call.price.version if call.price else 'no-charge'}",
                                    step=self.step, role=self.role, attempt_id=self.attempt,
                                    lease_generation=lease.generation if lease else None,
                                    request_sha256=request_sha, attempt_row=self.attempt_row,
                                    prefix=self._prefix(), model=call.model)
        return entry["call_id"]

    def _take_slot(self, call: PreparedCall, call_id: str, limit: float, purpose: str) -> Grant:
        """Wait for this machine's generation slot; cancellation, a lost lease or the deadline ends the wait unsent."""
        from .v2.resources.device import DeviceBusy, DeviceError, DeviceSlot

        def check() -> None:
            self._remaining(limit, purpose)

        try:
            return DeviceSlot().acquire({"call_id": call_id, "model": call.model, "base_url": redact(call.base_url)},
                                        timeout=limit, check=check, settles=call.settles)
        except DeviceBusy as e:
            raise InferenceTimeout(str(e), sent=False) from e
        except DeviceError as e:
            raise CapacityUncertain(str(e), sent=False) from e

    def _close(self, call_id: str, rec: dict, outcome: str, note: str | None, *,
               usage: tuple[int | None, int | None] = (None, None), cost: int | None = None,
               best_effort: bool = False) -> int | None:
        from .store import LeaseLost
        note = redact(note) if note else note
        try:
            if self.ledger is None:
                return self.store.add_llm_call(rec)
            from .ledger import settle_in
            with self.store.tx(self.wf_id) as c:  # the call row and its settlement commit together or not at all
                row = self.store.insert_llm_call(c, {**rec, "call_id": call_id})
                settle_in(c, call_id, outcome, input_tokens=usage[0], output_tokens=usage[1],  # type: ignore[arg-type]
                          cost_microusd=cost, llm_call_id=row, note=note)
            return row
        except LeaseLost:
            if best_effort:  # fenced out: recovery by the next owner marks the open reservation uncertain
                return None
            raise

    def malformed(self, rec: dict, reason: str) -> None:
        """The answer arrived (and was charged) but could not be used."""
        if self.ledger is not None and rec.get("call_id"):
            self.ledger.mark_malformed(rec["call_id"], reason)
