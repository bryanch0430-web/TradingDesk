"""Referee's maker of made-up frozen folders, in the format of research/datasets/FROZEN_FORMAT.md.

    python make_folder.py OUT --seed 1 --stocks 400 [--season] [--growth] [--drift 0.01] [--cents]
                          [--float32] [--copies 2] [--end 2015-03-31]

Written from the format page and the plan text alone; it uses no code of program E or program F. Nothing in
it comes from a market. Every price path is a random walk. "Subject" events get one labelled piece of nasty
content each; `cases.csv` (written beside the folder, not inside) says which, and what the text of the plan
demands for it.
"""

import argparse
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import exchange_calendars as xc
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SPREAD = ROOT / "data/research/agents/G_referee/spread.csv"  # from research/datasets/pead_spread.py
MIN, HOUR = 60 * 10**9, 3600 * 10**9
BLOCK = 500
_CAL = xc.get_calendar("XNYS", start="2003-06-02", end="2020-12-31").schedule
ALL_DAYS = _CAL.index.to_numpy().astype("datetime64[D]")
ALL_OPEN = _CAL["open"].astype("datetime64[ns, UTC]").astype("int64").to_numpy()
ALL_CLOSE = _CAL["close"].astype("datetime64[ns, UTC]").astype("int64").to_numpy()
BARS = pa.schema(
    [("sid", pa.int32()), ("symbol", pa.string()), ("d", pa.date32())]
    + [(c, pa.float64()) for c in ("open_ok", "close_ok", "dv", "adj", "hi", "lo", "vol")]
)
LOSS = {"NYSE": 0.30, "AMEX": 0.30, "NASDAQ": 0.55, "": 0.55}


@dataclass(frozen=True)
class Plan:
    seed: int = 1
    stocks: int = 400
    season: bool = False  # filings of a quarter within a few sessions: slots run short
    growth: bool = False  # half of the stocks are listed later: first quarters have fewer than 200 events
    drift: float = 0.0  # planted gain over 20 sessions for large jumps with higher earnings
    cents: bool = False  # prices in whole cents
    float32: bool = False  # prices that went through 32 bits: 12.800000190734863
    copies: int = 2  # subject events per case and block
    end: str = "2015-03-31"  # last day of the folder: the period ends earlier, the folder does not
    eps_up: float = 0.6


# ---------------------------------------------------------------- subject cases
# Each function gets the arrays of the block (a), stock i, sessions b, R, e = R + 1, x = e + 20 and changes
# them. It returns what the text of the plan demands of the main rule: "no trade", or the session of the exit
# and the loss. None: the exit is the planned one.


def _missing(a, i, t):
    a.has[i, t] = False


def _split(when, factor):
    def change(a, i, b, r, e, x):
        a.adj[i, when(b, r, e, x) :] *= factor

    return change


def _case_no_bar_e(a, i, b, r, e, x):
    _missing(a, i, e)
    return "no trade"


def _case_no_open_e(a, i, b, r, e, x):
    a.no_open[i, e] = True
    return "no trade"


def _case_no_close_e(a, i, b, r, e, x):
    a.no_close[i, e] = True


def _case_no_bar_x(a, i, b, r, e, x):
    _missing(a, i, x)
    return x + 1, 0.0


def _case_no_open_x(a, i, b, r, e, x):
    a.no_open[i, x] = True
    return x + 1, 0.0


def _case_halt_over_x(a, i, b, r, e, x):
    a.has[i, x - 3 : x + 6] = False
    return x + 6, 0.0


def _case_halt_then_no_open(a, i, b, r, e, x):
    a.has[i, x - 1 : x + 3] = False
    a.no_open[i, x + 3] = True
    return x + 4, 0.0


def _case_halt_inside(a, i, b, r, e, x):
    a.has[i, e + 4 : e + 10] = False


def _case_no_closes_inside(a, i, b, r, e, x):
    a.no_close[i, e : e + 6] = True


def _case_split_in_halt(a, i, b, r, e, x):
    a.has[i, e + 4 : e + 10] = False
    a.adj[i, e + 7 :] *= 2.0


def _case_no_close_r(a, i, b, r, e, x):
    a.no_close[i, r] = True
    return "no trade"


def _case_no_close_b(a, i, b, r, e, x):
    a.no_close[i, b] = True
    return "no trade"


def _case_no_bar_r(a, i, b, r, e, x):
    _missing(a, i, r)
    return "no trade"


def _case_traded_55(a, i, b, r, e, x):
    a.has[i, b - 59 : b + 1] = True
    a.has[i, b - 40 : b - 35] = False


def _case_traded_54(a, i, b, r, e, x):
    a.has[i, b - 59 : b + 1] = True
    a.has[i, b - 40 : b - 34] = False
    return "no trade"


def _case_price_5(a, i, b, r, e, x):
    a.scale[i] = ("close", b, 5.0)


def _case_price_below_5(a, i, b, r, e, x):
    a.scale[i] = ("close", b, 4.9999)
    return "no trade"


def _case_volume_10m(a, i, b, r, e, x):
    a.dv[i, b - 59 : b + 1] = np.r_[np.full(29, 5e6), 10e6, 10e6, np.full(29, 5e7)]
    a.has[i, b - 59 : b + 1] = True


def _case_volume_below(a, i, b, r, e, x):
    a.dv[i, b - 59 : b + 1] = np.r_[np.full(29, 5e6), 9_999_999.98, 10e6, np.full(29, 5e7)]
    a.has[i, b - 59 : b + 1] = True
    return "no trade"


def _case_open_1280(a, i, b, r, e, x):
    a.scale[i] = ("open", e, 1280.0)


def _case_open_1280_01(a, i, b, r, e, x):
    a.scale[i] = ("open", e, 1280.01)
    return "no trade"


def _case_open_12_80(a, i, b, r, e, x):
    a.scale[i] = ("open", e, 12.80)


def _case_eps_level(a, i, b, r, e, x):
    a.eps.append((i, b, r, 0.5, 0.5, "table:diluted", "ok"))
    return "no trade"


def _case_eps_sentence(a, i, b, r, e, x):
    a.eps.append((i, b, r, 0.9, 0.5, "sentence", "unreadable"))
    return "no trade"


def _case_eps_net_income(a, i, b, r, e, x):
    a.eps.append((i, b, r, np.nan, np.nan, "net_income:table", "unreadable"))
    return "no trade"


def _case_eps_loss_smaller(a, i, b, r, e, x):
    a.eps.append((i, b, r, -0.10, -0.55, "table:basic and diluted", "ok"))


LOCAL = {
    "split 2:1 on R": _split(lambda b, r, e, x: r, 2.0),
    "reverse split 1:10 on R": _split(lambda b, r, e, x: r, 0.1),
    "value factor on R": _split(lambda b, r, e, x: r, 1.0731),
    "split 3:2 on e": _split(lambda b, r, e, x: e, 1.5),
    "split 3:1 while held": _split(lambda b, r, e, x: e + 9, 3.0),
    "reverse split 1:7 while held": _split(lambda b, r, e, x: e + 9, 1 / 7),
    "value factor while held": _split(lambda b, r, e, x: e + 5, 1.2489),
    "split 2:1 on the exit day": _split(lambda b, r, e, x: x, 2.0),
    "split in a halt": _case_split_in_halt,
    "no bar on e": _case_no_bar_e,
    "no open on e": _case_no_open_e,
    "no close on e": _case_no_close_e,
    "no bar on the exit day": _case_no_bar_x,
    "no open on the exit day": _case_no_open_x,
    "halt over the exit day": _case_halt_over_x,
    "halt over the exit day, then no open": _case_halt_then_no_open,
    "halt while held": _case_halt_inside,
    "no closes from e on": _case_no_closes_inside,
    "no close on R": _case_no_close_r,
    "no close on b": _case_no_close_b,
    "no bar on R": _case_no_bar_r,
    "traded on 55 of 60": _case_traded_55,
    "traded on 54 of 60": _case_traded_54,
    "close(b) = 5.00": _case_price_5,
    "close(b) = 4.9999": _case_price_below_5,
    "median volume 10,000,000": _case_volume_10m,
    "median volume below 10,000,000": _case_volume_below,
    "open(e) = 1280": _case_open_1280,
    "open(e) = 1280.01": _case_open_1280_01,
    "open(e) = 12.80": _case_open_12_80,
    "eps level": _case_eps_level,
    "eps from a sentence": _case_eps_sentence,
    "net income only": _case_eps_net_income,
    "smaller loss a share": _case_eps_loss_smaller,
}
# name: (last session with a bar, reason or None = no row, exchange, crash before the end)
ENDS = {
    "takeover while held": (lambda b, r, e, x: e + 7, "takeover", "NYSE", False),
    "bankruptcy while held, NYSE": (lambda b, r, e, x: e + 7, "bankruptcy", "NYSE", False),
    "cause while held, AMEX": (lambda b, r, e, x: e + 7, "cause", "AMEX", False),
    "unknown while held, Nasdaq": (lambda b, r, e, x: e + 7, "unknown", "NASDAQ", False),
    "unknown while held, NYSE": (lambda b, r, e, x: e + 7, "unknown", "NYSE", False),
    "bankruptcy after a crash, Nasdaq": (lambda b, r, e, x: e + 9, "bankruptcy", "NASDAQ", True),
    "last bar on b": (lambda b, r, e, x: b, "unknown", "NYSE", False),
    "last bar on R": (lambda b, r, e, x: r, "bankruptcy", "NASDAQ", False),
    "last bar on e": (lambda b, r, e, x: e, "cause", "NASDAQ", False),
    "last bar the day before the exit": (lambda b, r, e, x: x - 1, "unknown", "AMEX", False),
    "last bar on the exit day": (lambda b, r, e, x: x, "unknown", "NYSE", False),
    "stops without a row while held": (lambda b, r, e, x: e + 7, None, "NYSE", False),
    "stops without a row after a crash": (lambda b, r, e, x: e + 9, None, "NASDAQ", True),
}


class Block:
    """Arrays of one block of stocks, sessions of the folder as columns."""

    def __init__(self, plan: Plan, rng, first: int, k: int, market, t0: int, length: int, scale_q) -> None:
        self.plan, self.rng, self.k, self.t0, self.n = plan, rng, k, t0, length
        self.number = first
        self.beta = rng.uniform(0.5, 1.5, k)
        self.night = self.beta[:, None] * market[0] + rng.normal(0, 0.006, (k, length))
        self.day = self.beta[:, None] * market[1] + rng.normal(0, 0.014, (k, length))
        self.scale_q = scale_q
        self.adj = np.ones((k, length))
        self.has = rng.random((k, length)) > 0.0015
        self.no_open = rng.random((k, length)) < 0.001
        self.no_close = rng.random((k, length)) < 0.0004
        level = np.exp(rng.normal(np.log(60e6), 1.0, k))
        self.dv = level[:, None] * np.exp(rng.normal(0, 0.35, (k, length)))
        self.start_price = np.exp(rng.uniform(np.log(5), np.log(140), k))
        self.start_price[rng.random(k) < 0.01] = rng.uniform(900, 1400)
        self.eps: list[tuple] = []
        self.scale: dict[int, tuple] = {}
        self.first = np.zeros(k, np.int64)
        if plan.growth:
            late = np.flatnonzero(rng.random(k) < 0.5)
            self.first[late] = rng.integers(1, 1200, len(late))
        self.exchange = rng.choice(["NYSE", "AMEX", "NASDAQ"], k, p=[0.42, 0.06, 0.52]).astype(object)
        self.category = np.where(
            rng.random(k) < 0.05, rng.choice(["adr", "fund", "canadian", "partnership", "other"], k), "common"
        ).astype(object)
        self.exchange[rng.random(k) < 0.02] = ""


def dates_of(known, acc, filed, report):
    """b and R in session numbers of the whole calendar, from readings 2, 3 and 5."""
    ny = pd.DatetimeIndex(pd.to_datetime(acc, utc=True)).tz_convert("America/New_York")
    day = np.where(known, ny.tz_localize(None).to_numpy().astype("datetime64[D]"), filed)
    upto = np.searchsorted(ALL_DAYS, day, "right") - 1
    r = np.where(known, np.searchsorted(ALL_CLOSE, acc, "right"), upto + 1)
    b = np.where(known, np.searchsorted(ALL_CLOSE, acc, "left") - 1, upto)
    dist = upto - (np.searchsorted(ALL_DAYS, report, "right") - 1)
    dist = np.where(np.isnat(report), -9, np.maximum(dist, 0))
    b = np.where(dist == 1, np.searchsorted(ALL_DAYS, report, "left") - 1, b)
    return b, r, dist


def filings(a: Block, sess_last: int) -> pd.DataFrame:
    """Quarterly filings of every stock with every kind of acceptance time and report date."""
    rng, k, n = a.rng, a.k, a.n
    q0 = np.arange(3, n - 6, 63)
    phase = rng.integers(20, 27, k) if a.plan.season else rng.integers(2, 56, k)
    t = q0[None, :] + phase[:, None] + rng.integers(-4, 5, (k, len(q0)))
    i, q = np.nonzero((t < n - 4) & (t > 0))
    t = t[i, q]
    kinds = ["pre", "post", "in", "close", "second_before", "evening", "unknown", "holiday"]
    kind = rng.choice(kinds, len(t), p=[0.42, 0.36, 0.05, 0.02, 0.02, 0.06, 0.05, 0.02]).astype(object)
    # filed around the end and the start of the period: planned exit on the last session and one later, b on
    # 2005-01-03 and one earlier
    last = int(np.searchsorted(ALL_DAYS, np.datetime64("2014-12-31"))) - a.t0
    first = int(np.searchsorted(ALL_DAYS, np.datetime64("2005-01-03"))) - a.t0
    pinned = np.zeros(len(t), bool)
    for goal in (last - 21, last - 20, first + 1, first):
        near = np.flatnonzero((np.abs(t - goal) < 12) & ~pinned)
        pick = near[: min(3, len(near))]
        t[pick], kind[pick], pinned[pick] = goal, "pre", True
    s = t + a.t0
    acc = np.select(
        [kind == "pre", kind == "post", kind == "in", kind == "close", kind == "second_before"],
        [
            ALL_OPEN[s] - rng.integers(1, 200, len(t)) * MIN,
            ALL_CLOSE[s] + rng.integers(1, 5100, len(t)) * 10**9,
            ALL_OPEN[s] + (rng.random(len(t)) * (ALL_CLOSE[s] - ALL_OPEN[s]) * 0.98).astype(np.int64),
            ALL_CLOSE[s],
            ALL_CLOSE[s] - 10**9,
        ],
        ALL_CLOSE[s] + rng.integers(95, 280, len(t)) * MIN,
    )
    day = ALL_DAYS[s].copy()
    filed = day.copy()
    filed[kind == "evening"] = ALL_DAYS[s + 1][kind == "evening"]
    # accepted on a weekday without a session (Good Friday, other holidays)
    weekday = np.arange(ALL_DAYS[0], ALL_DAYS[-1], dtype="datetime64[D]")
    weekday = weekday[np.is_busday(weekday) & ~np.isin(weekday, ALL_DAYS)]
    for j in np.flatnonzero(kind == "holiday"):
        d = weekday[np.argmin(np.abs(weekday - day[j]))]
        if abs((d - day[j]).astype(int)) > 25:
            kind[j] = "evening"
            continue
        acc[j] = pd.Timestamp(f"{d} 10:15").tz_localize("America/New_York").value
        day[j] = filed[j] = d
    report = day.copy()
    word = rng.choice(5, len(t), p=[0.86, 0.09, 0.02, 0.02, 0.01])
    word[pinned] = 0
    report[word == 1] -= np.timedelta64(1, "D")  # one calendar day: over a weekend still one session
    report[word == 2] -= rng.integers(4, 9, int((word == 2).sum())).astype("timedelta64[D]")
    report[word == 3] += rng.integers(1, 5, int((word == 3).sum())).astype("timedelta64[D]")
    report[word == 4] = np.datetime64("NaT", "D")
    f = pd.DataFrame(
        {
            "i": i,
            "q": q,
            "kind": kind,
            "acc": acc,
            "filed": filed,
            "report": report,
            "form": "8-K",
            "drop": "",
        }
    )
    f["main"] = True
    pick = rng.random(len(f))
    f.loc[pick < 0.012, "drop"] = "no_sid"
    f.loc[(pick >= 0.012) & (pick < 0.018), "drop"] = "wrong_company"
    f.loc[(pick >= 0.018) & (pick < 0.024), "drop"] = "other_share_class"
    f = pd.concat([f, more_filings(f, rng)], ignore_index=True)
    f["known"] = (f.kind != "unknown").to_numpy()
    b, r, dist = dates_of(
        f.known.to_numpy(),
        f.acc.to_numpy(np.int64),
        f.filed.to_numpy().astype("datetime64[D]"),
        f.report.to_numpy().astype("datetime64[D]"),
    )
    f["b"], f["r"], f["dist"] = b - a.t0, r - a.t0, dist
    return f[(f.r < n) & (f.b >= 0)].reset_index(drop=True)


def more_filings(f: pd.DataFrame, rng) -> pd.DataFrame:
    """Amendments, second filings within, at and just beyond 45 calendar days, two filings of one second."""
    parts = []
    for share, form, days in (
        (0.02, "8-K/A", (1, 2, 7, 20, 44, 45, 46)),
        (0.02, "8-K", (0, 1, 3, 30, 40, 45, 46, 47)),
        (0.02, "8-K", (-45, -46, -44)),
    ):
        g = f[(rng.random(len(f)) < share) & (f.kind != "holiday")].copy()
        d = rng.choice(days, len(g))
        old = pd.to_datetime(g.filed)
        new = old + pd.to_timedelta(d, "D")
        ok = (new.dt.day_of_week < 5).to_numpy()
        moved = pd.to_datetime(new.dt.strftime("%Y-%m-%d") + " 07:45").dt.tz_localize("America/New_York")
        g["acc"] = np.where(
            d == 0, g.acc, moved.dt.tz_convert("UTC").astype("datetime64[ns, UTC]").astype("int64")
        )
        g["filed"], g["report"] = new.to_numpy(), np.where(d == 0, g.report, new.to_numpy())
        g["report"] = pd.to_datetime(g.report)
        g["form"], g["main"] = form, False
        g.loc[(d != 0) & (g.kind == "unknown"), "kind"] = "pre"
        g.loc[d != 0, "kind"] = "pre"
        parts.append(g[ok])
    return pd.concat(parts, ignore_index=True)


def make_block(plan: Plan, rng, first: int, k: int, market, t0: int, days, scale_q) -> dict:
    n = len(days)
    a = Block(plan, rng, first, k, market, t0, n, scale_q)
    f = filings(a, n)
    f["jump"] = rng.normal(0, 1, len(f)) * scale_q[np.minimum(f.r.to_numpy() // 63, len(scale_q) - 1)]
    f["up"] = rng.random(len(f)) < plan.eps_up
    cases, ends = [], {}
    a.exchange_end = a.exchange.copy()
    subjects = _choose(a, f, plan, rng, days)
    for name, rows in subjects.items():
        for j in rows:
            i, b, r = int(f.i[j]), int(f.b[j]), int(f.r[j])
            e, x = r + 1, r + 21
            f.loc[j, "jump"], f.loc[j, "up"] = rng.uniform(0.32, 0.45), True
            a.has[i, b - 59 : x + 10] = True  # nothing else may be missing around a subject event
            a.no_open[i, b : x + 10] = a.no_close[i, b : x + 10] = False
            if name in LOCAL:
                want = LOCAL[name](a, i, b, r, e, x)
            else:
                last_of, reason, exchange, crash = ENDS[name]
                stop = last_of(b, r, e, x)
                ends[i] = (stop, reason)
                a.exchange[i] = a.exchange_end[i] = exchange
                if crash:
                    a.day[i, stop - 2 : stop + 1] -= 1.45  # to about one per cent of the price
                loss = 0.0 if reason in (None, "takeover") else LOSS[exchange]
                if stop <= r:
                    want = "no trade"
                elif reason is None:
                    want = "period end"
                else:
                    want = (x, 0.0) if stop >= x else (stop + 1, loss)
            cases.append((name, j, i, b, r, want if want is not None else (x, 0.0)))
    return _finish(a, f, cases, ends, plan, rng, days)


def _choose(a: Block, f: pd.DataFrame, plan: Plan, rng, days) -> dict[str, list[int]]:
    """Subject events: plain first news of solid stocks, one ending or a few local cases to a stock."""
    lo = int(np.searchsorted(days, np.datetime64("2005-02-15")))
    hi = int(np.searchsorted(days, np.datetime64("2014-10-15")))
    f = f.sort_values(["i", "acc"], kind="stable")
    filed = pd.to_datetime(f.filed)
    near = (f.i == f.i.shift()) & ((filed - filed.shift()).dt.days <= 50)
    near |= (f.i == f.i.shift(-1)) & ((filed.shift(-1) - filed).dt.days <= 50)
    solid = (a.category == "common") & (a.exchange != "") & (np.median(a.dv, axis=1) > 25e6)
    solid &= (a.start_price > 15) & (a.start_price < 300)
    good = f.main & (f["drop"] == "") & f.kind.isin(["pre", "post", "in"]) & (f.dist == 0) & ~near
    good &= (f.b > lo) & (f.r < hi) & solid[f.i] & (f.b > a.first[f.i] + 70)
    # every subject event is far from the next one of the same stock
    rows = f.index[good].to_numpy().copy()
    rng.shuffle(rows)
    out: dict[str, list[int]] = {}
    names = [*ENDS, *LOCAL]
    ending: set[int] = set()
    count: dict[int, int] = {}
    want = [(name, c) for c in range(plan.copies) for name in names]
    pool = list(rows)
    for name, _ in want:
        for at, j in enumerate(pool):
            i = int(f.i[j])
            if (
                i in ending
                or (name in ENDS and i in count)
                or count.get(i, 0) >= (1 if name.startswith(("close(b)", "open(e)")) else 3)
            ):
                continue
            if i in a.scale or (name.startswith(("close(b)", "open(e)")) and i in count):
                continue
            if any(
                abs(int(f.r[j]) - int(f.r[o])) < 130 for rs in out.values() for o in rs if int(f.i[o]) == i
            ):
                continue
            if name in ENDS:
                ending.add(i)
            if name.startswith(("close(b)", "open(e)")):
                a.scale[i] = None
            count[i] = count.get(i, 0) + 1
            out.setdefault(name, []).append(int(j))
            pool.pop(at)
            break
    return out


def _finish(a: Block, f: pd.DataFrame, cases, ends, plan, rng, days) -> dict:
    """Prices, series ends, renames, twins, second classes; tables of the block."""
    k, n = a.k, a.n
    i, r, jump = f.i.to_numpy(), f.r.to_numpy(), f.jump.to_numpy()
    main = f.main.to_numpy() | (rng.random(len(f)) < 0.3)
    inside = (f.kind == "in").to_numpy()
    np.add.at(a.night, (i[main & ~inside], r[main & ~inside]), jump[main & ~inside])
    np.add.at(a.day, (i[main & inside], r[main & inside]), jump[main & inside])
    if plan.drift:
        for j in np.flatnonzero(main & (jump > 0.05) & f.up.to_numpy()):
            a.day[i[j], r[j] + 1 : r[j] + 21] += plan.drift / 20
    subject = {c[2] for c in cases}
    # random splits and value factors
    for s in np.flatnonzero(rng.random(k) < 0.3):
        for _ in range(rng.integers(1, 3)):
            t = int(rng.integers(40, n - 1))
            if s in subject and any(c[2] == s and c[3] - 1 <= t <= c[4] + 23 for c in cases):
                continue  # a subject event shows one thing only
            a.adj[s, t:] *= rng.choice([2.0, 3.0, 1.5, 1.25, 0.1, 0.05, 1.0417, 1.3127])
    log = np.log(a.start_price)[:, None] + np.cumsum(a.night + a.day, axis=1)
    log -= np.maximum(log.max(axis=1) - np.log(2500), 0)[:, None]
    for s, at in a.scale.items():  # the whole path is moved, so that one price has the wanted value
        if at is not None:
            now = log[s, at[1]] - (a.day[s, at[1]] if at[0] == "open" else 0)
            log[s] += np.log(at[2] * a.adj[s, at[1]]) - now
    digits = 2 if plan.cents else 4
    close = np.round(np.exp(log) / a.adj, digits)
    open_ = np.round(np.exp(log - a.day) / a.adj, digits)
    close, open_ = np.maximum(close, 10.0**-digits), np.maximum(open_, 10.0**-digits)
    for s, at in a.scale.items():
        if at is not None:
            (open_ if at[0] == "open" else close)[s, at[1]] = at[2]
    # ends of ordinary stocks
    reasons = ["takeover", "bankruptcy", "cause", "unknown", None]
    for s in range(k):
        if s not in subject and s not in ends and rng.random() < 0.16:
            ends[s] = (int(rng.integers(90, n - 1)), rng.choice(reasons, p=[0.45, 0.2, 0.1, 0.15, 0.1]))
    a.has &= np.arange(n)[None, :] >= a.first[:, None]
    for s, (stop, _) in ends.items():
        a.has[s, stop + 1 :] = False
    alive = [s for s in range(k) if s not in ends]
    a.has[alive, -1] = True  # nobody else stops before the end of the folder
    series = [  # sid, cik, letters, category, exchange, row, first and last session
        [
            a.number + s,
            5_000_000 - (a.number + s),
            f"S{a.number + s}",
            a.category[s],
            a.exchange[s],
            s,
            0,
            n - 1,
        ]
        for s in range(k)
    ]
    delist = []
    for s, (stop, reason) in ends.items():
        bars = np.flatnonzero(a.has[s, : stop + 1])
        if len(bars) and reason is not None:
            delist.append((a.number + s, days[bars[-1]], reason, a.exchange_end[s] if a.exchange[s] else ""))
    ev = f.assign(sid=a.number + f.i, cik=5_000_000 - (a.number + f.i), row=f.index)
    spare = a.number + 1_000_000
    extra_ev, free = (
        [],
        [s for s in alive if s not in subject and a.category[s] == "common" and a.exchange[s]],
    )
    rng.shuffle(free)
    share = max(2, k // 60)
    # a rename: the series goes on under another sid, company the same (reading 22)
    for s in free[:share]:
        cut = int(rng.integers(max(200, a.first[s] + 50), n - 200))
        cut = int(np.flatnonzero(a.has[s, : cut + 1])[-1])
        series[s][7] = cut
        delist.append((a.number + s, days[cut], "takeover", a.exchange[s]))
        series.append(
            [spare + s, series[s][1], f"R{a.number + s}", "common", a.exchange[s], s, cut + 1, n - 1]
        )
        ev.loc[(ev.i == s) & (ev.b > cut), "sid"] = spare + s
    # stops without a row, and the company goes on under another sid: one position for each company
    for s in free[share : share + max(1, share // 2)]:
        cut = int(rng.integers(max(300, a.first[s] + 50), n - 300))
        mine = ev[
            (ev.i == s) & (ev.r + 5 < n) & (ev.r > max(300, a.first[s] + 100)) & (ev.r < n - 400) & ev.main
        ]
        if len(mine):
            cut = int(mine.r.iloc[0]) + 6
            ev.loc[mine.index[0], "up"] = True
        series[s][7] = cut
        series.append(
            [spare + s, series[s][1], f"Q{a.number + s}", "common", a.exchange[s], s, cut + 1, n - 1]
        )
        ev.loc[(ev.i == s) & (ev.b > cut), "sid"] = spare + s
    # second share class: same company, less volume, both in the basket
    for s in free[2 * share : 3 * share]:
        a.has = np.vstack([a.has, a.has[s]])
        for name in ("no_open", "no_close", "adj"):
            setattr(a, name, np.vstack([getattr(a, name), getattr(a, name)[s]]))
        a.dv = np.vstack([a.dv, a.dv[s] * 0.6])
        open_, close = (
            np.vstack([open_, open_[s] * 0.97]).round(4),
            np.vstack([close, close[s] * 0.97]).round(4),
        )
        series.append(
            [spare + s, series[s][1], f"S{a.number + s}.B", "common", a.exchange[s], len(a.has) - 1, 0, n - 1]
        )
        ev.loc[(ev.i == s) & (rng.random(len(ev)) < 0.15), ["drop", "sid"]] = ["other_share_class", spare + s]
    # twins: another company with the same prices and the same filings: equal announcement returns
    for s in free[3 * share : 5 * share]:
        series.append(
            [spare + s, 9_000_000 + a.number + s, f"T{a.number + s}", "common", a.exchange[s], s, 0, n - 1]
        )
        extra_ev.append(ev[ev.i == s].assign(sid=spare + s, cik=9_000_000 + a.number + s))
    ev = pd.concat([ev, *extra_ev], ignore_index=True)
    if plan.float32:
        open_, close = open_.astype(np.float32).astype(float), close.astype(np.float32).astype(float)
    open_ = np.where(a.no_open, np.nan, open_)
    close = np.where(a.no_close, np.nan, close)
    return {
        "a": a,
        "open": open_,
        "close": close,
        "series": series,
        "delist": delist,
        "ev": ev,
        "cases": cases,
    }


def bar_table(part: dict, days, year_of, y: int) -> pa.Table:
    a, cols = part["a"], np.flatnonzero(year_of == y)
    out = []
    for sid, _, letters, _, _, row, lo, hi in part["series"]:
        t = cols[(cols >= lo) & (cols <= hi)]
        t = t[a.has[row, t]]
        if len(t):
            o, c = part["open"][row, t], part["close"][row, t]
            out.append(
                (
                    np.full(len(t), sid),
                    np.full(len(t), letters, object),
                    days[t],
                    o,
                    c,
                    a.dv[row, t],
                    a.adj[row, t],
                )
            )
    joined = [np.concatenate(v) for v in zip(*out, strict=True)]
    return as_bars(*joined)


def as_bars(sid, symbol, d, o, c, dv, adj) -> pa.Table:
    cols = {
        "sid": sid.astype(np.int32),
        "symbol": symbol,
        "d": d.astype("datetime64[D]"),
        "open_ok": o,
        "close_ok": c,
        "dv": dv,
        "adj": adj,
        "hi": np.fmax(o, c),
        "lo": np.fmin(o, c),
        "vol": dv / 20.0,
    }
    return pa.table([pa.array(cols[f.name], f.type, from_pandas=True) for f in BARS], schema=BARS)


def write(out: Path, plan: Plan, cases_file: Path | None = None) -> pd.DataFrame:
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(plan.seed)
    t0 = int(np.searchsorted(ALL_DAYS, np.datetime64("2004-01-01")))
    t1 = int(np.searchsorted(ALL_DAYS, np.datetime64(plan.end), "right"))
    days = ALL_DAYS[t0:t1]
    n, year_of = len(days), days.astype("datetime64[Y]").astype(int) + 1970
    market = (rng.normal(0.0001, 0.004, n), rng.normal(0.0002, 0.008, n))
    scale_q = rng.uniform(0.03, 0.10, n // 63 + 2)  # in some quarters many beat the threshold, in others few
    spy_c = np.round(110 * np.exp(np.cumsum(market[0] + market[1])), 4)
    spy_o = np.round(110 * np.exp(np.cumsum(market[0] + market[1]) - market[1]), 4)
    years = sorted(set(year_of))
    files = {y: pq.ParquetWriter(out / f"bars_{y}.parquet", BARS) for y in years}
    tables: dict[str, list] = {"ev": [], "sec": [], "delist": [], "cases": []}
    for lo in range(0, plan.stocks, BLOCK):
        k = min(BLOCK, plan.stocks - lo)
        part = make_block(plan, rng, 2000 + lo, k, market, t0, days, scale_q)
        for y in years:
            files[y].write_table(bar_table(part, days, year_of, y))
        collect(tables, part, spy_c, days, rng)
    for y in years:  # SPY last, so that the order of the rows means nothing
        t = np.flatnonzero(year_of == y)
        files[y].write_table(
            as_bars(
                np.full(len(t), 1777),
                np.full(len(t), "SPY", object),
                days[t],
                spy_o[t],
                spy_c[t],
                np.full(len(t), 2e10),
                np.ones(len(t)),
            )
        )
        files[y].close()
    side_tables(out, plan, rng, tables, days, market)
    write_sums(out)
    cases = pd.concat(tables["cases"], ignore_index=True)
    cases.to_csv(cases_file or out.with_name(out.name + "_cases.csv"), index=False)
    return cases


def collect(tables: dict, part: dict, spy_c, days, rng) -> None:
    """Events, earnings rows and labelled cases of one block."""
    a, ev = part["a"], part["ev"]
    row = ev.i.to_numpy()
    b, r = ev.b.to_numpy(), ev.r.to_numpy()
    c = np.where(a.has[: a.k], part["close"][: a.k], np.nan) * a.adj[: a.k]
    ev["ear"] = c[row, r] / c[row, b] - spy_c[r] / spy_c[b]
    acc = np.array(
        [f"{v:010d}" for v in rng.permutation(len(ev)) + 1_000_000 * (1 + len(tables["ev"]))], object
    )
    yy = pd.to_datetime(ev.filed).dt.strftime("%y").to_numpy()
    ev["accession"] = [
        f"{x[:10]}-{y}-{z:06d}" for x, y, z in zip(acc, yy, rng.integers(0, 999_999, len(ev)), strict=True)
    ]
    now = np.round(rng.normal(0.5, 0.4, len(ev)), 2)
    step = np.round(rng.integers(1, 40, len(ev)) / 100, 2)
    ev["eps"], ev["eps_year_ago"] = now, np.round(np.where(ev.up.astype(bool), now - step, now + step), 2)
    word = rng.random(len(ev))
    ev["method"] = np.where(
        word < 0.08, "sentence", np.where(word < 0.12, "net_income:table", "table:diluted")
    )
    ev["status"] = np.where(word < 0.12, "unreadable", "ok")
    ev.loc[(word >= 0.08) & (word < 0.12), ["eps", "eps_year_ago"]] = np.nan
    ev.loc[word < 0.02, "method"] = None
    label = {}
    by_row = {
        int(v): j
        for j, v in zip(ev.index, ev["row"], strict=True)
        if v == v and ev.sid[j] == a.number + ev.i[j]
    }
    for name, j, _, _, _, want in part["cases"]:
        if j not in by_row:
            continue
        at = by_row[j]
        ev.loc[at, ["method", "status"]] = ["table:diluted", "ok"]
        ev.loc[at, ["eps", "eps_year_ago"]] = [1.25, 1.00]
        label[at] = (name, want)
    for i, bb, rr, now_, ago, method, status in a.eps:
        at = ev.index[(ev.i == i) & (ev.b == bb) & (ev.r == rr) & (ev.sid == a.number + i)][0]
        ev.loc[at, ["eps", "eps_year_ago", "method", "status"]] = [now_, ago, method, status]
    ev["category"], ev["exchange"] = a.category[row], a.exchange[row]
    names = {s[0]: s[2] for s in part["series"]}
    ev["symbol"] = ev.sid.map(names).fillna("")
    gone = (ev["drop"] == "no_sid").to_numpy()
    ev["sid"] = ev.sid.astype("Int32")
    ev.loc[gone, "sid"] = pd.NA
    ev.loc[gone, ["symbol", "category", "exchange"]] = ""
    # releases were fetched for large announcement returns and for a few others
    ev["fetched"] = (ev.ear.fillna(0) > 0) | (rng.random(len(ev)) < 0.1) | ev.index.isin(list(label))
    tables["ev"].append(ev)
    rows = [
        (name, ev.accession[at], int(ev.sid[at]), days[ev.b[at]], days[ev.r[at]], *_wanted(want, days))
        for at, (name, want) in label.items()
    ]
    tables["cases"].append(
        pd.DataFrame(rows, columns=["case", "accession", "sid", "b", "R", "want", "exit", "loss"])
    )
    tables["sec"].append(
        pd.DataFrame(
            [s[:5] for s in part["series"]], columns=["sid", "cik", "symbol", "category", "exchange"]
        )
    )
    tables["delist"].append(pd.DataFrame(part["delist"], columns=["sid", "last_day", "reason", "exchange"]))


def _wanted(want, days) -> tuple:
    if isinstance(want, str):
        return want, None, None
    return "trade", days[want[0]], want[1]


def side_tables(out: Path, plan: Plan, rng, tables: dict, days, market) -> None:
    ev = pd.concat(tables["ev"], ignore_index=True)
    ev = ev.sample(frac=1, random_state=plan.seed).reset_index(drop=True)
    ny = pd.to_datetime(ev.acc, utc=True).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
    day = np.where(ev.known, ny, pd.to_datetime(ev.filed).dt.strftime("%Y-%m-%d"))
    pd.DataFrame(
        {
            "event_id": np.arange(len(ev)),
            "cik": ev.cik.astype("int64"),
            "accession": ev.accession,
            "form": ev.form,
            "symbol": ev.symbol,
            "sid": ev.sid,
            "category": ev.category,
            "exchange": ev.exchange,
            "acceptance": pd.to_datetime(ev.acc, utc=True).where(ev.known.astype(bool)),
            "filing_date": pd.to_datetime(ev.filed),
            "report_date": pd.to_datetime(ev.report),
            "items": np.where(
                day < "2004-08-23", "12", rng.choice(["2.02", "2.02,9.01", "2.02,7.01,9.01"], len(ev))
            ),
            "drop_reason": ev["drop"],
        }
    ).to_parquet(out / "events.parquet", index=False)
    eps = ev[ev.fetched][["accession", "eps", "eps_year_ago", "method", "status"]].copy()
    eps["net_income"], eps["net_income_year_ago"], eps["confidence"] = (
        eps.eps * 1e7,
        eps.eps_year_ago * 1e7,
        1.0,
    )
    names = [
        "accession",
        "eps",
        "eps_year_ago",
        "net_income",
        "net_income_year_ago",
        "method",
        "confidence",
        "status",
    ]
    eps[names].to_parquet(out / "eps.parquet", index=False)
    sec = pd.concat(tables["sec"], ignore_index=True)
    spy = pd.DataFrame([(1777, 884_394, "SPY", "fund", "AMEX")], columns=sec.columns)
    sec = pd.concat([sec, spy], ignore_index=True).sample(frac=1, random_state=plan.seed)
    sec = sec.astype({"sid": "int32", "cik": "Int64"})
    sec.assign(is_common=sec.category == "common").to_parquet(out / "securities.parquet", index=False)
    end = pd.concat(tables["delist"], ignore_index=True).astype({"sid": "int32"})
    end["last_day"] = pd.to_datetime(end.last_day)
    end.to_parquet(out / "delist.parquet", index=False)
    ciks = np.unique(ev.cik)
    sic = rng.choice([2834, 7372, 6022, 3674, 1311, 100], len(ciks)).astype(object)
    sic[rng.random(len(ciks)) < 0.05] = None
    pd.DataFrame({"cik": ciks, "sic": pd.array(sic, "Int64")}).to_parquet(
        out / "companies.parquet", index=False
    )
    (out / "spread.csv").write_bytes(SPREAD.read_bytes())
    macro(out, rng, days, market)


def macro(out: Path, rng, days, market) -> None:
    sec = ALL_DAYS.astype("datetime64[s]").astype(np.int64) + 13 * 3600 + 1200
    level = np.round((2 + np.cumsum(rng.normal(0, 0.03, len(sec)))).clip(0.01, 6), 3).tolist()
    for j in rng.integers(5, len(level) - 1, 12):
        level[j] = None  # days without a quote
    # one quote before 2003-06-02: program F stops without it, see REPORT.md
    _yahoo(out / "irx.json", "^IRX", [int(sec[0]) - 3 * 86_400, *sec.tolist()], [2.0, *level], -21600, {})
    ex = (
        ALL_DAYS[np.arange(60, len(ALL_DAYS), 63)].astype("datetime64[s]").astype(np.int64) + 14 * 3600 + 1800
    )
    paid = {str(v): {"amount": 0.55, "date": int(v)} for v in ex}
    _yahoo(out / "spy.json", "SPY", sec.tolist(), [100.0] * len(sec), -18000, {"dividends": paid})
    f = pd.DataFrame(rng.normal(0, 0.005, (len(ALL_DAYS), 7)), index=pd.DatetimeIndex(ALL_DAYS, name="d"))
    f.columns = ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "Mom", "RF"]
    f["RF"] = 0.00008
    f.loc[pd.DatetimeIndex(days), "Mkt-RF"] = market[0] + market[1]
    f.to_parquet(out / "factors.parquet")


def _yahoo(path: Path, name: str, times: list, close: list, offset: int, events: dict) -> None:
    body = {
        "meta": {"symbol": name, "gmtoffset": offset},
        "timestamp": times,
        "events": events,
        "indicators": {"quote": [{"close": close}]},
    }
    path.write_text(json.dumps({"chart": {"result": [body], "error": None}}), encoding="utf-8")


def write_sums(out: Path) -> None:
    """checksums.txt: SHA-256, two spaces, file name. MADE_UP is the mark that program F asks for."""
    (out / "MADE_UP").write_text("made-up data\n", encoding="utf-8")
    skip = {"MADE_UP", "checksums.txt"}
    files = sorted(p for p in out.iterdir() if p.name not in skip)
    text = "".join(f"{hashlib.file_digest(p.open('rb'), 'sha256').hexdigest()}  {p.name}\n" for p in files)
    (out / "checksums.txt").write_bytes(text.encode())


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("out", type=Path)
    for name, value in Plan().__dict__.items():
        if isinstance(value, bool):
            p.add_argument(f"--{name}", action="store_true")
        else:
            p.add_argument(f"--{name}", type=type(value), default=value)
    o = vars(p.parse_args())
    out = o.pop("out")
    cases = write(out, Plan(**o))
    print(f"{out}: {len(cases)} labelled events")


if __name__ == "__main__":
    main()
