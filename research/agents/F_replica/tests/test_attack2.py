"""Second attack, on the program that reads the frozen format. Whole folders go in at the command line, trade
files come out. The expected figures were worked out on paper before the program ran on the folder; the prices
are chosen so that this is easy. (One was wrong: see the cut-off of 0.1809 below.)"""

import json
import os
import pathlib
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
import statsmodels.api as sm
from worlds import DAYS, NUMBER, Folder, Plain, flat, go, nasty

import compare
from replica.adapter import load
from replica.config import MAIN, Period
from replica.events import build_events
from replica.run import main
from replica.study import study
from replica.trades import run

END = '2014-12-31'


def path(b: str, r: str, jump: float = 1.2, p: float = 10.0, end: str = END, **days: tuple) -> dict:
    """p until b, p x jump on R, 12.80 / 13.00 on the day after (e), 13.00 until the planned exit at 14.00,
    then 15.00. Days may be given as d20050420=(open, close)."""
    e, x = go(r, 1), go(r, 21) if NUMBER[r] + 21 < len(DAYS) else DAYS[-1]
    out = flat('2004-01-02', b, p) | flat(go(b, 1), r, round(p * jump, 4)) | flat(e, end, 13.0)
    out |= {e: (12.8, 13.0), x: (14.0, 15.0)} | flat(go(x, 1) if x < DAYS[-1] else x, end, 15.0)
    out = {d: v for d, v in out.items() if d <= end}
    for name, v in days.items():
        d = f'{name[1:5]}-{name[5:7]}-{name[7:]}'
        out = {k: w for k, w in out.items() if k != d} if v is None else out | {d: v}
    return out


def pool(
    f: Folder, first: int, r: str, last: str, n: int = 200, eps: tuple | None = (1, 2, 'table:x', 'ok')
) -> None:
    """n events with a jump of 0.0%, 0.1%, 0.2% ... on R; their series ends by a takeover."""
    b = go(r, -1)
    for i in range(n):
        s = f.stock(first + i, flat(go(r, -90), b, 100.0) | flat(r, last, round(100 + i / 10, 1)))
        f.filing(s, f'{r} 07:00', r, eps=eps if i >= 0.1 * n else None)  # the lowest were never read
        f.ends(s, last, 'takeover')


@pytest.fixture(scope='module')
def out(tmp_path_factory: pytest.TempPathFactory) -> pathlib.Path:
    d = tmp_path_factory.mktemp('hand')
    f = Folder(2004, 2015)
    f.stock(
        1,
        {**flat('2004-01-02', '2005-04-11', 100.0), **flat('2005-04-12', END, 101.0)},
        1e10,
        symbol='SPY',
        category='fund',
        exchange='',
    )
    pool(f, 2000, '2004-11-15', '2004-12-10')
    pool(f, 3000, '2005-02-15', '2005-03-10')
    pool(f, 4000, '2014-08-15', '2014-09-10')
    b, r = '2005-04-04', '2005-04-05'
    at = f'{r} 07:00'
    down = (1.0, 1.1, 'table:diluted', 'ok')

    # events of the first quarter that must not enter the pool: a jump of 50% each. One of them inside and the
    # cut-off is no longer 0.1809. None is an event, so nobody may ask for their figures (no row in eps).
    q, qb = '2005-02-15', '2005-02-14'
    bad = [flat('2004-01-02', qb, 100.0) | flat(q, END, 150.0) for _ in range(12)]
    f.stock(501, bad[0], category='adr')
    f.filing(501, f'{q} 07:00', q, category='adr', eps=None)
    f.stock(502, bad[0])
    f.filing(502, f'{q} 07:00', None, eps=None)
    f.stock(503, bad[0])
    f.filing(503, f'{q} 07:00', '2005-02-11', eps=None)  # two sessions late
    f.stock(504, bad[0])
    f.filing(504, '2005-01-03 07:00', '2005-01-03', form='8-K/A', eps=None)
    f.filing(504, f'{q} 07:00', q, eps=None)  # 43 days after an amendment
    f.stock(505, flat('2004-01-02', qb, 4.9999) | flat(q, END, 7.0))
    f.filing(505, f'{q} 07:00', q, eps=None)
    f.stock(506, bad[0], dv=9_999_999.0)
    f.filing(506, f'{q} 07:00', q, eps=None)
    k = NUMBER[qb]
    f.stock(507, {a: v for a, v in bad[0].items() if a not in DAYS[k - 40 : k - 34]})  # 54 of 60 days
    f.filing(507, f'{q} 07:00', q, eps=None)
    f.stock(508, bad[0] | {qb: (100.0, None)})
    f.filing(508, f'{q} 07:00', q, eps=None)
    f.stock(509, bad[0] | {q: (150.0, None)})
    f.filing(509, f'{q} 07:00', q, eps=None)
    f.stock(510, bad[0])
    f.filing(510, f'{q} 07:00', q, eps=None, form='8-K/A')
    f.stock(511, bad[0])
    f.filing(511, f'{q} 07:00', q, eps=None, drop='wrong_company')
    f.stock(512, bad[0], exchange='')
    f.filing(512, f'{q} 07:00', q, eps=None, exchange='')

    f.stock(101, path(b, r))
    f.filing(101, at, r)
    for sid, jump in ((102, 1.1808), (103, 1.181)):  # cut-off 0.1809
        f.stock(sid, path(b, r, jump))
        f.filing(sid, at, r)
    for sid, e in (
        (104, (1, 1, 'table:x', 'ok')),
        (105, down),
        (106, (2, 1, 'text:x', 'unreadable')),
        (107, (-0.1, -0.2, 'table:x', 'ok')),
    ):
        f.stock(sid, path(b, r))
        f.filing(sid, at, r, eps=e)
    # dates
    two = path(b, '2005-04-06', d20050405=(11.0, 11.0))
    f.stock(108, two)
    f.filing(108, f'{r} 16:00:00', r)  # at the very close: b = 4 April, R = 6 April
    f.stock(109, two)
    f.filing(109, f'{r} 16:00:01', r)  # one second later b = 5 April: 12 / 11, no signal
    one = path(r, '2005-04-06')
    f.stock(110, one)
    f.filing(110, f'{r} 16:00:01', r)
    f.stock(111, one)
    f.filing(111, None, r, filed=r)  # no time: R = the session after the filing date
    f.stock(112, path('2005-04-01', r, d20050404=(11.9, 11.9)))
    f.filing(112, at, '2005-04-04')  # one session late: b before the report date
    f.stock(113, path(b, r))
    f.filing(113, at, '2005-04-01')  # two sessions late
    f.stock(114, path(b, r))
    f.filing(114, at, '2005-04-08')  # report date in the future: like the same day
    f.stock(115, path('2005-04-01', '2005-04-06'))
    f.filing(115, f'{r} 17:00', '2005-04-04')
    f.stock(116, path('2005-04-01', '2005-04-04'))
    f.filing(116, '2005-04-04 07:00', '2005-04-02')  # news on a Saturday
    f.stock(117, path(b, r))
    f.filing(117, f'{b} 23:30', b)  # 03:30 UTC of the next day
    # splits
    f.stock(
        118,
        {a: (o, c) if a < '2005-04-15' else (o / 2, c / 2) for a, (o, c) in path(b, r).items()},
        adj={'2005-04-15': 2.0},
        exchange='NASDAQ',
    )
    f.filing(118, at, r, exchange='NASDAQ')
    f.stock(
        119,
        flat('2004-01-02', b, 5.0)
        | {r: (6, 6), go(r, 1): (4, 5)}
        | flat('2005-04-07', '2005-04-14', 5.0)
        | flat('2005-04-15', '2005-05-03', 48.0)
        | flat('2005-05-04', END, 45.0),
        1e9,
        adj={'2005-04-15': 0.1},
    )
    f.filing(119, at, r)
    # days without a price
    f.stock(120, path(b, r, d20050406=(None, 13.0)))
    f.stock(121, path(b, r, d20050406=None))
    f.stock(122, path(b, r, d20050504=(None, 13.5), d20050505=(14.0, 15.0)))
    f.stock(123, path(b, r, d20050504=None, d20050505=None, d20050506=(14.0, 15.0)))
    for sid in (120, 121, 122, 123):
        f.filing(sid, at, r)
    # series that end on 20 April
    for sid, price, why, where in (
        (124, 2.0, 'bankruptcy', 'NASDAQ'),
        (125, 14.0, 'takeover', 'NYSE'),
        (126, 10.0, 'unknown', 'AMEX'),
    ):
        f.stock(sid, path(b, r, end='2005-04-20', d20050420=(price, price)), exchange=where)
        f.filing(sid, at, r, exchange=where)
        f.ends(sid, '2005-04-20', why, where)
    f.stock(127, flat('2005-04-21', END, 1.0), cik=125)  # the line goes on under another number
    # whole shares
    for sid, p in ((128, 1280.0), (129, 1280.01)):
        f.stock(sid, path(b, r, p=1000.0, d20050406=(p, 1300.0), d20050504=(1400.0, 1400.0)))
        f.filing(sid, at, r)
    # 45 days
    f.stock(130, path(b, r))
    f.filing(130, '2005-02-19 10:00', '2005-02-18', form='8-K/A', eps=None)
    f.filing(130, at, r)  # 45 days: blocked
    f.stock(131, path(b, r))
    f.filing(131, '2005-02-18 23:30', '2005-02-18', form='8-K/A', eps=None)  # 19 February in UTC
    f.filing(131, at, r)  # 46 days: free
    f.stock(132, path(b, r))
    f.filing(
        None, '2005-03-28 09:00', '2005-03-28', cik=132, drop='no_sid', category='', exchange='', eps=None
    )
    f.filing(132, at, r)  # blocked by a dropped one
    # edges of the price and volume rule, all allowed
    f.stock(133, path(b, r, p=5.0), 1e7)
    k = NUMBER[b]
    f.stock(134, {a: v for a, v in path(b, r).items() if a not in DAYS[k - 40 : k - 35]})
    # the 5 USD are the real price of that day: 9.80 / 2 = 4.90 is too cheap, 4.00 x 10 = 40.00 is not
    for sid, p, ratio in ((147, 4.9, 2.0), (148, 40.0, 0.1)):
        f.stock(
            sid,
            {a: (o, c) if a >= '2005-01-10' else (p * ratio,) * 2 for a, (o, c) in path(b, r, p=p).items()},
            adj={'2005-01-10': ratio},
        )
        f.filing(sid, at, r)
    # SPY gains 1% on 12 April: 0.1908 - 0.01 is not enough, 0.191 - 0.01 is
    f.stock(135, path('2005-04-11', '2005-04-12', 1.1908))
    f.stock(136, path('2005-04-11', '2005-04-12', 1.191))
    for sid, when in ((133, r), (134, r), (135, '2005-04-12'), (136, '2005-04-12')):
        f.filing(sid, f'{when} 07:00', when)
    # one filing, two classes, unmarked: the one with the larger volume, although the other rose more
    f.stock(137, path(b, r, 1.5), 5e7, cik=137)
    f.stock(138, path(b, r), 1e8, cik=137)
    f.filing(137, at, r, cik=137, acc='0000000137-05-000001')
    f.filing(138, at, r, cik=137, acc='0000000137-05-000001', eps=None)
    # the reaction day is the last trading day: an event, but it cannot be bought
    f.stock(139, path(b, r, end=r))
    f.filing(139, at, r)
    f.ends(139, r, 'takeover')
    # borders of the period
    f.stock(140, path('2004-12-31', '2005-01-03'))
    f.filing(140, '2005-01-03 07:00', '2005-01-03')
    f.stock(141, path('2005-01-03', '2005-01-04'))
    f.filing(141, '2005-01-04 07:00', '2005-01-04')
    last, late = ('2014-11-28', '2014-12-01'), ('2014-12-01', '2014-12-02')
    f.stock(142, path(*last))
    f.stock(143, path(*late))
    f.stock(144, path(*last, end='2014-12-18', d20141218=(9.0, 9.0)) | {'2015-06-01': (1.0, 1.0)})
    f.stock(145, path(*last, end='2014-12-18', d20141218=(9.0, 9.0)), exchange='NASDAQ')
    f.stock(146, path(*last, d20141231=(None, 9.0)))
    f.ends(146, END, 'bankruptcy')
    for sid, (_, when) in ((142, last), (143, late), (144, last), (145, last), (146, last)):
        f.filing(sid, f'{when} 07:00', when, exchange='NASDAQ' if sid == 145 else 'NYSE')
    f.write(d / 'in')
    main(['--input', str(d / 'in'), '--out', str(d / 'out')])
    return d / 'out'


def trades(out: pathlib.Path, name: str) -> pd.DataFrame:
    return pd.read_csv(out / f'trades_{name}.csv').set_index('sid').sort_index()


IN, OUT = 1.0003 + 3.072, 1.0003 + 0.02884 + 0.0195 + 3.36  # 100 shares: 1280 and 1400 USD at 20 + 4 bp
A, X = '2005-04-06', '2005-05-04'
PLAIN = 120 - IN - OUT
WANT = {
    101: (A, X, 'sold', 100, PLAIN),
    103: (A, X, 'sold', 100, PLAIN),
    107: (A, X, 'sold', 100, PLAIN),
    108: ('2005-04-07', '2005-05-05', 'sold', 100, PLAIN),
    110: ('2005-04-07', '2005-05-05', 'sold', 100, PLAIN),
    111: ('2005-04-07', '2005-05-05', 'sold', 100, PLAIN),
    112: (A, X, 'sold', 100, PLAIN),
    114: (A, X, 'sold', 100, PLAIN),
    115: ('2005-04-07', '2005-05-05', 'sold', 100, PLAIN),
    116: ('2005-04-05', '2005-05-03', 'sold', 100, PLAIN),
    117: (A, X, 'sold', 100, PLAIN),
    # 200 shares at 7.00: twice the per-share fees
    118: (A, X, 'sold', 100, 120 - IN - (1.0006 + 0.02884 + 0.039 + 3.36)),
    # 320 shares at 4.00: half a cent is 12.5 bp, more than 10; + 2. Then 32 shares at 45.00: 10 + 2 bp
    119: (A, X, 'sold', 320, 160 - (1.6 + 0.00096 + 1.856) - (1 + 0.000096 + 0.029664 + 0.00624 + 1.728)),
    122: (A, '2005-05-05', 'sold', 100, PLAIN),
    123: (A, '2005-05-06', 'sold', 100, PLAIN),
    # 100 x 2.00 less 55% = 90 USD: commission 1% of it; half a cent a share + 4 bp
    124: (
        A,
        '2005-04-21',
        'delisted',
        100,
        90 - 1280 - IN - (0.9 + 0.0003 + 0.001854 + 0.0195 + 0.5 + 0.036),
    ),
    125: (A, '2005-04-21', 'delisted', 100, PLAIN),
    126: (A, '2005-04-21', 'delisted', 100, 700 - 1280 - IN - (1.0003 + 0.01442 + 0.0195 + 1.68)),
    128: (A, X, 'sold', 1, 120 - (1.000003 + 3.072) - (1.000003 + 0.02884 + 0.000195 + 3.36)),
    131: (A, X, 'sold', 100, PLAIN),
    # 10 million a day: 40 + 8 bp
    133: (A, X, 'sold', 100, 120 - (1.0003 + 6.144) - (1.0003 + 0.02884 + 0.0195 + 6.72)),
    134: (A, X, 'sold', 100, PLAIN),
    136: ('2005-04-13', '2005-05-11', 'sold', 100, PLAIN),
    138: (A, X, 'sold', 100, PLAIN),
    148: (A, X, 'sold', 100, PLAIN),
    141: ('2005-01-05', '2005-02-03', 'sold', 100, PLAIN),
    # 2014: 10 + 2 bp on every order of the main rule, also at the last close of the period (reading 32)
    142: ('2014-12-02', END, 'sold', 100, 120 - (1.0003 + 1.536) - (1.0003 + 0.02884 + 0.0195 + 1.68)),
    # 144 trades again in 2015, 145 never: no row, so nobody may know, and both lose nothing (reading 34)
    144: ('2014-12-02', END, 'period_end', 100, 900 - 1280 - 2.5363 - (1.0003 + 0.01854 + 0.0195 + 1.08)),
    145: ('2014-12-02', END, 'period_end', 100, 900 - 1280 - 2.5363 - (1.0003 + 0.01854 + 0.0195 + 1.08)),
    146: ('2014-12-02', END, 'period_end', 100, 900 - 1280 - 2.5363 - (1.0003 + 0.01854 + 0.0195 + 1.08)),
}


def test_every_reading_from_the_folder_to_the_trade(out: pathlib.Path) -> None:
    t = trades(out, 'main')
    assert t.index.tolist() == sorted(WANT)
    for sid, (e, x, kind, n, net) in WANT.items():
        got = t.loc[sid]
        assert (got.entry_date, got.exit_date, got.exit_kind, got.shares) == (e, x, kind, n), sid
        assert got.net == pytest.approx(net, abs=1e-9), sid
    # 200 events of 0.0 to 19.9% give 0.1791 (place 179.1). The first quarter of 2005 also has 140 and 141,
    # two events of 20%, bought or not: place 201 x 0.9 = 180.9
    assert t.threshold[[141, 142, 144]].tolist() == pytest.approx([0.1791] * 3, abs=1e-12)
    assert t.close_b[148] == 40
    # reading 35: the last price, and the loss apart
    assert t.exit_price[[124, 125, 126, 145]].tolist() == [2, 14, 10, 9]
    assert t.delist_loss[[124, 125, 126, 145]].tolist() == [0.55, 0, 0.3, 0]
    assert t.threshold.drop([141, 142, 144, 145, 146]).to_numpy() == pytest.approx(0.1809, abs=1e-12)
    assert t.ear[[101, 108, 112, 136, 138]].tolist() == pytest.approx([0.2, 0.2, 0.2, 0.181, 0.2])
    assert t.b_date[[108, 110, 111, 112, 115, 116]].tolist() == [
        '2005-04-04',
        '2005-04-05',
        '2005-04-05',
        '2005-04-01',
        '2005-04-01',
        '2005-04-01',
    ]


def test_neighbours_and_other_costs_by_hand(out: pathlib.Path) -> None:
    """Stock 101: 12.80 / 13.00 on 6 April, 13.00 until 4 May (14.00 / 15.00)."""

    def net(name: str, sid: int = 101) -> float:
        return float(trades(out, name).net[sid])

    # ten sessions: sold at the open of 20 April for 1300
    assert net('N1_hold10') == pytest.approx(20 - IN - (1.0003 + 0.02678 + 0.0195 + 3.12))
    # close to close: 98 shares, 1274 and 1470 USD, 20 + 2 bp
    assert net('N4_close_to_close') == pytest.approx(
        196 - (1.000294 + 2.8028) - (1.000294 + 0.030282 + 0.01911 + 3.234)
    )
    assert net('cost_1.5x') == pytest.approx(120 - 1.5 * (IN + OUT))
    assert net('cost_2x') == pytest.approx(120 - 2 * (IN + OUT))
    base = 0.35 + 0.0002583 + 0.30 + 0.02 + 0.0003
    assert net('tiered') == pytest.approx(120 - (base + 3.072) - (base + 0.02884 + 0.0195 + 3.36))
    # one session later: 98 shares at 13.00, sold at 15.00 on 5 May
    late = trades(out, 'delay1').loc[101]
    assert (late.entry_date, late.exit_date, late.shares, late.gross) == ('2005-04-07', '2005-05-05', 98, 196)
    fifth = trades(out, 'N3_top_fifth')
    assert fifth.threshold[[102, 142]].tolist() == pytest.approx([0.1608, 0.1592], abs=1e-12)
    assert sorted(set(fifth.index) - set(WANT)) == [102, 135]
    # N2: 40 sessions: the events of 1 December 2014 no longer fit, 101 leaves on 2 June 2005 at 15.00
    two = trades(out, 'N2_hold40')
    assert set(WANT) - set(two.index) == {142, 144, 145, 146}
    assert (two.exit_date[101], two.gross[101]) == ('2005-06-02', 220)
    # the 20 best of the pool of February: above 0.1791, but their figures fell
    assert trades(out, 'not_up').index.tolist() == [104, 105, *range(3180, 3200)]
    assert trades(out, 'unreadable').index.tolist() == [106]
    s = json.loads((out / 'summary.json').read_text())
    assert s['main']['skipped']['no price at entry'] == 3  # 120, 121, 139
    assert s['main']['skipped']['no share affordable'] == 1
    assert s['main']['skipped']['above the cut-off, exit after the period'] == 1


def test_trades_and_days_add_up_in_every_table(out: pathlib.Path) -> None:
    names = [f.stem[7:] for f in out.glob('trades_*.csv')]
    assert len(names) >= 11
    for n in names:
        t, d = trades(out, n), pd.read_csv(out / f'daily_{n}.csv')
        assert t.net.sum() == pytest.approx(d.pnl.sum(), abs=1e-8), n
        assert (d.date.iloc[0], d.date.iloc[-1]) == (t.entry_date.min(), t.exit_date.max())


@pytest.mark.parametrize('lost', ['sid', 'exit_date', 'exit_price', 'delist_loss'])
def test_no_verdict_if_a_column_that_decides_is_missing(
    out: pathlib.Path, tmp_path: pathlib.Path, lost: str
) -> None:
    """The comparison said "100% identical, holds" although the exit day of the other program had an unknown
    name and was never compared."""
    other = tmp_path / 'other.csv'
    pd.read_csv(out / 'trades_main.csv').rename(columns={lost: 'something'}).to_csv(other, index=False)
    files = [str(out / 'trades_main.csv'), str(other), *[str(out / 'daily_main.csv')] * 2]
    with pytest.raises(SystemExit, match=rf"other\.csv: no column for \['{lost}'\]"):
        compare.main(files)
    assert compare.main([*files, '--rename-b', f'something={lost}']) == 0


def test_an_old_result_is_never_left_beside_a_new_run(out: pathlib.Path, tmp_path: pathlib.Path) -> None:
    before = {f.name: f.read_bytes() for f in out.iterdir()}
    with pytest.raises(SystemExit, match='already holds a result'):
        main(['--input', str(out.parent / 'in'), '--out', str(out)])
    assert {f.name: f.read_bytes() for f in out.iterdir()} == before
    (tmp_path / 'not_read.csv').write_text('accession\n')  # the list of a run that stopped
    main(['--input', str(out.parent / 'in'), '--out', str(tmp_path), '--core'])
    assert (tmp_path / 'summary.json').exists()
    assert not (tmp_path / 'not_read.csv').exists()


def test_two_stock_world(tmp_path: pathlib.Path) -> None:
    """The basket is A and B. A: 10.00, 12.00 on R (5 April), 12.80 from the next open on, 14.08 from the open
    of 20 April on. B: 20.00; 6 April 21.00 / 22.00; 4 May 23.10 / 24.20. SPY 100; 6 April 101 / 102; 4 May
    103.02 / 104. New basket on 29 April. Interest 0.01% a day."""
    f = Folder()
    spy = flat('2004-01-02', '2005-04-05', 100.0) | {'2005-04-06': (101.0, 102.0)}
    f.stock(
        1,
        spy
        | flat('2005-04-07', '2005-05-03', 102.0)
        | {'2005-05-04': (103.02, 104.0)}
        | flat('2005-05-05', END, 104.0),
        1e10,
        symbol='SPY',
        category='fund',
        exchange='',
    )
    pool(f, 3000, '2005-02-15', '2005-03-10')
    f.stock(
        10,
        flat('2004-01-02', '2005-04-04', 10.0)
        | {'2005-04-05': (12.0, 12.0)}
        | flat('2005-04-06', '2005-04-19', 12.8)
        | flat('2005-04-20', END, 14.08),
    )
    f.stock(
        20,
        flat('2004-01-02', '2005-04-05', 20.0)
        | {'2005-04-06': (21.0, 22.0)}
        | flat('2005-04-07', '2005-05-03', 22.0)
        | {'2005-05-04': (23.1, 24.2)}
        | flat('2005-05-05', END, 24.2),
    )
    f.filing(10, '2005-04-05 07:00', '2005-04-05')
    f.write(tmp_path / 'in')
    s = main(['--input', str(tmp_path / 'in'), '--out', str(tmp_path / 'out'), '--core'])
    d = pd.read_csv(tmp_path / 'out' / 'daily_main.csv').set_index('date')
    assert (len(d), d.index[0], d.index[-1]) == (21, '2005-04-06', '2005-05-04')
    want = pd.DataFrame(0.0, index=d.index, columns=['pnl', 'E', 'X_spy', 'X_ew'])
    c0, c1 = 1.0003 + 3.072, 1.0003 + 1408 * 20.6e-6 + 0.0195 + 1408 * 0.0024
    want.loc['2005-04-06'] = [-c0, 0, 1280 / 101, 1280 * (2.38 / 2.33 - 1)]  # 1.28 + 1.10, 1.28 + 1.05
    want.loc['2005-04-07':'2005-04-20', 'E'] = 1280
    want.loc['2005-04-20', ['pnl', 'X_ew']] = [128, 1280 * (2.508 / 2.38 - 1)]  # 1.408 + 1.10
    want.loc['2005-04-21':, 'E'] = 1408
    want.loc['2005-05-04'] = [-c1, 1408, 14.08, 1408 * 0.025]  # (1 + 23.1 / 22) / 2
    want /= 128_000
    for c in ('E', 'X_spy', 'X_ew'):
        np.testing.assert_allclose(d[c], want[c], rtol=0, atol=1e-15, err_msg=c)
    np.testing.assert_allclose(d.y, want.pnl, rtol=0, atol=1e-15)
    assert set(d.rf) == {0.0001}
    for x in ('X_spy', 'X_ew'):
        rf = want.E * 0.0001
        ref = sm.OLS(want.pnl - rf, sm.add_constant(want[x] - rf)).fit(
            cov_type='HAC', cov_kwds={'maxlags': 21}
        )
        got = s['main']['alpha' + x[1:]]
        assert (got['t'], got['alpha_day'], got['beta']) == pytest.approx(
            (ref.tvalues.iloc[0], ref.params.iloc[0], ref.params.iloc[1]), rel=1e-6
        )
        ref = sm.OLS(want.pnl - rf, sm.add_constant(want[x] - rf)).fit(
            cov_type='HAC', cov_kwds={'maxlags': 10}
        )
        assert got['t_lag10'] == pytest.approx(ref.tvalues.iloc[0], rel=1e-6)
    assert s['main']['net_usd'] == pytest.approx(128 - c0 - c1)


TWO_YEARS = Period('discovery', np.datetime64('2005-01-03'), np.datetime64('2006-12-31'), 2.0)
SETTINGS = {
    'main': {},
    'N1_hold10': {'hold': 10},
    'N2_hold40': {'hold': 40, 'slots': 200},
    'N3_top_fifth': {'slots': 200},
    'N4_close_to_close': {'at_close': True},
    'delay1': {'late': 1},
    'cost_1.5x': {'times': 1.5},
    'cost_2x': {'times': 2.0},
    'tiered': {'plan': 'tiered'},
    'spread_second': {'model': 'second'},
    'not_up': {'slots': 10**9},
    'unreadable': {'slots': 10**9},
    'fake_any': {'slots': 10**9},
}


@pytest.mark.parametrize('seed', [int(s) for s in os.environ.get('ATTACK2_SEEDS', '1 2').split()])
def test_random_worlds_against_a_simulator_written_from_the_rules(tmp_path: pathlib.Path, seed: int) -> None:
    """From the same files, worlds.Plain works out events, cut-offs, trades, daily table and basket in plain
    loops. Same trades in all 13 settings, every figure equal to 1e-9; t against statsmodels."""
    nasty(seed).write(tmp_path)
    x = load(tmp_path, 2004, TWO_YEARS.last_exit)
    got = study(x, TWO_YEARS, draws=0, small=2)
    o = Plain(tmp_path, 2004, '2006-12-31')
    real, fake = o.eligible(), o.eligible(-30, drop_overlaps=True)
    assert len(real) == got['summary']['funnel']['eligible'] > 2000
    for name, how in SETTINGS.items():
        wanted = {'not_up': ('down',), 'unreadable': ('bad',), 'fake_any': None}.get(name, ('up',))
        sig = o.signals(fake if name == 'fake_any' else real, 0.8 if name == 'N3_top_fifth' else 0.9, wanted)
        done, day = o.trade(sig, '2005-01-03', **how)
        t, d = got['tables'][name]
        t = t.set_index('accession')
        assert sorted(done) == sorted(t.index), name
        assert len(done) > 20
        mine = pd.DataFrame(done).T.loc[t.index]
        for a, b in (('sid', 'sid'), ('kind', 'exit_kind')):
            assert mine[a].tolist() == t[b].tolist()
        for a, b in (('b', 'b_date'), ('R', 'R_date'), ('e', 'entry_date'), ('x', 'exit_date')):
            assert [DAYS[i] for i in mine[a]] == t[b].astype(str).str[:10].tolist()
        for a, b in (
            ('ear', 'ear'),
            ('cut', 'threshold'),
            ('v', 'dv60'),
            ('n', 'shares'),
            ('now', 'shares_out'),
            ('in', 'entry_price'),
            ('out', 'exit_price'),
            ('lost', 'delist_loss'),
            ('net', 'net'),
        ):
            np.testing.assert_allclose(t[b].to_numpy(float), mine[a].to_numpy(float), rtol=1e-9, atol=1e-9)
        want = o.daily(done, day, 1280.0 * (200 if name in ('N2_hold40', 'N3_top_fifth') else 100))
        assert want.date.tolist() == d.date.astype(str).str[:10].tolist()
        for c in ('pnl', 'E', 'X_spy', 'X_ew', 'rf'):
            np.testing.assert_allclose(d[c], want[c], rtol=0, atol=1e-9, err_msg=f'{name} {c}')
        if name in ('main', 'N4_close_to_close'):
            left = want.pnl / 128_000 - want.E * want.rf
            for c in ('spy', 'ew'):
                fit = sm.OLS(left, sm.add_constant(want[f'X_{c}'] - want.E * want.rf)).fit(
                    cov_type='HAC', cov_kwds={'maxlags': 21, 'use_correction': False}
                )
                s = got['summary'] if name == 'main' else got['summary']['neighbours']
                assert s[name][f'alpha_{c}']['t'] == pytest.approx(fit.tvalues.iloc[0], rel=1e-7)
    events, _ = build_events(x.filings, x.eps, x.market)
    kinds = set()
    for slots in (2, 6):  # few slots, long holds
        t = run(x.market, events, replace(MAIN, slots=slots, quantile=0.8, hold=30), TWO_YEARS).trades
        done, _ = o.trade(o.signals(real, 0.8, ('up',)), '2005-01-03', slots=slots, hold=30)
        assert {a: v['net'] for a, v in done.items()} == pytest.approx(
            dict(zip(t.accession, t.net, strict=True))
        )
        kinds |= set(t.exit_kind)
    assert kinds >= {'sold', 'delisted'}
