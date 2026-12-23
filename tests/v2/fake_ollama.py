"""A scripted stand-in for the Ollama HTTP API (no model, no inference). Replies are synthetic fixtures."""
from __future__ import annotations

import json
import select
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "fixture-model:1b"
DIGEST = "sha256:" + "0" * 64


class FakeOllama:
    """Serve /api/version, /api/tags and /api/chat. Each chat request consumes the next scripted reply:
    {"content": str, "prompt_eval_count": int | None, "eval_count": int | None, "delay": float, "status": int}."""

    def __init__(self, replies: list[dict]):
        self.replies = list(replies)
        self.chat_requests: list[dict] = []
        self.disconnects = 0
        self.lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                return None

            def _send(self, status: int, body: dict) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                if self.path == "/api/version":
                    self._send(200, {"version": "0.0.0-fixture"})
                elif self.path == "/api/tags":
                    self._send(200, {"models": [{"name": MODEL, "digest": DIGEST, "size": 1,
                                                 "details": {"family": "fixture", "parameter_size": "1B",
                                                             "quantization_level": "Q4_K_M"}}]})
                else:
                    self._send(404, {"error": "not found"})

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with fake.lock:
                    fake.chat_requests.append(body)
                    reply = fake.replies.pop(0) if fake.replies else {"status": 500, "content": "no reply scripted"}
                if not fake._wait(self, float(reply.get("delay", 0))):
                    with fake.lock:
                        fake.disconnects += 1
                    return
                if reply.get("status", 200) != 200:
                    self._send(reply["status"], {"error": reply.get("content", "error")})
                    return
                out = {"model": MODEL, "message": {"role": "assistant", "content": reply["content"]}, "done": True,
                       "done_reason": "stop", "total_duration": 1_000_000, "load_duration": 0,
                       "eval_duration": 500_000}
                for key in ("prompt_eval_count", "eval_count"):
                    if reply.get(key) is not None:
                        out[key] = reply[key]
                self._send(200, out)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @staticmethod
    def _wait(handler: BaseHTTPRequestHandler, delay: float) -> bool:
        """Sleep for `delay`, returning False as soon as the client closes the connection (like a server that stops
        generating when its client goes away)."""
        end = time.time() + delay
        while time.time() < end:
            ready, _, _ = select.select([handler.connection], [], [], 0.05)
            if ready:
                try:
                    if not handler.connection.recv(1, socket.MSG_PEEK):  # empty read: the peer closed
                        return False
                except OSError:  # reset by the peer
                    return False
        return True

    def __enter__(self) -> FakeOllama:
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.server.shutdown()
        self.server.server_close()
