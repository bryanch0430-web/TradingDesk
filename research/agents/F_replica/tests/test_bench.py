"""Equal-weight basket against plain loops, and by hand."""
import numpy as np
import pandas as pd
import pytest
from helpers import SESS, market
from test_trades import random_market

from replica import bench


def test_by_hand() -> None:
    """Two stocks bought at the month end; weights drift, one goes bankrupt, one misses a day."""
    t0 = int(SESS.month_ends(1000, 1030)[0])
    start = t0 - 59
    spy = {t: (100.0, 100.0) for t in range(start, t0 + 5)}
    a = {t: (10.0, 10.0) for t in range(start, t0 + 1)} | {t0 + 1: (11.0, 12.0), t0 + 3: (14.0, 15.0)}
    b = {t: (20.0, 20.0) for t in range(start, t0 + 1)} | {t0 + 1: (20.0, 18.0)}
    m = market({'SPY': spy, 'A': a, 'B': b}, t0 + 4, gone={'B': (t0 + 1, .55)})
    u = bench.universe(m, t0, t0 + 4)
    assert [x.tolist() for x in u.members] == [[1, 2]]
    r = bench.equal_weight(m, u, t0 + 4)
    value_open = [(1.1 + 1.0) / 2, (1.2 + .9 * .45) / 2, (1.4 + .405) / 2, (1.5 + .405) / 2]
    value_close = [(1.2 + .9) / 2, (1.2 + .405) / 2, (1.5 + .405) / 2, (1.5 + .405) / 2]
    before = [1.0, *value_close[:-1]]
    k = slice(t0 + 1, t0 + 5)
    assert r.co[k].tolist() == pytest.approx([o / v - 1 for o, v in zip(value_open, before, strict=True)])
    assert r.cc[k].tolist() == pytest.approx([c / v - 1 for c, v in zip(value_close, before, strict=True)])
    day = [c / o - 1 for c, o in zip(value_close, value_open, strict=True)]
    assert r.oc[k].tolist() == pytest.approx(day)


@pytest.mark.parametrize('seed', range(6))
def test_against_plain_loops(seed: int) -> None:
    m, _ = random_market(seed, 0.0)
    u = bench.universe(m, 965, m.end)
    r = bench.equal_weight(m, u, m.end)
    rows = {(int(k) // 8192, int(k) % 8192): (o, c, a) for k, o, c, a in zip(
        m.bars.key, m.bars.open, m.bars.close, m.bars.adj, strict=True)}
    month = SESS.day.astype('M8[M]')
    ends = [t for t in range(965, m.end + 1) if month[t] != month[t + 1]]
    assert u.ends.tolist() == ends
    for i, t0 in enumerate(ends):
        t1 = ends[i + 1] if i + 1 < len(ends) else m.end
        hold = {}
        for s in range(1, len(m.sids)):
            n = sum((s, t) in rows for t in range(t0 - 59, t0 + 1))
            if n >= 55 and (s, t0) in rows and rows[s, t0][1] >= 5:
                hold[s] = {'units': 1 / (rows[s, t0][1] * rows[s, t0][2]), 'value': 1.0}
        assert sorted(hold) == u.members[i].tolist()
        total = float(len(hold))
        for t in range(t0 + 1, t1 + 1):
            at_open = 0.0
            for s, h in hold.items():
                if t == m.last_day[s] + 1:
                    h['value'] *= 1 - m.haircut[s]
                o = rows.get((s, t), (np.nan,) * 3)
                at_open += h['units'] * o[0] * o[2] if o[0] == o[0] else h['value']
                if o[1] == o[1]:
                    h['value'] = h['units'] * o[1] * o[2]
            at_close = sum(h['value'] for h in hold.values())
            assert r.co[t] == pytest.approx(at_open / total - 1, abs=1e-12)
            assert r.cc[t] == pytest.approx(at_close / total - 1, abs=1e-12)
            assert r.oc[t] == pytest.approx(at_close / at_open - 1, abs=1e-12)
            total = at_close


def test_groups_and_the_three_parts() -> None:
    m, _ = random_market(3, 0.0)
    u = bench.universe(m, 965, m.end)
    whole = bench.equal_weight(m, u, m.end)
    label = np.arange(len(m.sids)) % 2
    two = bench.equal_weight(m, u, m.end, label)
    one = bench.equal_weight(m, u, m.end, np.zeros(len(m.sids), int))
    np.testing.assert_allclose(one.cc[0], whole.cc)
    k = np.isfinite(two.cc)
    np.testing.assert_allclose((1 + two.co[k]) * (1 + two.oc[k]), 1 + two.cc[k])
    assert k[:, u.ends[0] + 1:].all()


def test_spy_dividend_belongs_to_the_night() -> None:
    m, _ = random_market(2, 0.0)
    pay = np.zeros(len(SESS))
    pay[1000] = 0.7
    a, b = bench.spy(m), bench.spy(m, pay)
    base = m.bars.close[m.bars.at(np.array([0]), np.array([999]))][0]
    assert b.cc[1000] - a.cc[1000] == pytest.approx(.7 / base)
    assert b.co[1000] - a.co[1000] == pytest.approx(.7 / base)
    pd.testing.assert_series_equal(pd.Series(a.oc), pd.Series(b.oc))
