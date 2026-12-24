"""M3.2 and M3.3: adapter contracts over an injected transport. Synthetic replies; no live compatibility is implied."""
from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from systemfactory import llm
from systemfactory.v2.providers import transport as transport_mod
from systemfactory.v2.providers.ports import ChatRequest, Message
from systemfactory.v2.providers.service import connect, observed, prepare
from systemfactory.v2.routing.ports import ContextPlan

from .fake_ollama import DIGEST, MODEL
from .m3 import Scripted, a_target, endpoint

SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]}
TAGS = {"models": [{"name": MODEL, "digest": DIGEST, "details": {"quantization_level": "Q4_K_M"}}]}
OLLAMA = {"/api/version": {"version": "0.12.0"}, "/api/tags": TAGS, "/api/ps": {"models": [{"name": MODEL}]}}
ROW = {"id": MODEL, "status": {"value": "loaded"}, "context_length": 65536}
BASALT = {"/health": {"service": "basalt", "status": "ok"}, "/v1/models": {"data": [ROW]}}
DOWN = llm.ProviderUnavailable("refused", sent=False)


def adapter(kind: str, transport: Scripted, **extra):
    prefix = {"ollama": "", "basalt": "/v1", "openai_compatible": "/gateway/v1"}[kind]
    return connect(endpoint(kind, prefix, **extra), environ={"LOCAL_KEY": "k-123"}, transport=transport)


def completion(**changes) -> dict:
    return {"model": MODEL, "choices": [{"message": {"content": '{"a": "x"}'}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7}, **changes}


def ask(provider, target=None) -> llm.ChatResult:
    return provider.chat(ChatRequest(target or a_target(), (Message("user", "hi"),), SCHEMA, seed=3), timeout=5)


# ---- discovery is passive and honest
def test_ollama_inventory_keeps_native_metadata():
    t = Scripted(OLLAMA)
    found = adapter("ollama", t).discover(timeout=1)
    (m,) = found.models
    assert (found.status, m.model.digest, m.model.quantization, m.residency, m.json_schema, m.context_tokens) == (
        "ready", DIGEST, "Q4_K_M", "loaded", "supported", None)
    assert t.seen == [("GET", "/api/version"), ("GET", "/api/tags"), ("GET", "/api/ps")]


@pytest.mark.parametrize("version, support", [("0.4.9", "unsupported"), ("0.5.0", "supported"), ("dev", "unknown")])
def test_ollama_schema_support_follows_the_reported_version(version, support):
    t = Scripted({**OLLAMA, "/api/version": {"version": version}, "/api/ps": (404, "")})
    (m,) = adapter("ollama", t).discover(timeout=1).models
    assert (m.json_schema, m.residency) == (support, "unknown")


def test_basalt_inventory_uses_only_health_and_the_model_list():
    rows = [ROW, {"id": "parked", "status": {"value": "unloaded"}}, {"id": "bare"}, {"id": "nap", "asleep": True, **{
        "status": {"value": "loaded"}}}, {"id": "bad", "status": {"value": "failed", "error": "x"}}]
    t = Scripted({**BASALT, "/v1/models": {"data": rows}})
    found = adapter("basalt", t).discover(timeout=1)
    assert [(m.model.model_id, m.residency, m.context_tokens) for m in found.models] == [
        (MODEL, "loaded", 65536), ("parked", "unloaded", None), ("bare", "unknown", None), ("nap", "unloaded", None),
        ("bad", "failed", None)]
    assert all(m.json_schema == "unknown" and m.model.digest is None for m in found.models)
    assert t.seen == [("GET", "/health"), ("GET", "/v1/models")]


@pytest.mark.parametrize("kind, route, answer, status", [
    ("ollama", "/api/version", DOWN, "unavailable"), ("ollama", "/api/tags", {"oops": 1}, "unknown"),
    ("basalt", "/health", DOWN, "unavailable"), ("basalt", "/health", (503, {"status": "loading"}), "loading"),
    ("basalt", "/health", {"service": "other"}, "unknown"), ("basalt", "/health", (404, ""), "unknown"),
    ("basalt", "/v1/models", (401, ""), "unauthorized"), ("basalt", "/v1/models", "<html>", "unknown"),
    ("basalt", "/v1/models", {"data": []}, "ready"),
])
def test_an_unusable_service_is_never_reported_as_an_empty_one(kind, route, answer, status):
    found = adapter(kind, Scripted({**OLLAMA, **BASALT, route: answer})).discover(timeout=1)
    assert found.status == status and found.models == ()


def test_generic_endpoint_without_a_model_list_stays_unverified():
    found = adapter("openai_compatible", Scripted({"/gateway/v1/models": (404, "")})).discover(timeout=1)
    assert found.status == "unknown"
    assert observed(found, a_target(), needs_schema=True, requires_loaded=False) is None
    with pytest.raises(llm.IdentityMismatch, match="cannot be verified"):  # a pinned identity must be checkable
        observed(found, a_target(digest=DIGEST), needs_schema=True, requires_loaded=False)


# ---- the target is checked before anything is sent
@pytest.mark.parametrize("kind, routes, target, error", [
    ("ollama", {"/api/tags": {"models": []}}, {}, llm.ModelNotFound),
    ("ollama", {"/api/tags": {"models": TAGS["models"] * 2}}, {}, llm.IdentityMismatch),
    ("ollama", {"/api/tags": {"models": [{**TAGS["models"][0], "remote_host": "https://ollama.com:443"}]}}, {},
     llm.AccessRefused),
    ("ollama", {}, {"digest": "sha256:" + "1" * 64}, llm.IdentityMismatch),
    ("ollama", {}, {"quantization": "Q8_0"}, llm.IdentityMismatch),
    ("ollama", {"/api/version": {"version": "0.4.0"}}, {}, llm.UnsupportedRequest),
    ("ollama", {}, {"json_schema": "unsupported"}, llm.UnsupportedRequest),
    ("ollama", {"/api/version": DOWN}, {}, llm.ProviderUnavailable),
    ("basalt", {}, {"digest": DIGEST}, llm.IdentityMismatch),
    ("basalt", {}, {"context_limit": 65537}, llm.UnsupportedRequest),
    ("basalt", {"/v1/models": (403, "")}, {}, llm.AccessRefused),
    ("basalt", {"/v1/models": {"data": [{**ROW, "status": {"value": "unloaded"}}]}}, {}, llm.ProviderUnavailable),
    ("basalt", {"/health": (503, "")}, {}, llm.ProviderUnavailable),
])
def test_a_target_that_is_not_as_configured_is_refused_unsent(kind, routes, target, error):
    provider = adapter(kind, Scripted({**OLLAMA, **BASALT, **routes}))
    with pytest.raises(error) as err:
        observed(provider.discover(timeout=1), a_target(**target), needs_schema=True,
                 requires_loaded=provider.requires_loaded)
    assert not err.value.sent


def test_an_ollama_server_that_cannot_list_its_models_is_not_asked_to_run_one():
    t = Scripted({**OLLAMA, "/api/tags": (500, "")}, {"model": MODEL, "message": {"content": "{}"}})
    call = prepare(adapter("ollama", t), a_target(), ContextPlan((), 1, 1, ()), schema=None, seed=1)
    with pytest.raises(llm.IdentityMismatch, match="cannot be verified") as err:
        call.identify(1)
    assert not err.value.sent and t.posts == []


def test_matching_pins_are_accepted():
    provider = adapter("ollama", Scripted(OLLAMA))
    seen = observed(provider.discover(timeout=1), a_target(digest=DIGEST, quantization="q4_k_m"), needs_schema=True,
                    requires_loaded=False)
    assert seen is not None and seen.model.digest == DIGEST


# ---- request encoding
def test_ollama_request_carries_the_target_limits():
    t = Scripted(OLLAMA, {"model": MODEL, "message": {"content": "{}"}, "prompt_eval_count": 5, "eval_count": 2,
                          "load_duration": 10**9, "done_reason": "stop"})
    res = ask(adapter("ollama", t), a_target(keep_alive="5m"))
    (body,) = t.posts
    assert body["options"] == {"temperature": 0, "seed": 3, "num_ctx": 65536, "num_predict": 1024}
    assert (body["format"], body["keep_alive"], body["stream"]) == (SCHEMA, "5m", False)
    assert (res.model, res.input_tokens, res.output_tokens, res.load_seconds) == (MODEL, 5, 2, 1.0)


@pytest.mark.parametrize("kind, route", [("basalt", "/v1/chat/completions"),
                                         ("openai_compatible", "/gateway/v1/chat/completions")])
def test_compatible_request_route_schema_and_credential(kind, route):
    t = Scripted({}, completion())
    provider = adapter(kind, t, credential_env="LOCAL_KEY")
    res = ask(provider)
    (body,) = t.posts
    assert t.seen == [("POST", route)] and t.headers == [{"Authorization": "Bearer k-123"}]
    assert body["response_format"] == {"type": "json_schema",
                                       "json_schema": {"name": "reply", "strict": True, "schema": SCHEMA}}
    assert (body["max_tokens"], body["stream"], body["model"]) == (1024, False, MODEL)
    assert (res.model, res.input_tokens, res.output_tokens, res.load_seconds) == (MODEL, 11, 7, None)
    assert "k-123" not in repr(provider)


# ---- replies: what is missing stays missing
@pytest.mark.parametrize("changes, field, value", [
    ({"usage": None}, "input_tokens", None), ({"usage": {"prompt_tokens": 4}}, "output_tokens", None),
    ({"usage": {"prompt_tokens": -1, "completion_tokens": True}}, "output_tokens", None),
    ({"usage": {"prompt_tokens": 10**19, "completion_tokens": 1}}, "input_tokens", None),
    ({"model": None}, "model", None), ({"model": "other"}, "model", "other"),
    ({"choices": []}, "content", ""), ({"choices": [{"message": {"content": None}}]}, "content", ""),
])
def test_compatible_reply_gaps_are_not_filled(changes, field, value):
    assert getattr(ask(adapter("basalt", Scripted({}, completion(**changes)))), field) == value


def test_ollama_does_not_answer_for_an_unnamed_model():
    t = Scripted(OLLAMA, {"message": {"content": "{}"}})
    assert ask(adapter("ollama", t)).model is None


@pytest.mark.parametrize("status, error, sent", [
    (400, llm.UnsupportedRequest, True), (422, llm.UnsupportedRequest, True), (401, llm.AccessRefused, False),
    (404, llm.ModelNotFound, False), (429, llm.RateLimited, False), (503, llm.ProviderUnavailable, True),
    (500, llm.ProviderError, True), (302, llm.ProviderError, True)])
@pytest.mark.parametrize("kind", ["ollama", "basalt"])
def test_http_failures_are_typed_and_sent_once(kind, status, error, sent):
    t = Scripted({}, "no", status)
    with pytest.raises(error) as err:
        ask(adapter(kind, t))
    assert err.value.sent is sent and len(t.posts) == 1  # no retry, no second request without the schema


@pytest.mark.parametrize("kind", ["ollama", "basalt"])
def test_a_reply_that_is_not_an_object_is_an_error(kind):
    with pytest.raises(llm.ProviderError):
        ask(adapter(kind, Scripted({}, "[1]")))


@pytest.mark.parametrize("kind", ["ollama", "basalt"])
def test_a_repeated_credential_never_leaves_the_adapter(kind):
    t = Scripted({**OLLAMA, **BASALT, "/api/tags": (401, "bad key k-123"), "/v1/models": (401, "bad key k-123")},
                 "bad key k-123", 401)
    provider = adapter(kind, t, credential_env="LOCAL_KEY")
    with pytest.raises(llm.AccessRefused, match="redacted:credential") as err:
        ask(provider)
    assert "k-123" not in str(err.value) + str(provider.discover(timeout=1))


class _Metadata(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.end_headers()
        try:
            for _ in range(200):
                self.wfile.write(b" " * (1 if self.path == "/slow" else 1 << 16))
                if self.path == "/slow":
                    time.sleep(0.05)
        except OSError:
            pass  # the client left, as it should

    def log_message(self, *args) -> None:
        pass


@pytest.mark.parametrize("path, error", [("/slow", llm.InferenceTimeout), ("/huge", llm.ProviderError)])
def test_metadata_is_bounded_in_time_and_size(path, error, monkeypatch):
    monkeypatch.setattr(transport_mod, "MAX_METADATA_BYTES", 1 << 20)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Metadata)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    started = time.monotonic()
    try:
        with pytest.raises(error) as err:
            transport_mod.HttpTransport().get(f"http://127.0.0.1:{server.server_port}{path}", headers={}, timeout=0.5)
    finally:
        server.shutdown()
        server.server_close()
    assert not err.value.sent and time.monotonic() - started < 5


def test_no_adapter_is_substituted_for_an_unverified_one():
    cloud = endpoint("openai_compatible", locality="cloud", origin="https://api.example.invalid")
    with pytest.raises(LookupError, match="no verified adapter"):
        connect(cloud, environ={})
