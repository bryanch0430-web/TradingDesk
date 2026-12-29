"""Signals -> trades: entry, exit, splits, halts, delistings, slots, and the cash flows of every trade."""

import heapq

import numpy as np
import pandas as pd

from pead.costs import order_cost
from pead.loaders import Inputs
from pead.market import TICKS, Endings, Floats, Ints, Panel
from pead.settings import Settings
from pead.signals import SIGNAL

TRADED = "traded"
PERIOD_END = "period_end"
COST_FILL = {"open": "open", "close": "auction"}  # the fill type belongs to the rule, not to the order (17)


def make_trades(
    data: Inputs, signals: pd.DataFrame, end: Endings, rule: Settings
) -> tuple[pd.DataFrame, pd.Series]:
    """The trades in the order of entry, and the final status of every filing."""
    todo, status = candidates(data, signals, end, rule)
    verdict = fill_slots(todo["e"].to_numpy(), todo["x"].to_numpy(), todo["cik"].to_numpy(), rule.slots)
    status[todo.index] = verdict
    return cash_flows(data, todo[verdict == TRADED].reset_index(drop=True), end, rule), status


def candidates(
    data: Inputs, signals: pd.DataFrame, end: Endings, rule: Settings
) -> tuple[pd.DataFrame, pd.Series]:
    """Signals that can be bought, with shares and exit, in the order of the slots; and the status so far."""
    panel, last = data.panel, data.panel.length - 1
    status = signals["status"].copy()
    todo = signals[status == SIGNAL].sort_values(["e", "ear", "accession"], ascending=[True, False, True])

    late = todo["e"] + rule.hold > last
    status[todo.index[late]] = "planned_exit_after_the_period"
    todo = todo[~late]
    price = panel.ticks(rule.fill, todo["sec"].to_numpy(), todo["e"].to_numpy())
    status[todo.index[price == 0]] = "no_price_at_entry"
    todo, price = todo[price > 0], price[price > 0]
    shares = rule.position_usd * TICKS // price
    status[todo.index[shares == 0]] = "no_whole_share"
    todo, price, shares = todo[shares > 0], price[shares > 0], shares[shares > 0]
    exits, kind = find_exits(panel, end, todo["sec"].to_numpy(), todo["e"].to_numpy() + rule.hold, rule.fill)
    return todo.assign(shares=shares, entry_ticks=price, x=exits, exit_kind=kind), status


def find_exits(panel: Panel, end: Endings, sec: Ints, planned: Ints, field: str) -> tuple[Ints, np.ndarray]:
    """First session from the planned one with a price; earlier if delisted; at the latest the period end."""
    exits, kind = planned.astype(np.int64), np.full(len(sec), "", object)
    gone = end.session[sec]
    i, now = np.arange(len(sec)), 0
    while len(i):
        over = exits[i] >= panel.length
        kind[i[over]], exits[i[over]] = PERIOD_END, panel.length - 1
        i = i[~over]
        out = gone[i] <= exits[i]
        kind[i[out]], exits[i[out]] = end.reason[sec[i[out]]], gone[i[out]]
        i = i[~out]
        sold = panel.ticks(field, sec[i], exits[i]) > 0
        kind[i[sold]] = "planned" if now == 0 else "late"
        i = i[~sold]
        exits[i] += 1
        now += 1
    return exits, kind


def fill_slots(entry: Ints, exits: Ints, cik: Ints, slots: int) -> np.ndarray:
    """Signals come in the order of entry session, EAR from high to low, accession number.

    Exits of a session go first. A company that is still held is skipped and takes no slot.
    """
    verdict = np.full(len(entry), TRADED, object)
    held: list[tuple[int, int]] = []
    companies: set[int] = set()
    for i, (start, stop, company) in enumerate(
        zip(entry.tolist(), exits.tolist(), cik.tolist(), strict=True)
    ):
        while held and held[0][0] <= start:
            companies.remove(heapq.heappop(held)[1])
        if company in companies:
            verdict[i] = "company_already_held"
        elif len(held) >= slots:
            verdict[i] = "no_free_slot"
        else:
            heapq.heappush(held, (stop, company))
            companies.add(company)
    return verdict


def exit_terms(
    panel: Panel, trades: pd.DataFrame, end: Endings, rule: Settings
) -> tuple[Floats, Floats, Floats]:
    """Real price per share before the delisting loss, split factor at the exit, and the part received.

    A delisting pays `left` of the last price (reading 35 writes the last price itself); a period end pays
    the last price. The last price is the entry price if there was no close since.
    """
    sec, e, x = (trades[c].to_numpy() for c in ("sec", "e", "x"))
    kind = trades["exit_kind"].to_numpy(object)
    sold = np.isin(kind, ("planned", "late"))
    row = np.where(sold, panel.row[sec, x], panel.last[sec, x])
    fresh = panel.session[row] >= e
    ticks = np.where(sold, getattr(panel, rule.fill)[row], panel.close[row])
    price = np.where(fresh, ticks, trades["entry_ticks"]) / TICKS
    factor = np.where(fresh, panel.adj[row], panel.factor(sec, e))
    left = np.where(sold | (kind == PERIOD_END), 1.0, end.left[sec])
    return price, factor, left


def cash_flows(data: Inputs, trades: pd.DataFrame, end: Endings, rule: Settings) -> pd.DataFrame:
    """Money paid and received. The ledger values the same trades by daily marks; both must agree."""
    panel, days = data.panel, data.sessions.days
    factor_in = panel.factor(trades["sec"].to_numpy(), trades["e"].to_numpy())
    price_in = trades["entry_ticks"].to_numpy() / TICKS
    price_out, factor_out, left = exit_terms(panel, trades, end, rule)
    price_received = price_out * left
    shares = trades["shares"].to_numpy(float)
    shares_out = shares * factor_out / factor_in
    volume = trades["dollar_volume"].to_numpy()  # at b: known at the entry, and one figure for both sides
    entry_day, exit_day = days[trades["e"]], days[trades["x"]]
    how = (COST_FILL[rule.fill], data.spreads[rule.spread], rule.plan, rule.cost_mult)
    buy = order_cost(False, shares, price_in, entry_day, volume, *how)
    sell = order_cost(True, shares_out, price_received, exit_day, volume, *how)
    paid, received = shares * price_in, shares_out * price_received
    net = received - paid - buy["total"] - sell["total"]
    return trades.assign(
        entry_day=entry_day,
        exit_day=exit_day,
        planned_exit_day=days[trades["e"] + rule.hold],
        entry_price=price_in,
        exit_price=price_out,
        delist_loss=1.0 - left,
        exit_shares=shares_out,
        paid=paid,
        received=received,
        **{f"entry_{name}": part for name, part in buy.items()},
        **{f"exit_{name}": part for name, part in sell.items()},
        gross=received - paid,
        cost=buy["total"] + sell["total"],
        net=net,
        net_on_paid=net / paid,
        net_on_position=net / rule.position_usd,
    )
