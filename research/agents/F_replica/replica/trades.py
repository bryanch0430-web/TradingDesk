"""Fills, slots and a long ledger with one row per trade and day."""
import heapq
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .config import Period, Setting
from .costs import fees
from .events import above, signals
from .market import NEVER, Market

SOLD, DELISTED, PERIOD_END = 0, 1, 2
KIND = np.array(['sold', 'delisted', 'period_end'])
NONE, BOUGHT, HELD, LEFT = 0, 1, 2, 3    # which hours of the day the position was exposed


@dataclass(frozen=True)
class Fills:
    sid: np.ndarray
    e: np.ndarray
    x: np.ndarray          # session of the actual exit
    kind: np.ndarray
    auction_in: np.ndarray     # filled at the closing price (section 12a, reading 17)
    auction_out: np.ndarray
    p_in: np.ndarray
    p_out: np.ndarray      # per share of the day of the last price, after any delisting loss
    adj_in: np.ndarray
    ratio: np.ndarray      # shares at exit per share bought
    ok: np.ndarray

    def pick(self, keep: np.ndarray) -> 'Fills':
        return Fills(**{k: v[keep] for k, v in self.__dict__.items()})


def fill(m: Market, sid: np.ndarray, e: np.ndarray, hold: int, last: int, at_close: bool = False) -> Fills:
    """Entry on session e, exit at the first price from session e + hold on, or by delisting.

    A delisted stock is paid out at the open of the session after its last trade. A position that cannot be
    sold before the period ends is closed at its last price at the close of the last session.
    """
    b = m.bars
    row = b.at(sid, e)
    p_in = np.where(row >= 0, (b.close if at_close else b.open)[row], np.nan)
    gone = m.last_day[sid]
    ok = np.isfinite(p_in) & (e + hold <= last) & (gone >= e)
    out = b.first_from(sid, e + hold, at_close)
    t_out = np.where(out >= 0, b.session(out), NEVER)
    dead = gone < t_out
    x = np.where(dead, np.minimum(gone, NEVER - 1) + 1, t_out)
    kind = np.where(x > last, PERIOD_END, np.where(dead, DELISTED, SOLD))
    x = np.minimum(x, last)
    lastrow = b.last_to(sid, np.where(dead, np.minimum(gone, last), last))
    lastrow = np.where((lastrow >= 0) & (b.session(lastrow) >= e), lastrow, -1)
    p_last = np.where(lastrow >= 0, b.close[lastrow], p_in)
    p_sold = np.where(out >= 0, (b.close if at_close else b.open)[out], np.nan)
    p_out = np.where(kind == SOLD, p_sold, p_last * np.where(kind == DELISTED, 1 - m.haircut[sid], 1.0))
    end = np.where(kind == SOLD, out, np.where(lastrow >= 0, lastrow, row))
    adj_in = np.where(row >= 0, b.adj[row], np.nan)
    auction_out = (kind == PERIOD_END) | ((kind == SOLD) & at_close)
    return Fills(sid, e, x, kind, np.full(len(e), at_close), auction_out, p_in, p_out, adj_in,
                 b.adj[end] / adj_in, ok)


def whole_shares(position: float, price: np.ndarray) -> np.ndarray:
    """floor(position / opening price); 0 where there is no price."""
    return np.floor(position / np.where(np.isfinite(price), price, np.inf))


def settle(m: Market, f: Fills, dv: np.ndarray, s: Setting) -> dict[str, np.ndarray]:
    """Whole shares, and the cost of both sides in USD."""
    n0 = whole_shares(s.position, f.p_in)
    n1 = n0 * f.ratio
    year = m.sess.day.astype('datetime64[Y]').astype(np.int64) + 1970
    mult = s.cost_mult
    out = {'shares': n0, 'shares_out': n1, 'invested': n0 * f.p_in, 'gross': n1 * f.p_out - n0 * f.p_in}
    out['fee_in'] = mult * fees(n0, f.p_in, False, s.plan, f.auction_in)
    out['fee_out'] = mult * fees(n1, f.p_out, True, s.plan, f.auction_out)
    bps_in = m.spread.half_spread(s.spread, year[f.e], dv, f.p_in, f.auction_in)
    bps_out = m.spread.half_spread(s.spread, year[f.x], dv, f.p_out, f.auction_out)
    out['spread_in'] = mult * out['invested'] * bps_in / 1e4
    out['spread_out'] = mult * n1 * f.p_out * bps_out / 1e4
    out['cost'] = out['fee_in'] + out['fee_out'] + out['spread_in'] + out['spread_out']
    out['net'] = out['gross'] - out['cost']
    return out


def allocate(e: np.ndarray, x: np.ndarray, first: np.ndarray, cik: np.ndarray, slots: int) -> np.ndarray:
    """Which signals get a slot. `first` = order of preference inside a session (lower goes first)."""
    taken = np.zeros(len(e), bool)
    busy: list[tuple[int, int]] = []
    held: set[int] = set()
    el, xl, cl = e.tolist(), x.tolist(), cik.tolist()
    for i in np.lexsort((first, e)).tolist():
        while busy and busy[0][0] <= el[i]:           # exits before entries at the same open
            held.discard(heapq.heappop(busy)[1])
        if len(busy) < slots and cl[i] not in held:
            heapq.heappush(busy, (xl[i], cl[i]))
            held.add(cl[i])
            taken[i] = True
    return taken


@dataclass(frozen=True)
class Ledger:
    trade: np.ndarray
    t: np.ndarray
    value: np.ndarray      # value at the previous close, or at the opening price on the day of purchase
    pnl: np.ndarray
    hours: np.ndarray


def ledger(m: Market, f: Fills, s: dict[str, np.ndarray], at_close: bool) -> Ledger:
    n = f.x - f.e + 1
    i = np.repeat(np.arange(len(n)), n)
    first = np.r_[0, np.cumsum(n)[:-1]].astype(np.int64)
    k = np.arange(len(i)) - first[i]
    t = f.e[i] + k
    is_first, is_last = k == 0, k == n[i] - 1
    row = m.bars.last_to(f.sid[i], t)
    ok = (row >= 0) & (m.bars.session(row) >= f.e[i])
    cost0 = s['shares'] * f.p_in
    mark = np.where(ok, s['shares'][i] * m.bars.close[row] * m.bars.adj[row] / f.adj_in[i], cost0[i])
    mark = np.where(is_last, (s['shares_out'] * f.p_out)[i], mark)
    before = np.where(is_first, cost0[i], np.r_[0.0, mark[:-1]])
    pnl = mark - before
    pnl -= np.where(is_first, (s['fee_in'] + s['spread_in'])[i], 0.0)
    pnl -= np.where(is_last, (s['fee_out'] + s['spread_out'])[i], 0.0)
    hours = np.where(is_first, NONE if at_close else BOUGHT, HELD)
    leaves_at_open = (f.kind == DELISTED) | ((f.kind == SOLD) & (not at_close))
    return Ledger(i, t, before, pnl, np.where(is_last & leaves_at_open[i], LEFT, hours))


@dataclass(frozen=True)
class Run:
    setting: Setting
    trades: pd.DataFrame
    ledger: Ledger
    skipped: dict[str, int]


def in_period(m: Market, a: pd.DataFrame, s: Setting, period: Period) -> tuple[pd.DataFrame, int]:
    """Events with b in the period and a planned exit by its end; and how many the second rule drops."""
    a = a[a.b >= m.sess.first_on_or_after(period.first_base)]
    a = a.assign(e=a.R + 1 + s.delay)
    fits = a.e + s.hold <= int(m.sess.last_on_or_before(period.last_exit))
    return a[fits].reset_index(drop=True), int(np.sum(~fits))


def candidates(m: Market, events: pd.DataFrame, s: Setting, period: Period,
               cuts: dict[int, float] | None = None) -> tuple[pd.DataFrame, Fills, dict[str, int]]:
    """Signals of the period that can be bought, with their fills, before slots are given out."""
    last = int(m.sess.last_on_or_before(period.last_exit))
    if last > m.end:
        raise ValueError('prices are not loaded to the end of the period')
    a, late = in_period(m, above(events, s, cuts), s, period)
    sig = signals(a, s.group)
    skipped = {'signals': len(sig), 'above the cut-off, exit after the period': late}
    f = fill(m, sig.sid.to_numpy(), sig.e.to_numpy(), s.hold, last, s.at_close)
    affordable = whole_shares(s.position, f.p_in) >= 1
    skipped['no price at entry'] = int(np.sum(~f.ok))
    skipped['no share affordable'] = int(np.sum(f.ok & ~affordable))
    keep = f.ok & affordable
    return sig[keep].reset_index(drop=True), f.pick(keep), skipped


def run(m: Market, events: pd.DataFrame, s: Setting, period: Period,
        cuts: dict[int, float] | None = None) -> Run:
    sig, f, skipped = candidates(m, events, s, period, cuts)
    pref = np.empty(len(sig), np.int64)
    pref[np.lexsort((sig.sid, sig.accession.to_numpy(str), -sig.ear))] = np.arange(len(sig))
    take = allocate(f.e, f.x, pref, sig.cik.to_numpy(), s.slots)
    skipped['no slot or company already held'] = int(np.sum(~take))
    return book(m, sig[take].reset_index(drop=True), f.pick(take), s, skipped)


def check_public(m: Market, sig: pd.DataFrame, f: Fills) -> None:
    """Stops the run if any entry comes before the news could be known. Made-up dates are not checked."""
    known = sig.known.to_numpy(bool)
    before = np.where(known, m.sess.open_ns[f.e] > sig.acc_ns.to_numpy(np.int64),
                      m.sess.day[f.e - 1] > sig.filing_day.to_numpy().astype('datetime64[D]'))
    if not np.all(before | ~sig.real.to_numpy(bool)):
        raise AssertionError('entry before the news was public')


def book(m: Market, sig: pd.DataFrame, f: Fills, s: Setting, skipped: dict[str, int]) -> Run:
    check_public(m, sig, f)
    c = settle(m, f, sig.dv60.to_numpy(float), s)
    day = m.sess.day
    t = pd.DataFrame({
        'accession': sig.accession, 'cik': sig.cik, 'sid': m.sids[f.sid],
        'b_date': day[sig.b], 'R_date': day[sig.R], 'entry_date': day[f.e], 'exit_date': day[f.x],
        'exit_kind': KIND[f.kind], 'ear': sig.ear,
        'threshold': sig.threshold, 'surprise': sig.kind, 'dv60': sig.dv60, 'close_b': sig.close_b,
        'entry_price': f.p_in, 'exit_price': f.p_out, **c, 'net_pct': 100 * c['net'] / c['invested']})
    return Run(s, t, ledger(m, f, c, s.at_close), skipped)
