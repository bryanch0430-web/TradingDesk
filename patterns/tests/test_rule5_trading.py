"""CLAUDE.md section 6 rule 5: patterns never touches trading (no broker packages, ports or connections)."""

from __future__ import annotations

import ast
import importlib.util
import re
import sys

import pytest

from helpers import (
    BROKER_PACKAGES,
    PATTERNS,
    REPO,
    SRC,
    TESTS,
    import_violations,
    parse,
    port_violations,
    python_files,
)


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name).lower()


def test_lock_has_no_broker_packages():
    names = set()
    for line in (PATTERNS / "requirements.lock").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            names.add(_norm(line.partition("==")[0]))
    assert names & {_norm(p) for p in BROKER_PACKAGES} == set()


@pytest.mark.parametrize("package", sorted(BROKER_PACKAGES))
def test_broker_package_not_installed(package):
    assert importlib.util.find_spec(package) is None


@pytest.mark.parametrize(
    "path", python_files(SRC) + python_files(TESTS), ids=lambda p: p.relative_to(REPO).as_posix()
)
def test_no_broker_imports(path):
    assert import_violations(parse(path), BROKER_PACKAGES) == []


@pytest.mark.parametrize("path", python_files(SRC), ids=lambda p: p.relative_to(REPO).as_posix())
def test_no_broker_ports_in_source(path):
    # Only SRC: conftest.py and helpers.py list the ports on purpose.
    assert port_violations(parse(path)) == []


def test_audit_hook_blocks_broker_port():
    # sys.audit fires the hook only; no socket is created even if the hook were missing.
    with pytest.raises(PermissionError, match="broker port"):
        sys.audit("socket.connect", None, ("127.0.0.1", 7497))


def test_audit_hook_blocks_any_network():
    with pytest.raises(PermissionError, match="network access is disabled"):
        sys.audit("socket.connect", None, ("203.0.113.10", 443))


@pytest.mark.parametrize(
    "snippet", ["import ib_async", "from ibapi.client import EClient", "import ib_insync"]
)
def test_checker_catches_broker_imports(snippet):
    assert import_violations(ast.parse(snippet), BROKER_PACKAGES)


@pytest.mark.parametrize("snippet", ["PORT = 7497", "connect('127.0.0.1', 4002)"])
def test_checker_catches_broker_ports(snippet):
    assert port_violations(ast.parse(snippet))


def test_checker_ignores_other_ports():
    assert port_violations(ast.parse("PORT = 443")) == []
