"""Session-wide guards for every patterns test (CLAUDE.md section 6, rules 2 and 5).

An audit hook is installed before any test runs:
  * opening or listing S3 data (data/raw, data/cleaned, data/forward, and logs/ outside logs/patterns)
    raises PermissionError before the operating system is asked;
  * every socket connection is refused (tests run offline); broker ports get their own message.
Limitation: file access done inside C/C++ extensions (for example pyarrow) does not raise Python audit
events, so the path function in patterns_core.paths remains the primary control.
"""

from __future__ import annotations

import os
import sys

import pytest

from helpers import BROKER_PORTS, REPO

_BLOCKED_DIRS = tuple(os.path.normcase(str(REPO / "data" / d)) for d in ("raw", "cleaned", "forward"))
_LOGS = os.path.normcase(str(REPO / "logs"))
_LOGS_PATTERNS = os.path.normcase(str(REPO / "logs" / "patterns"))


def _under(path: str, base: str) -> bool:
    return path == base or path.startswith(base + os.sep)


def is_blocked_path(raw: object) -> bool:
    if not isinstance(raw, (str, bytes, os.PathLike)):
        return False  # file descriptors and similar
    path = os.path.normcase(os.path.abspath(os.fsdecode(raw)))
    if any(_under(path, d) for d in _BLOCKED_DIRS):
        return True
    return path.startswith(_LOGS + os.sep) and not _under(path, _LOGS_PATTERNS)


def _audit_hook(event: str, args: tuple) -> None:
    if event in {"open", "os.listdir", "os.scandir"} and args and is_blocked_path(args[0]):
        raise PermissionError(f"patterns may not access S3 data: {os.fsdecode(args[0])}")
    if event == "socket.connect":
        address = args[1] if len(args) > 1 else None
        port = address[1] if isinstance(address, tuple) and len(address) >= 2 else None
        if port in BROKER_PORTS:
            raise PermissionError(f"patterns may not connect to a broker port ({port})")
        raise PermissionError("network access is disabled during patterns tests")


sys.addaudithook(_audit_hook)


@pytest.fixture(autouse=True)
def _sandbox_root(tmp_path, monkeypatch):
    """Point patterns_core.paths at an empty temporary repository root for every test."""
    root = tmp_path / "repo"
    (root / "data" / "patterns").mkdir(parents=True)
    (root / "logs" / "patterns").mkdir(parents=True)
    monkeypatch.setenv("PATTERNS_REPO_ROOT", str(root))
    return root


@pytest.fixture
def sandbox_config(_sandbox_root):
    """The sandbox root plus a copy of the real read-only patterns/config (exclusion list etc.)."""
    target = _sandbox_root / "patterns" / "config"
    target.mkdir(parents=True)
    source = REPO / "patterns" / "config" / "exclusion_list.yaml"
    (target / "exclusion_list.yaml").write_bytes(source.read_bytes())
    return _sandbox_root
