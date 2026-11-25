"""The only entry point for filesystem paths that patterns reads or writes (CLAUDE.md section 6, rule 2).

Every path must resolve inside ``data/patterns/`` or ``logs/patterns/`` of the repository root.
``..`` segments and symlinks are resolved before the check, so they cannot escape.
Tests point ``PATTERNS_REPO_ROOT`` at a temporary folder that contains no S3 data.
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT_OVERRIDE_ENV = "PATTERNS_REPO_ROOT"


class PathOutsideSandbox(PermissionError):
    """Raised when a path would leave data/patterns or logs/patterns."""


def repo_root() -> Path:
    override = os.environ.get(ROOT_OVERRIDE_ENV)
    if override:
        return Path(override).resolve()
    # paths.py -> patterns_core -> src -> patterns -> repository root
    return Path(__file__).resolve().parents[3]


def allowed_roots() -> tuple[Path, Path]:
    root = repo_root()
    return (root / "data" / "patterns", root / "logs" / "patterns")


def check(path: str | os.PathLike[str]) -> Path:
    resolved = Path(path).resolve()
    for base in allowed_roots():
        base = base.resolve()
        if resolved == base or resolved.is_relative_to(base):
            return resolved
    raise PathOutsideSandbox(f"path is outside data/patterns and logs/patterns: {resolved}")


def save_text(path: str | os.PathLike[str], text: str) -> Path:
    """Write UTF-8 text (LF line endings) to a checked path, creating parent folders inside the sandbox."""
    target = check(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")
    return target


def save_bytes_new(path: str | os.PathLike[str], data: bytes) -> Path:
    """Write bytes to a checked path that must not exist yet (write-once files such as raw snapshots)."""
    target = check(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as fh:
        fh.write(data)
    return target


def data_path(*parts: str) -> Path:
    return check(allowed_roots()[0].joinpath(*parts))


def logs_path(*parts: str) -> Path:
    return check(allowed_roots()[1].joinpath(*parts))
