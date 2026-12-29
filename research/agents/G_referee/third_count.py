"""A third count of the main rule by the referee, from the raw files and the plan (no code of E or F).

    python third_count.py [FOLDER RUN]        default: folder `base` and run s01, the same made-up data

Taken from E: only which events were traded, with their b and R. Counted here: EAR, median volume, entry,
shares, exit day and price, loss, fees, spread, net, daily profit, E, X against SPY, alpha and its t value.
One trade and one day at a time, slow and plain. Not counted: eligibility, thresholds, slots, the EW basket.
"""

import json
import sys

import numpy as np
import pandas as pd
import statsmodels.api as sm
from referee import RUNS, WORK

SPY = 1777  # sid of SPY in the made-up folders
LOSS = {"NYSE": 0.30, "AMEX": 0.30}


def half_spread_bps(table: pd.DataFrame, year: int, volume: float, price: float) -> float:
    t = table[(table.model == "main") & (table.year == year)].sort_values("adv_usd")
    at, grid = np.log(volume), np.log(t.adv_usd)
    base = np.exp(np.interp(at, grid, np.log(t.base_bps)))
    extra = np.exp(np.interp(at, grid, np.log(t.surcharge_open_bps)))
    return max(base, 0.005 / price * 1e4) + extra


def order(sell: bool, shares: float, price: float, spread_bps: float) -> float:
    money = shares * price
    fee = min(max(0.005 * shares, 1.0), 0.01 * money) + 0.000003 * shares
    if sell:
        fee += 20.60 / 1e6 * money + min(0.000195 * shares, 9.79)
    return fee + money * spread_bps / 1e4


def main() -> None:
    folder = WORK / "folders" / (sys.argv[1] if len(sys.argv) > 1 else "base")
    run = RUNS / (sys.argv[2] if len(sys.argv) > 2 else "s01")
    theirs = {
        "E": pd.read_parquet(run / "e/trades_main.parquet").set_index("accession"),
        "F": pd.read_csv(run / "f/trades_main.csv").set_index("accession"),
    }
    pick = theirs["E"][["sid", "b_date", "R_date"]]
    bars = pd.concat(pd.read_parquet(folder / f"bars_{y}.parquet") for y in range(2004, 2015))
    bars = bars.assign(d=pd.to_datetime(bars.d).astype("datetime64[ns]"))
    bars = (
        bars[bars.sid.isin([*pick.sid, SPY]) & (bars.d <= "2014-12-31")].set_index(["sid", "d"]).sort_index()
    )
    spy = bars.loc[SPY]
    days, last = spy.index, len(spy) - 1
    ended = pd.read_parquet(folder / "delist.parquet").set_index("sid")
    spread = pd.read_csv(folder / "spread.csv")
    rows, daily = {}, {k: np.zeros(len(days)) for k in ("pnl", "held", "x")}
    s_open, s_close = (spy.open_ok * spy.adj).to_numpy(), (spy.close_ok * spy.adj).to_numpy()

    for key, t in pick.iterrows():
        own = bars.loc[t.sid].reindex(days)
        o, c, adj, dv = (own[k].to_numpy(float) for k in ("open_ok", "close_ok", "adj", "dv"))
        b, r = days.get_loc(pd.Timestamp(t.b_date)), days.get_loc(pd.Timestamp(t.R_date))
        ear = c[r] * adj[r] / (c[b] * adj[b]) - s_close[r] / s_close[b]
        volume = float(np.median(np.nan_to_num(dv[b - 59 : b + 1])))
        e = r + 1
        shares = int(np.floor(round(1280 / o[e], 9)))
        gone = last + 1
        if t.sid in ended.index and pd.Timestamp(ended.last_day[t.sid]) <= days[-1]:
            gone = days.get_loc(pd.Timestamp(ended.last_day[t.sid])) + 1  # the session after the last trade
        x = e + 20
        while x < gone and x <= last and np.isnan(o[x]):
            x += 1
        loss, price = 0.0, o[x] if x < gone and x <= last else np.nan
        value, factor = o[e] * adj[e], adj[e]  # value of a first share; `value` keeps the last price
        path = {}
        for day in range(e, min(x, last) + 1):
            if not np.isnan(c[day]) and day < gone:
                value, factor = c[day] * adj[day], adj[day]
            path[day] = value
        kind = "sold"
        if gone <= min(x, last):
            x, kind = gone, "delisted"
            if ended.reason[t.sid] != "takeover":
                loss = LOSS.get(ended.exchange[t.sid], 0.55)
            price = path[gone - 1] / factor
        elif x > last:
            x, kind = last, "period_end"
            price = path[last] / factor
        else:
            factor = adj[x]
        count_out = shares * factor / adj[e]
        got = price * (1 - loss)
        cost_in = order(False, shares, o[e], half_spread_bps(spread, days[e].year, volume, o[e]))
        cost_out = order(True, count_out, got, half_spread_bps(spread, days[x].year, volume, got))
        gross = count_out * got - shares * o[e]
        rows[key] = {
            "ear": ear, "dv60": volume, "entry_price": o[e], "shares": shares,
            "exit_date": days[x], "kind": kind,
            "exit_received": got, "delist_loss": loss, "gross": gross, "cost": cost_in + cost_out,
            "net": gross - cost_in - cost_out,
        }  # fmt: skip
        one = shares / adj[e]
        before = shares * o[e]
        daily["pnl"][e] += one * path[e] - before - cost_in
        daily["x"][e] += before * (s_close[e] / s_open[e] - 1)
        for day in range(e + 1, x + 1):
            before = one * path[day - 1]
            daily["held"][day] += before
            at_open = day == x and kind != "period_end"
            after = count_out * got if day == x else one * path[day]
            daily["pnl"][day] += after - before - (cost_out if day == x else 0)
            daily["x"][day] += before * ((s_open if at_open else s_close)[day] / s_close[day - 1] - 1)

    mine = pd.DataFrame(rows).T
    chart = json.loads((folder / "irx.json").read_text(encoding="utf-8"))["chart"]["result"][0]
    when = pd.to_datetime(
        np.array(chart["timestamp"]) + chart["meta"].get("gmtoffset", 0), unit="s"
    ).normalize()
    rate = pd.Series(chart["indicators"]["quote"][0]["close"], index=when, dtype=float).dropna()
    rate = rate[~rate.index.duplicated(keep="last")]
    rf = np.array([rate[rate.index < d].iloc[-1] for d in days]) / 100 / 252
    first, end = (days.get_loc(v) for v in (days[days > pick.R_date.min()][0], mine.exit_date.max()))
    span = slice(first, end + 1)
    y, held, back = (daily[k][span] / 128_000 for k in ("pnl", "held", "x"))
    fit = sm.OLS(y - held * rf[span], sm.add_constant(back - held * rf[span]))
    fits = {
        lag: fit.fit(cov_type="HAC", cov_kwds={"maxlags": lag, "use_correction": False})
        for lag in (10, 21, 63)
    }

    print(
        f"{len(mine)} trades; exits {mine.kind.value_counts().to_dict()}; "
        f"with a loss {(mine.delist_loss > 0).sum()}"
    )
    print("largest gap of any trade to E and to F:")
    f = theirs["F"]
    theirs["F"] = f.assign(kind=f.exit_kind, exit_received=f.exit_price * (1 - f.delist_loss))
    for name in (
        "ear",
        "dv60",
        "entry_price",
        "shares",
        "exit_received",
        "delist_loss",
        "gross",
        "cost",
        "net",
    ):
        gap = [np.abs(mine[name].astype(float) - v[name].reindex(mine.index)).max() for v in theirs.values()]
        print(f"  {name:14} {gap[0]:.1e}  {gap[1]:.1e}")
    for name in ("exit_date", "kind"):
        a = mine[name].astype(str).str[:10]
        other = [v[name].reindex(mine.index).astype(str).str[:10] for v in theirs.values()]
        print(f"  {name:14} {[int((a != v).sum()) for v in other]} differ")
    f = json.loads((run / "f/summary.json").read_text(encoding="utf-8"))["main"]
    net = mine.net.astype(float)
    print(
        f"net USD                mine {net.sum():.6f}   E {theirs['E'].net.sum():.6f}   F {f['net_usd']:.6f}"
    )
    per_trade = f["net_pct_of_position_size_per_trade"]
    print(f"net % per trade        mine {(net / 12.80).mean():.8f}   F {per_trade:.8f}")
    print(f"alpha a day, SPY       mine {fits[21].params[0]:.10e}   F {f['alpha_spy']['alpha_day']:.10e}")
    for lag, r in fits.items():
        print(f"t at lag {lag:2}, SPY       mine {r.tvalues[0]:.8f}   F {f['alpha_spy'][f't_lag{lag}']:.8f}")


if __name__ == "__main__":
    main()
