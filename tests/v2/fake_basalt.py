"""A scripted server with the control behaviour of Basalt 0.10.0 as read in its source. No model, no inference.

One model is held at a time, and loading another ends it, whoever asked for it. A load goes on when its caller leaves.
An unload is refused with 409 while a request runs."""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from systemfactory.v2.resources.ports import Snapshot

MODELS = ("small-coder", "reviewer-one", "reviewer-two")
TOTAL_MIB, HELD_MIB = 16000, 12000


class FakeBasalt:
    def __init__(self, *, loaded: str | None = None, load_seconds: float = 0.0, reply: str = '{"a": "x"}',
                 broken: tuple[str, ...] = (), chat_seconds: float = 0.0, sizes: dict[str, int] | None = None):
        self.loaded, self.loading, self.load_seconds, self.reply = loaded, None, load_seconds, reply
        self.broken, self.failed, self.busy_for = set(broken), dict[str, str](), 0
        self.chat_seconds, self.sizes = chat_seconds, sizes or {}
        self.replies: dict[str, str] = {}   # by model, instead of `reply`
        self.started = 1_700_000_000
        self.asleep: set[str] = set()
        self.log: list[str] = []            # control and chat requests, in order
        self.reads: list[str] = []
        self.most_at_once = self.running = 0
        self.lock = threading.Lock()
        self.drop_answer = False            # the connection dies while the load goes on
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                return None

            def do_GET(self) -> None:
                fake.reads.append(self.path)
                path = self.path.split("?")[0]
                self._json(*{"/health": fake._health, "/v1/models": fake._models, "/slots": fake._slots,
                             "/metrics": fake._metrics}.get(path, lambda: (404, {}))())

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                answer = {"/v1/load": fake._load, "/v1/unload": fake._unload,
                          "/v1/chat/completions": fake._chat}[self.path](body)
                if answer is None:
                    self.connection.close()
                    return
                if isinstance(answer, bytes):
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(answer)
                    return
                self._json(*answer)

            def _json(self, status: int, body: Any) -> None:
                data = json.dumps(body).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass  # the caller left

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def restart(self, loaded: str | None = None) -> None:
        self.started += 100
        self.loaded, self.loading = loaded, None

    def sample(self) -> tuple[Snapshot, ...]:
        held = self.sizes.get(self.loaded, HELD_MIB) if self.loaded else 0
        return (Snapshot(datetime.now(timezone.utc), "fixture-gpu", TOTAL_MIB, TOTAL_MIB - 1000 - held, 32000, 20000,
                         "fixture", 0),)

    # ---- status
    def _health(self) -> tuple[int, Any]:
        return 200, {"service": "basalt", "status": "ok", "model": self.loading or self.loaded or MODELS[0],
                     "loaded": self.loaded is not None, "loading": self.loading is not None,
                     "percent": 42.0 if self.loading else None}

    def _models(self) -> tuple[int, Any]:
        def state(m: str) -> dict:
            if m == self.loading:
                return {"value": "loading"}
            if m == self.loaded:
                return {"value": "loaded"}
            return {"value": "failed", "error": self.failed[m]} if m in self.failed else {"value": "unloaded"}
        return 200, {"data": [{"id": m, "created": self.started, "status": state(m), "asleep": m in self.asleep,
                               "context_length": 65536} for m in MODELS]}

    def _slots(self) -> tuple[int, Any]:
        return 200, [{"state": "decoding" if self.running else "idle", "generated": 7, "tok_s": 31.5, "n_ctx": 65536,
                      "ctx_used": 90, "text": "PRIVATE ANSWER"}]

    def _metrics(self) -> tuple[int, Any]:
        return 200, {"experts_map": {"kind": "experts", "recent": [0, 3, 1], "tier": [0, 2, 0], "total": 4096},
                     "requests": [{"prompt": "PRIVATE PROMPT"}]}

    # ---- control
    def _load(self, body: dict) -> tuple[int, Any] | None:
        model = body["model"]
        self.log.append(f"load {model}")
        if model not in MODELS:
            return 404, {"error": {"message": "model not found"}}
        self.loaded, self.loading = None, model
        time.sleep(self.load_seconds)
        self.loading = None
        if model in self.broken:
            self.failed[model] = "out of memory"
            return 503, {"error": {"type": "server_error", "message": f"{model} did not load: out of memory"}}
        self.loaded = model
        self.asleep.discard(model)
        self.failed.pop(model, None)
        return None if self.drop_answer else (200, {"status": "loaded", "model": model})

    def _unload(self, body: dict) -> tuple[int, Any]:
        self.log.append(f"unload {body['model']}")
        if self.busy_for > 0:
            self.busy_for -= 1
            return 409, {"error": {"type": "model_busy", "message": "a request is running or queued"}}
        was = self.loaded == body["model"]
        if was:
            self.loaded = None
        return 200, {"status": "unloaded" if was else "not loaded"}

    def _chat(self, body: dict) -> tuple[int, Any] | bytes:
        with self.lock:
            self.running += 1
            self.most_at_once = max(self.most_at_once, self.running)
        self.log.append(f"chat {body['model']}" + ("" if self.loaded == body["model"] else " NOT LOADED"))
        time.sleep(self.chat_seconds)
        with self.lock:
            self.running -= 1
        if body.get("stream"):
            items = [{"model": body["model"], "choices": [{"delta": {"content": self.reply}}]},
                     {"model": body["model"], "choices": [{"delta": {}, "finish_reason": "stop"}]}]
            return b"".join(b"data: " + json.dumps(i).encode() + b"\n\n" for i in items) + b"data: [DONE]\n\n"
        content = self.replies.get(body["model"], self.reply)
        return 200, {"model": body["model"], "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                     "usage": {"prompt_tokens": 11, "completion_tokens": 7}}

    def __enter__(self) -> FakeBasalt:
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()
