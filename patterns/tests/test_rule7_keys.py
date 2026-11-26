"""CLAUDE.md section 6 rule 7: API keys and tokens live only in environment variables.

These tests never read the real PATTERNS_MASSIVE_API_KEY value.
"""

from __future__ import annotations

import pytest

from helpers import PATTERNS, REPO, SRC, parse, python_files, string_constants

S3_KEY_NAMES = {"MASSIVE_API_KEY", "FRED_API_KEY"}  # patterns uses PATTERNS_MASSIVE_API_KEY (spec 3.1)


def test_no_env_files_under_patterns():
    found = [
        p.relative_to(REPO).as_posix()
        for p in PATTERNS.rglob(".env*")
        if ".venv" not in p.relative_to(PATTERNS).parts and (p.name == ".env" or p.name.startswith(".env."))
    ]
    assert found == []


@pytest.mark.parametrize("path", python_files(SRC), ids=lambda p: p.relative_to(REPO).as_posix())
def test_source_does_not_use_s3_key_names(path):
    assert [(ln, s) for ln, s in string_constants(parse(path)) if s in S3_KEY_NAMES] == []


@pytest.mark.parametrize("path", python_files(SRC), ids=lambda p: p.relative_to(REPO).as_posix())
def test_source_never_builds_apikey_urls(path):
    assert [(ln, s) for ln, s in string_constants(parse(path)) if "apikey=" in s.lower()] == []


def test_fake_key_never_reaches_outputs(sandbox_config, monkeypatch, capsys):
    """A fake key, fake HTTP that echoes the key in an error body and in a network exception, and a
    printed traceback: the key may appear only in the Authorization header, nowhere else."""
    import datetime as dt
    import traceback

    import requests

    from patterns_core import cli
    from patterns_core.massive import Client, RequestFailed
    from step5_helpers import BASE, Market, Resp, clock, sandbox_text

    fake = "FAKE-KEY-9f8e7d6c5b4a"
    monkeypatch.setenv("PATTERNS_MASSIVE_API_KEY", fake)
    market = Market()
    calls: list[tuple[str, dict, dict]] = []

    class Session:
        def get(self, url, params=None, headers=None, timeout=None):
            calls.append((url, dict(params or {}), dict(headers or {})))
            if params and params.get("active") == "false":
                return Resp(500, f"internal error for token {fake}")
            if "/stocks/2026-11-17" in url:
                raise requests.ConnectionError(f"failed {url} with Authorization: Bearer {fake}")
            return market(url, dict(params or {}))

    c = Client(session=Session(), spacing_s=0, sleep=lambda _s: None)  # key read from the environment
    rc = cli.backfill(
        c, dt.date(2026, 11, 16), dt.date(2026, 11, 18), now=clock(dt.datetime(2026, 11, 26, tzinfo=dt.UTC))
    )
    assert rc == 4  # stopped on the network error
    try:
        c.get("probe", "/v2/aggs/grouped/locale/us/market/stocks/2026-11-17")
    except RequestFailed:
        traceback.print_exc()
    out = capsys.readouterr()
    assert fake not in out.out and fake not in out.err and "<redacted>" in out.out + out.err
    assert fake not in sandbox_text(sandbox_config)
    assert all(fake not in url and fake not in str(params) for url, params, _ in calls)
    assert all(h.get("Authorization") == f"Bearer {fake}" for _, _, h in calls)
    assert all(url.startswith(BASE) for url, _, _ in calls)
