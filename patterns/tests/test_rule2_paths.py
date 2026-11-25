"""CLAUDE.md section 6 rule 2: patterns reads and writes only data/patterns and logs/patterns."""

from __future__ import annotations

import ast
import os
import sys

import pytest

from conftest import is_blocked_path
from helpers import REPO, SRC, file_access_violations, parse, python_files, string_constants
from patterns_core import paths

# Modules allowed to touch the filesystem directly. Step 5/6 adds the storage module here, nothing else.
FILE_ACCESS_ALLOWED = {"paths.py"}

S3_PATH_FRAGMENTS = (
    "data/raw",
    "data/cleaned",
    "data/forward",
    "trial_and_data_access_log",
    "raw_download_manifest",
    "freeze_archive_sha256",
    "env_manifest",
)


# --- path function ---------------------------------------------------------------------------------


def test_sandbox_root_is_temporary(_sandbox_root):
    assert paths.repo_root() == _sandbox_root.resolve()
    assert not (paths.repo_root() / "data" / "raw").exists()


def test_allowed_paths(_sandbox_root):
    assert paths.data_path("raw", "grouped", "2026-11-24.json.gz").is_relative_to(_sandbox_root.resolve())
    assert paths.logs_path("raw_manifest.jsonl").parent == (_sandbox_root / "logs" / "patterns").resolve()


@pytest.mark.parametrize(
    "parts",
    [
        ("..", "raw", "x.csv"),
        ("..", "cleaned", "qqq_daily_cleaned_1999_2026.parquet"),
        ("..", "..", "logs", "trial_and_data_access_log.jsonl"),
        ("..", "..", "s3", "guard.py"),
    ],
)
def test_parent_traversal_is_rejected(parts):
    with pytest.raises(paths.PathOutsideSandbox):
        paths.data_path(*parts)


def test_s3_locations_are_rejected(_sandbox_root):
    for target in (
        _sandbox_root / "data" / "raw" / "x",
        _sandbox_root / "data" / "forward" / "x",
        _sandbox_root / "logs" / "env_manifest.json",
        _sandbox_root / "data" / "patterns_evil" / "x",
    ):
        with pytest.raises(paths.PathOutsideSandbox):
            paths.check(target)


def test_save_text_writes_inside_and_refuses_outside(_sandbox_root):
    target = paths.save_text(paths.logs_path("sub", "probe.json"), "{}\n")
    assert target.read_bytes() == b"{}\n"
    with pytest.raises(paths.PathOutsideSandbox):
        paths.save_text(_sandbox_root / "logs" / "trial_and_data_access_log.jsonl", "x")
    assert not (_sandbox_root / "logs" / "trial_and_data_access_log.jsonl").exists()


def _make_config(root):
    cfg = root / "patterns" / "config"
    cfg.mkdir(parents=True)
    (cfg / "x.yaml").write_text("a: 1\n", encoding="utf-8")
    return cfg


def test_config_can_be_read(_sandbox_root):
    _make_config(_sandbox_root)
    assert paths.read_config_text(paths.config_path("x.yaml")) == "a: 1\n"


def test_config_cannot_be_written(_sandbox_root):
    cfg = _make_config(_sandbox_root)
    with pytest.raises(paths.PathOutsideSandbox):
        paths.save_text(paths.config_path("x.yaml"), "a: 2\n")
    with pytest.raises(paths.PathOutsideSandbox):
        paths.save_bytes_new(paths.config_path("new.bin"), b"x")
    assert (cfg / "x.yaml").read_text(encoding="utf-8") == "a: 1\n" and not (cfg / "new.bin").exists()


@pytest.mark.parametrize(
    "parts",
    [
        ("..", "..", "data", "raw", "x.csv"),
        ("..", "..", "logs", "env_manifest.json"),
        ("..", "src", "patterns_core", "paths.py"),
    ],
)
def test_config_escape_is_rejected(_sandbox_root, parts):
    _make_config(_sandbox_root)
    with pytest.raises(paths.PathOutsideSandbox):
        paths.config_path(*parts)


def test_read_config_refuses_other_locations(_sandbox_root):
    target = _sandbox_root / "data" / "patterns" / "x.yaml"
    target.write_text("a: 1\n", encoding="utf-8")
    with pytest.raises(paths.PathOutsideSandbox):
        paths.read_config_text(target)


def test_symlink_escape_is_rejected(_sandbox_root):
    outside = _sandbox_root / "data" / "raw"
    outside.mkdir()
    link = _sandbox_root / "data" / "patterns" / "link"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except OSError:
        pytest.skip("creating symlinks needs extra privileges on this Windows account")
    with pytest.raises(paths.PathOutsideSandbox):
        paths.data_path("link", "x")


# --- static checks on patterns source --------------------------------------------------------------


SRC_FILES = python_files(SRC)


@pytest.mark.parametrize("path", SRC_FILES, ids=lambda p: p.relative_to(REPO).as_posix())
def test_no_s3_path_strings(path):
    hits = [
        (ln, s)
        for ln, s in string_constants(parse(path))
        if any(f in s.replace("\\", "/") for f in S3_PATH_FRAGMENTS)
    ]
    assert hits == []


@pytest.mark.parametrize("path", SRC_FILES, ids=lambda p: p.relative_to(REPO).as_posix())
def test_file_access_only_in_allowed_modules(path):
    if path.name in FILE_ACCESS_ALLOWED:
        return
    assert file_access_violations(parse(path)) == []


@pytest.mark.parametrize(
    "snippet",
    ["open('x')", "from pathlib import Path\nPath('x').read_text()", "import gzip\ngzip.open('x')"],
)
def test_checker_catches_file_access(snippet):
    assert file_access_violations(ast.parse(snippet))


# --- audit hook ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "target",
    [
        REPO / "data" / "raw" / "__never_exists__",
        REPO / "data" / "cleaned" / "__never_exists__",
        REPO / "data" / "forward" / "__never_exists__",
        REPO / "logs" / "trial_and_data_access_log.jsonl",
    ],
)
def test_audit_hook_blocks_s3_data(target):
    # sys.audit fires the hook only; no file is opened even if the hook were missing.
    with pytest.raises(PermissionError):
        sys.audit("open", str(target), "r", 0)
    with pytest.raises(PermissionError):
        sys.audit("os.listdir", str(target.parent) if target.parent != REPO / "logs" else str(target))


def test_audit_hook_allows_patterns_locations():
    for target in (REPO / "data" / "patterns" / "x", REPO / "logs" / "patterns" / "x", REPO / "logs"):
        assert not is_blocked_path(target)
        sys.audit("open", str(target), "r", 0)
