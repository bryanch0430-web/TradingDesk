"""Mirror of the patterns isolation tests for s3api (CLAUDE.md section 6, rules 1, 2 and 5).

Static AST scan of every s3api/**/*.py (the .venv excluded):
  * no import of patterns / patterns_core (rule 1);
  * no broker package: ib_async, ibapi, ib_insync (rule 5);
  * no network client: requests, httpx, urllib, urllib3, aiohttp, socket, http.client;
  * no write-mode open() and no Path.write_text / write_bytes (read-only API).
"""

import ast
from pathlib import Path

import pytest

S3API = Path(__file__).resolve().parent.parent

FORBIDDEN_TOP = {
    "patterns",
    "patterns_core",
    "patternsapi",
    "ib_async",
    "ibapi",
    "ib_insync",
    "requests",
    "httpx",
    "urllib",
    "urllib3",
    "aiohttp",
    "socket",
}
FORBIDDEN_FULL = {"http.client"}
WRITE_MODE_CHARS = set("wax+")
WRITE_METHODS = {"write_text", "write_bytes"}


def _sources() -> list[Path]:
    files = [p for p in S3API.rglob("*.py") if ".venv" not in p.relative_to(S3API).parts]
    assert files, "no s3api sources found"
    return sorted(files)


def _imported_modules(tree: ast.AST) -> set[str]:
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            mods.add(node.module)
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, (ast.Name, ast.Attribute))
            and getattr(node.func, "id", getattr(node.func, "attr", None)) in {"__import__", "import_module"}
            and node.args
            and isinstance(node.args[0], ast.Constant)
        ):
            mods.add(str(node.args[0].value))
    return mods


def _open_mode(call: ast.Call) -> str | None:
    """Mode string of an open(...) / x.open(...) call, '' if not given, None if not a constant."""
    is_builtin = isinstance(call.func, ast.Name) and call.func.id == "open"
    is_method = isinstance(call.func, ast.Attribute) and call.func.attr == "open"
    if not (is_builtin or is_method):
        return "-"  # not an open call
    mode_node = None
    pos = 1 if is_builtin else 0  # open(file, mode) vs Path.open(mode)
    if len(call.args) > pos:
        mode_node = call.args[pos]
    for kw in call.keywords:
        if kw.arg == "mode":
            mode_node = kw.value
    if mode_node is None:
        return ""
    if isinstance(mode_node, ast.Constant) and isinstance(mode_node.value, str):
        return mode_node.value
    return None


@pytest.mark.parametrize("path", _sources(), ids=lambda p: p.relative_to(S3API).as_posix())
def test_no_forbidden_imports(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    bad = sorted(
        m for m in _imported_modules(tree) if m.split(".")[0] in FORBIDDEN_TOP or m in FORBIDDEN_FULL
    )
    assert not bad, f"{path.name} imports {bad}"


@pytest.mark.parametrize("path", _sources(), ids=lambda p: p.relative_to(S3API).as_posix())
def test_no_write_mode_open(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Attribute) and node.func.attr in WRITE_METHODS:
            pytest.fail(f"{path.name}:{node.lineno} calls {node.func.attr}")
        mode = _open_mode(node)
        if mode == "-":
            continue
        assert mode is not None, f"{path.name}:{node.lineno} open() with a non-constant mode"
        assert not (set(mode) & WRITE_MODE_CHARS), f"{path.name}:{node.lineno} open() in write mode"


def test_scanner_catches_violations():
    src = "import patterns_core\nfrom ib_async import IB\nimport urllib.request\nopen('f', 'w')\n"
    tree = ast.parse(src)
    mods = _imported_modules(tree)
    assert {"patterns_core", "ib_async", "urllib.request"} <= mods
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    assert any(set(_open_mode(c) or "") & WRITE_MODE_CHARS for c in calls)
