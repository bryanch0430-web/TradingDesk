"""CLAUDE.md section 6 rule 4: excluded Nasdaq-100 products never reach any patterns output."""

from __future__ import annotations

import gzip
import re

import yaml

from helpers import PATTERNS, REPO

SPEC_LIST = {"QQQ", "QQQM", "TQQQ", "SQQQ", "QLD", "QID", "PSQ"}  # PATTERNS_SPEC.md section 4 item 2
CLAUDE_MINIMUM = {"QQQ", "TQQQ", "SQQQ"}  # CLAUDE.md section 6 rule 4

# Human-written review documents quote the symbols on purpose; they are not program output.
HUMAN_DOCS = re.compile(r"spec_review_.*\.md$")
TEXT_SUFFIXES = {".json", ".jsonl", ".csv", ".md", ".txt", ".gz"}


def _exclusion_list() -> set[str]:
    data = yaml.safe_load((PATTERNS / "config" / "exclusion_list.yaml").read_text(encoding="utf-8"))
    return set(data["symbols"])


def test_exclusion_list_contents():
    symbols = _exclusion_list()
    assert CLAUDE_MINIMUM <= symbols
    assert symbols == SPEC_LIST


def test_probe_constants_match_exclusion_list():
    from patterns_core import probe_massive

    assert probe_massive.EXCLUDED == _exclusion_list()


def _output_files():
    for base in (REPO / "data" / "patterns", REPO / "logs" / "patterns"):
        if base.exists():
            for p in sorted(base.rglob("*")):
                if p.is_file() and p.suffix in TEXT_SUFFIXES and not HUMAN_DOCS.search(p.name):
                    yield p


def test_no_excluded_symbol_in_outputs():
    pattern = re.compile(r"\b(" + "|".join(sorted(_exclusion_list())) + r")\b")
    hits = []
    for path in _output_files():
        raw = path.read_bytes()
        text = (gzip.decompress(raw) if path.suffix == ".gz" else raw).decode("utf-8", errors="replace")
        hits += [f"{path.relative_to(REPO).as_posix()}: {m}" for m in sorted(set(pattern.findall(text)))]
    assert hits == []


def test_fetch_and_universe_layers_drop_excluded_and_non_whitelisted_symbols(sandbox_config):
    """Fetch layer: QQQ (even mislabelled as common stock), an ETF (SPY) and an unknown ticker (ZZZU) are in
    the fake responses; none of them may reach any saved file, manifest, log or console line.
    Universe layer: the exclusion list is checked a second time, whatever the bars look like."""
    import datetime as dt
    from decimal import Decimal

    from patterns_core import cli
    from patterns_core.bars import Bar
    from patterns_core.universe import PRESETS, load_exclusion_list, membership
    from step5_helpers import NEVER_STORED, Market, client, clock, sandbox_text

    c, _ = client(Market())
    lines: list[str] = []
    first, last = dt.date(2026, 11, 16), dt.date(2026, 11, 18)
    assert (
        cli.backfill(c, first, last, now=clock(dt.datetime(2026, 11, 26, tzinfo=dt.UTC)), out=lines.append)
        == 0
    )
    text = sandbox_text(sandbox_config) + "\n".join(lines)
    for token in NEVER_STORED:
        assert not re.search(rf"\b{token}\b", text), token
    bar = Bar(last, Decimal(100), Decimal(101), Decimal(99), Decimal(100), Decimal(10**9))
    for sym in sorted(load_exclusion_list()):
        assert not membership(sym, [bar], {last}, last, PRESETS["universe_v2"], load_exclusion_list()).member
