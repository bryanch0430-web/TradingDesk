"""HTTP helpers. Secrets come from env vars by name only and never appear in logs."""

from __future__ import annotations

import os
import time

import requests

GENERIC_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) research-script/0.1"


def env_key(name: str) -> str:
    v = os.environ.get(name)
    if not v:
        raise RuntimeError(f"environment variable {name} is not set")
    return v


def get(
    url: str,
    params: dict | None = None,
    headers: dict | None = None,
    timeout: float = 60,
    retries: int = 2,
    backoff: float = 5.0,
) -> requests.Response:
    h = {"User-Agent": GENERIC_UA}
    if headers:
        h.update(headers)
    last = None
    for attempt in range(retries + 1):
        try:
            r = requests.get(url, params=params, headers=h, timeout=timeout)
            if r.status_code in (429, 502, 503, 504) and attempt < retries:
                time.sleep(backoff * (attempt + 1))
                continue
            return r
        except requests.RequestException as exc:  # noqa: PERF203
            last = exc
            if attempt < retries:
                time.sleep(backoff * (attempt + 1))
    raise RuntimeError(f"request failed: {type(last).__name__}")
