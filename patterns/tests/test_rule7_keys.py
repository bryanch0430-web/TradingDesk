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


@pytest.mark.skip(reason="step 5: fake key + mocked HTTP (including an HTTP error and a traceback)")
def test_fake_key_never_reaches_outputs():
    # Plan: monkeypatch PATTERNS_MASSIVE_API_KEY to a fake value, run the fetch layer against mocked HTTP,
    # then assert the fake value is absent from data/patterns, logs/patterns, stdout and stderr.
    raise NotImplementedError
