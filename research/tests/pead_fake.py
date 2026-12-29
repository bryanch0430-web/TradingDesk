"""Made-up worlds for the PEAD tests: random prices, filings, earnings, delistings. No real number is used."""

import hashlib
import json
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))

from pead import adapter  # noqa: E402
from pead.checks import Extras  # noqa: E402
from pead.costs import p4_spread_rows, spread_tables  # noqa: E402
from pead.loaders import Inputs, assemble  # noqa: E402
from pead.sessions import calendar_of  # noqa: E402
from pead.settings import DISCOVERY, ONE_DAY, Period  # noqa: E402

SPY_SID = 1
FIRST_SID = 100
FIRST_CIK = 5000
SPREADS = spread_tables(p4_spread_rows())


@dataclass(frozen=True)
class Plan:
    """What a world looks like. The defaults have no drift after earnings at all."""

    seed: int = 1
    stocks: int = 250
    limit: str = "2006-12-29"
    period: Period = DISCOVERY  # its first days; `limit` sets the last one
    drift: float = 0.0  # total extra return from the open of R + 1 to the open 20 sessions later
    drift_sessions: int = 20
    eps_up: float = 0.8  # share of filings with higher earnings
    market_day: float = 0.01  # standard deviation of the market per session
    own_day: float = 0.02  # of a stock's own return
    jump: float = 0.06  # of the reaction to earnings
    splits: int = 0  # stocks with a split somewhere


@dataclass(frozen=True, eq=False)
class World:
    period: Period
    bars: pd.DataFrame
    events: pd.DataFrame
    eps: pd.DataFrame
    securities: pd.DataFrame
    delist: pd.DataFrame
    yields: pd.Series
    planted: np.ndarray = field(default_factory=lambda: np.array([]))  # events that got the drift

    def inputs(self) -> Inputs:
        return assemble(
            self.period,
            self.bars,
            self.events,
            self.eps,
            self.securities,
            self.delist,
            self.yields,
            SPREADS,
        )

    def but(self, **tables: object) -> "World":
        return replace(self, **tables)

    def until(self, day: str) -> "World":
        """The same world as it looked at the end of this day: every later row is gone."""
        cut = pd.Timestamp(day)
        events = self.events[self.events["filed"] <= cut]
        return self.but(
            bars=self.bars[self.bars["d"] <= cut],
            events=events,
            eps=self.eps[self.eps["accession"].isin(events["accession"])],
            delist=self.delist[self.delist["last_day"] <= cut],
            yields=self.yields[self.yields.index <= cut],
        )


def utc(day: object, clock: str) -> pd.Timestamp:
    """New York clock time as a UTC time without a mark."""
    local = pd.Timestamp(f"{str(day)[:10]} {clock}").tz_localize("America/New_York")
    return local.tz_convert("UTC").tz_localize(None).as_unit("ns")


def event_table(rows: list[dict]) -> pd.DataFrame:
    """Filings from short descriptions; what is left out gets an ordinary value."""
    usual = {
        "form": "8-k",
        "category": "common",
        "exchange": "NYSE",
        "items": "2.02",
        "report": pd.NaT,
        "accepted": pd.NaT,
    }
    usual["dropped"] = ""
    out = pd.DataFrame([usual | row for row in rows])
    out["event_id"] = np.arange(len(out))
    if "accession" not in out:
        out["accession"] = [f"A-{i:07d}" for i in range(len(out))]
    if "symbol" not in out:
        out["symbol"] = "S" + out["sid"].astype(str)
    return out.assign(
        accepted=pd.to_datetime(out["accepted"]).astype("datetime64[ns]"),
        filed=pd.to_datetime(out["filed"]).astype("datetime64[s]"),
        report=pd.to_datetime(out["report"]).astype("datetime64[s]"),
        sid=out["sid"].astype("Int64"),
    )


def make_world(plan: Plan) -> World:
    """Stocks move with the market one to one, their own part has mean zero in the night and in the day."""
    rng = np.random.default_rng(plan.seed)
    period = replace(plan.period, limit=np.datetime64(plan.limit))
    ses = calendar_of(period)
    days = ses.days[: ses.first_after(period.limit)]
    length, n = len(days), plan.stocks
    events, base, reaction, in_session, jumps = _filings(rng, plan, ses, length)

    night_market, day_market = _two_parts(rng, plan.market_day, (length,), 0.0003)
    night, day = _two_parts(rng, plan.own_day, (n, length), 0.0)
    who = events["sid"].to_numpy(np.int64) - FIRST_SID
    np.multiply.at(night, (who[~in_session], reaction[~in_session]), 1 + jumps[~in_session])
    np.multiply.at(day, (who[in_session], reaction[in_session]), 1 + jumps[in_session])
    level = np.exp(rng.uniform(np.log(15), np.log(90), n))[:, None]

    own = np.cumprod(night * day, axis=1)
    up = rng.random(len(events)) < plan.eps_up
    planted = np.zeros(len(events), bool)
    if plan.drift:
        planted = up & (own[who, reaction] / own[who, base] > 1.0)
        _plant(night, day, who[planted], reaction[planted] + 1, plan)
        own = np.cumprod(night * day, axis=1)
    market = np.cumprod(night_market * day_market)
    close = level * own * market
    open_ = close / (day * day_market)
    spy_close, spy_open = 120 * market, 120 * market / day_market

    adj = _splits(rng, plan, length)
    volume = np.exp(rng.uniform(np.log(15e6), np.log(400e6), n))[:, None] * np.exp(
        rng.normal(0, 0.3, (n, length))
    )
    sid = np.repeat(np.arange(n) + FIRST_SID, length)
    bars = pd.DataFrame(
        {
            "sid": np.r_[np.full(length, SPY_SID), sid],
            "symbol": pd.Categorical(
                np.r_[np.full(length, "SPY"), np.repeat([f"S{i}" for i in range(n)], length)]
            ),
            "d": np.tile(days.astype("datetime64[s]"), n + 1),
            "open": np.r_[spy_open, (open_ / adj).ravel()].round(4),
            "close": np.r_[spy_close, (close / adj).ravel()].round(4),
            "dv": np.r_[np.full(length, 5e9), volume.ravel()],
            "adj": np.r_[np.ones(length), adj.ravel()],
        }
    )
    year_ago = rng.normal(0.4, 0.3, len(events)).round(2)
    change = rng.integers(1, 30, len(events)) / 100
    eps = pd.DataFrame(
        {
            "accession": events["accession"],
            "eps": (year_ago + np.where(up, change, -change)).round(2),
            "eps_year_ago": year_ago,
            "method": "table:diluted",
        }
    )
    return World(period, bars, events, eps, _securities(n), no_delistings(), _yields(days), planted)


def _two_parts(
    rng: np.random.Generator, spread: float, shape: tuple, mean: float
) -> tuple[np.ndarray, np.ndarray]:
    """Gross returns of night and day whose variances add up to spread squared, mean `mean` per session."""
    night = 1 + mean / 2 + rng.normal(0, spread * np.sqrt(0.4), shape)
    return night, 1 + mean / 2 + rng.normal(0, spread * np.sqrt(0.6), shape)


def _filings(rng: np.random.Generator, plan: Plan, ses: object, length: int) -> tuple:
    """One filing a quarter per stock, 60 to 66 sessions apart, from the last quarter before the period on."""
    start = int(ses.first_after(plan.period.first_base)) - 65
    count = (length - start) // 63 + 1
    session = start + rng.integers(5, 55, plan.stocks)[:, None] + 63 * np.arange(count)
    session = (session + rng.integers(-1, 2, session.shape)).ravel()
    who = np.repeat(np.arange(plan.stocks), count)
    keep = session < length
    who, session = who[keep], session[keep]
    kind = rng.choice(4, len(who), p=[0.4, 0.4, 0.15, 0.05])  # before, after, during the session, day after
    clock = np.array(["07:30", "16:30", "11:00", "08:00"])[kind]
    day = ses.days[session]
    report = np.where(kind == 3, ses.days[session - 1], day)
    local = pd.DatetimeIndex([f"{d} {c}" for d, c in zip(day.astype(str), clock, strict=True)])
    accepted = local.tz_localize("America/New_York").tz_convert("UTC").tz_localize(None)
    reaction = session + (kind == 1)
    base = np.where(kind == 1, session, np.where(kind == 3, session - 2, session - 1))
    inside = reaction < length
    table = pd.DataFrame(
        {
            "event_id": np.arange(len(who)),
            "cik": who + FIRST_CIK,
            "accession": [f"A-{i:07d}" for i in rng.permutation(len(who))],
            "form": "8-k",
            "symbol": [f"S{i}" for i in who],
            "sid": pd.array(who + FIRST_SID, dtype="Int64"),
            "category": "common",
            "dropped": "",
            "exchange": np.where(who % 2 == 0, "NYSE", "NASDAQ"),
            "items": "2.02",
            "accepted": accepted.as_unit("ns"),
            "filed": day.astype("datetime64[s]"),
            "report": report.astype("datetime64[s]"),
        }
    )
    jumps = rng.normal(0, plan.jump, len(who)).clip(-0.4, 0.4)
    return (
        table[inside].reset_index(drop=True),
        base[inside],
        reaction[inside],
        (kind == 2)[inside],
        jumps[inside],
    )


def _plant(night: np.ndarray, day: np.ndarray, who: np.ndarray, entry: np.ndarray, plan: Plan) -> None:
    """Extra growth in equal steps from the open of the entry to the open of the exit."""
    step = (1 + plan.drift) ** (1 / (2 * plan.drift_sessions))
    length = night.shape[1]
    for k in range(plan.drift_sessions):
        for part, when in ((day, entry + k), (night, entry + k + 1)):
            inside = when < length
            np.multiply.at(part, (who[inside], when[inside]), step)


def _splits(rng: np.random.Generator, plan: Plan, length: int) -> np.ndarray:
    adj = np.ones((plan.stocks, length))
    for stock in rng.permutation(plan.stocks)[: plan.splits]:
        adj[stock, rng.integers(80, length) :] *= rng.choice([2.0, 1.5, 3.0, 0.5, 0.2])
    return adj


def _securities(n: int) -> pd.DataFrame:
    who = np.arange(n)
    stocks = pd.DataFrame(
        {
            "sid": who + FIRST_SID,
            "cik": who + FIRST_CIK,
            "symbol": [f"S{i}" for i in who],
            "category": "common",
            "exchange": np.where(who % 2 == 0, "NYSE", "NASDAQ"),
            "is_common": True,
        }
    )
    fund = {
        "sid": SPY_SID,
        "cik": 0,
        "symbol": "SPY",
        "category": "fund",
        "exchange": None,
        "is_common": False,
    }
    return pd.concat([pd.DataFrame([fund]), stocks], ignore_index=True)


def no_delistings() -> pd.DataFrame:
    return delist_table([])


def delist_table(rows: list[tuple]) -> pd.DataFrame:
    """Rows of sid, last trading day, reason, exchange."""
    out = pd.DataFrame(rows, columns=["sid", "last_day", "reason", "exchange"])
    return out.assign(
        sid=out["sid"].astype("int64"), last_day=pd.to_datetime(out["last_day"]).astype("datetime64[s]")
    )


def _yields(days: np.ndarray) -> pd.Series:
    index = pd.DatetimeIndex(np.r_[days[0] - 3 * ONE_DAY, days].astype("datetime64[s]"))
    return pd.Series(2.0 + 0.5 * np.sin(np.arange(len(index)) / 50), index=index)


def write_frozen(world: World, folder: Path) -> None:
    """The world in the layout of research/datasets/FROZEN_FORMAT.md, with factors, codes and dividends."""
    folder.mkdir(parents=True, exist_ok=True)
    bars = world.bars.assign(symbol=world.bars["symbol"].astype("str"))
    bars = bars.assign(hi=bars[["open", "close"]].max(axis=1), lo=bars[["open", "close"]].min(axis=1))
    bars = bars.assign(vol=(bars["dv"] / bars["close"]).round(), n=100, flags=0)
    bars = bars.sample(frac=1, random_state=3)  # the order of rows must not matter
    for year, part in bars.groupby(bars["d"].dt.year):
        part = part.assign(d=part["d"].dt.date).rename(columns=adapter.BARS)
        part.to_parquet(folder / adapter.BARS_FILE.format(year=year), index=False)
    eps = world.eps
    if "status" not in eps:
        read = eps["method"].astype("str").str.startswith("table:") & eps["eps"].notna()
        eps = eps.assign(status=np.where(read & eps["eps_year_ago"].notna(), "ok", "unreadable"))
    for table, names, file in (
        (world.events, adapter.EVENTS, adapter.EVENTS_FILE),
        (world.securities, adapter.SECURITIES, adapter.SECURITIES_FILE),
        (world.delist, adapter.DELIST, adapter.DELIST_FILE),
        (eps, adapter.EPS, adapter.EPS_FILE),
    ):
        table.rename(columns=names).to_parquet(folder / file, index=False)
    p4_spread_rows().rename(columns=adapter.SPREAD).to_csv(folder / adapter.SPREAD_FILE, index=False)
    write_yields(world.yields, folder / adapter.IRX_FILE)
    write_extras(extras(world), folder)
    write_sums(folder)


def write_sums(folder: Path) -> None:
    """checksums.txt of all other files in the folder."""
    files = sorted(p for p in folder.iterdir() if p.name != adapter.CHECKSUMS_FILE)
    lines = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}" for p in files]
    (folder / adapter.CHECKSUMS_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_yields(yields: pd.Series, path: Path) -> None:
    offset = -21600
    stamps = [int(d.timestamp()) + 7 * 3600 + 1200 - offset for d in yields.index]
    quote = {"close": [None if np.isnan(v) else float(v) for v in yields]}
    result = {"meta": {"gmtoffset": offset}, "timestamp": stamps, "indicators": {"quote": [quote]}}
    path.write_text(json.dumps({"chart": {"result": [result]}}), encoding="utf-8")


def extras(world: World, seed: int = 9) -> Extras:
    """Made-up factors (the market is the SPY of the world), industry codes and SPY dividends."""
    rng = np.random.default_rng(seed)
    spy = world.bars[world.bars["sid"] == SPY_SID].set_index("d")["close"]
    days = pd.DatetimeIndex(spy.index)
    market = spy.pct_change().fillna(0.0).to_numpy()
    small = rng.normal(0, 0.005, (2, len(days)))
    factors = pd.DataFrame({"market": market, "size": small[0], "momentum": small[1]}, index=days)
    ciks = world.securities.query("is_common")["cik"].to_numpy(np.int64)
    industry = pd.Series(rng.choice([0, 13, 28, 36, 73], len(ciks)), index=ciks)
    dividends = pd.Series(0.6, index=days[days.isin(days[60::63])])
    return Extras(factors, industry, dividends)


def write_extras(tables: Extras, folder: Path) -> None:
    """The same in the layout of the files that the checks read."""
    names = [folder / n for n in (adapter.FACTORS_FILE, adapter.COMPANIES_FILE, adapter.SPY_FILE)]
    tables.factors.rename(columns=adapter.FACTORS).assign(HML=0.0).rename_axis("d").to_parquet(names[0])
    code = tables.industry.map(lambda two: f"{two:02d}11" if two else "")
    pd.DataFrame({"cik": code.index, "name": "x", "sic": code.to_numpy()}).to_parquet(names[1])
    offset = -18000
    stamps = [int(d.timestamp()) + 9 * 3600 + 1800 - offset for d in tables.dividends.index]
    paid = {str(s): {"amount": float(v), "date": s} for s, v in zip(stamps, tables.dividends, strict=True)}
    result = {"meta": {"gmtoffset": offset}, "timestamp": [], "events": {"dividends": paid}}
    names[2].write_text(json.dumps({"chart": {"result": [result]}}), encoding="utf-8")
