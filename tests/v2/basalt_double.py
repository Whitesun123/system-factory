"""Stands in for Basalt's command line: `<python> serve --config FILE --host H --port N`. It answers /health and nothing else.

Copied to a file named `serve` beside the configuration; the program started is then a Python instead of basalt.exe."""
import argparse
import http.server
import json
import os
import sys
import time
from pathlib import Path

p = argparse.ArgumentParser()
p.add_argument("--config", required=True)
p.add_argument("--host", required=True)
p.add_argument("--port", type=int, required=True)
args = p.parse_args()
wish = json.loads(Path(args.config).read_text(encoding="utf-8"))
print("double started", flush=True)
Path(args.config).with_name("environment.json").write_text(json.dumps(dict(os.environ)), encoding="utf-8")
time.sleep(wish.get("delay", 0))
if wish.get("fail"):
    print("no such model", file=sys.stderr, flush=True)
    sys.exit(3)


class Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = json.dumps({"service": wish.get("service", "basalt"), "status": "ok"}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        pass


http.server.HTTPServer((args.host, args.port), Health).serve_forever()
