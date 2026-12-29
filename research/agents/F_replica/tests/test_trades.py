"""Trade ledger: one example worked out by hand, a second simulator in plain loops, and single situations."""
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
from helpers import SESS, Naive, cuts, event, frame, market, period

from replica import bench
from replica.config import HAIRCUT_NASDAQ, HAIRCUT_OTHER, MAIN, Setting
from replica.costs import SpreadTable
from replica.market import Market
from replica.study import daily
from replica.trades import Run, run

R = 1000                                     # reaction session in most tests; entry is session 1001
SHORT = replace(MAIN, hold=2)


def spy(a: int, z: int) -> dict[int, tuple[float, float]]:
    return {t: (100.0 + t % 7, 100.5 + t % 5) for t in range(a, z + 1)}


def flat(a: int, z: int, p: float = 50.0) -> dict[int, tuple[float, float]]:
    return dict.fromkeys(range(a, z + 1), (p, p))


def go(m: Market, events: list[dict], s: Setting = MAIN, last: int | None = None) -> Run:
    return run(m, frame(events), s, period(R - 60, m.end if last is None else last), cuts())


def table(m: Market, r: Run) -> pd.DataFrame:
    b = bench.spy(m)
    return daily(m, r, b, b)


def test_worked_by_hand() -> None:
    prices = {'SPY': {999: (99, 99), 1000: (100, 100), 1001: (101, 102), 1002: (102, 103.02),
                      1003: (104, 90)},
              'A': {999: (45, 45), 1000: (47, 48), 1001: (50, 51), 1002: (51.5, 52), 1003: (53, 10)}}
    m = market(prices, 1003, bps=10)
    r = go(m, [event(m, 'A', R)], SHORT)
    t = r.trades.iloc[0]
    assert (t.shares, t.entry_price, t.exit_price, t.gross) == (25, 50, 53, 75)
    assert t.fee_in == pytest.approx(1.000075)
    assert t.spread_in == pytest.approx(1.25)
    assert t.fee_out == pytest.approx(1.00 + 0.027295 + 0.004875 + 0.000075)
    assert t.spread_out == pytest.approx(1.325)
    assert t.net == pytest.approx(75 - 2.250075 - 2.357245)
    d = table(m, r)
    assert d.pnl.tolist() == pytest.approx([22.749925, 25.0, 25 - 2.357245])
    assert (d.E * 128_000).tolist() == pytest.approx([0, 1275, 1300])
    assert (d.X_spy * 128_000).tolist() == pytest.approx(
        [1250 * (102 / 101 - 1), 1275 * (103.02 / 102 - 1), 1300 * (104 / 103.02 - 1)])


def random_market(seed: int, bps: float,
                  surcharge: tuple[float, float] = (0, 0)) -> tuple[Market, list[dict]]:
    """Nine stocks, 260 sessions, with days without a trade, halts, splits, takeovers and bankruptcies."""
    rng = np.random.default_rng(seed)
    a, z = 900, 1160
    prices, adj, gone = {'SPY': {}}, {}, {}
    p = 100.0
    for t in range(a, z + 1):
        o = p * np.exp(rng.normal(0, .005))
        p = o * np.exp(rng.normal(0, .01))
        prices['SPY'][t] = (o, p)
    for i in range(9):
        name, p, f = f'S{i}', float(rng.uniform(6, 200)), 1.0
        prices[name], adj[name] = {}, {}
        end = int(rng.integers(a + 80, z)) if i % 3 == 0 else z
        halt = int(rng.integers(a + 70, z - 30)) if i % 4 == 1 else 10**6
        for t in range(a, end + 1):
            if rng.random() < .02:
                g = float(rng.choice([2, 3, .1, .5]))
                f, p = f * g, p / g
                adj[name][t] = f
            o = p * np.exp(rng.normal(0, .01))
            p = o * np.exp(rng.normal(0, .02))
            if rng.random() < .05 or halt <= t < halt + 25 or (i == 5 and t > z - 25):    # 5 never reopens
                continue
            prices[name][t] = (None if rng.random() < .03 else o, None if rng.random() < .03 else p)
        if i % 3 == 0:
            gone[name] = (max(prices[name]), float(rng.choice([0, .3, .55])))
    m = market(prices, z, adj, gone=gone, bps=bps, surcharge=surcharge)
    events = [event(m, f'S{rng.integers(0, 9)}', int(r), round(rng.uniform(.06, .3), 2), acc=f'x{k:03}')
              for k, r in enumerate(np.sort(rng.integers(a + 61, z - 5, 70)))]
    return m, events


@pytest.mark.parametrize('at_close', [False, True])
@pytest.mark.parametrize('seed', range(12))
def test_against_the_plain_simulator(seed: int, at_close: bool) -> None:
    m, events = random_market(seed, 7.0, (4.0, 2.5))
    s = Setting(hold=(5, 20)[seed % 2], slots=(3, 100)[seed % 3 == 0], at_close=at_close, capital=10_000.0)
    r = go(m, events, s)
    done, day = Naive(m, 10_000.0, s.slots, s.hold, at_close, 7.0, (4.0, 2.5)).run(events, R - 60, m.end)
    t = r.trades
    assert len(t) > 8
    assert {k: v[0] for k, v in done.items()} == dict(zip(t.accession, SESS.exact(t.exit_date), strict=True))
    assert t.net.tolist() == pytest.approx([done[k][1] for k in t.accession], abs=1e-8)
    b = bench.spy(m)
    d = table(m, r)
    at = SESS.exact(d.date.to_numpy())
    assert d.pnl.tolist() == pytest.approx([day[i]['pnl'] for i in at], abs=1e-8)
    assert d.E.tolist() == pytest.approx([day[i]['E'] for i in at], abs=1e-12)
    back = {'oc': b.oc, 'cc': b.cc, 'co': b.co}
    x = [sum(v * back[k][i] for k, v in day[i]['parts']) / 10_000 for i in at]
    assert d.X_spy.tolist() == pytest.approx(x, abs=1e-12)
    assert t.net.sum() == pytest.approx(d.pnl.sum(), abs=1e-7)    # trades and days add up
    assert set(t.exit_kind) <= {'sold', 'delisted', 'period_end'}


def test_the_random_markets_contain_every_kind_of_exit() -> None:
    kinds, ratios = set(), set()
    for seed in range(12):
        m, events = random_market(seed, 7.0)
        t = go(m, events, Setting(hold=20)).trades
        kinds |= set(t.exit_kind)
        ratios |= set(np.sign(np.round(t.shares_out / t.shares, 9) - 1))
        late = SESS.exact(t.exit_date) - SESS.exact(t.entry_date)
        kinds |= {'late'} if (late > 20).any() else set()
    assert kinds == {'sold', 'delisted', 'period_end', 'late'}
    assert ratios == {-1.0, 0.0, 1.0}    # reverse split, none, forward split


@pytest.mark.parametrize('at_close', [False, True])
def test_a_copy_of_spy_earns_exactly_x(at_close: bool) -> None:
    m, _ = random_market(1, 0.0)
    prices = {n: {int(k) % 8192: (o, c) for k, o, c in zip(m.bars.key, m.bars.open, m.bars.close, strict=True)
                  if k // 8192 == 0} for n in ('SPY', 'COPY')}
    m = market(prices, 1160)
    s = replace(MAIN, cost_mult=0.0, at_close=at_close)
    r = go(m, [event(m, 'COPY', R), event(m, 'COPY', R + 30)], s)
    d = table(m, r)
    assert len(r.trades) == 2
    assert d.y.tolist() == pytest.approx(d.X_spy.tolist(), abs=1e-15)


@pytest.mark.parametrize('ratio', [2.0, 1.5, 0.1])
@pytest.mark.parametrize('when', [R - 5, R + 1, R + 2, R + 11, R + 21])
def test_split_changes_nothing_but_the_share_count(ratio: float, when: int) -> None:
    rng = np.random.default_rng(5)
    path = {t: tuple(60 * np.exp(rng.normal(0, .1, 2))) for t in range(R - 60, R + 25)}
    plain = {'SPY': spy(R - 60, R + 24), 'A': path}
    split = {'SPY': plain['SPY'], 'A': {t: (o / ratio, c / ratio) if t >= when else (o, c)
                                        for t, (o, c) in path.items()}}
    one, two = market(plain, R + 24), market(split, R + 24, {'A': {when: ratio}})
    s = replace(MAIN, cost_mult=0.0)
    a, b = (go(m, [event(m, 'A', R)], s).trades.iloc[0] for m in (one, two))
    assert b.net_pct == pytest.approx(a.net_pct, rel=1e-12)    # also with other whole-share counts
    inside = R + 1 < when <= R + 21
    assert b.shares_out / b.shares == pytest.approx(ratio if inside else 1.0)
    if when > R + 1:
        assert (b.shares, b.net) == (a.shares, pytest.approx(a.net))


@pytest.mark.parametrize('loss', [0.0, HAIRCUT_OTHER, HAIRCUT_NASDAQ])
def test_delisting(loss: float) -> None:
    """Last trade in session 1007 at 40; the money (less the loss) arrives at the next open."""
    a = flat(R - 60, R + 7) | {R + 7: (44.0, 40.0)}
    m = market({'SPY': spy(R - 60, R + 30), 'A': a}, R + 30, gone={'A': (R + 7, loss)})
    r = go(m, [event(m, 'A', R)], replace(MAIN, cost_mult=0.0))
    t = r.trades.iloc[0]
    assert (t.exit_kind, SESS.exact(t.exit_date)) == ('delisted', R + 8)
    assert (t.exit_price, t.delist_loss) == (40, loss)                      # section 12a, reading 35
    assert t.net == pytest.approx(25 * (40 * (1 - loss) - 50))
    d = table(m, r)
    assert d.pnl.iloc[-1] == pytest.approx(-25 * 40 * loss)
    assert d.pnl.iloc[-2] == pytest.approx(-250)
    assert d.X_spy.iloc[-1] * 128_000 == pytest.approx(1000 * bench.spy(m).co[R + 8])


def test_halt_keeps_the_last_price_and_sells_at_the_next_trade() -> None:
    a = flat(R - 60, R + 15) | {R + 15: (50.0, 48.0)} | flat(R + 26, R + 40, 30.0)
    m = market({'SPY': spy(R - 60, R + 40), 'A': a}, R + 40)
    r = go(m, [event(m, 'A', R)], replace(MAIN, cost_mult=0.0))
    t, d = r.trades.iloc[0], table(m, r)
    assert (t.exit_kind, SESS.exact(t.exit_date), t.exit_price) == ('sold', R + 26, 30)
    assert d.pnl.iloc[15:25].tolist() == [0.0] * 10
    assert d.E.iloc[20] == pytest.approx(25 * 48 / 128_000)


def test_halt_over_the_end_of_the_period_is_closed_at_the_last_price() -> None:
    a = flat(R - 60, R + 15) | {R + 15: (50.0, 48.0)} | flat(R + 26, R + 40, 1.0)
    m = market({'SPY': spy(R - 60, R + 40), 'A': a}, R + 40)
    t = go(m, [event(m, 'A', R)], replace(MAIN, cost_mult=0.0), last=R + 23).trades.iloc[0]
    assert (t.exit_kind, SESS.exact(t.exit_date), t.exit_price) == ('period_end', R + 23, 48)


def test_no_position_without_a_trade_or_a_whole_share() -> None:
    a = flat(R - 60, R + 30)
    no_open = a | {R + 1: (None, 50.0)}
    absent = {t: v for t, v in a.items() if t != R + 1}
    dear = flat(R - 60, R + 30, 1280.0001)
    just = flat(R - 60, R + 30, 1280.0)
    m = market({'SPY': spy(R - 60, R + 30), 'A': no_open, 'B': absent, 'C': dear, 'D': just}, R + 30)
    r = go(m, [event(m, n, R) for n in 'ABCD'])
    assert r.trades.sid.tolist() == ['D']
    assert r.trades.shares.tolist() == [1]
    assert (r.skipped['no price at entry'], r.skipped['no share affordable']) == (2, 1)


def test_period_borders() -> None:
    m = market({'SPY': spy(R - 60, R + 60), 'A': flat(R - 60, R + 60)}, R + 60)
    for last, n in ((R + 20, 0), (R + 21, 1)):                              # planned exit = R + 21
        assert len(go(m, [event(m, 'A', R)], last=last).trades) == n
    for first, n in ((R - 1, 1), (R, 0)):                                   # base session = R - 1
        assert len(run(m, frame([event(m, 'A', R)]), MAIN, period(first, R + 60), cuts()).trades) == n


def test_slots_highest_ear_first_and_stable_ties() -> None:
    names = [f'S{i}' for i in range(6)]
    m = market({'SPY': spy(R - 60, R + 60)} | {n: flat(R - 60, R + 60) for n in names}, R + 60)
    ear = [.10, .30, .20, .20, .20, .06]
    events = [event(m, n, R, e, acc=f'{9 - i}') for i, (n, e) in enumerate(zip(names, ear, strict=True))]
    for order in (events, events[::-1]):
        assert sorted(go(m, order, replace(MAIN, slots=3)).trades.sid) == ['S1', 'S3', 'S4']  # tie: accession


def test_exits_come_before_entries_at_the_same_open() -> None:
    m = market({'SPY': spy(R - 60, R + 60), 'A': flat(R - 60, R + 60), 'B': flat(R - 60, R + 60)}, R + 60)
    one = replace(MAIN, slots=1)
    assert len(go(m, [event(m, 'A', R), event(m, 'B', R + 20)], one).trades) == 2      # A leaves at R + 21
    assert len(go(m, [event(m, 'A', R), event(m, 'B', R + 19)], one).trades) == 1


def test_one_position_per_company() -> None:
    m = market({'SPY': spy(R - 60, R + 60), 'A': flat(R - 60, R + 60), 'B': flat(R - 60, R + 60)}, R + 60)
    two = [event(m, 'A', R, cik=7), event(m, 'B', R + 5, cik=7)]
    assert go(m, two).trades.sid.tolist() == ['A']
    two = [event(m, 'A', R, cik=7), event(m, 'B', R + 20, cik=7)]
    assert go(m, two).trades.sid.tolist() == ['A', 'B']


def test_signal_must_be_above_zero_and_above_the_threshold() -> None:
    names = [f'S{i}' for i in range(4)]
    m = market({'SPY': spy(R - 60, R + 60)} | {n: flat(R - 60, R + 60) for n in names}, R + 60)
    ev = frame([event(m, n, R, e) for n, e in zip(names, (.05, .0501, -.01, 0.0), strict=True)])
    p = period(R - 60, R + 60)
    assert run(m, ev, MAIN, p, cuts(.05)).trades.sid.tolist() == ['S1']
    assert run(m, ev, MAIN, p, cuts(-.05)).trades.sid.tolist() == ['S0', 'S1']
    ev['up'] = [True, False, True, True]
    assert len(run(m, ev, MAIN, p, cuts(.05)).trades) == 0


def test_entry_before_the_news_stops_the_run() -> None:
    m = market({'SPY': spy(R - 60, R + 60), 'A': flat(R - 60, R + 60)}, R + 60)
    bad = event(m, 'A', R) | {'acc_ns': SESS.open_ns[R + 1]}
    with pytest.raises(AssertionError, match='before the news'):
        go(m, [bad])


OPEN, AUCTION = 1.75, 1.50        # 1250 USD at 10 + 4 bp in the first minutes, at 10 + 2 bp in an auction


@pytest.mark.parametrize(('at_close', 'last_bar', 'until', 'kind', 'spread_in', 'spread_out'), [
    (False, R + 60, R + 60, 'sold', OPEN, OPEN), (True, R + 60, R + 60, 'sold', AUCTION, AUCTION),
    (False, R + 5, R + 60, 'delisted', OPEN, OPEN), (True, R + 5, R + 60, 'delisted', AUCTION, AUCTION),
    (False, R + 5, R + 30, 'period_end', OPEN, OPEN),
    (True, R + 5, R + 30, 'period_end', AUCTION, AUCTION)])
def test_kind_of_fill(at_close: bool, last_bar: int, until: int, kind: str, spread_in: float,
                      spread_out: float) -> None:
    """Section 12a, reading 32: every order of the main rule pays the surcharge of the first minutes, every
    order of N4 the one of the auction, also a delisting and what is closed at the end of a period. In the
    Tiered plan 25 shares cost 0.075 at the exchange in the open and 0.04 in an auction."""
    gone = {'A': (last_bar, 0.0)} if kind == 'delisted' else {}
    m = market({'SPY': spy(R - 60, R + 60), 'A': flat(R - 60, last_bar)}, until, gone=gone, bps=10,
               surcharge=(4, 2))
    t = go(m, [event(m, 'A', R)], replace(MAIN, at_close=at_close)).trades.iloc[0]
    assert (t.exit_kind, t.spread_in) == (kind, pytest.approx(spread_in))
    assert t.spread_out == pytest.approx(spread_out)
    t = go(m, [event(m, 'A', R)], replace(MAIN, at_close=at_close, plan='tiered')).trades.iloc[0]
    rest = .35 + .0002583 + .005 + .000075                   # commission, pass-through, clearing, audit
    venue = {OPEN: .075, AUCTION: .04}
    assert t.fee_in == pytest.approx(rest + venue[spread_in])
    assert t.fee_out == pytest.approx(rest + venue[spread_out] + .02575 + .004875)


def test_spread_by_year_of_the_fill_and_volume_at_the_base() -> None:
    """Bought in December 2009, sold in January 2010. The volume at b is 100 million, half way in the logs
    between 10 million and 1 billion: 2009 sqrt(40 x 10) = 20 bp, 2010 sqrt(80 x 20) = 40 bp. Second model:
    1 bp, half a cent."""
    r = int(np.flatnonzero(SESS.day == np.datetime64('2009-12-14'))[0])
    m = market({'SPY': spy(r - 60, r + 30), 'A': flat(r - 60, r + 30)}, r + 30)
    volume, none = [1e7, 1e9], [1e-300, 1e-300]
    m = replace(m, spread=SpreadTable({
        ('main', 2009): np.log([volume, [40, 10], none, none]),
        ('main', 2010): np.log([volume, [80, 20], none, none]),
        ('second', 2009): np.log([[1e7], *[[1e-300]] * 3]),
        ('second', 2010): np.log([[1e7], *[[1e-300]] * 3])}))
    ev = [event(m, 'A', r) | {'dv60': 1e8}]
    p = period(r - 60, r + 30)
    t = run(m, frame(ev), MAIN, p, cuts()).trades.iloc[0]
    assert (str(t.entry_date)[:4], str(t.exit_date)[:4]) == ('2009', '2010')
    assert (t.spread_in, t.spread_out) == (pytest.approx(2.50), pytest.approx(5.00))
    t = run(m, frame(ev), replace(MAIN, spread='second'), p, cuts()).trades.iloc[0]
    assert (t.spread_in, t.spread_out) == (pytest.approx(.125), pytest.approx(.125))    # half a cent a share


def test_delay_and_costs_on_both_sides() -> None:
    m = market({'SPY': spy(R - 60, R + 60), 'A': flat(R - 60, R + 60)}, R + 60, bps=10)
    base, late = (go(m, [event(m, 'A', R)], replace(MAIN, delay=k)).trades.iloc[0] for k in (0, 1))
    assert SESS.exact(late.entry_date) - SESS.exact(base.entry_date) == 1
    assert SESS.exact(late.exit_date) - SESS.exact(base.exit_date) == 1
    assert base.gross == 0
    assert base.net == pytest.approx(-(1 + 1.25 + 1 + 1250 * 20.6e-6 + 25 * .000195 + 1.25 + 50 * .000003))
    double = go(m, [event(m, 'A', R)], replace(MAIN, cost_mult=2.0)).trades.iloc[0]
    assert double.net == pytest.approx(2 * base.net)
