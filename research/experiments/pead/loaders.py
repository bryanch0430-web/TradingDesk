"""Frozen files -> tables with the program's own names. Nothing after the period's limit is ever read."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from pead import adapter
from pead.costs import SpreadTable, spread_tables
from pead.guard import BANNED, check_days, check_limit, open_period
from pead.market import DataError, Panel, build_panel
from pead.sessions import Sessions, calendar_of
from pead.settings import ONE_DAY, Period

THREADS = 4
MEMORY = "2GB"


@dataclass(frozen=True, eq=False)
class Inputs:
    """All a run needs. Tests build it from made-up tables, run.py from files."""

    period: Period
    sessions: Sessions  # reaches one year past the limit: dates only
    panel: Panel
    events: pd.DataFrame
    eps: pd.DataFrame
    securities: pd.DataFrame
    delist: pd.DataFrame
    rf: np.ndarray  # per session with data: bill yield of the previous close / 252
    spreads: dict[str, SpreadTable]  # 'main' and 'second'


def assemble(
    period: Period,
    bars: pd.DataFrame,
    events: pd.DataFrame,
    eps: pd.DataFrame,
    securities: pd.DataFrame,
    delist: pd.DataFrame,
    yields: pd.Series,
    spreads: dict[str, SpreadTable],
) -> Inputs:
    """Checks the dates of every table once more and builds the panel. `yields` is in percent, by day."""
    check_limit(period)
    for what, days in (
        ("bars", bars["d"]),
        ("events", events["accepted"]),
        ("events", events["filed"]),
        ("delist", delist["last_day"]),
        ("bill yields", yields.index),
    ):
        check_days(what, days.to_numpy(), period)
    ses = calendar_of(period)
    panel = build_panel(bars, ses, period.limit)
    rf = daily_rf(yields, ses.days[: panel.length])
    return Inputs(period, ses, panel, events, eps, securities, delist, rf, spreads)


def daily_rf(yields: pd.Series, days: np.ndarray) -> np.ndarray:
    """Yield of the last close strictly before each session, as a decimal, / 252."""
    known = yields.dropna().sort_index()
    at = np.searchsorted(known.index.to_numpy().astype("datetime64[D]"), days, side="left") - 1
    if (at < 0).any():
        raise DataError("no bill yield before the first session")
    return known.to_numpy(float)[at] / 100 / 252


def load(data: Path, name: str, unlock: Path | None = None) -> Inputs:
    """The only way from the frozen files to a run. It goes through the guard itself, every time."""
    period = open_period(name, unlock)
    check_limit(period)
    events, securities = load_events(data, period), load_securities(data)
    common = securities[securities["is_common"] & securities["exchange"].notna()]["sid"]
    wanted = pd.concat([common, events["sid"].dropna().astype("int64")]).drop_duplicates()
    banned = securities[securities["symbol"].isin(BANNED)]["sid"]
    eps = load_eps(data, events["accession"])
    check_words(events, eps)
    return assemble(
        period,
        load_bars(data, wanted[~wanted.isin(banned)], period),
        events,
        eps,
        securities,
        load_delist(data, period),
        load_yields(data / adapter.IRX_FILE, period),
        load_spreads(data),
    )


def check_words(events: pd.DataFrame, eps: pd.DataFrame) -> None:
    """A word that adapter.py does not know would drop every filing and look like a failed study."""
    for what, known in (
        ("form", events["form"].isin(adapter.FORMS)),
        ("category", events["category"].isin(adapter.COMMON)),
        ("exchange", events["exchange"].notna()),
        ("sid", events["sid"].notna()),
        ("empty drop reason", events["dropped"] == ""),
        ("earnings method", eps["method"].astype("str").str.startswith(adapter.READABLE_EPS)),
    ):
        if not known.any():
            raise DataError(f"not one filing has a known {what}: compare the frozen files with adapter.py")


def files_read(data: Path, period: Period, checks: bool = False) -> list[Path]:
    """Every file that `load` opens, and those that only the checks need."""
    tables = [adapter.EVENTS_FILE, adapter.SECURITIES_FILE, adapter.DELIST_FILE, adapter.EPS_FILE]
    tables += [adapter.SPREAD_FILE, adapter.IRX_FILE]
    if checks:
        tables += [adapter.FACTORS_FILE, adapter.COMPANIES_FILE, adapter.SPY_FILE]
    return [*_bar_files(data, period), *(data / name for name in tables)]


def check_sums(data: Path, sums: dict[Path, str]) -> None:
    """The files must be the frozen ones."""
    if not (data / adapter.CHECKSUMS_FILE).exists():
        raise DataError(f"no {adapter.CHECKSUMS_FILE} in {data}: is the data frozen?")
    listed = {}
    for line in (data / adapter.CHECKSUMS_FILE).read_text(encoding="utf-8").splitlines():
        found = re.search(r"\b[0-9a-fA-F]{64}\b", line)
        if found:
            rest = line.replace(found.group(), " ").split()
            listed |= {re.split(r"[/\\]", word.strip("*:|,`"))[-1]: found.group().lower() for word in rest}
    wrong = [path.name for path, have in sums.items() if listed.get(path.name) != have]
    if wrong:
        raise DataError(f"not as in {adapter.CHECKSUMS_FILE}, or not listed there: {', '.join(wrong)}")


def _bar_files(data: Path, period: Period) -> list[Path]:
    years = range(int(str(period.load_from)[:4]), int(str(period.limit)[:4]) + 1)
    return [data / adapter.BARS_FILE.format(year=year) for year in years]


def _connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute(f"set threads={THREADS}; set memory_limit='{MEMORY}'; set timezone='UTC'")
    return con


def _columns(con: duckdb.DuckDBPyConnection, path: Path, names: dict[str, str]) -> str:
    """Select list that renames the columns, or a clear error."""
    have = {r[0] for r in con.execute("describe select * from read_parquet(?)", [path.as_posix()]).fetchall()}
    missing = sorted(set(names.values()) - have)
    if missing:
        raise DataError(f"{path.name} has no column {missing}; it has {sorted(have)}. See adapter.py")
    return ", ".join(f'"{theirs}" as "{ours}"' for ours, theirs in names.items())


def load_bars(data: Path, sids: pd.Series, period: Period) -> pd.DataFrame:
    """Rows of the wanted sids and of SPY, year by year. Files of later years are not even opened."""
    con = _connect()
    con.register("wanted", pd.DataFrame({"sid": sids.to_numpy(np.int64)}))
    con.register("banned", pd.DataFrame({"symbol": sorted(BANNED)}))
    parts = []
    for path in _bar_files(data, period):
        query = f"""
            with raw as (select {_columns(con, path, adapter.BARS)} from read_parquet(?)),
                 b as (select * replace (coalesce(symbol, '') as symbol) from raw)  -- else NULL drops the row
            select sid::bigint sid, symbol = '{adapter.SPY}' as spy, d::date d, open::double "open",
                   close::double "close", coalesce(dv, 0)::double dv, adj::double adj
            from b
            where d::date between ? and ? and symbol not in (select symbol from banned)
              and (symbol = '{adapter.SPY}' or sid in (select sid from wanted))"""
        limits = [str(period.load_from), str(period.limit)]
        got = con.execute(query, [path.as_posix(), *limits]).fetchnumpy()
        parts.append({name: _filled(column) for name, column in got.items()})
    con.close()
    out = {name: np.concatenate([part[name] for part in parts]) for name in parts[0]}
    out["d"] = out["d"].astype("datetime64[s]")
    out["symbol"] = pd.Categorical.from_codes(out.pop("spy").astype(np.int8), ["", adapter.SPY])
    return pd.DataFrame(out, copy=False)


def _filled(column: np.ndarray) -> np.ndarray:
    masked = np.ma.isMaskedArray(column) and column.dtype.kind == "f"
    return np.ma.filled(column, np.nan) if masked else np.asarray(column)


def _table(
    path: Path, names: dict[str, str], where: str = "", values: tuple = (), keys: pd.Series | None = None
) -> pd.DataFrame:
    con = _connect()
    if keys is not None:
        con.register("wanted", pd.DataFrame({"key": keys.astype("str")}))
    query = f"with t as (select {_columns(con, path, names)} from read_parquet(?)) select * from t {where}"
    out = con.execute(query, [path.as_posix(), *values]).df()
    con.close()
    return out


def load_events(data: Path, period: Period) -> pd.DataFrame:
    """One row per Item 2.02 filing of the period, dropped rows included."""
    file = data / adapter.EVENTS_FILE
    if len(_table(file, adapter.EVENTS, "where filed is null")):
        raise DataError("every filing needs a filing date")
    where = "where filed::date between ? and ? and (accepted is null or accepted::timestamp < ?::timestamp)"
    values = (str(period.load_from), str(period.limit), str(period.limit + ONE_DAY))
    raw = _table(file, adapter.EVENTS, where, values)
    accepted = pd.to_datetime(raw["accepted"], utc=True).dt.tz_localize(None).astype("datetime64[ns]")
    out = raw.assign(
        accepted=accepted,
        filed=pd.to_datetime(raw["filed"]).astype("datetime64[s]"),
        report=pd.to_datetime(raw["report"]).astype("datetime64[s]"),
        form=_words(raw["form"]),
        category=_words(raw["category"]),
        exchange_word=_words(raw["exchange"]),
        exchange=_words(raw["exchange"]).map(adapter.EXCHANGES),
        items=_words(raw["items"]).fillna(""),
        sid=raw["sid"].astype("Int64"),
        dropped=_words(raw["dropped"]).fillna(""),
    )
    strange = sorted(set(out["dropped"]) - adapter.DROPPED - {""})
    if strange:
        raise DataError(f"unknown drop reason {strange}")
    if out["cik"].isna().any() or out["accession"].isna().any() or out["accession"].duplicated().any():
        raise DataError("every filing needs a cik, and an accession number of its own")
    return out.sort_values(["accession", "event_id"], kind="stable").reset_index(drop=True)


def load_securities(data: Path) -> pd.DataFrame:
    raw = _table(data / adapter.SECURITIES_FILE, adapter.SECURITIES)
    if raw["sid"].duplicated().any() or raw["is_common"].isna().any():
        raise DataError("securities needs one row per sid, each with is_common")
    exchange = _words(raw["exchange"]).map(adapter.EXCHANGES)
    # only this category may be in the basket: no ADR, fund, partnership or Canadian company (reading 23)
    common = raw["is_common"].astype(bool) & _words(raw["category"]).isin(adapter.COMMON)
    return raw.assign(is_common=common, exchange=exchange)


def load_delist(data: Path, period: Period) -> pd.DataFrame:
    """Only delistings that had happened by the limit: a later one is not known yet."""
    raw = _table(
        data / adapter.DELIST_FILE, adapter.DELIST, "where last_day::date <= ?", (str(period.limit),)
    )
    return raw.assign(
        last_day=pd.to_datetime(raw["last_day"]).astype("datetime64[s]"),
        reason=_words(raw["reason"]).fillna("unknown"),
        exchange=_words(raw["exchange"]).map(adapter.EXCHANGES),
    )


def load_eps(data: Path, accessions: pd.Series) -> pd.DataFrame:
    """Earnings read from the releases of the loaded filings only."""
    where = "where accession in (select key from wanted) order by accession"
    out = _table(data / adapter.EPS_FILE, adapter.EPS, where, keys=accessions)
    if out["accession"].duplicated().any():
        raise DataError("two earnings rows for one filing")
    said = _words(out["status"]).map(adapter.EPS_STATUS)
    ours = out["method"].astype("str").str.startswith(adapter.READABLE_EPS)
    ours &= out["eps"].notna() & out["eps_year_ago"].notna()
    if said.isna().any() or (said.astype(bool) != ours).any():
        raise DataError("the earnings table calls a row readable that is not by reading 1, or the other way")
    return out


def load_spreads(data: Path) -> dict[str, SpreadTable]:
    """The frozen half-spreads. Both models of reading 18 must be there."""
    path = data / adapter.SPREAD_FILE
    raw = pd.read_csv(path)
    missing = sorted(set(adapter.SPREAD.values()) - set(raw.columns))
    if missing:
        raise DataError(f"{path.name} has no column {missing}; it has {sorted(raw.columns)}. See adapter.py")
    rows = pd.DataFrame({ours: raw[theirs] for ours, theirs in adapter.SPREAD.items()})
    tables = spread_tables(rows.assign(model=_words(rows["model"]).map(adapter.SPREAD_WORDS)))
    if set(tables) != set(adapter.SPREAD_WORDS.values()):
        raise DataError(f"{path.name} must hold the models {sorted(adapter.SPREAD_WORDS)}")
    return tables


def _words(column: pd.Series) -> pd.Series:
    return column.astype("str").str.strip().str.lower().where(column.notna())


def _chart(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))["chart"]["result"][0]


def _chart_days(chart: dict, seconds: list[int]) -> np.ndarray:
    local = np.asarray(seconds, np.int64) + int(chart["meta"]["gmtoffset"])
    return local.astype("datetime64[s]").astype("datetime64[D]")


def load_yields(path: Path, period: Period) -> pd.Series:
    """Yahoo chart JSON of ^IRX: percent by day, cut at the limit."""
    result = _chart(path)
    days = _chart_days(result, result["timestamp"])
    close = np.array(result["indicators"]["quote"][0]["close"], dtype=float)
    keep = days <= period.limit
    index = pd.DatetimeIndex(days[keep].astype("datetime64[s]"))
    return pd.Series(close[keep], index=index).groupby(level=0).last()


def load_dividends(path: Path, period: Period) -> pd.Series:
    """Cash dividends of SPY in USD a share by ex-day, from its Yahoo chart JSON, cut at the limit (9.9)."""
    result = _chart(path)
    paid = list(result["events"]["dividends"].values())
    days = _chart_days(result, [one["date"] for one in paid])
    index = pd.DatetimeIndex(days.astype("datetime64[s]"))
    out = pd.Series([float(one["amount"]) for one in paid], index=index).groupby(level=0).sum()
    return out[(days_of(out) >= period.load_from) & (days_of(out) <= period.limit)]


def days_of(series: pd.Series) -> np.ndarray:
    return series.index.to_numpy().astype("datetime64[D]")


def load_factors(path: Path, period: Period) -> pd.DataFrame:
    """Market, size and momentum by day in decimals from the French library, cut at the limit (9.8)."""
    out = pd.read_parquet(path, columns=list(adapter.FACTORS.values()))
    out = out.rename(columns={theirs: ours for ours, theirs in adapter.FACTORS.items()})
    return out[out.index <= pd.Timestamp(str(period.limit))]


def load_sic(path: Path) -> pd.Series:
    """First two digits of the industry code by company number, 0 if there is none (9.8)."""
    raw = pd.read_parquet(path, columns=list(adapter.COMPANIES.values()))
    code = pd.to_numeric(raw[adapter.COMPANIES["sic"]], errors="coerce").fillna(0).astype("int64")
    out = pd.Series((code // 100).to_numpy(), index=raw[adapter.COMPANIES["cik"]].astype("int64").to_numpy())
    return out[~out.index.duplicated()]
