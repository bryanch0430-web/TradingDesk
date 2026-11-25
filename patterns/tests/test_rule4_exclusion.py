"""CLAUDE.md section 6 rule 4: excluded Nasdaq-100 products never reach any patterns output."""

from __future__ import annotations

import gzip
import re

import pytest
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


@pytest.mark.skip(reason="step 5: fetch-layer and universe-layer filtering, and the non-common-stock check")
def test_fetch_and_universe_layers_drop_excluded_and_non_whitelisted_symbols():
    raise NotImplementedError
