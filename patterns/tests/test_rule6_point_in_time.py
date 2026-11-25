"""CLAUDE.md section 6 rule 6: at bar t a detector may use only data up to t and never repaint.

Static bans here (PATTERNS_SPEC.md section 11 item 6). Look-ahead through positional indexing such as
``iloc[t + 1]`` cannot be caught statically; the prefix-invariance tests (steps 3 and 4) cover it.
"""

from __future__ import annotations

import ast

import pytest

from helpers import REPO, SRC, lookahead_violations, parse, python_files


@pytest.mark.parametrize("path", python_files(SRC), ids=lambda p: p.relative_to(REPO).as_posix())
def test_no_lookahead_constructs(path):
    assert lookahead_violations(parse(path)) == []


@pytest.mark.parametrize(
    "snippet",
    [
        "s.shift(-1)",
        "s.shift(periods=-2)",
        "s.rolling(5, center=True).mean()",
        "s.bfill()",
        "s.fillna(method='bfill')",
        "s.interpolate()",
    ],
)
def test_checker_catches_lookahead(snippet):
    assert lookahead_violations(ast.parse(snippet))


def test_checker_allows_backward_shift():
    assert lookahead_violations(ast.parse("s.shift(1)")) == []


@pytest.mark.skip(reason="steps 3-4: prefix invariance of components and detectors on bars[:t]")
def test_prefix_invariance_of_components_and_detectors():
    raise NotImplementedError


@pytest.mark.skip(reason="step 4: day-by-day run and one replay produce the same detection events")
def test_run_and_replay_produce_same_detection_events():
    raise NotImplementedError
