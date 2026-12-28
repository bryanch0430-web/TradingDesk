"""Tests of the checker's own code on synthetic data; no real company, no real number."""

import re

import pandas as pd
import pytest
from audit_columns import is_heading, number
from audit_rows import forms
from compare_labels import correct, score, wilson
from draw import draw
from ledger import checked_counts
from look import text_of
from xbrl_ref import first, reference, value


def fact(tag: str, start: str, end: str, val: float, accn: str, filed: str, span: str) -> dict:
    d = {"tag": tag, "start": start, "end": end, "val": val, "accn": accn, "filed": filed, "span": span}
    return d | {k: pd.Timestamp(d[k]) for k in ("start", "end", "filed")}


@pytest.fixture
def quarter() -> pd.DataFrame:
    rows = [
        fact("epsd", "2012-04-01", "2012-06-30", 0.50, "A", "2012-08-05", "q"),
        fact("epsd", "2011-04-01", "2011-06-30", 0.40, "A", "2012-08-05", "q"),
        fact("epsd", "2012-04-01", "2012-06-30", 0.99, "LATER", "2013-08-05", "q"),
        fact("epsd", "2012-01-01", "2012-03-31", 0.30, "OLD", "2012-05-05", "q"),
        fact("ni", "2012-04-01", "2012-06-30", 50.0, "A", "2012-08-05", "q"),
        fact("ni", "2011-04-01", "2011-06-30", 60.0, "A", "2012-08-05", "q"),
    ]
    return pd.DataFrame(rows)


def test_plain_quarter_uses_the_first_report(quarter):
    r = reference(quarter, pd.Timestamp("2012-07-25"))
    assert (r["kind"], r["r"], r["r0"], r["n"], r["n0"]) == ("q", 0.50, 0.40, 50.0, 60.0)


def test_no_reference_when_the_latest_quarter_is_old(quarter):
    assert reference(quarter, pd.Timestamp("2013-01-25"))["kind"] is None


def test_quarter_ended_less_than_five_days_ago_is_not_used(quarter):
    """The quarter before it was already filed in May, so this filing has no reference at all."""
    assert reference(quarter, pd.Timestamp("2012-07-02")) == {"kind": None}


def test_fourth_quarter_is_year_minus_nine_months():
    rows = [
        fact("epsd", "2012-01-01", "2012-12-31", 2.00, "K", "2013-02-20", "fy"),
        fact("epsd", "2011-01-01", "2011-12-31", 1.50, "K", "2013-02-20", "fy"),
        fact("epsd", "2012-01-01", "2012-09-30", 1.40, "Q3", "2012-11-05", "9m"),
        fact("epsd", "2011-01-01", "2011-09-30", 1.60, "Q3", "2012-11-05", "9m"),
    ]
    r = reference(pd.DataFrame(rows), pd.Timestamp("2013-02-01"))
    assert (r["kind"], r["r"], r["r0"]) == ("q4", pytest.approx(0.60), pytest.approx(-0.10))


def test_first_and_value(quarter):
    end = pd.Timestamp("2012-06-30")
    assert first(quarter, end, "q", pd.Timestamp("2012-07-01")) == "A"
    assert first(quarter, end, "q", pd.Timestamp("2014-01-01")) is None
    assert value(quarter, "A", "epsd", pd.Timestamp("2011-07-02"), "q", 12) == 0.40


def test_wilson():
    assert wilson(0, 10)[0] == 0.0 and wilson(10, 10)[1] == 1.0
    lo, hi = wilson(50, 100)
    assert lo == pytest.approx(0.4038, abs=1e-4) and hi == pytest.approx(0.5962, abs=1e-4)


def test_draw_is_stratified_and_fixed():
    t = pd.DataFrame(
        {"accession": [f"{i:04d}" for i in range(340)], "y": [2004 + i % 17 for i in range(340)]}
    )
    a = draw(t)
    assert len(a) == 120 and a.groupby("y").size().min() == 7 and a.accession.is_unique
    assert a.equals(draw(t.sample(frac=1, random_state=1)))


def test_text_of_keeps_a_row_on_one_line():
    raw = "<TEXT><html><table><tr><td>EPS</td><td></td><td>0.10</td></tr><tr><td>x</td></tr></table></html>"
    assert [x for x in text_of(raw).split("\n") if x.strip()] == ["EPS | 0.10", "x"]


def test_heading_and_number():
    assert is_heading("2004 | over/(under) | 2003")
    assert not is_heading("Income before income taxes | change")
    assert not is_heading("Net income change | 12,345")
    assert re.search(number(0.05), "$ .05") and not re.search(number(0.05), "10.05")
    assert "0.50" in forms(-0.5)


def test_score_and_correction():
    d = pd.DataFrame(
        {"k": [1, 2], "h": [0.5, 0.4], "h0": [0.6, 0.3], "eps": [0.5, -0.4], "eps_year_ago": [0.4, -0.3]}
    )
    s = score(d)
    assert s.exact.tolist() == [False, False] and (s.s == s.sp).tolist() == [False, False]
    c = score(correct(d, pd.DataFrame({"k": [1], "eps": [0.5], "eps_year_ago": [0.4]})))
    assert c.exact.tolist() == [True, False] and (c.s == c.sp).tolist() == [True, False]


def test_checked_counts():
    d = pd.DataFrame({"accession": list("abc"), "has": [True, True, False], "confidence": [0.9, 0.5, 0.9]})
    bad = pd.DataFrame({"accession": ["a", "b"], "kind": ["wrong_sign", "wrong_size"]})
    r = checked_counts(d, bad, 0.8)
    assert (r["pairs"], r["wrong sign"], r["wrong size"]) == (1, 1, 0)
