# ruff: noqa: E501
"""Cost of one round trip of about USD 1,280 in a US stock for an IBKR Hong Kong client.

Fee schedule: IBKR HK pages read 2026-12-28 (URLs in REPORT.md). Spreads: SEC analysis, 88 FR (doc 2022-27617) Table 9,
exchange column, percent effective HALF-spread, Q1 2022, all-day. Money is Decimal; percentages are taken on the real
notional (whole shares). Run: python costs.py <output folder>
"""

import csv
import sys
from decimal import ROUND_FLOOR
from decimal import Decimal as D
from pathlib import Path

BUDGET = D(1280)
PRICES = [D(p) for p in (5, 10, 25, 50, 100, 400)]
SIZES = ("large", "mid", "small")
MULTS = (D(1), D("1.5"), D(2))
BP = D(10000)

# --- published schedule -------------------------------------------------------------------------------------------
SEC31 = D("0.0000206")  # of sale value, sells only, from 2026-04-04
TAF, TAF_CAP = (
    D("0.000195"),
    D("9.79"),
)  # per share sold, 2026 standing rate (fee holiday 2026-10-01 to 2026-12-31)
CAT = D("0.000003")  # per share, both sides (IBKR page)
CLEAR = D("0.0002")  # per share, both sides, Tiered, max 0.5% of value
PASS = D("0.000175") + D("0.00056")  # of Tiered commission (NYSE + FINRA pass-through)
VENUE = {  # per share, Tiered only
    "nasdaq_auction": {"open": D("0.0015"), "close": D("0.0016")},
    "nyse_auction": {"open": D("0.0010"), "close": D("0.0010")},
    "arca_auction": {"open": D("0.0015"), "close": D("0.0012")},
    "amex_auction": {"open": D("0.0005"), "close": D("0.0005")},
    "remove": {"open": D("0.0030"), "close": D("0.0030")},
}

# --- estimated part -----------------------------------------------------------------------------------------------
# SEC Table 9, EX effective half-spread (bps): price group -> value. large = S&P 500; mid = non-S&P 500, top third by
# share volume; small = non-S&P 500, middle third; micro = bottom third.
SPREAD = {
    "large": (D("2.47"), D("1.32"), D("1.50")),
    "mid": (D("10.25"), D("4.89"), D("5.33")),
    "small": (D("26.91"), D("10.03"), D("10.07")),
    "micro": (D("53.61"), D("23.60"), D("17.82")),
}
OPEN_FACTOR = D(2)  # ASSUMPTION: spread at the open = 2 x all-day average. No modern source found.
TICK = D("0.01")


def commission(plan, sh, value, tier_min=D("0.35")):
    rate, low = (D("0.005"), D("1.00")) if plan == "fixed" else (D("0.0035"), tier_min)
    return min(max(rate * sh, low), D("0.01") * value)


def fees(plan, side, sh, price, venue="nasdaq_auction", session="open", taf=TAF, sec=SEC31):
    """Schedule cost in USD, split by component."""
    v = sh * price
    c = commission(plan, sh, v)
    out = {"commission": c, "cat": CAT * sh}
    if side == "sell":
        out["sec31"], out["taf"] = sec * v, min(taf * sh, TAF_CAP)
    if plan == "tiered":
        out["venue"] = VENUE[venue][session] * sh
        out["clearing"] = min(CLEAR * sh, D("0.005") * v)
        out["pass_through"] = PASS * c
    return out


def half_spread_bps(size, price, session="open"):
    s = SPREAD[size][0 if price < 30 else 1 if price < 100 else 2]
    if session == "open":
        s *= OPEN_FACTOR
    return max(s, TICK / 2 / price * BP)  # cannot be tighter than half of a one-cent tick


def rt(r):
    return r["fee_buy"] + r["fee_sell"]


def show(x, notional):
    return f"{x:.2f} ({x / notional * BP:.1f})"


def c(r, k):
    return f"{r[k + '_usd']:.2f} / {r[k + '_pct']:.2f}%"


def selftest():
    # IBKR's own published examples
    assert commission("fixed", 100, D(2500)) == D("1.00")
    assert commission("fixed", 1000, D(25000)) == D("5.00")
    assert commission("fixed", 1000, D(250)) == D("2.50")
    assert commission("fixed", 10, D(2)) == D("0.02")
    f = fees("tiered", "sell", D(200000), D(5), "remove", taf=D("0.000166"), sec=D(0))
    f["taf"] = D("8.30")  # the example page still shows the 2024-25 TAF cap
    got = {k: round(v, 2) for k, v in f.items()}
    assert (got["commission"], got["venue"], got["clearing"], got["cat"]) == (700, 600, 40, D("0.60")), got
    assert abs(sum(f.values()) - D("1349.41")) < D("0.02"), sum(
        f.values()
    )  # IBKR total, components truncated


def main(out):
    selftest()
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for plan in ("fixed", "tiered"):
        for venue in ("nasdaq_auction",) if plan == "fixed" else tuple(VENUE):
            for p in PRICES:
                sh = (BUDGET / p).to_integral_value(ROUND_FLOOR)
                v = sh * p
                for size in (*SIZES, "micro"):
                    for exit_ in ("open", "close"):
                        fb = sum(fees(plan, "buy", sh, p, venue, "open").values())
                        fs = sum(fees(plan, "sell", sh, p, venue, exit_).values())
                        hb = half_spread_bps(size, p, "open") / BP * v
                        hs = half_spread_bps(size, p, exit_) / BP * v
                        for m in MULTS:
                            r = dict(
                                plan=plan,
                                venue=venue if plan == "tiered" else "included",
                                price=p,
                                shares=sh,
                                notional=v,
                                size=size,
                                exit=exit_,
                                mult=m,
                                fee_buy=fb,
                                fee_sell=fs,
                                spread_buy=m * hb,
                                spread_sell=m * hs,
                            )
                            r["buy_usd"], r["sell_usd"] = fb + m * hb, fs + m * hs
                            r["rt_usd"] = r["buy_usd"] + r["sell_usd"]
                            r["buy_pct"], r["sell_pct"], r["rt_pct"] = (
                                100 * r[k] / v for k in ("buy_usd", "sell_usd", "rt_usd")
                            )
                            r["rt_pct_all_costs_mult"] = 100 * m * (fb + fs + hb + hs) / v
                            rows.append(
                                {
                                    k: (
                                        round(x, 4)
                                        if isinstance(x, D)
                                        and k not in ("price", "shares", "notional", "mult")
                                        else x
                                    )
                                    for k, x in r.items()
                                }
                            )
    with open(out / "cost_table.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, rows[0].keys())
        w.writeheader()
        w.writerows(rows)

    def pick(**k):
        return next(r for r in rows if all(r[a] == b for a, b in k.items()))

    print("A. Schedule fees only (USD; bps of notional), whole shares")
    print(
        "| Price | Shares | Notional | Fixed buy | Fixed sell | Fixed RT | Tiered buy | Tiered sell | Tiered RT (Nasdaq auction) | Tiered RT (NYSE auction) | Tiered RT (remove liquidity) | Cheaper |"
    )
    print("|" + "---:|" * 12)
    for p in PRICES:
        a = pick(plan="fixed", price=p, size="large", exit="open", mult=D(1))
        t = {
            ven: pick(plan="tiered", venue=ven, price=p, size="large", exit="open", mult=D(1))
            for ven in ("nasdaq_auction", "nyse_auction", "remove")
        }
        n = t["nasdaq_auction"]
        print(
            f"| {p} | {a['shares']} | {a['notional']} | "
            + " | ".join(
                show(x, a["notional"])
                for x in (
                    a["fee_buy"],
                    a["fee_sell"],
                    rt(a),
                    n["fee_buy"],
                    n["fee_sell"],
                    rt(n),
                    rt(t["nyse_auction"]),
                    rt(t["remove"]),
                )
            )
            + f" | {'Tiered' if rt(n) < rt(a) else 'Fixed'} |"
        )

    print("\nB. Half-spread per side at the open, 1x (bps)")
    print("| Price | large | mid | small | micro |\n|---:|---:|---:|---:|---:|")
    for p in PRICES:
        print(f"| {p} | " + " | ".join(f"{half_spread_bps(s, p):.1f}" for s in SPREAD) + " |")

    for plan in ("fixed", "tiered"):
        print(
            f"\nC. {plan.upper()}: buy at open + sell at open, Nasdaq auction fee. USD and % of notional; multiplier on spread only"
        )
        print(
            "| Price | Size | Buy 1x | Sell 1x | Round trip 1x | Round trip 1.5x | Round trip 2x |\n|---:|---|---:|---:|---:|---:|---:|"
        )
        for p in PRICES:
            for s in SIZES:
                r = [pick(plan=plan, price=p, size=s, exit="open", mult=m) for m in MULTS]
                print(
                    f"| {p} | {s} | {c(r[0], 'buy')} | {c(r[0], 'sell')} | {c(r[0], 'rt')} | {c(r[1], 'rt')} | {c(r[2], 'rt')} |"
                )

    print("\nD. Break-even price below which Fixed beats Tiered (Nasdaq auction both ways)")
    for cents in range(100, 5000, 5):
        p = D(cents) / 100
        sh = (BUDGET / p).to_integral_value(ROUND_FLOOR)
        x = {
            pl: sum(fees(pl, "buy", sh, p).values()) + sum(fees(pl, "sell", sh, p).values())
            for pl in ("fixed", "tiered")
        }
        if x["tiered"] < x["fixed"]:
            print("first price where Tiered is cheaper:", p, {k: round(v, 3) for k, v in x.items()})
            break

    print("\nE. Currency conversion, USD and % of 1,280")
    for name, one in (
        ("keep USD in the account", D(0)),
        ("auto conversion 0.03% each way", D("0.0003") * BUDGET),
        ("manual FX order, USD 2.00 minimum each way", D(2)),
    ):
        print(
            f"| {name} | {one:.2f} ({100 * one / BUDGET:.3f}%) | {2 * one:.2f} ({200 * one / BUDGET:.3f}%) |"
        )
    print("\nF. Dividend withholding, % of position = 30% x yield x days/365")
    for y in (D(1), D(2), D(4)):
        print(f"| yield {y}% | " + " | ".join(f"{d}d {D('0.3') * y * d / 365:.3f}%" for d in (30, 90)) + " |")
    print(
        "\nG. Round-trip fees under the older Tiered minimum of USD 0.70 (2006 to 2013 pages), other items as in 2026"
    )
    for p in PRICES:
        sh = (BUDGET / p).to_integral_value(ROUND_FLOOR)
        v = sh * p
        extra = 2 * (commission("tiered", sh, v, D("0.70")) - commission("tiered", sh, v))
        now = sum(sum(fees("tiered", side, sh, p).values()) for side in ("buy", "sell"))
        fixed = sum(sum(fees("fixed", side, sh, p).values()) for side in ("buy", "sell"))
        print(f"| {p} | Tiered 0.35 min {now:.2f} | Tiered 0.70 min {now + extra:.2f} | Fixed {fixed:.2f} |")
    print("rows written:", len(rows))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
