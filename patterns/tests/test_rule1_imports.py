"""CLAUDE.md section 6 rule 1: patterns and S3 never import each other (both directions)."""

from __future__ import annotations

import ast

import pytest

from helpers import (
    PATTERNS_PACKAGES,
    REPO,
    S3_PACKAGES,
    SRC,
    TESTS,
    import_violations,
    parse,
    python_files,
    subprocess_violations,
)

PATTERNS_FILES = python_files(SRC) + python_files(TESTS)
S3_FILES = python_files(REPO / "s3") + python_files(REPO / "scripts") + python_files(REPO / "tests")


def test_file_sets_are_not_empty():
    assert PATTERNS_FILES and S3_FILES


@pytest.mark.parametrize("path", PATTERNS_FILES, ids=lambda p: p.relative_to(REPO).as_posix())
def test_patterns_does_not_import_s3(path):
    tree = parse(path)
    assert import_violations(tree, S3_PACKAGES) == []
    assert subprocess_violations(tree) == []


@pytest.mark.parametrize("path", S3_FILES, ids=lambda p: p.relative_to(REPO).as_posix())
def test_s3_does_not_import_patterns(path):
    # Reads S3 source code as text only; nothing from S3 is imported or executed.
    assert import_violations(parse(path), PATTERNS_PACKAGES) == []


@pytest.mark.parametrize(
    "snippet",
    [
        "import s3",
        "from s3 import guard",
        "import scripts.s0_init",
        "import importlib\nimportlib.import_module('s3.audit')",
        "__import__('s3')",
    ],
)
def test_checker_catches_s3_imports(snippet):
    assert import_violations(ast.parse(snippet), S3_PACKAGES)


@pytest.mark.parametrize(
    "snippet",
    [
        "import subprocess\nsubprocess.run(['python', 'scripts/s0_init.py'])",
        "import subprocess\nsubprocess.Popen('python -m s3 x', shell=True)",
        "import os\nos.system(r'python scripts\\fetch_raw.py')",
    ],
)
def test_checker_catches_subprocess_into_s3(snippet):
    assert subprocess_violations(ast.parse(snippet))


def test_checker_catches_patterns_imports():
    assert import_violations(ast.parse("from patterns_core import paths"), PATTERNS_PACKAGES)
