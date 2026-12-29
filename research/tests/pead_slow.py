"""A second, slow program for H1 and its neighbours, written from sections 3 to 5 and the readings of 12a.

It shares no code with research/experiments/pead: plain dictionaries, real share counts and real prices
instead of split-free arrays, one loop per trade and day. Only the calendar package is the same. For tests.
"""

import bisect
import datetime as dt
import math
from collections import defaultdict
from dataclasses import dataclass, field
from statistics import median
from zoneinfo import ZoneInfo

import exchange_calendars
import numpy as np
import pandas as pd

NY, UTC = ZoneInfo("America/New_York"), dt.UTC
LEFT = {"NYSE": 0.70, "AMEX": 0.70}  # everywhere else 0.45


@dataclass
class Rule:
    hold: int = 20
    percentile: float = 0.90
    at_close: bool = False
    slots: int = 100
    min_pool: int = 200
    delay: int = 0


@dataclass
class Answer:
    pool: set[str] = field(default_factory=set)
    signals: set[str] = field(default_factory=set)
    trades: dict[str, dict] = field(default_factory=dict)
    days: dict[dt.date, dict[str, float]] = field(default_factory=dict)


class Slow:
    def __init__(self, world, half_spread) -> None:
        """`half_spread(price, day, dollar_volume, fill)` in basis points."""
        self.half_spread = half_spread
        self.limit, self.first_base = (
            pd.Timestamp(str(d)).date() for d in (world.period.limit, world.period.first_base)
        )
        start = str(world.period.load_from)
        cal = exchange_calendars.get_calendar("XNYS", start=start, end=str(self.limit + dt.timedelta(400)))
        self.days = [d.date() for d in cal.sessions]
        self.closes = [c.to_pydatetime() for c in cal.closes]
        self.last = bisect.bisect_right(self.days, self.limit) - 1
        self.bar: dict[int, dict[dt.date, tuple]] = defaultdict(dict)
        for r in world.bars.itertuples():
            price = [None if math.isnan(v) else round(v * 10_000) for v in (r.open, r.close)]
            self.bar[r.sid][r.d.date()] = (*price, r.dv, r.adj)
        self.spy = world.bars[world.bars["symbol"] == "SPY"]["sid"].iloc[0]
        self.home = {r.sid: r.exchange for r in world.securities.itertuples()}
        self.common = [
            r.sid for r in world.securities.itertuples() if r.is_common and isinstance(r.exchange, str)
        ]
        self.gone = {}  # sid -> (session at whose open the end is booked, part of the last price paid)
        for r in world.delist.itertuples():
            place = r.exchange if isinstance(r.exchange, str) else self.home.get(r.sid)
            left = 1.0 if r.reason == "takeover" else LEFT.get(place, 0.45)
            self.gone[r.sid] = (self.days.index(r.last_day.date()) + 1, left)
        eps = world.eps[world.eps["method"].astype(str).str.startswith("table:")]
        self.eps = {r.accession: (r.eps, r.eps_year_ago) for r in eps.itertuples()}
        self.events = [self._event(r) for r in world.events.itertuples()]
        self.bills = sorted((d.date(), v) for d, v in world.yields.dropna().items())
        self.basket_cache: dict[int, dict[dt.date, tuple[float, float]]] = {}

    def _event(self, r) -> dict:
        """b, R and the distance of readings 2, 3 and 5."""
        filed = r.filed.date()
        report = None if pd.isna(r.report) else r.report.date()
        if pd.isna(r.accepted):
            moment = dt.datetime.combine(filed, dt.time(23, 59, 59), NY)
        else:
            moment = r.accepted.to_pydatetime().replace(tzinfo=UTC)
        day = moment.astimezone(NY).date()
        react = next(i for i, close in enumerate(self.closes) if close > moment)
        base = react - 1
        while base >= 0 and not self.closes[base] < moment:
            base -= 1
        late = None if report is None else sum(report < s <= day for s in self.days)
        if late == 1:
            base = max((i for i, s in enumerate(self.days) if s < report), default=-1)
        fit = r.form == "8-k" and r.category == "common" and isinstance(r.exchange, str) and r.dropped == ""
        fit = fit and day >= dt.date(2004, 8, 23) and not pd.isna(r.sid)
        return {
            "id": r.accession, "cik": r.cik, "sid": None if pd.isna(r.sid) else int(r.sid), "moment": moment,
            "day": day, "b": base, "R": react, "fit": fit and late is not None and late <= 1,
        }  # fmt: skip

    def close(self, sid: int, t: int) -> tuple[int, float] | None:
        """Real closing price in hundredths of a cent and split factor."""
        row = self.bar[sid].get(self.days[t])
        return None if row is None or row[1] is None else (row[1], row[3])

    def rule_passed(self, sid: int, t: int) -> float | None:
        """Median dollar volume if price and volume rule hold at the close of session t."""
        last = self.close(sid, t)
        if t < 0 or last is None or last[0] < 50_000:
            return None
        rows = [self.bar[sid].get(self.days[k]) if k >= 0 else None for k in range(t - 59, t + 1)]
        volume = median(0.0 if row is None else row[2] for row in rows)
        good = volume >= 10_000_000 and sum(row is not None for row in rows) >= 55
        return volume if good else None

    def gain(self, sid: int, a: int, b: int) -> float:
        one, two = self.close(sid, a), self.close(sid, b)
        return two[0] * two[1] / (one[0] * one[1]) - 1

    def signals(self, rule: Rule, out: Answer) -> list[dict]:
        by_company = defaultdict(list)
        for ev in self.events:
            by_company[ev["cik"]].append(ev)
        pool = []
        for ev in self.events:
            before = [
                o for o in by_company[ev["cik"]]
                if (o["moment"], o["id"]) < (ev["moment"], ev["id"]) and (ev["day"] - o["day"]).days <= 45
            ]  # fmt: skip
            if not ev["fit"] or before or ev["b"] < 0 or ev["R"] > self.last or ev["sid"] not in self.bar:
                continue
            volume = self.rule_passed(ev["sid"], ev["b"])
            if volume is None or self.close(ev["sid"], ev["R"]) is None:
                continue
            ear = self.gain(ev["sid"], ev["b"], ev["R"]) - self.gain(self.spy, ev["b"], ev["R"])
            pool.append(ev | {"ear": ear, "volume": volume})
        out.pool = {ev["id"] for ev in pool}

        def quarter(ev: dict) -> int:
            day = self.days[ev["R"]]
            return day.year * 4 + (day.month - 1) // 3

        ears = defaultdict(list)
        for ev in pool:
            ears[quarter(ev)].append(ev["ear"])
        found = []
        for ev in pool:
            old = sorted(ears[quarter(ev) - 1])
            if len(old) < rule.min_pool or self.days[ev["b"]] < self.first_base:
                continue
            place = rule.percentile * (len(old) - 1)
            low = int(place)
            limit = old[low] + (place - low) * (old[min(low + 1, len(old) - 1)] - old[low])
            now, year_ago = self.eps.get(ev["id"], (math.nan, math.nan))
            if ev["ear"] > limit and ev["ear"] > 0 and now > year_ago:
                found.append(ev)
        out.signals = {ev["id"] for ev in found}
        return found

    def exit_of(self, sid: int, planned: int, column: int) -> tuple[int, str]:
        for t in range(planned, self.last + 1):
            if sid in self.gone and t >= self.gone[sid][0]:
                return self.gone[sid][0], "gone"
            row = self.bar[sid].get(self.days[t])
            if row is not None and row[column] is not None:
                return t, "sold"
        return self.last, "period"

    def order(self, sale: bool, shares: float, price: float, t: int, volume: float, at_close: bool) -> float:
        """Reading 17, in the words of the plan."""
        value = shares * price
        commission = min(max(0.005 * shares, 1.00), 0.01 * value)
        fees = 0.000003 * shares
        if sale:
            fees += 20.60 * value / 1_000_000 + min(0.000195 * shares, 9.79)
        bps = self.half_spread(price, self.days[t], volume, "auction" if at_close else "open")
        return commission + fees + bps / 10_000 * value

    def run(self, rule: Rule) -> Answer:
        out, capital = Answer(), rule.slots * 1280
        column = 1 if rule.at_close else 0
        wishes = []
        for ev in self.signals(rule, out):
            e = ev["R"] + 1 + rule.delay
            if e + rule.hold > self.last:
                continue
            row = self.bar[ev["sid"]].get(self.days[e])
            if row is None or row[column] is None or row[column] > 12_800_000:
                continue
            x, how = self.exit_of(ev["sid"], e + rule.hold, column)
            wishes.append(ev | {"e": e, "x": x, "how": how, "ticks": row[column], "factor": row[3]})
        held: list[dict] = []
        for t in range(self.last + 1):
            held = [w for w in held if w["x"] > t]
            today = sorted((w for w in wishes if w["e"] == t), key=lambda w: (-w["ear"], w["id"]))
            for w in today:
                if len(held) < rule.slots and all(h["cik"] != w["cik"] for h in held):
                    held.append(w)
                    out.trades[w["id"]] = w
        table = defaultdict(lambda: defaultdict(float))
        for w in out.trades.values():
            self.follow(w, rule, table)
        first = min(w["e"] for w in out.trades.values())
        final = max(w["x"] for w in out.trades.values())
        for t in range(first, final + 1):
            row = {k: table[t][k] / capital for k in ("y", "E", "X_spy", "X_ew")}
            row["rf"] = [v for d, v in self.bills if d < self.days[t]][-1] / 100 / 252
            out.days[self.days[t]] = row
        return out

    def follow(self, w: dict, rule: Rule, table: dict) -> None:
        """One position from day to day: real shares, real prices."""
        sid, shares, price = w["sid"], 12_800_000 // w["ticks"], w["ticks"] / 10_000
        paid = shares * price
        costs = self.order(False, shares, price, w["e"], w["volume"], rule.at_close)
        value, count, factor = paid, float(shares), w["factor"]
        table[w["e"]]["y"] -= costs
        for t in range(w["e"], w["x"] + 1):
            row = self.bar[sid].get(self.days[t])
            if row is not None:
                count, factor = count * row[3] / factor, row[3]
            before, final, entry = value, t == w["x"], t == w["e"]
            spy, ew = self.spy_parts(t), self.ew_parts(t)
            hours = "all"
            if not entry:
                table[t]["E"] += before
            if final:
                part = self.gone[sid][1] if w["how"] == "gone" else 1.0
                if w["how"] == "sold":
                    got = row[1 if rule.at_close else 0] / 10_000
                    hours = "all" if rule.at_close else "night"
                else:
                    if w["how"] == "period" and row is not None and row[1] is not None:
                        value = count * row[1] / 10_000
                    got = value / count * part
                    hours = "all" if w["how"] == "period" else "night"
                money = count * got
                fee = self.order(True, count, got, t, w["volume"], rule.at_close)
                table[t]["y"] += money - before - fee
                costs += fee
                w |= {"net": money - paid - costs, "shares": shares}
            else:
                if entry and rule.at_close:
                    hours = "none"
                elif entry:
                    hours = "day"
                if not (entry and rule.at_close) and row is not None and row[1] is not None:
                    value = count * row[1] / 10_000
                table[t]["y"] += value - before
            for name, (night, day) in (("X_spy", spy), ("X_ew", ew)):
                rate = {"all": (1 + night) * (1 + day) - 1, "night": night, "day": day, "none": 0.0}[hours]
                table[t][name] += before * rate

    def spy_parts(self, t: int) -> tuple[float, float]:
        opening, closing = self.bar[self.spy][self.days[t]][:2]
        return opening / self.bar[self.spy][self.days[t - 1]][1] - 1, closing / opening - 1

    def ew_parts(self, t: int) -> tuple[float, float]:
        """Night and day of the basket bought at the last close of the month before."""
        start = t - 1
        while self.days[start].month == self.days[start + 1].month:
            start -= 1
        if start not in self.basket_cache:
            self.basket_cache[start] = self.basket(start)
        return self.basket_cache[start][self.days[t]]

    def basket(self, start: int) -> dict[dt.date, tuple[float, float]]:
        purse = {}  # sid -> dollars per split-free share at the last price, units
        for sid in self.common:
            if self.rule_passed(sid, start) is not None:
                ticks, factor = self.close(sid, start)
                purse[sid] = [1.0, ticks * factor]
        out, before, t = {}, float(len(purse)), start + 1
        while t <= self.last and self.days[t].month == self.days[start + 1].month:
            opened = closed = 0.0
            for sid, slot in purse.items():
                if sid in self.gone and t == self.gone[sid][0]:
                    slot[0] *= self.gone[sid][1]
                row = self.bar[sid].get(self.days[t])
                at_open = slot[0]
                if row is not None and row[0] is not None:
                    at_open = slot[0] * row[0] * row[3] / slot[1]
                if row is not None and row[1] is not None:
                    slot[:] = [slot[0] * row[1] * row[3] / slot[1], row[1] * row[3]]
                opened, closed = opened + at_open, closed + slot[0]
            out[self.days[t]] = (opened / before - 1, closed / opened - 1)
            before, t = closed, t + 1
        return out


SPY_SID = 7


def nasty_world(seed: int, stocks: int = 260):
    """Everything that can go wrong at once. The numbers are random, no stock is real."""
    import pead_fake as fake
    from pead.settings import Period

    rng = np.random.default_rng(seed)
    period = Period(
        "discovery", np.datetime64("2010-06-01"), np.datetime64("2011-01-03"), np.datetime64("2012-11-30")
    )
    cal = exchange_calendars.get_calendar("XNYS", start="2010-06-01", end="2012-11-30")
    days, n = cal.sessions, len(cal.sessions)
    clocks = (
        "00:30",
        "07:00",
        "09:31",
        "12:59",
        "13:00",
        "13:01",
        "15:59",
        "16:00",
        "16:01",
        "17:45",
        "23:10",
    )
    bars, events, eps, securities, gone = [], [], [], [], []

    def series(sid: int, level: float, noise: float, dollars: float) -> pd.DataFrame:
        jumps = rng.standard_t(3, n) * noise
        close = level * np.exp(np.cumsum(jumps))
        opening = np.r_[level, close[:-1]] * np.exp(rng.normal(0, noise / 2, n))
        return pd.DataFrame(
            {"sid": sid, "d": days, "open": opening, "close": close, "dv": dollars * rng.lognormal(0, 0.6, n)}
        )

    spy = series(SPY_SID, 120.0, 0.006, 1e10).assign(adj=1.0, symbol="SPY")
    bars.append(spy.round({"open": 4, "close": 4}))
    for i in range(stocks):
        sid, cik = 100 + i, 9000 + i // 2 * 2 if i % 20 < 2 else 9000 + i  # some companies have two stocks
        table = series(
            sid, float(np.exp(rng.uniform(np.log(4.5), np.log(300)))), 0.02, 10 ** rng.uniform(6.8, 8.5)
        )
        adj, jump = np.ones(n), np.ones(n)
        for _ in range(rng.integers(0, 3)):
            adj[rng.integers(1, n) :] *= rng.choice([2.0, 1.5, 3.0, 0.1, 0.25, 1.1])
        home = rng.choice(["NYSE", "NASDAQ", "AMEX"])
        for when in rng.integers(20, 70) + 62 * np.arange(11):
            when = int(when + rng.integers(-6, 7))
            if when >= n:
                break
            day = days[when].date() - dt.timedelta(int(rng.choice([0, 0, 0, 0, 1, 2])))
            jump[when:] *= np.exp(rng.normal(0, 0.07))
            name = f"{rng.integers(10**9):010d}"
            report = day - dt.timedelta(int(rng.choice([0, 0, 0, 0, 0, 1, 1, 2, 3, 4, -1])))
            clock = str(rng.choice(clocks))
            row = {
                "cik": cik, "sid": sid, "accession": name, "exchange": home, "filed": day,
                "accepted": pd.NaT if rng.random() < 0.05 else fake.utc(day, clock),
                "report": pd.NaT if rng.random() < 0.02 else report,
                "form": "8-k/a" if rng.random() < 0.04 else "8-k",
                "category": "adr" if rng.random() < 0.02 else "common",
                "dropped": rng.choice(["", "wrong_company"], p=[0.98, 0.02]),
            }  # fmt: skip
            events.append(row)
            if rng.random() < 0.08:  # a second filing on the same day or some weeks later
                later = day + dt.timedelta(int(rng.choice([0, 0, 20, 44, 45, 46, 47])))
                if later <= days[-1].date():
                    more = {"filed": later, "report": later, "accession": f"{rng.integers(10**9):010d}"}
                    more["accepted"] = fake.utc(later, clock if rng.random() < 0.5 else "18:00")
                    events.append(row | more)
        table[["open", "close"]] = table[["open", "close"]].mul(jump / adj, axis=0).clip(lower=0.02).round(4)
        table = table.assign(adj=adj, symbol=f"S{i}")
        table.loc[rng.random(n) < 0.015, "open"] = np.nan
        table.loc[rng.random(n) < 0.015, "close"] = np.nan
        keep = rng.random(n) > 0.004
        if rng.random() < 0.3:
            begin = rng.integers(60, n)
            keep[begin : begin + rng.integers(2, 45)] = False
        fate = rng.random()
        if fate < 0.45:  # one in three of these series stops without a word in the table
            stop = int(rng.integers(130, n + 1))
            keep[stop:] = False
            if fate < 0.30:
                last = days[np.flatnonzero(keep)[-1]]
                why = str(rng.choice(["takeover", "bankruptcy", "cause", "unknown"]))
                gone.append((sid, last, why, rng.choice(np.array([home, None], object))))
        bars.append(table[keep])
        securities.append(
            {"sid": sid, "cik": cik, "symbol": f"S{i}", "category": "common",
             "is_common": rng.random() > 0.05, "exchange": home if rng.random() > 0.05 else None}
        )  # fmt: skip
    events = fake.event_table(events).drop_duplicates("accession", ignore_index=True)
    for name in events["accession"]:
        old = round(float(rng.normal(0.3, 0.3)), 2)
        new = round(old + float(rng.choice([-0.1, 0.0, 0.01, 0.05, 0.2, 0.3])), 2)
        method = str(rng.choice(["table:diluted", "table:basic", "text:diluted"], p=[0.8, 0.1, 0.1]))
        eps.append((name, new, old, method))
    fund = {
        "sid": SPY_SID,
        "cik": 1,
        "symbol": "SPY",
        "category": "fund",
        "is_common": False,
        "exchange": None,
    }
    early = pd.DatetimeIndex(np.r_[days.to_numpy()[:1] - np.timedelta64(4, "D"), days.to_numpy()])
    bills = pd.Series(rng.uniform(0.01, 5, len(early)).round(3), index=early.astype("datetime64[s]"))
    bills[rng.random(len(bills)) < 0.05] = np.nan
    bills.iloc[0] = 1.0
    frame = pd.concat(bars, ignore_index=True).sample(frac=1, random_state=seed, ignore_index=True)
    return fake.World(
        period,
        frame.assign(d=frame["d"].astype("datetime64[s]")),
        events,
        pd.DataFrame(eps, columns=["accession", "eps", "eps_year_ago", "method"]),
        pd.DataFrame([fund, *securities]),
        fake.delist_table(gone),
        bills,
    )
