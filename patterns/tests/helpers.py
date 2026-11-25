"""Shared helpers for the isolation tests: repository locations and AST checkers.

The checkers return a list of human-readable violations; an empty list means compliant.
Each checker is also exercised on hand-written snippets (meta-tests) so a silent checker cannot pass.
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PATTERNS = REPO / "patterns"
SRC = PATTERNS / "src"
TESTS = PATTERNS / "tests"

S3_PACKAGES = frozenset({"s3", "scripts"})
PATTERNS_PACKAGES = frozenset({"patterns", "patterns_core"})
BROKER_PACKAGES = frozenset({"ib_async", "ibapi", "ib_insync"})
BROKER_PORTS = frozenset({7496, 7497, 4001, 4002})


def python_files(base: Path) -> list[Path]:
    if not base.exists():
        return []
    return sorted(p for p in base.rglob("*.py") if ".venv" not in p.parts and "__pycache__" not in p.parts)


def parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        left = dotted(node.value)
        return f"{left}.{node.attr}" if left else node.attr
    return ""


def _top(module: str) -> str:
    return module.split(".", 1)[0]


def imported_top_levels(tree: ast.AST) -> list[tuple[int, str]]:
    """Top-level module names from import statements and from importlib / __import__ string arguments."""
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [(node.lineno, _top(a.name)) for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.append((node.lineno, _top(node.module)))
        elif isinstance(node, ast.Call):
            name = dotted(node.func)
            if name in {"__import__", "importlib.import_module", "import_module"} and node.args:
                arg = node.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    found.append((node.lineno, _top(arg.value)))
    return found


def import_violations(tree: ast.AST, banned: frozenset[str]) -> list[str]:
    return [f"line {ln}: imports {mod}" for ln, mod in imported_top_levels(tree) if mod in banned]


def subprocess_violations(tree: ast.AST) -> list[str]:
    """Any process launch whose arguments mention S3 scripts or the s3 package."""
    out: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = dotted(node.func)
        if not (name.startswith("subprocess.") or name in {"os.system", "os.popen", "os.startfile"}):
            continue
        for sub in ast.walk(node):
            if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                text = sub.value.replace("\\", "/").lower()
                if "scripts/" in text or text == "s3" or "s3/" in text or "-m s3" in text:
                    out.append(f"line {node.lineno}: {name} mentions {sub.value!r}")
    return out


def port_violations(tree: ast.AST) -> list[str]:
    return [
        f"line {n.lineno}: broker port {n.value}"
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and type(n.value) is int and n.value in BROKER_PORTS
    ]


def lookahead_violations(tree: ast.AST) -> list[str]:
    """Static point-in-time bans (PATTERNS_SPEC.md section 11 item 6)."""
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in {"bfill", "backfill", "interpolate"}:
            out.append(f"line {node.lineno}: .{node.attr}")
        if not isinstance(node, ast.Call):
            continue
        for kw in node.keywords:
            if kw.arg == "center" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                out.append(f"line {node.lineno}: center=True")
            if (
                kw.arg == "method"
                and isinstance(kw.value, ast.Constant)
                and kw.value.value
                in {
                    "bfill",
                    "backfill",
                }
            ):
                out.append(f"line {node.lineno}: method={kw.value.value!r}")
        if isinstance(node.func, ast.Attribute) and node.func.attr == "shift":
            candidates = list(node.args[:1]) + [kw.value for kw in node.keywords if kw.arg == "periods"]
            for arg in candidates:
                if isinstance(arg, ast.UnaryOp) and isinstance(arg.op, ast.USub):
                    out.append(f"line {node.lineno}: shift with a negative period")
                elif isinstance(arg, ast.Constant) and isinstance(arg.value, int) and arg.value < 0:
                    out.append(f"line {node.lineno}: shift with a negative period")
    return out


FILE_ACCESS_ATTRS = frozenset(
    {"open", "read_text", "write_text", "read_bytes", "write_bytes", "unlink", "mkdir", "rmdir", "touch"}
)
FILE_ACCESS_PREFIXES = (
    "gzip.open",
    "shutil.",
    "os.remove",
    "os.rename",
    "os.open",
    "pd.read_",
    "pandas.read_",
)


def file_access_violations(tree: ast.AST) -> list[str]:
    """Direct filesystem access; only the modules allow-listed in the rule-2 test may do this."""
    out: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = dotted(node.func)
        if name == "open" or name.startswith(FILE_ACCESS_PREFIXES):
            out.append(f"line {node.lineno}: {name}()")
        elif isinstance(node.func, ast.Attribute) and node.func.attr in FILE_ACCESS_ATTRS:
            out.append(f"line {node.lineno}: .{node.func.attr}()")
    return out


def string_constants(tree: ast.AST) -> list[tuple[int, str]]:
    return [
        (n.lineno, n.value)
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    ]
