"""One question a folder: a copy of folder s01 with a single change, run through both programs.

    python probes.py [NAME ...]        without a name: all of them

Needs the kept results of s01 (python referee.py run s01 --seed 1 --stocks 320). Each probe says what changed;
the output shows exit codes, last lines of a program that stopped, and the differences between the two.
"""

import json
import shutil
import subprocess
import sys

import numpy as np
import pandas as pd
from make_folder import ALL_DAYS, Plan, as_bars, macro, write_sums
from referee import HERE, ROOT, RUNS, WORK, call, compare, run_programs

BASE = WORK / "folders/base"
OUT = WORK / "probes"


class Folder:
    """The copy that a probe may change."""

    def __init__(self, path) -> None:
        self.path = path
        self.events = pd.read_parquet(path / "events.parquet")
        self.eps = pd.read_parquet(path / "eps.parquet")
        self.delist = pd.read_parquet(path / "delist.parquet")
        self.securities = pd.read_parquet(path / "securities.parquet")
        self.found = pd.read_parquet(RUNS / "s01/e/events_main.parquet").set_index("accession")
        self.wide = pd.read_parquet(RUNS / "s01/e/events_N3.parquet").set_index("accession")
        self.trades = pd.read_parquet(RUNS / "s01/e/trades_main.parquet").set_index("accession")
        self.cases = pd.read_csv(RUNS / "s01/cases.csv")

    def bars(self, year: int, edit) -> None:
        file = self.path / f"bars_{year}.parquet"
        edit(pd.read_parquet(file)).to_parquet(file, index=False)

    def years(self, first, last, edit) -> None:
        for year in range(pd.Timestamp(first).year, pd.Timestamp(last).year + 1):
            self.bars(year, edit)

    def save(self) -> None:
        for name in ("events", "eps", "delist", "securities"):
            getattr(self, name).to_parquet(self.path / f"{name}.parquet", index=False)
        write_sums(self.path)

    def plain_trade(self, n: int = 0) -> pd.Series:
        """An ordinary trade of the main rule in the middle of the period, on NYSE, not a labelled one."""
        t = self.trades[~self.trades.index.isin(self.cases.accession) & (self.trades.kind == "sold")]
        nyse = self.securities[self.securities.exchange == "NYSE"].sid
        t = t[
            t.sid.isin(nyse) & t.entry_date.between("2008-01-01", "2012-12-31") & ~t.sid.isin(self.delist.sid)
        ]
        return t.sort_index().iloc[n]


def never_read(f: Folder, k: str) -> str:
    f.eps = f.eps[f.eps.accession != k]
    return k


def release_main(f):
    """Never read: a release of an event above the top tenth, exit inside the period."""
    return never_read(f, f.plain_trade().name)


def release_top_fifth(f):
    """Never read: a release of an event between the top fifth and the top tenth (only N3 needs it)."""
    n3 = pd.read_parquet(RUNS / "s01/e/trades_N3.parquet").set_index("accession")
    return never_read(
        f, n3.index[~n3.index.isin(f.trades.index) & (n3.ear < n3.threshold + 1)].sort_values()[0]
    )


def release_late_exit(f):
    """Never read: a release above the top tenth, R after 2014-12-16: no setting can close it in time."""
    e = f.found[f.found.in_pool & f.found.R_date.between("2014-12-17", "2014-12-30")]
    k = e.index.sort_values()[0]
    sid, r = int(e.sid[k]), pd.Timestamp(e.R_date[k])

    def edit(b):
        b.loc[(b.sid == sid) & (pd.to_datetime(b.d) >= r), ["open_ok", "close_ok"]] *= 1.5
        return b

    f.years("2014-12-31", "2015-01-01", edit)
    return never_read(f, k)


def zero_volume(f):
    """Seven bars with prices but 0 dollars traded in the 60 sessions before b of one trade."""
    t = f.plain_trade()
    days = ALL_DAYS[np.searchsorted(ALL_DAYS, np.datetime64(t.b_date, "D")) - np.arange(5, 12)]

    def edit(b):
        b.loc[(b.sid == t.sid) & pd.to_datetime(b.d).isin(pd.to_datetime(days)), "dv"] = 0.0
        return b

    f.years(days.min(), days.max(), edit)
    return t.name


def empty_volume(f):
    """The same seven bars with an empty `dv`."""
    t = f.plain_trade()
    days = ALL_DAYS[np.searchsorted(ALL_DAYS, np.datetime64(t.b_date, "D")) - np.arange(5, 12)]

    def edit(b):
        b.loc[(b.sid == t.sid) & pd.to_datetime(b.d).isin(pd.to_datetime(days)), "dv"] = np.nan
        return b

    f.years(days.min(), days.max(), edit)
    return t.name


def ended_without_exchange(f):
    """delist.parquet has an empty exchange, securities.parquet says NYSE; bankruptcy while held."""
    k = f.cases[f.cases.case == "bankruptcy while held, NYSE"].iloc[0]
    f.delist.loc[f.delist.sid == k.sid, "exchange"] = ""
    return k.accession


def eps_contradiction(f):
    """A row says `unreadable` although the method starts with table: and both figures are there."""
    k = f.plain_trade().name
    f.eps.loc[f.eps.accession == k, "status"] = "unreadable"
    return k


def day_off(f):
    """One bar on Saturday 2010-03-06."""
    sid = f.plain_trade().sid

    def edit(b):
        one = b[b.sid == sid].iloc[[0]].copy()
        one["d"] = pd.Timestamp("2010-03-06").date()
        return pd.concat([b, one])

    f.bars(2010, edit)
    return str(sid)


def old_item(f):
    """A trade whose filing (after 2004-08-23) carries Item 12 and not Item 2.02."""
    k = f.plain_trade().name
    f.events.loc[f.events.accession == k, "items"] = "12"
    return k


def rate_file_starts_late(f):
    """irx.json starts on 2003-12-31: one quote before the first session of the price files."""
    file = f.path / "irx.json"
    chart = json.loads(file.read_text(encoding="utf-8"))
    r = chart["chart"]["result"][0]
    keep = [i for i, s in enumerate(r["timestamp"]) if s >= pd.Timestamp("2003-12-31", tz="UTC").timestamp()]
    r["timestamp"] = [r["timestamp"][i] for i in keep]
    quote = r["indicators"]["quote"][0]
    quote["close"] = [quote["close"][i] for i in keep]
    file.write_text(json.dumps(chart), encoding="utf-8")
    return ""


def two_companies_one_filing(f):
    """A joint filing: the same accession number in two rows with two company numbers."""
    k = f.plain_trade().name
    one = f.events[f.events.accession == k].assign(cik=1234, sid=pd.NA, drop_reason="no_sid", event_id=10**7)
    f.events = pd.concat([f.events, one.astype(f.events.dtypes.to_dict())], ignore_index=True)
    return k


def bars_after_last_day(f):
    """delist.parquet gives a last_day three sessions before the last bar, bankruptcy while held."""
    k = f.cases[f.cases.case == "bankruptcy while held, NYSE"].iloc[0]
    day = f.delist.loc[f.delist.sid == k.sid, "last_day"].iloc[0]
    earlier = ALL_DAYS[np.searchsorted(ALL_DAYS, np.datetime64(day, "D")) - 3]
    f.delist.loc[f.delist.sid == k.sid, "last_day"] = pd.Timestamp(earlier)
    return k.accession


def nulls_and_other_types(f):
    """Empty words as null instead of '', dates as days, times without a zone, 64-bit sid. Same meaning."""
    f.events = f.events.replace({"exchange": {"": None}, "category": {"": None}, "drop_reason": {"": None}})
    f.events["symbol"] = f.events.symbol.replace({"": None})
    f.events["acceptance"] = f.events.acceptance.dt.tz_localize(None)
    f.events["filing_date"] = f.events.filing_date.dt.date
    f.events["report_date"] = f.events.report_date.dt.date
    f.events["cik"] = f.events.cik.astype("Int64")
    f.securities = f.securities.replace({"exchange": {"": None}})
    f.delist = f.delist.replace({"exchange": {"": None}})
    f.delist["last_day"] = f.delist.last_day.dt.date

    def edit(b):
        return b.assign(d=pd.to_datetime(b.d), sid=b.sid.astype("int64"))

    for year in range(2004, 2016):
        f.bars(year, edit)
    return ""


def later_life(f):
    """As in the real folder: securities, events, series ends and filings that belong to 2015-2020 only."""
    sids = np.arange(700_000, 700_040)
    more = pd.DataFrame({"sid": sids, "cik": sids, "symbol": [f"L{s}" for s in sids], "category": "common"})
    more = more.assign(exchange="NASDAQ", is_common=True).astype(f.securities.dtypes.to_dict())
    f.securities = pd.concat([f.securities, more], ignore_index=True)
    day = pd.Timestamp("2017-05-03")
    gone = pd.DataFrame({"sid": sids[:20], "last_day": day, "reason": "unknown", "exchange": "NASDAQ"})
    f.delist = pd.concat([f.delist, gone.astype(f.delist.dtypes.to_dict())], ignore_index=True)
    like = f.events[f.events.accession == f.plain_trade().name]
    new = pd.concat([like] * 80, ignore_index=True)
    new["sid"] = np.tile(sids, 2)
    new["cik"] = np.tile(sids, 2)
    new["accession"] = [f"0009{i:06d}-16-{i:06d}" for i in range(80)]
    new["event_id"] = 10**7 + np.arange(80)
    late = np.arange(80) < 40  # half in 2016, half in 2009, when these securities have no bar yet
    new["acceptance"] = np.where(late, new.acceptance + pd.DateOffset(days=2500), new.acceptance)
    new["acceptance"] = pd.to_datetime(new.acceptance, utc=True)
    for c in ("filing_date", "report_date"):
        new[c] = pd.to_datetime(np.where(late, new[c] + pd.DateOffset(days=2500), new[c]))
    f.events = pd.concat([f.events, new.astype(f.events.dtypes.to_dict())], ignore_index=True)
    return ""


def zero_open(f):
    """`open_ok` = 0 instead of empty on the entry day of one trade."""
    t = f.plain_trade()

    def edit(b):
        b.loc[(b.sid == t.sid) & (pd.to_datetime(b.d) == pd.Timestamp(t.entry_date)), "open_ok"] = 0.0
        return b

    f.bars(pd.Timestamp(t.entry_date).year, edit)
    return t.name


def after_midnight(f):
    """A filing without a time on day D, another one of the company accepted at 00:30 New York on D + 1."""
    t = f.plain_trade()
    row = f.events[f.events.accession == t.name].copy()
    one = np.datetime64(pd.Timestamp(row.filing_date.iloc[0]), "D")
    at = pd.Timestamp(f"{one} 00:30").tz_localize("America/New_York").tz_convert("UTC")
    f.events.loc[f.events.accession == t.name, "acceptance"] = at
    before = row.assign(
        accession="0000000009-10-000009",
        event_id=10**7,
        acceptance=pd.Series(pd.NaT, row.index, row.acceptance.dtype),
    )
    before["filing_date"] = before["report_date"] = pd.Timestamp(ALL_DAYS[np.searchsorted(ALL_DAYS, one) - 1])
    f.events = pd.concat([f.events, before.astype(f.events.dtypes.to_dict())], ignore_index=True)
    eps = f.eps[f.eps.accession == t.name].assign(accession="0000000009-10-000009")
    f.eps = pd.concat([f.eps, eps], ignore_index=True)
    return t.name


CHANGES = [
    release_main,
    release_top_fifth,
    release_late_exit,
    zero_volume,
    empty_volume,
    ended_without_exchange,
    eps_contradiction,
    day_off,
    old_item,
    rate_file_starts_late,
    two_companies_one_filing,
    bars_after_last_day,
    nulls_and_other_types,
    later_life,
    zero_open,
    after_midnight,
]


def grid(path, stocks: int, quads: int, days_of_season: int) -> None:
    """Prices on a grid: many equal announcement returns, and in many quarters one that equals the threshold.

    The market stands still around the filings. The announcement returns of a quarter are steps of 0.1%, each
    `quads` times. The threshold falls exactly on a step if stocks - 1 is a multiple of 10.
    """
    path.mkdir(parents=True)
    rng = np.random.default_rng(77)
    t0 = int(np.searchsorted(ALL_DAYS, np.datetime64("2004-01-01")))
    days = ALL_DAYS[t0 : int(np.searchsorted(ALL_DAYS, np.datetime64("2014-12-31"))) + 1]
    n, offset = len(days), np.arange(len(days)) % 63
    quiet = (offset >= 8) & (offset <= 16 + days_of_season)
    spy = np.round(100 * np.exp(np.cumsum(np.where(quiet, 0, rng.normal(0, 0.01, n)))), 2)
    price = np.full((stocks + 30, n), 50.0)
    walk = rng.normal(0, 0.015, (30, n))
    price[stocks:] = np.round(40 * np.exp(np.cumsum(walk, axis=1)), 2)
    rows = []
    for q in range(n // 63):
        rank = rng.permutation(stocks) // quads
        for i in range(stocks):
            t = q * 63 + 12 + i % days_of_season
            if t < n - 1:
                price[i, t : min(t + 34, n)] = np.round(50 + 0.05 * (rank[i] - stocks // quads // 2), 2)
                rows.append((i, t))
    sid = np.repeat(np.arange(stocks + 30) + 100, n)
    when, p = np.tile(days, stocks + 30), price.ravel()
    year = when.astype("datetime64[Y]").astype(int) + 1970
    import pyarrow.parquet as pq

    letters = np.array([f"G{s}" for s in range(stocks + 130)], object)
    for y in range(2004, 2015):
        k = year == y
        own = days.astype("datetime64[Y]").astype(int) + 1970 == y
        m = int(own.sum())
        s = np.r_[sid[k], np.full(m, 7)]
        table = as_bars(
            s,
            np.r_[letters[sid[k]], np.full(m, "SPY", object)],
            np.r_[when[k], days[own]],
            np.r_[p[k], spy[own]],
            np.r_[p[k], spy[own]],
            np.full(len(s), 5e7),
            np.ones(len(s)),
        )
        pq.write_table(table, path / f"bars_{y}.parquet")
    who, t = np.array(rows).T
    day = days[t]
    acc = pd.to_datetime(pd.Series(day)).dt.strftime("%Y-%m-%d") + " 07:30"
    acceptance = pd.to_datetime(acc).dt.tz_localize("America/New_York").dt.tz_convert("UTC")
    names = [f"{v:010d}-00-000000" for v in rng.permutation(len(who))]
    events = pd.DataFrame(
        {"event_id": np.arange(len(who)), "cik": who + 50_000, "accession": names, "form": "8-K"}
    )
    events = events.assign(
        symbol=letters[who + 100],
        sid=pd.array(who + 100, "Int32"),
        category="common",
        exchange="NYSE",
        acceptance=acceptance,
        filing_date=pd.to_datetime(day),
        report_date=pd.to_datetime(day),
        items=np.where(day < np.datetime64("2004-08-23"), "12", "2.02"),
        drop_reason="",
    )
    events.to_parquet(path / "events.parquet", index=False)
    eps = pd.DataFrame({"accession": names, "eps": 1.1, "eps_year_ago": 1.0, "net_income": 1.0})
    eps = eps.assign(net_income_year_ago=1.0, method="table:diluted", confidence=1.0, status="ok")
    eps.to_parquet(path / "eps.parquet", index=False)
    s = np.arange(stocks + 30)
    sec = pd.DataFrame({"sid": s + 100, "cik": s + 50_000, "symbol": letters[s + 100], "category": "common"})
    sec = sec.assign(exchange="NYSE", is_common=True)
    spy_row = pd.DataFrame([(7, 1, "SPY", "fund", "AMEX", False)], columns=sec.columns)
    pd.concat([sec, spy_row]).astype({"sid": "int32"}).to_parquet(path / "securities.parquet", index=False)
    end = pd.DataFrame({"sid": [], "last_day": [], "reason": [], "exchange": []})
    end = end.astype({"sid": "int32", "last_day": "datetime64[s]", "reason": "str", "exchange": "str"})
    end.to_parquet(path / "delist.parquet", index=False)
    pd.DataFrame({"cik": s + 50_000, "sic": 2834}).to_parquet(path / "companies.parquet", index=False)
    shutil.copy(WORK / "spread.csv", path / "spread.csv")
    macro(path, rng, days, (np.zeros(n), np.r_[0, np.diff(np.log(spy))]))
    write_sums(path)


GRIDS = {"grid_threshold": (241, 1, 25), "grid_slots": (1401, 4, 3)}


def tail(path, lines: int = 3) -> str:
    text = [v for v in path.read_text(encoding="utf-8", errors="replace").splitlines() if v.strip()]
    return " / ".join(text[-lines:])[:600]


def report(name: str, note: str, subject: str, folder, out) -> None:
    codes = run_programs(folder, out)
    alone = [str(ROOT / "research/experiments/pead/run.py"), "discovery", "--data", str(folder)]
    codes["e_cli_main_rule_only"] = call("e_main", [*alone, "--out", str(out / "e_main")], out, ROOT)
    print(f"\n=== {name}: {note} [{subject}]")
    print("exit codes:", {k: v[0] for k, v in codes.items()})
    for k in ("e_cli", "f_cli"):
        if codes[k][0]:
            print(f"  {k}: {tail(out / (k + '.log'))}")
    if not any(codes[k][0] for k in ("e_driver", "e_cli", "f_cli", "f_driver")):
        res = compare(out)
        open_only = {k: v for k, v in res["by_field"].items() if "se_pct_paid" not in k}
        print("  differences:", open_only or "none")
        limits = {s: [k for k, ok in r["limits"].items() if not ok] for s, r in res["settings"].items()}
        print("  limits of section 11 broken:", {s: v for s, v in limits.items() if v} or "none")
        diff = pd.read_csv(out / "differences.csv")
        if subject:
            mine = diff[diff.key.astype(str) == subject]
            print(
                mine[mine["where"].isin(["main"])].to_string(index=False)
                if len(mine)
                else "  no line of the subject"
            )
        ev = res["events"]["main"]
        print(
            "  eligible",
            ev["eligible_e"],
            ev["eligible_f"],
            "signals",
            ev["signals_e"],
            ev["signals_f"],
            end="; ",
        )
        print("no free slot (E):", res["no_free_slot_e"]["main"])


def main(names: list[str]) -> None:
    if not BASE.exists():
        o = [sys.executable, str(HERE / "make_folder.py"), str(BASE), "--seed", "1", "--stocks", "320"]
        subprocess.run(o, check=True)
    assert Plan().copies == 2
    for change in CHANGES:
        name = change.__name__
        if names and name not in names:
            continue
        folder = WORK / "folders" / name
        shutil.rmtree(folder, ignore_errors=True)
        shutil.copytree(BASE, folder)
        f = Folder(folder)
        subject = change(f)
        f.save()
        report(name, change.__doc__, subject, folder, OUT / name)
        shutil.rmtree(folder)
    for name, shape in GRIDS.items():
        if names and name not in names:
            continue
        folder = WORK / "folders" / name
        shutil.rmtree(folder, ignore_errors=True)
        grid(folder, *shape)
        report(name, f"{grid.__doc__.splitlines()[0]} {shape}", "", folder, OUT / name)
        shutil.rmtree(folder)


if __name__ == "__main__":
    main(sys.argv[1:])
