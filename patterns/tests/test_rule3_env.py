"""CLAUDE.md section 6 rule 3: patterns has its own environment and never changes S3's."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from importlib import metadata
from pathlib import Path

import pytest

from helpers import PATTERNS, REPO, TESTS


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name).lower()


def _lock_pins(path: Path) -> set[tuple[str, str]]:
    pins = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            name, _, version = line.partition("==")
            pins.add((_norm(name), version))
    return pins


def test_running_in_patterns_venv():
    prefix = Path(sys.prefix).resolve()
    assert prefix == (PATTERNS / ".venv").resolve()
    assert prefix != (REPO / ".venv").resolve()


def test_root_files_match_baseline():
    baseline = json.loads((TESTS / "baseline" / "root_hashes.json").read_text(encoding="utf-8"))
    for name in ("requirements.lock", "pyproject.toml"):
        digest = hashlib.sha256((REPO / name).read_bytes()).hexdigest()
        assert digest == baseline[name], f"root {name} changed"


def test_root_venv_matches_root_lock():
    site = REPO / ".venv" / "Lib" / "site-packages"
    if not site.exists():
        pytest.skip("root .venv not present on this machine")
    installed = set()
    for d in site.glob("*.dist-info"):
        name, _, version = d.name[: -len(".dist-info")].rpartition("-")
        installed.add((_norm(name), version))
    locked = _lock_pins(REPO / "requirements.lock")
    assert locked <= installed, f"root .venv is missing {sorted(locked - installed)}"
    extra = {n for n, _ in installed - locked}
    assert extra <= {"pip", "setuptools", "wheel"}, f"root .venv has unexpected packages {sorted(extra)}"


def test_patterns_venv_matches_patterns_lock():
    installed = {(_norm(d.metadata["Name"]), d.version) for d in metadata.distributions()}
    installed = {(n, v) for n, v in installed if n not in {"pip", "setuptools", "wheel"}}
    assert installed == _lock_pins(PATTERNS / "requirements.lock")
