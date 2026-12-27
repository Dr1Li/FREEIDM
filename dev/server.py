"""Dev harness: serve the real UI with the real engine over HTTP.

Lets the genuine interface be driven in an ordinary browser, with a real
console and devtools, instead of inside the WebView2 window. Not shipped.
"""
from __future__ import annotations

import json
import sys
import traceback
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from freeidm.bridge import Api          # noqa: E402

UI = ROOT / "freeidm" / "ui"
api = Api()


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(UI), **kw)

    def log_message(self, fmt, *args):   # keep the console readable
        pass

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        if not self.path.startswith("/api/"):
            self._send(404, {"error": "not found"})
            return
        name = self.path[5:]
        method = getattr(api, name, None)
        if name.startswith("_") or not callable(method):
            self._send(400, {"error": f"no such api method: {name}"})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            args = json.loads(self.rfile.read(n) or b"{}").get("args", [])
            self._send(200, {"result": method(*args)})
        except Exception as exc:
            traceback.print_exc()
            self._send(200, {"error": f"{type(exc).__name__}: {exc}"})

    def do_GET(self) -> None:
        if self.path.startswith("/dev/"):
            f = ROOT / self.path.lstrip("/")
            if f.is_file():
                data = f.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/javascript")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
        super().do_GET()


def main() -> None:
    src = (UI / "index.html").read_text(encoding="utf-8")
    (UI / "_dev.html").write_text(
        src.replace('<script src="app.js"></script>',
                    '<script src="/dev/shim.js"></script>\n<script src="app.js"></script>'),
        encoding="utf-8")
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8732
    print(f"dev harness on http://127.0.0.1:{port}/_dev.html")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
