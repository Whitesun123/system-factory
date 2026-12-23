"""A scripted server that streams chat replies in the Ollama or the compatible format. No model, no inference."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .fake_ollama import DIGEST, MODEL


class FakeStream:
    def __init__(self, parts: list, *, model: str | None = MODEL, native: bool = True, delay: float = 0.0, end: bool = True,
                 reason: str = "stop", silent: threading.Event | None = None):
        self.requests: list[dict] = []
        self.disconnected = threading.Event()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                return None

            def do_GET(self) -> None:
                body = {"/api/version": {"version": "0.9.0"}, "/api/tags": {"models": [{"name": MODEL, "digest": DIGEST}]},
                        "/api/ps": {"models": [{"name": MODEL}]}, "/v1/models": {"data": [{"id": MODEL}]}}.get(self.path)
                data = json.dumps(body or {}).encode()
                self.send_response(200 if body else 404)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self) -> None:
                fake.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()
                if silent is not None:
                    silent.wait(30)  # accepts the request, then neither answers nor closes
                    return
                try:
                    for part in parts:
                        message = part if isinstance(part, dict) else {"content": part}
                        self._item({"message": message, "done": False} if native else {"choices": [{"delta": message}]})
                        time.sleep(delay)
                    if end:
                        self._item({"done": True, "done_reason": reason, "prompt_eval_count": 11, "eval_count": 4} if native
                                   else {"choices": [{"delta": {}, "finish_reason": reason}],
                                         "usage": {"prompt_tokens": 11, "completion_tokens": 4}})
                        if not native:
                            self.wfile.write(b"data: [DONE]\n\n")
                except OSError:
                    fake.disconnected.set()

            def _item(self, item: dict) -> None:
                line = json.dumps({**item, **({"model": model} if model else {})}).encode()
                self.wfile.write(line + b"\n" if native else b"data: " + line + b"\n\n")
                self.wfile.flush()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self) -> FakeStream:
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc) -> None:
        self.server.shutdown()
        self.server.server_close()
