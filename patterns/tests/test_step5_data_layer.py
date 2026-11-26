"""Step 5 data layer (PATTERNS_SPEC.md v0.7 sections 3.1-3.8), against a fake Massive API. Offline."""

from __future__ import annotations

import datetime as dt
import json
import re
from decimal import Decimal

import pytest

from patterns_core import cli, grouped, identity_store, jsonio, market, missing, revision, sessions, snapshots
from patterns_core.identity import REUSED_AFTER_DELISTING
from patterns_core.massive import Client, RateLimited
from step5_helpers import (
    BASE,
    FILLERS,
    NEVER_STORED,
    Market,
    Resp,
    client,
    clock,
    ms,
    row,
    sandbox_text,
)

D = [
    dt.date(2026, 11, 16),
    dt.date(2026, 11, 17),
    dt.date(2026, 11, 18),
    dt.date(2026, 11, 19),
    dt.date(2026, 11, 20),
]
T0 = dt.datetime(2026, 11, 26, 6, 0, tzinfo=dt.UTC)
KEPT_STANDARD = len(FILLERS) + 3  # AAPL, MSFT, ADR1
EXCLUSION = frozenset({"QQQ", "QQQM", "TQQQ", "SQQQ", "QLD", "QID", "PSQ"})


def word(token: str) -> re.Pattern:
    return re.compile(rf"\b{re.escape(token)}\b")


@pytest.fixture
def root(sandbox_config):
    return sandbox_config


def _run(m: Market, first=D[0], last=D[2], start=T0):
    c, s = client(m)
    lines: list[str] = []
    rc = cli.backfill(c, first, last, now=clock(start), out=lines.append)
    return rc, lines, s


def _grouped_calls(session, day: dt.date) -> int:
    return sum(1 for url, _, _ in session.calls if url.endswith(f"/stocks/{day.isoformat()}"))


# --- backfill end to end -----------------------------------------------------------------------------


def test_backfill_saves_whitelisted_days_and_builds_identity(root):
    rc, lines, _ = _run(Market())
    assert rc == 0
    saved = grouped.originals()
    assert sorted(saved) == D[:3]
    assert {int(e["rows_kept"]) for e in saved.values()} == {KEPT_STANDARD}
    table = identity_store.load_table()
    assert len(table.records) == KEPT_STANDARD and {r.seq for r in table.records} == {1}
    assert jsonio.read_lines(identity_store.manifest_path())[-1]["lines"] > 0
    text = sandbox_text(root)
    for token in NEVER_STORED:
        assert not word(token).search(text), token
    out = "\n".join(lines)
    assert "saved trading days: 3" in out
    for token in (*NEVER_STORED, "AAPL", "MSFT", "F0000"):
        assert not word(token).search(out), token


def test_backfill_is_resumable_after_429_without_retry(root):
    rc, lines, s = _run(Market(grouped_status={D[1]: 429}))
    assert rc == 3 and any("HTTP 429" in line for line in lines)
    assert _grouped_calls(s, D[1]) == 1  # not retried
    assert sorted(grouped.originals()) == [D[0]]
    rc, _, s2 = _run(Market(), start=T0 + dt.timedelta(hours=1))
    assert rc == 0
    assert _grouped_calls(s2, D[0]) == 0  # already saved: skipped
    assert sorted(grouped.originals()) == D[:3]
    # fresh snapshots are reused, not fetched again
    assert not any("/v3/reference/tickers" in url for url, _, _ in s2.calls)


def test_dry_run_makes_no_request(root, capsys):
    def boom():
        raise AssertionError("dry run must not build a client")

    rc = cli.main(["backfill", "--from", D[0].isoformat(), "--to", D[4].isoformat(), "--dry-run"], boom)
    out = capsys.readouterr().out
    assert rc == 0
    assert "grouped_requests: 5" in out and "estimated_requests:" in out and "estimated_minutes:" in out


# --- readiness (3.5) -----------------------------------------------------------------------------------


def _fetch(m: Market, day: dt.date, start=T0, allow_revision=False):
    c, _ = client(m)
    active = {t: {"type": "CS"} for t in [*FILLERS, "AAPL", "MSFT", "ADR1"]}
    return grouped.fetch_day(c, day, active, "active_x.json.gz", EXCLUSION, clock(start), allow_revision)


def _not_ready_lines():
    return jsonio.read_lines(grouped.not_ready_path())


def test_readiness_too_few_rows(root):
    rows = [row(s, D[0]) for s in ("AAPL", "MSFT", "SPY", *FILLERS[:100])]
    res = _fetch(Market(days={D[0]: rows}), D[0])
    assert not res.saved and "rows_below_minimum" in res.failures
    assert grouped.originals() == {}


def test_readiness_sentinel_missing_is_logged_by_number_only(root):
    rows = [r for r in Market.standard_rows(D[0]) if r["T"] != "MSFT"]
    res = _fetch(Market(days={D[0]: rows}), D[0])
    assert not res.saved and res.failures == ("sentinel_2_missing",)
    text = sandbox_text(root)
    assert "sentinel_2_missing" in text and not word("MSFT").search(text) and not word("SPY").search(text)


def test_readiness_sentinel_wrong_date(root):
    rows = Market.standard_rows(D[1])
    rows = [dict(r, t=ms(D[0])) if r["T"] == "AAPL" else r for r in rows]
    res = _fetch(Market(days={D[1]: rows}), D[1])
    assert res.failures == ("sentinel_1_wrong_date",)


def test_readiness_bad_http_status(root):
    res = _fetch(Market(grouped_status={D[0]: 403}), D[0])
    assert not res.saved and "http_status_403" in res.failures
    assert _not_ready_lines()[-1]["http_status"] == 403


def test_readiness_below_90_percent_of_previous_day(root):
    assert _fetch(Market(), D[0]).saved
    rows = [row(f"U{i:04d}", D[1]) for i in range(4000)] + [
        row(s, D[1]) for s in (*FILLERS[4000:], "AAPL", "MSFT", "SPY")
    ]
    res = _fetch(Market(days={D[1]: rows}), D[1], start=T0 + dt.timedelta(minutes=5))
    assert res.failures == ("below_90pct_of_previous_day",)
    assert sorted(grouped.originals()) == [D[0]]


# --- write-once, revisions, verify-raw -----------------------------------------------------------------


def test_original_is_write_once_and_redownload_is_a_revision(root):
    assert _fetch(Market(), D[0]).saved
    original = grouped.original_path(D[0])
    before = original.read_bytes()
    again = _fetch(Market(), D[0], start=T0 + dt.timedelta(minutes=1))
    assert not again.saved and again.failures == ("already_saved",)
    rev = _fetch(Market(), D[0], start=T0 + dt.timedelta(minutes=2), allow_revision=True)
    assert rev.saved and rev.revision
    assert original.read_bytes() == before
    entries = grouped.manifest()
    assert [e["revision"] for e in entries] == [False, True]
    assert entries[1]["file"].startswith("raw/grouped/revisions/")
    assert grouped.originals()[D[0]]["file"] == "raw/grouped/2026-11-16.json.gz"


def test_saved_numbers_round_trip_exactly(root):
    """Real Massive sends JSON numbers (e.g. 1.2e+07); they must be stored without any float rounding."""
    rows = Market.standard_rows(D[0])
    body = json.dumps({"status": "OK", "results": rows})
    first_sym = rows[0]["T"]
    body = body.replace(
        f'"T": "{first_sym}", "o": "19.90", "h": "20.10", "l": "19.80", "c": "20.00", "v": "1000000"',
        f'"T": "{first_sym}", "o": 19.90, "h": 20.10, "l": 19.80, "c": 20.123456789012345678, "v": 1.2e+07',
    )
    assert "1.2e+07" in body

    def handler(url, params):
        return Resp(200, body)

    c, _ = client(handler)
    active = {t: {"type": "CS"} for t in [*FILLERS, "AAPL", "MSFT"]}
    assert grouped.fetch_day(c, D[0], active, "active_x.json.gz", EXCLUSION, clock(T0)).saved
    saved = grouped.load_day(grouped.originals()[D[0]])["results"]
    first = next(r for r in saved if r["T"] == first_sym)
    assert Decimal(str(first["v"])) == Decimal("12000000")
    assert Decimal(str(first["c"])) == Decimal("20.123456789012345678")  # 20 digits: a float would lose them
    assert Decimal(str(first["o"])) == Decimal("19.90")


def test_verify_raw_detects_tampering(root):
    rc, _, _ = _run(Market())
    assert rc == 0
    lines: list[str] = []
    assert cli.verify_raw(out=lines.append) == 0
    target = grouped.original_path(D[1])
    target.write_bytes(target.read_bytes() + b"x")
    lines.clear()
    assert cli.verify_raw(out=lines.append) == 1
    assert any(line.startswith("MISMATCH raw/grouped/2026-11-17") for line in lines)


# --- snapshots: delisted paging and cutoff ---------------------------------------------------------------


def _paged_delisted(pages: list[list[dict]]):
    seen: list[str] = []

    def handler(url: str, params: dict) -> Resp:
        page = 1
        if "cursor=" in url:
            page = int(url.rsplit("cursor=", 1)[1])
        elif params.get("type") != "CS":
            return Resp(200, {"status": "OK", "results": []})
        seen.append(f"p{page}")
        body = {"status": "OK", "results": pages[page - 1]}
        if page < len(pages):
            body["next_url"] = f"{BASE}/v3/reference/tickers?cursor={page + 1}"
        return Resp(200, body)

    return handler, seen


def _delisted(sym, day, typ="CS"):
    return {"ticker": sym, "type": typ, "delisted_utc": f"{day}T00:00:00Z", "composite_figi": None}


def test_delisted_stops_early_when_descending(root):
    pages = [
        [_delisted("AAA", "2026-11-10"), _delisted("QQQ", "2026-10-02"), _delisted("BBB", "2026-10-01")],
        [_delisted("CCC", "2024-06-01")],
        [_delisted("DDD", "2023-01-01")],
    ]
    handler, seen = _paged_delisted(pages)
    c, _ = client(handler)
    rows, info = snapshots.fetch_delisted(c, EXCLUSION, dt.date(2024, 11, 26))
    assert [r["ticker"] for r in rows] == ["AAA", "BBB"]  # QQQ excluded, older rows dropped
    assert seen == ["p1", "p2"] and info["CS"]["stopped_early"] and info["CS"]["order_verified_descending"]


def test_delisted_reads_all_pages_when_order_is_not_descending(root):
    pages = [
        [_delisted("AAA", "2024-01-01"), _delisted("BBB", "2025-05-01")],
        [_delisted("CCC", "2023-06-01")],
        [_delisted("DDD", "2026-01-01")],
    ]
    handler, seen = _paged_delisted(pages)
    c, _ = client(handler)
    rows, info = snapshots.fetch_delisted(c, EXCLUSION, dt.date(2024, 11, 26))
    assert seen == ["p1", "p2", "p3"]
    assert not info["CS"]["order_verified_descending"] and not info["CS"]["stopped_early"]
    assert [r["ticker"] for r in rows] == ["BBB", "DDD"]


# --- identity rule (b) during backfill, effective_from split, missing bars -----------------------------


def _days_with(extra_by_day: dict[dt.date, tuple[str, ...]]):
    return {d: Market.standard_rows(d, extra) for d, extra in extra_by_day.items()}


def test_reuse_after_delisting_splits_the_history(root):
    days = _days_with(
        {
            D[0]: ("REUS", "HOLE", "OLDX"),
            D[1]: ("REUS", "HOLE", "OLDX"),
            D[2]: ("OLDX",),  # REUS gone (delisted on D[1]); HOLE simply has no bar
            D[3]: ("REUS", "HOLE", "OLDX"),
            D[4]: ("REUS", "HOLE", "OLDX"),
        }
    )
    m = Market(
        days=days,
        active={
            **Market().active,
            "CS": Market().active["CS"]
            + [{"ticker": t, "type": "CS", "composite_figi": None} for t in ("REUS", "HOLE", "OLDX")],
        },
        delisted=[_delisted("REUS", D[1].isoformat()), _delisted("OLDX", "2024-01-02")],
    )
    rc, lines, _ = _run(m, D[0], D[4])
    assert rc == 0
    table = identity_store.load_table()
    reus = [r for r in table.records if r.ticker == "REUS"]
    assert [(r.symbol_key, r.effective_from, r.reason) for r in reus][-1] == (
        "REUS|2",
        D[3],
        REUSED_AFTER_DELISTING,
    )
    assert [r.seq for r in table.records if r.ticker in ("OLDX", "HOLE")] == [1, 1]  # cutoff / no delisting
    built = {sd.symbol_key: [b.date for b in sd.bars] for sd in market.build_market(table, [], {"REUS"})}
    assert built == {"REUS|1": [D[0], D[1]], "REUS|2": [D[3], D[4]]}
    logged = jsonio.read_lines(root / "logs" / "patterns" / "missing_bars.jsonl")
    assert [(x["symbol"], x["date"]) for x in logged] == [("HOLE", D[2].isoformat())]
    assert any("'reused_tickers_total': 1" in line for line in lines)


def test_window_stats_counts():
    end = dt.date(2026, 11, 20)
    window = sessions.last_n(end, missing.WINDOW)
    before = sessions.between(dt.date(2025, 6, 1), window[0])
    full = before + window
    by_key = {
        ("FULL|1", "FULL"): full,
        ("ONE|1", "ONE"): [d for d in full if d != window[10]],
        ("THREE|1", "THREE"): [d for d in full if d not in window[20:23]],
        ("TEN|1", "TEN"): [d for d in full if d not in window[30:40]],
        ("YOUNG|1", "YOUNG"): window[100:],
        ("ENDED|1", "ENDED"): full[:-3],
    }
    s = missing.window_stats(by_key, end)
    assert (s["covering_window"], s["missing_none"], s["missing_at_least_one"]) == (4, 1, 3)
    assert (s["missing_exactly_one"], s["missing_two_or_more"]) == (1, 2)
    assert (s["missing_two_to_five"], s["missing_more_than_five"]) == (1, 1)
    assert (s["too_young_for_window"], s["not_trading_at_window_end"]) == (1, 1)


# --- revision monitoring (3.8 rule 2) ------------------------------------------------------------------


def test_revision_check_counts_and_logs_no_symbols(root):
    assert _run(Market(), D[0], D[3])[0] == 0
    changed = Market.standard_rows(D[0])
    changed = [dict(r, c="20.01") if r["T"] == "F0000" else r for r in changed if r["T"] != "F0001"]
    c, _ = client(Market(days={D[0]: changed}))
    rec = revision.check(c, D[3], EXCLUSION, clock(T0 + dt.timedelta(hours=2)))
    assert rec["checked_date"] == D[0].isoformat()
    assert rec["rows_changed_by_field"]["c"] == 1 and rec["rows_with_any_change"] == 1
    assert rec["rows_only_in_original"] == 1 and rec["rows_only_in_refetch"] == 0
    assert revision.warning_needed(rec)
    text = (root / "logs" / "patterns" / "revision_check.jsonl").read_text(encoding="utf-8")
    assert not word("F0000").search(text) and "20.01" not in text


def test_revision_check_without_original(root):
    c, s = client(Market())
    rec = revision.check(c, D[3], EXCLUSION, clock(T0))
    assert rec["result"] == "NO_ORIGINAL" and s.calls == [] and not revision.warning_needed(rec)


# --- client ----------------------------------------------------------------------------------------------


def test_client_stops_on_429_without_retry():
    c, s = client(lambda url, params: Resp(429, {"status": "ERROR"}))
    with pytest.raises(RateLimited):
        c.get("x", "/v3/reference/tickers/types")
    assert len(s.calls) == 1


def test_client_paces_requests():
    slept: list[int] = []
    ticks = iter([0, 0, 1, 1])
    c = Client(
        key="k", session=client(Market())[1], spacing_s=13, sleep=slept.append, clock=lambda: next(ticks)
    )
    c.get("a", "/v3/reference/splits")
    c.get("b", "/v3/reference/splits")
    assert slept and slept[0] >= 12


def test_client_refuses_foreign_urls():
    c, s = client(Market())
    from patterns_core.massive import RequestFailed

    with pytest.raises(RequestFailed):
        c.get("x", "https://example.com/steal")
    assert s.calls == []
