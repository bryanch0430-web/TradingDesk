"""Tests of section 9: E as it is, F as it is, and E with ONE definition switched to F's (in memory only).

    python section9.py FOLDER F_SUMMARY.json

If the third column equals the second, that definition is the whole difference.
"""

import json
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "research/experiments"))

from pead import adapter, benchmarks, controls, exposures, ledger, signals, slices  # noqa: E402
from pead.loaders import load, load_dividends, load_sic  # noqa: E402
from pead.settings import Settings  # noqa: E402
from pead.signals import SIGNAL  # noqa: E402
from pead.study import NO_LIMIT, book, regressions, run, without_slots  # noqa: E402


def few(r):
    t = r.trades
    fit = regressions(r.daily)
    return len(t), float(t.net.sum()), fit["spy"]["t_lag21"], fit["ew"]["t_lag21"]


def theirs(x):
    return x["trades"], x["net_usd"], x["alpha_spy"]["t"], x["alpha_ew"]["t"]


class Switch:
    """Changes one name of a module of E while the block runs."""

    def __init__(self, module, name, value):
        self.at, self.value = (module, name), value

    def __enter__(self):
        self.old = getattr(*self.at)
        setattr(*self.at, self.value)

    def __exit__(self, *_):
        setattr(*self.at, self.old)


def main() -> None:
    folder, f = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    t = f["tests"]
    data = load(folder, "discovery", None)
    main_ = run(data, Settings())
    rows = [("main: trades, net, t SPY, t EW", few(main_), theirs(f["main"]), None)]

    # 2: break-even size, on the trades (E) or on all signals that can be bought (F)
    every = run(data, replace(main_.rule, slots=NO_LIMIT), main_)
    size = slices.break_even_size(data, main_)["break_even_usd_net"]
    price, last_bad, grid = every.trades.entry_price.to_numpy(), -1, 50 * 1.05 ** np.arange(200)
    for i, usd in enumerate(grid):  # the search steps of F, and the average per dollar invested
        shares = np.floor(usd / price)
        some = every.trades[shares > 0].assign(shares=shares[shares > 0].astype(int))
        flows = slices.cash_flows(data, some, main_.market.end, every.rule)
        if not len(some) or (flows["net"] / flows["paid"]).mean() <= 0:
            last_bad = i
    all_signals = float(grid[last_bad + 1]) if last_bad + 1 < len(grid) else float("inf")
    rows.append(
        (
            "2 break-even size USD; switch: all signals, 5% steps, per dollar invested",
            size,
            t["2 break-even"]["position USD, fixed"],
            all_signals,
        )
    )
    cost = slices.break_even_cost(data, main_)["multiplier_net_profit"]
    rows.append(("2 break-even multiple of costs", cost, t["2 break-even"]["multiple of all costs"], None))

    # 3
    a, b = slices.without_best_trades(data, main_)["net_profit_usd"], slices.best_companies(data, main_)
    g = t["3 and 10 groups"]
    rows.append(("3 net without the best 1%", a, g["net USD without the best 1%"], None))
    rows.append(
        (
            "3 share of the ten best",
            b["share_of_net_profit"],
            g["share of profit from the ten best companies"],
            None,
        )
    )

    # 4: may the stock have a filing whose reaction session is the entry session itself?
    def pool(r):
        pools, owner = controls.control_pools(data, r)
        size = np.array([len(p[1]) for p in pools])[owner]
        return float(np.median(size[size > 0]))  # F leaves trades without a control out of the median

    one = pool(main_)
    with Switch(controls, "_out_before_the_open", lambda _, found: np.ones(len(found), bool)):
        two = pool(main_)
    rows.append(
        ("4 median pool; switch: R = e", one, t["4 random control"]["median number of control stocks"], two)
    )

    # 5
    for kind, name in (("not_up", "5 earnings not up"), ("unreadable", "5 earnings unreadable")):
        r = without_slots(run(data, replace(main_.rule, slots=NO_LIMIT, earnings=kind), main_))
        k = run(data, replace(main_.rule, earnings=kind), main_)
        rows.append((f"5 {kind}; switch: 100 slots", few(r), theirs(t[name]), few(k)))

    # 6: length of the jumps; then also the ten sessions counted from R, not from b, and the slots
    def jump(result, reach_from_b=True, slots=NO_LIMIT):
        found, _ = controls.find_jumps(data, result)
        if not reach_from_b:
            r = main_.found["R"].to_numpy(np.int64)
            near = controls.Spans.of(main_.found["cik"], r - 1, r)
            found = found[~near.touched(found["cik"], found["R"] - 11, found["R"] + 10)].reset_index(
                drop=True
            )
        made = book(data, found, result.market, replace(main_.rule, slots=slots))
        return without_slots(made) if slots == NO_LIMIT else made

    long = (main_.found["R"] - main_.found["b"]) != 1
    short = replace(main_, found=main_.found.assign(status=main_.found["status"].where(~long, "left_out")))
    lengths = (main_.found["R"] - main_.found["b"])[main_.found["status"] == SIGNAL].value_counts().to_dict()
    reach = few(jump(main_)), few(jump(short))
    with Switch(
        controls, "REACH", 9
    ):  # b - 9 = R - 10 for one-day jumps; the far side is cut to R + 10 below
        near_b = few(jump(short, reach_from_b=False, slots=100))
    rows.append(
        ("6 jumps; switch: one-day jumps only", reach[0], theirs(t["6 jumps without a filing"]), reach[1])
    )
    rows.append(
        (
            "6 same; switch: also R - 10 to R + 10, 100 slots",
            "",
            theirs(t["6 jumps without a filing"]),
            near_b,
        )
    )
    print("sessions from b to R of the signals:", lengths)

    # 7: fake dates near a true event
    rule = replace(main_.rule, shift=controls.SHIFT, earnings="any", slots=NO_LIMIT)
    kept = few(without_slots(run(data, rule, main_)))
    with Switch(signals, "touches_truth", lambda ev, *_: np.zeros(len(ev), bool)):
        full = few(run(data, replace(rule, slots=100), main_))
    rows.append(
        ("7 fake dates; switch: near ones stay, 100 slots", kept, theirs(t["7 fake dates, jump only"]), full)
    )

    # 8: own industry with the stock itself and without a least number of peers
    sic = load_sic(folder / adapter.COMPANIES_FILE)
    own = exposures.industry_exposure(data, main_, sic)["alpha"]["t_lag21"]
    with Switch(exposures, "MIN_PEERS", 1):
        whole = replace(main_, trades=main_.trades.assign(sec=-1))
        same = exposures.industry_exposure(data, whole, sic)["alpha"]["t_lag21"]
    rows.append(("8 t, own industry; switch: stock itself in, 1 peer", own, t["8 own industry"]["t"], same))

    # 9: does the dividend earn the day part of the ex-day?
    paid = load_dividends(folder / adapter.SPY_FILE, data.period)
    first = exposures.spy_with_dividends(data, main_, paid)["alpha"]["t_lag21"]
    rows_, spy = main_.rows, benchmarks.spy(data)
    close = data.panel.comparable(
        "close", np.full(data.panel.length, data.panel.spy), np.arange(data.panel.length)
    )
    extra = np.zeros(data.panel.length)
    extra[np.searchsorted(data.sessions.days, exposures.days_of(paid))] = 0.7 * paid.to_numpy(float)
    extra[1:] /= close[:-1]
    held = ~(rows_["bought_at_open"] | rows_["bought_at_close"]).to_numpy()
    dollars = (
        ledger.benchmark_dollars(rows_, spy)
        + held * rows_["before"].to_numpy() * extra[rows_["t"].to_numpy()]
    )
    plain = exposures.with_series(main_, "plain", dollars)["alpha"]["t_lag21"]
    rows.append(
        (
            "9 t, SPY with dividends; switch: simply added",
            first,
            t["9 SPY with dividends after tax"]["t"],
            plain,
        )
    )
    eq = exposures.equal_per_position(data, main_)
    rows.append(
        (
            "11 t, equal weight per position",
            (eq["spy"]["t_lag21"], eq["ew"]["t_lag21"]),
            tuple(t["11 equal weight per position and day"][k]["t"] for k in ("spy", "ew")),
            None,
        )
    )

    def word(x):
        if isinstance(x, tuple | list):
            return "(" + ", ".join(word(v) for v in x) + ")"
        return f"{x:.6g}" if isinstance(x, float) else str(x)

    for name, e, ff, sw in rows:
        print(
            f"{name}\n    E         {word(e)}\n    F         {word(ff)}"
            + (f"\n    E switched {word(sw)}" if sw is not None else "")
        )


if __name__ == "__main__":
    main()
