"""Record desk API GET responses as fixtures for stub_api.py. GET only; never refreshes."""

import argparse
import json
import re
import urllib.request
from pathlib import Path


def fixture_name(path_and_query: str) -> str:
    """Path plus query with every non-alphanumeric run replaced by '_', plus '.json'."""
    return re.sub(r"[^A-Za-z0-9]+", "_", path_and_query) + ".json"


FIXED = (
    "/api/desk/status",
    "/api/desk/triggers",
    "/api/desk/overview",
    "/api/desk/universe",
    "/api/desk/daily-pnl?limit=90",
    "/api/desk/regime",
    "/api/desk/watches?status=ACTIVE",
    "/api/desk/decisions",
)


def fetch(base, path, out):
    url = base + path
    if "refresh" in url.lower():
        raise SystemExit(f"refusing refresh URL: {url}")
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=30) as resp:
        status, body = resp.status, resp.read()
    print(status, url, flush=True)
    (out / fixture_name(path)).write_bytes(body)
    return json.loads(body)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--base", default="http://127.0.0.1:8003")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    base = args.base.rstrip("/")
    results = {p: fetch(base, p, args.out) for p in FIXED}
    items = results["/api/desk/decisions"].get("items", [])
    for item in items[:5]:
        fetch(base, f"/api/desk/decisions/{item['research_id']}", args.out)
    positions = results["/api/desk/overview"].get("positions", [])
    for sym in [p["symbol"] for p in positions if p.get("symbol")]:
        fetch(base, f"/api/desk/chart?symbol={sym}&timeframe=1d&limit=90", args.out)


if __name__ == "__main__":
    main()
