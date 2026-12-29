"""summary.json, neighbours.json and checks.json -> one readable markdown file."""

import json
from pathlib import Path

HKD = 7.80  # per USD (section 4)
FILES = {"summary": "summary.json", "neighbours": "neighbours.json", "checks": "checks.json"}
LINE = (
    "Trades",
    "Net USD",
    "Net a trade",
    "Error",
    "Over SPY",
    "Over EW",
    "Alpha t, SPY",
    "Alpha t, EW",
)
Row = list[str]
BIG_ORDERS = "The spread does not grow with the order here, so large positions look better than they are."
MOMENTUM = """If the jumps earn as much as H1, the gain is momentum after a large move and not earnings
news. The search looks ten sessions ahead for a filing, so nobody could trade it."""
FAKE_HOW = """**How:** b and R of every filing move back 30 sessions. The rule then runs again on the moved
dates alone: price and volume, EAR, thresholds. A moved event is left out if any time from its b to its exit
lies between b and exit of a true filing of the company. There is no earnings condition: press releases were
fetched only for filings with a large true reaction, so asking for good earnings here would pick stocks by
what they did 30 sessions later. The fair comparison is therefore the line with all large true reactions."""
FAKE_CAN = """**It can show** that the program, the calendar, the choice of liquid stocks, the benchmarks
or the costs produce a gain where there was no earnings news. Both lines would then be about equally good."""
FAKE_CANNOT = """**It cannot show** that the true dates are right: a wrong acceptance time would not be seen
here. It is no clean zero either. The moves on fake dates are smaller, some have other news behind them, some
run up before the coming report, and only companies that lived to file 30 sessions later are in it, which
helps the control a little. If stocks in the EW basket gain on average after their true reports, the fake
trades lag EW by construction, because they never hold a stock at that time. Test 6 is the one that compares
moves of equal size."""
YARDSTICKS = """The first three alphas are on the fixed capital, those of test 11 on the money at work.
Factors and SPY contain dividends here and the trades do not, so these alphas are too low by the dividends of
the stocks held."""


def pct(value: float | None, digits: int = 2) -> str:
    return "-" if value is None else f"{100 * value:.{digits}f}%"


def num(value: float | None, digits: int = 2) -> str:
    return "-" if value is None else f"{value:,.{digits}f}"


def table(head: tuple[str, ...], rows: list[Row]) -> str:
    """First column left, the others right."""
    lines = [head, ("---", *("---:" for _ in head[1:])), *rows]
    return "\n".join("| " + " | ".join(line) + " |" for line in lines)


def line(name: str, figures: dict) -> Row:
    """One book as a row: `figures` comes from study.brief."""
    if not figures.get("trades"):
        return [name, "0", *("-" for _ in LINE[1:])]
    gain, over, alpha = figures["net_gain"], figures["over_benchmark"], figures["alpha"]
    return [
        name,
        num(figures["trades"], 0),
        num(figures["net_profit_usd"], 0),
        pct(gain["mean"]),
        pct(gain["se"]),
        pct(over["spy"]["mean"]),
        pct(over["ew"]["mean"]),
        num(alpha["spy"]["t_lag21"]),
        num(alpha["ew"]["t_lag21"]),
    ]


def lines(first: str, books: dict[str, dict]) -> str:
    return table((first, *LINE), [line(name, figures) for name, figures in books.items()])


def as_brief(figures: dict) -> dict:
    """study.describe -> the names of study.brief."""
    if not figures["trades"]:
        return {"trades": 0}
    return figures | {
        "net_gain": figures["net_gain_per_trade_on_1280"],
        "over_benchmark": figures["gain_over_benchmark_per_trade_on_1280"],
    }


def main_section(summary: dict) -> str:
    main, gates = summary["main"], summary["gates"]
    out = [f"## 1. Main rule H1: {gates['verdict']}"]
    out.append(
        table(
            ("Gate", "Value", "Needed", "Passed"),
            [
                [name, num(row["value"]), row["needed"], "yes" if row["pass"] else "NO"]
                for name, row in gates["rows"].items()
            ],
        )
    )
    if not main["trades"]:
        return "\n\n".join([*out, "Not one trade."])
    boot = main["bootstrap_95"]
    gain, paid = main["net_gain_per_trade_on_1280"], main["net_gain_per_trade_on_paid"]
    interval = boot["net_gain_per_trade_on_1280"] or (None, None)
    profit = main["net_profit_usd"]
    rows = [
        ["Filings, events in the pool, trades"]
        + [f"{main['filings']:,}, {main['events_in_pool']:,}, {main['trades']:,}"],
        ["First entry, last exit", f"{main['first_entry']}, {main['last_exit']}"],
        ["Net profit", f"USD {num(profit, 0)} (HKD {num(profit * HKD, 0)})"],
        ["Gross profit, costs", f"USD {num(main['gross_profit_usd'], 0)}, USD {num(main['cost_usd'], 0)}"],
        ["Net gain a trade on USD 1,280", f"{pct(gain['mean'])} (error {pct(gain['se'])})"],
        ["95% interval of it, block bootstrap", f"{pct(interval[0])} to {pct(interval[1])}"],
        ["Net gain a trade on the money invested", pct(paid["mean"])],
        ["Sharpe", num(main["sharpe"])],
        ["Monthly profit factor", num(main["monthly_profit_factor"])],
        ["Largest drawdown", pct(main["drawdown"], 1)],
        ["Average part of the capital invested", pct(main["mean_part_invested"], 1)],
    ]
    for name in ("spy", "ew"):
        fit = main["alpha"][name]
        low, high = boot[f"alpha_per_year_{name}"] or (None, None)
        rows.append(
            [f"Alpha a year on the capital, {name.upper()}"]
            + [f"{pct(fit['alpha_per_year'])} (95%: {pct(low)} to {pct(high)}), beta {num(fit['beta'])}"]
        )
        rows.append(
            [f"Its t, lags 21 / 10 / 63, {name.upper()}"]
            + [f"{num(fit['t_lag21'])} / {num(fit['t_lag10'])} / {num(fit['t_lag63'])}"]
        )
    other = summary["without_loss_for_unknown_endings"]
    if other["alpha"]:
        ts = " / ".join(num(other["alpha"][n]["t_lag21"]) for n in ("spy", "ew"))
        rows.append(["Alpha t without the loss for unknown endings, SPY / EW", ts])
    out.append(table(("Figure", "Value"), rows))
    if interval[1] is not None:
        out.append(
            f"This run rules out an average net gain above {pct(interval[1])} a trade, and nothing below it. "
            "FAIL means: not shown to be tradable (section 8)."
        )
    series = summary["facts"]["series"]
    out.append(
        f"Series that stop without a row in the delisting table: {series['stopped_without_a_row']}, "
        f"{series['of_these_silent_for_over_20_sessions']} of them silent for more than 20 sessions. "
        "They are held at their last price without a loss. The table names every series that ends for good, "
        "so these should be halts and known gaps (reading 27). Look at them if there are many."
    )
    out.append(
        table(
            ("What became of the filings", "Number"),
            [[name, num(count, 0)] for name, count in main["status_counts"].items()],
        )
    )
    return "\n\n".join(out)


def neighbour_section(others: dict, main: dict | None) -> str:
    books = ({"H1": as_brief(main)} if main else {}) | {k: as_brief(v) for k, v in others.items()}
    note = "They are never promoted to the main rule."
    return "\n\n".join(["## 2. Neighbours", lines("Setting", books), note])


def cost_section(costs: dict) -> str:
    names = {
        "no_costs": "No costs",
        "x1": "Fixed plan (main)",
        "x1.5": "All costs x 1.5",
        "x2": "All costs x 2",
        "tiered": "Tiered plan",
        "second_spread": "Dearer spreads in 2018-2020 (reading 18)",
    }
    even, size = costs["break_even_cost"], costs["break_even_size"]

    def times(value: float | None) -> str:
        return "never: it loses before costs" if value is None else f"{value:.2f} x the main costs"

    def usd(value: int | None) -> str:
        top = size["tried_to_usd"]
        if value is None:
            return f"none up to USD {top:,}"
        return f"USD {value:,}" + (" or less" if value <= size["tried_from_usd"] else "")

    return "\n\n".join(
        [
            "### Test 2: costs",
            lines("Costs", {names[k]: v for k, v in costs["lines"].items()}),
            table(
                ("Break-even", "Value"),
                [
                    ["Gross gain a trade", pct(even["gross_gain_per_trade"])],
                    ["Costs a trade", pct(even["cost_per_trade"])],
                    ["Costs at which the net profit is zero", times(even["multiplier_net_profit"])],
                    ["Costs at which alpha against SPY is zero", times(even["multiplier_alpha_spy"])],
                    ["Costs at which alpha against EW is zero", times(even["multiplier_alpha_ew"])],
                    ["Position from which on a trade wins", usd(size["break_even_usd_net"])],
                    ["Position from which on it beats EW", usd(size["break_even_usd_over_ew"])],
                ],
            ),
            table(
                ("Position, USD", "Net a trade", "Over EW"),
                [[f"{row['position_usd']:,}", pct(row["net"]), pct(row["over_ew"])] for row in size["table"]],
            ),
            BIG_ORDERS,
        ]
    )


def concentration_section(part: dict) -> str:
    best, few = part["without_best_trades"], part["best_companies"]
    share = few["share_of_net_profit"]
    return "\n\n".join(
        [
            "### Test 3: years, best trades, best companies",
            lines("Year of entry", part["by_year"]),
            lines(
                "",
                {
                    "Without the best 1% of trades": best,
                    "Without the ten best companies": few["without_them"],
                },
            ),
            f"The {best['removed']} best trades made USD {num(best['their_profit_usd'], 0)}. The ten best of "
            f"{few['companies']:,} companies made USD {num(few['profit_of_the_ten_usd'], 0)}, "
            + ("and there is no profit." if share is None else f"{pct(share, 0)} of the profit."),
        ]
    )


def random_section(part: dict) -> str:
    if not part.get("trades_with_a_control"):
        return "### Test 4: random stocks\n\nNo trade has a control."
    rows = [
        [name, pct(p["main"]), pct(p["control"]), f"{pct(p['control_low95'])} to {pct(p['control_high95'])}"]
        + [pct(p["main_minus_control"]), num(p["p_one_sided"], 3)]
        for name, p in (("Net", part["net"]), ("Before costs", part["gross"]))
    ]
    head = ("Gain a trade", "H1", "Control", "95% of the draws", "Difference", "p")
    return "\n\n".join(
        [
            "### Test 4: random stocks",
            table(head, rows),
            f"{part['trades_with_a_control']:,} of {part['trades']:,} trades, {part['draws']:,} draws, "
            f"median {part['stocks_to_choose_from_median']:.0f} stocks to choose from (least "
            f"{part['stocks_to_choose_from_least']}). The p value covers the choice of stocks on the given "
            "dates only, not the luck of the dates.",
        ]
    )


def jump_section(part: dict) -> str:
    out = [
        "### Test 6: equally large moves without an earnings filing within 10 sessions",
        lines("", {"Jumps": part}),
    ]
    if "matched" in part:
        same = part["matched"]
        names = {"net": "Net", "over_spy": "Over SPY", "over_ew": "Over EW"}
        rows = [
            [names[k], pct(v["main"]), pct(v["jumps"]), pct(v["difference"]["mean"])]
            + [pct(v["difference"]["se"]), num(v["difference"]["t"])]
            for k, v in same["gains"].items()
        ]
        out.append(table(("Same length and size", "H1", "Jumps", "Difference", "Error", "t"), rows))
        out.append(
            f"This table uses {same['main_trades']:,} H1 trades ({pct(same['part_of_main_trades'], 0)}) with "
            f"at least 20 jumps of the same window length and size, and {same['jumps']:,} jumps. Median "
            f"move of all jumps {pct(part['median_ear'], 1)}, of all H1 trades "
            f"{pct(part['median_ear_of_main'], 1)}."
        )
    search = ", ".join(f"{k.replace('_', ' ')} {v:,}" for k, v in part["search"].items())
    out.append(f"Search: {search}.")
    out.append(MOMENTUM)
    return "\n\n".join(out)


def fake_section(part: dict, true: dict) -> str:
    names = {"True dates, all large reactions": true, "Fake dates": part}
    facts = (
        f"{part['moved_events_in_pool']:,} moved events pass the price and volume rule, "
        f"{part['thrown_out_near_a_true_event']:,} were thrown out near a true event. Median threshold "
        f"{pct(part['median_threshold'], 1)}, median move of the trades {pct(part['median_ear'], 1)}."
    )
    head = "### Test 7: fake dates, 30 sessions before the real ones"
    return "\n\n".join([head, lines("", names), facts, FAKE_HOW, FAKE_CAN, FAKE_CANNOT])


def exposure_section(checks: dict) -> str:
    part, equal = checks["test_08_exposure"], checks["test_11_equal_weight_per_position"]
    factors, industry, spy = part["factors"], part["industry"], checks["test_09_spy_with_dividends"]
    rows = [
        ["Test 8: market, size and momentum", pct(factors["alpha_per_year"]), num(factors["t_lag21"]), "-"],
        ["Test 8: own industry"]
        + [pct(industry["alpha"]["alpha_per_year"]), num(industry["alpha"]["t_lag21"])]
        + [pct(industry["over_benchmark"]["mean"])],
        ["Test 9: SPY with 70% of its dividends"]
        + [pct(spy["alpha"]["alpha_per_year"]), num(spy["alpha"]["t_lag21"])]
        + [pct(spy["over_benchmark"]["mean"])],
    ]
    for name in ("spy", "ew"):
        rows.append(
            [f"Test 11: equal weight per position, {name.upper()}"]
            + [pct(equal[name]["alpha_per_year"]), num(equal[name]["t_lag21"]), "-"]
        )
    loads = ", ".join(f"{k} {num(v['beta'])} (t {num(v['t'])})" for k, v in factors["loadings"].items())
    return "\n\n".join(
        [
            "### Tests 8, 9 and 11: other yardsticks",
            table(("Yardstick", "Alpha a year", "t, lag 21", "Gain a trade over it"), rows),
            f"Loadings: {loads}. Peers in the own industry for "
            f"{pct(industry['part_of_position_days_with_peers'], 0)} of the position-days, else EW.",
            YARDSTICKS,
        ]
    )


def account_section(accounts: dict) -> str:
    rows = []
    for a in accounts.values():
        if not a["signals"]:
            continue
        own, luck = a["highest_ear_first"], a["random_fillings"]
        for name, label, show in (
            ("trades", "Trades", lambda v: num(v, 0)),
            ("net_profit_usd", "Net profit, USD", lambda v: num(v, 0)),
            ("net_gain_per_year", "A year, of the capital", lambda v: pct(v, 1)),
            ("drawdown", "Largest drawdown", lambda v: pct(v, 1)),
        ):
            cells = [
                show(v) for v in (own[name], luck[name]["low5"], luck[name]["median"], luck[name]["high95"])
            ]
            rows.append([f"{a['slots']} slots, USD {a['capital_usd']:,.0f}: {label}", *cells])
        rows.append(
            [f"{a['slots']} slots: fillings with a loss, with a drawdown over 25%", "-", "-"]
            + [
                f"{pct(luck['share_with_a_loss'], 0)}, {pct(luck['share_with_drawdown_over_25_percent'], 0)}",
                "-",
            ]
        )
    head = ("Account", "Highest EAR first", "Random, 5%", "Random, median", "Random, 95%")
    return "\n\n".join(["## 4. Small accounts", table(head, rows), "They decide nothing (section 3)."])


def check_section(checks: dict) -> str:
    if not checks["main"]["trades"]:
        return "## 3. Tests of section 9\n\nNot one trade, nothing to test."
    names = {
        "not_up": "Earnings not up",
        "unreadable": "Earnings unreadable",
        "any": "All large reactions",
    }
    late = {"H1": checks["main"], "One session later": checks["test_01_entry_one_session_later"]}
    other = {"H1": checks["main"]} | {names[k]: v for k, v in checks["test_05_other_earnings"].items()}
    groups = checks["test_10_groups"]
    return "\n\n".join(
        [
            "## 3. Tests of section 9",
            "They are reported whatever they show and rescue nothing.",
            "### Test 1: entry one session later",
            lines("Entry", late),
            cost_section(checks["test_02_costs"]),
            concentration_section(checks["test_03_concentration"]),
            random_section(checks["test_04_random_control"]),
            "### Test 5: same EAR rule, other earnings",
            lines("Earnings", other),
            jump_section(checks["test_06_jumps_without_filing"]),
            fake_section(checks["test_07_fake_dates"], checks["test_05_other_earnings"]["any"]),
            exposure_section(checks),
            "### Test 10: groups",
            lines("Dollar volume a day, USD", groups["volume"]),
            lines("Price at the entry, USD", groups["price"]),
            lines("Volume, price", groups["both"]),
            account_section(checks["small_accounts"]),
        ]
    )


def write_report(folder: Path) -> Path:
    """Report on whatever parts lie in the folder. Parts of different runs are named as such."""
    parts = {
        name: json.loads((folder / file).read_text(encoding="utf-8"))
        for name, file in FILES.items()
        if (folder / file).is_file()
    }
    if not parts:
        raise FileNotFoundError(f"{folder} holds none of {', '.join(FILES.values())}")
    periods = sorted({part["period"]["name"] for part in parts.values()})
    one = next(iter(parts.values()))
    same = all(
        part["program"] == one["program"]
        and all(one["input"].get(k, v) == v for k, v in part["input"].items())
        for part in parts.values()
    )
    out = [f"# PEAD, {' and '.join(periods)}"]
    if len(periods) > 1 or not same:
        out.append("**WARNING: the parts below come from different periods, programs or input files.**")
    missing = [file for name, file in FILES.items() if name not in parts]
    if missing:
        out.append(f"Not run yet: {', '.join(missing)}.")
    out.append(
        "Gains are parts of a USD 1,280 position, after costs unless stated. Errors are grouped by entry "
        "month. Over SPY, over EW: minus what the same dollars made there over the same hours."
    )
    summary = parts.get("summary")
    if summary:
        out.append(main_section(summary))
    others = parts.get("neighbours", {}).get("neighbours") or (summary or {}).get("neighbours")
    if others:
        out.append(neighbour_section(others, summary["main"] if summary else None))
    if "checks" in parts:
        out.append(check_section(parts["checks"]["checks"]))
    path = folder / "report.md"
    path.write_text("\n\n".join(out) + "\n", encoding="utf-8", newline="\n")
    return path
