"""Massive REST client for patterns (PATTERNS_SPEC.md v0.7 section 3.1).

* The key comes from PATTERNS_MASSIVE_API_KEY and is sent only in the ``Authorization: Bearer`` header,
  never in a URL; it is scrubbed from every error message this module raises.
* One request every 13 seconds (the Basic plan allows 5 per minute and sends no rate-limit headers).
* HTTP 429 raises ``RateLimited`` and nothing is retried.
* Headers are never logged. The HTTP session is injectable so tests stay offline.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from decimal import Decimal

import requests

BASE = "https://api.massive.com"
KEY_ENV = "PATTERNS_MASSIVE_API_KEY"
SPACING_S = 13


class MissingKey(RuntimeError):
    pass


class RateLimited(RuntimeError):
    """HTTP 429. The caller must stop; nothing is retried."""


class RequestFailed(RuntimeError):
    """Network-level failure; the message never contains the key."""


@dataclass(frozen=True)
class Reply:
    status: int
    body: dict
    text: str


class Client:
    def __init__(
        self,
        key: str | None = None,
        session=None,
        spacing_s: int = SPACING_S,
        sleep: Callable[[int], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._key = key if key is not None else os.environ.get(KEY_ENV, "")
        if not self._key:
            raise MissingKey(f"{KEY_ENV} is not set; nothing was requested.")
        self._session = session if session is not None else requests.Session()
        self._spacing = spacing_s
        self._sleep = sleep
        self._clock = clock
        self._last: float | None = None
        self.requests = 0
        self.labels: list[tuple[str, int]] = []  # (label, http status); no URLs, no headers

    def scrub(self, text: str) -> str:
        return text.replace(self._key, "<redacted>")

    def _pace(self) -> None:
        if self._last is not None and self._spacing > 0:
            wait = self._spacing - (self._clock() - self._last)
            if wait > 0:
                self._sleep(int(wait) + 1)
        self._last = self._clock()

    def get(self, label: str, path: str, params: dict | None = None) -> Reply:
        url = path if path.startswith("http") else BASE + path
        if not url.startswith(BASE + "/"):
            raise RequestFailed(f"{label}: refusing a URL outside the Massive API")
        self._pace()
        try:
            r = self._session.get(
                url, params=params, headers={"Authorization": f"Bearer {self._key}"}, timeout=60
            )
        except requests.RequestException as exc:
            raise RequestFailed(self.scrub(f"{label}: {type(exc).__name__}: {exc}")) from None
        self.requests += 1
        self.labels.append((label, r.status_code))
        if r.status_code == 429:
            raise RateLimited(label)
        text = r.text
        try:
            body = json.loads(text, parse_float=Decimal)
        except ValueError:
            body = {}
        return Reply(r.status_code, body if isinstance(body, dict) else {}, text)

    def paged(self, label: str, path: str, params: dict, max_pages: int) -> Iterator[Reply]:
        """Follow ``next_url`` (query parameters are carried by the URL itself after the first page)."""
        current, current_params = path, dict(params)
        for page in range(1, max_pages + 1):
            reply = self.get(f"{label}_p{page}", current, current_params)
            yield reply
            nxt = reply.body.get("next_url") if reply.status == 200 else None
            if not nxt:
                return
            current, current_params = str(nxt), None
