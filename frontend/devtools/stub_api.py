"""Stub desk API for UI development: serves recorded fixtures and injects faults.

Usage: python stub_api.py --port 8013 --fixtures <dir>
Control: GET /__stub/mode[?set=<mode>]
"""

import argparse
import json
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

MODES = ("ok", "down", "http500", "malformed", "slow", "empty", "nullsnap", "missing")
MISSING_KEYS = ("positions", "recent_orders", "etfs", "bars")
SLOW_SECONDS = 25
CANCEL_DELAY_SECONDS = 0.8

state = {"mode": "ok", "fixtures": Path(".")}


def fixture_name(path_and_query: str) -> str:
    """Path plus query with every non-alphanumeric run replaced by '_', plus '.json'."""
    return re.sub(r"[^A-Za-z0-9]+", "_", path_and_query) + ".json"


def drop_keys(node, keys):
    if isinstance(node, dict):
        return {k: drop_keys(v, keys) for k, v in node.items() if k not in keys}
    if isinstance(node, list):
        return [drop_keys(v, keys) for v in node]
    return node


def null_snapshots(node):
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k == "tool_calls" and isinstance(v, list):
                out[k] = [
                    {**c, "result_snapshot": None} if isinstance(c, dict) else c
                    for c in v
                ]
            else:
                out[k] = null_snapshots(v)
        return out
    if isinstance(node, list):
        return [null_snapshots(v) for v in node]
    return node


def empty_lists(node):
    if isinstance(node, list):
        return []
    if isinstance(node, dict):
        return {k: [] if isinstance(v, list) else v for k, v in node.items()}
    return node


def apply_mode(mode, data):
    if mode == "empty":
        return empty_lists(data)
    if mode == "nullsnap":
        return null_snapshots(data)
    if mode == "missing":
        return drop_keys(data, MISSING_KEYS)
    return data


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, status, body, ctype="application/json"):
        raw = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _fault(self):
        """Handle modes that skip the fixture. Returns True when handled."""
        mode = state["mode"]
        if mode == "down":
            self.close_connection = True
            return True
        if mode == "http500":
            self._send(500, "stub: internal error", "text/plain")
            return True
        if mode == "malformed":
            self._send(200, "<html>oops</html>", "application/json")
            return True
        if mode == "slow":
            time.sleep(SLOW_SECONDS)
        return False

    def do_GET(self):
        parts = urlsplit(self.path)
        if parts.path == "/__stub/mode":
            new = parse_qs(parts.query).get("set", [None])[0]
            if new is not None:
                if new not in MODES:
                    self._send(400, json.dumps({"error": "bad mode", "modes": MODES}))
                    return
                state["mode"] = new
            self._send(200, json.dumps({"mode": state["mode"], "modes": MODES}))
            return
        if not parts.path.startswith("/api/desk"):
            self._send(404, json.dumps({"error": "no fixture"}))
            return
        if self._fault():
            return
        fixtures = state["fixtures"]
        for candidate in (self.path, parts.path):
            f = fixtures / fixture_name(candidate)
            if f.is_file():
                data = apply_mode(state["mode"], json.loads(f.read_text("utf-8")))
                self._send(200, json.dumps(data))
                return
        self._send(404, json.dumps({"error": "no fixture"}))

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        parts = urlsplit(self.path)
        if re.fullmatch(r"/api/desk/watches/[^/]+/cancel", parts.path):
            if self._fault():
                return
            time.sleep(CANCEL_DELAY_SECONDS)
            self._send(200, json.dumps({"ok": True}))
            return
        self._send(404, json.dumps({"error": "no fixture"}))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8013)
    ap.add_argument("--fixtures", type=Path, required=True)
    args = ap.parse_args()
    state["fixtures"] = args.fixtures
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.daemon_threads = True
    print(f"stub api on 127.0.0.1:{args.port}, fixtures {args.fixtures}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
