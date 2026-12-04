"""Static isolation checks for patternsapi/** (AST scan, .venv excluded). Read-only, no network, no S3."""

from __future__ import annotations

import ast
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent
FORBIDDEN_MODULES = {"s3", "s3api", "ib_async", "ibapi", "ib_insync", "requests", "httpx", "socket"}
FORBIDDEN_DOTTED = {"urllib.request", "http.client"}
S3_PATH_MARKERS = ("data/raw", "data/cleaned", "data/forward", "trial_and_data_access_log")
WRITE_ATTRS = {"write_text", "write_bytes"}
SELF = Path(__file__).name


def _files() -> list[Path]:
    return [
        p
        for p in PKG.rglob("*.py")
        if ".venv" not in p.relative_to(PKG).parts and "__pycache__" not in p.parts
    ]


def _in_tests(p: Path) -> bool:
    return p.relative_to(PKG).parts[0] == "tests"


def _parse(p: Path) -> ast.AST:
    return ast.parse(p.read_text(encoding="utf-8"), filename=str(p))


def _imports(tree: ast.AST):
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                yield a.name
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            yield n.module
            for a in n.names:
                yield f"{n.module}.{a.name}"


def _is_forbidden(name: str, in_tests: bool) -> bool:
    if any(name == d or name.startswith(d + ".") for d in FORBIDDEN_DOTTED):
        return True
    top = name.split(".")[0]
    if top == "httpx" and in_tests:  # httpx is TestClient's backend; tests only
        return False
    return top in FORBIDDEN_MODULES


def _write_mode(call: ast.Call) -> bool:
    mode = call.args[1] if len(call.args) >= 2 else None
    for kw in call.keywords:
        if kw.arg == "mode":
            mode = kw.value
    return (
        isinstance(mode, ast.Constant)
        and isinstance(mode.value, str)
        and any(c in mode.value for c in "wax+")
    )


def test_files_found():
    assert any(p.name == "app.py" for p in _files())


def test_no_forbidden_imports():
    bad = []
    for p in _files():
        bad += [f"{p.name}: {m}" for m in _imports(_parse(p)) if _is_forbidden(m, _in_tests(p))]
    assert not bad, bad


def test_no_write_access():
    bad = []
    for p in _files():
        for n in ast.walk(_parse(p)):
            if not isinstance(n, ast.Call):
                continue
            f = n.func
            if isinstance(f, ast.Name) and f.id == "open" and _write_mode(n):
                bad.append(f"{p.name}:{n.lineno} open(write)")
            elif isinstance(f, ast.Attribute):
                # tests may write fixture files under tmp_path; the service itself never writes
                if f.attr in WRITE_ATTRS and not _in_tests(p):
                    bad.append(f"{p.name}:{n.lineno} {f.attr}")
                elif f.attr == "open" and _write_mode(n):
                    bad.append(f"{p.name}:{n.lineno} .open(write)")
    assert not bad, bad


def test_no_s3_data_paths_in_literals():
    bad = []
    for p in _files():
        if p.name == SELF:  # this file names the markers in its own constants
            continue
        for n in ast.walk(_parse(p)):
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                v = n.value.replace("\\", "/")
                if any(m in v for m in S3_PATH_MARKERS):
                    bad.append(f"{p.name}:{n.lineno}")
    assert not bad, bad


def test_scanner_detects_violations():
    names = list(_imports(ast.parse("import s3.guard\nfrom urllib import request\nimport socket")))
    assert all(_is_forbidden(n, False) for n in ("s3.guard", "urllib.request", "socket"))
    assert "urllib.request" in names
    assert _is_forbidden("httpx", False) and not _is_forbidden("httpx", True)
    assert _write_mode(ast.parse("open('x','w')").body[0].value)
    assert not _write_mode(ast.parse("open('x')").body[0].value)
