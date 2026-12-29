"""Readings 32, 34 and 35 and the format page of 2026-12-29: one made-up folder at the command line, every
figure on the right hand side worked out on paper before the program was changed.

All stocks: 10.00 until b, 12.00 on R, next day e 12.80 / 13.00, then 13.00. SPY never moves. Each trades 100
million USD a day. Main rule: 100 shares at 12.80 = 1280 USD. N4: 98 shares at 13.00 = 1274 USD.
Half-spread at that volume: 2005 20 bp, open + 4, auction + 2. 2014 10 bp, open + 2, auction + 1.
"""

import json
import pathlib

import pandas as pd
import pytest
from test_attack2 import END, path, pool
from worlds import Folder, flat

import compare
from replica.run import main

B, R, E, X = '2005-04-04', '2005-04-05', '2005-04-06', '2005-05-04'
STOP = '2005-04-20'
JUNK = b'not a parquet file, and not the file of checksums.txt either'


@pytest.fixture(scope='module')
def out(tmp_path_factory: pytest.TempPathFactory) -> pathlib.Path:
    d = tmp_path_factory.mktemp('readings')
    f = Folder(2004, 2014)
    f.stock(1, flat('2004-01-02', END, 100.0), 1e10, symbol='SPY', category='fund', exchange='')
    pool(f, 3000, '2005-02-15', '2005-03-10')
    pool(f, 4000, '2014-08-15', '2014-09-10')
    last = ('2014-11-28', '2014-12-01')
    f.stock(201, path(*last, end='2014-12-18', d20141218=(9.0, 9.0)), exchange='NASDAQ')  # stops, no row
    f.filing(201, f'{last[1]} 07:00', last[1], exchange='NASDAQ')
    for sid, price, why, listed, row in (
        (202, 2.0, 'bankruptcy', 'NASDAQ', 'NASDAQ'),
        (203, 14.0, 'takeover', 'NYSE', 'NYSE'),
        (204, 10.0, 'bankruptcy', 'NYSE', ''),  # the row has no exchange: 55%
        (205, 10.0, 'unknown', 'AMEX', 'AMEX'),
    ):
        f.stock(sid, path(B, R, end=STOP, d20050420=(price, price)), exchange=listed)
        f.filing(sid, f'{R} 07:00', R, exchange=listed)
        f.ends(sid, STOP, why, row)
    f.stock(206, path(B, R, d20050406=(None, 13.0), d20050504=(None, 13.5)))  # no trade by 10:00, twice
    f.filing(206, f'{R} 07:00', R)
    f.stock(207, path(B, R), exchange='')  # no exchange: no event, not in the basket
    f.filing(207, f'{R} 07:00', R, exchange='', eps=None)
    # adj counts shares per share of the first day: 1, then 3, then 6. Bought at 3, so 100 shares become 200
    three = {a: (30.0, 30.0) if a < '2005-01-10' else v for a, v in path(B, R).items()}
    f.stock(
        208,
        {a: (o, c) if a < '2005-04-15' else (o / 2, c / 2) for a, (o, c) in three.items()},
        adj={'2005-01-10': 3.0, '2005-04-15': 6.0},
    )
    f.filing(208, f'{R} 07:00', R)
    f.write(d / 'in')
    (d / 'in' / 'bars_2015.parquet').write_bytes(JUNK)
    main(['--input', str(d / 'in'), '--out', str(d / 'out')])
    return d / 'out'


def trades(out: pathlib.Path, name: str) -> pd.DataFrame:
    return pd.read_csv(out / f'trades_{name}.csv').set_index('sid').sort_index()


IN05, IN14 = 1.0003 + 1280 * 24e-4, 1.0003 + 1280 * 12e-4
AUC05, AUC14 = 1.000294 + 1274 * 22e-4, 1.000294 + 1274 * 11e-4
MORNING = '2005-04-21'
# sid: exit day, kind, exit price, loss, USD received, cost of the sale
MAIN = {
    201: (END, 'period_end', 9.0, 0.0, 900, 1.0003 + 0.01854 + 0.0195 + 900 * 12e-4),
    # 0.90 a share: 1% of 90 USD beats the minimum; half a cent a share beats 20 bp; + 4 bp
    202: (MORNING, 'delisted', 2.0, 0.55, 90, 0.9 + 0.0003 + 0.001854 + 0.0195 + 0.5 + 90 * 4e-4),
    203: (MORNING, 'delisted', 14.0, 0.0, 1400, 1.0003 + 0.02884 + 0.0195 + 1400 * 24e-4),
    204: (MORNING, 'delisted', 10.0, 0.55, 450, 1.0003 + 0.00927 + 0.0195 + 450 * 24e-4),
    205: (MORNING, 'delisted', 10.0, 0.30, 700, 1.0003 + 0.01442 + 0.0195 + 700 * 24e-4),
    208: (X, 'sold', 7.0, 0.0, 1400, 1.0006 + 0.02884 + 0.039 + 1400 * 24e-4),  # 200 shares at 7.00
}
N4 = {
    201: (END, 'period_end', 9.0, 0.0, 882, 1.000294 + 0.0181692 + 0.01911 + 882 * 11e-4),
    202: (MORNING, 'delisted', 2.0, 0.55, 88.2, 0.882294 + 0.00181692 + 0.01911 + 0.49 + 88.2 * 2e-4),
    203: (MORNING, 'delisted', 14.0, 0.0, 1372, 1.000294 + 0.0282632 + 0.01911 + 1372 * 22e-4),
    204: (MORNING, 'delisted', 10.0, 0.55, 441, 1.000294 + 0.0090846 + 0.01911 + 441 * 22e-4),
    205: (MORNING, 'delisted', 10.0, 0.30, 686, 1.000294 + 0.0141316 + 0.01911 + 686 * 22e-4),
    206: (X, 'sold', 13.5, 0.0, 1323, 1.000294 + 0.0272538 + 0.01911 + 1323 * 22e-4),
    208: (X, 'sold', 7.5, 0.0, 1470, 1.000588 + 0.030282 + 0.03822 + 1470 * 22e-4),  # 196 at 7.50
}


@pytest.mark.parametrize(
    ('name', 'want', 'paid', 'cost05', 'cost14'),
    [('main', MAIN, 1280, IN05, IN14), ('N4_close_to_close', N4, 1274, AUC05, AUC14)],
    ids=['main', 'N4'],
)
def test_ends_by_hand(
    out: pathlib.Path, name: str, want: dict, paid: float, cost05: float, cost14: float
) -> None:
    """Reading 32: every order of the main rule at the open surcharge, every order of N4 at the auction one,
    also at the end of the period and for a delisting. Reading 34: 201 stops without a row, is held at 9.00
    and loses nothing more. Reading 35: price before the loss, loss apart."""
    t = trades(out, name)
    assert t.index.tolist() == sorted(want)  # 206 has no opening price on e; 207 has no exchange
    for sid, (day, kind, price, loss, usd, fees) in want.items():
        got = t.loc[sid]
        assert (got.exit_date, got.exit_kind, got.exit_price, got.delist_loss) == (day, kind, price, loss), (
            sid
        )
        assert got.gross == pytest.approx(usd - paid, abs=1e-9), sid
        cost_in = cost14 if sid == 201 else cost05
        assert got.net == pytest.approx(usd - paid - cost_in - fees, abs=1e-9), sid


def test_kind_of_fill_in_the_tiered_plan(out: pathlib.Path) -> None:
    """The exchange fee follows the kind of fill as well: 0.0030 a share for 201 at the end of the period."""
    base = 0.35 + 0.0002583 + 100 * 0.0030 + 0.02 + 0.0003
    cost = 2 * base + 1280 * 12e-4 + 0.01854 + 0.0195 + 900 * 12e-4
    assert trades(out, 'tiered').cost[201] == pytest.approx(cost, abs=1e-9)


def test_no_later_price_file_is_opened_not_even_for_its_hash(out: pathlib.Path) -> None:
    """bars_2015.parquet is junk without a line in checksums.txt, and 201 has no row: nobody may look."""
    s = json.loads((out / 'summary.json').read_text())
    assert [n for n in s['input sha256'] if n.startswith('bars_')] == [
        f'bars_{y}.parquet' for y in range(2004, 2015)
    ]
    assert (out.parent / 'in' / 'bars_2015.parquet').read_bytes() == JUNK
    assert any('without a line in checksums.txt' in w and 'bars_2015.parquet' in w for w in s['WARNINGS'])


def test_series_without_a_row_are_counted(out: pathlib.Path) -> None:
    s = json.loads((out / 'summary.json').read_text())
    assert s['series that stop without a row in delist.parquet'] == {
        'series': 1,
        'with an open main trade': 1,
        'in the basket then': 1,
    }
    assert any(w.startswith('1 series stop before the end of the period') for w in s['WARNINGS'])
    line = pd.read_csv(out / 'series_without_end_row.csv').set_index('sid')
    assert line.index.tolist() == [201]
    assert line.last_bar[201] == '2014-12-18'


def test_days_and_trades_add_up(out: pathlib.Path) -> None:
    """The loss of a delisting is in the daily table too, on the morning after the last trade."""
    for name in ('main', 'N4_close_to_close', 'tiered'):
        d = pd.read_csv(out / f'daily_{name}.csv').set_index('date')
        assert d.pnl.sum() == pytest.approx(trades(out, name).net.sum(), abs=1e-8)
    d = pd.read_csv(out / 'daily_main.csv').set_index('date')
    lost = 0.55 * 200 + 0.55 * 1000 + 0.30 * 1000
    assert d.pnl[MORNING] == pytest.approx(-lost - sum(MAIN[s][5] for s in (202, 203, 204, 205)), abs=1e-9)


def test_compare_looks_at_the_loss(
    out: pathlib.Path, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The price no longer shows a wrong loss, so the loss decides about identity too. Empty means no loss."""
    mine, other, days = out / 'trades_main.csv', tmp_path / 'other.csv', str(out / 'daily_main.csv')
    t = pd.read_csv(mine)

    def same(change: pd.DataFrame, *more: str) -> bool:
        change.to_csv(other, index=False)
        compare.main([str(mine), str(other), days, days, *more])
        line = next(x for x in capsys.readouterr().out.splitlines() if 'trades identical' in x)
        return line.endswith('True')

    assert same(t.assign(delist_loss=t.delist_loss.where(t.delist_loss > 0)))
    assert not same(t.assign(delist_loss=t.delist_loss.replace(0.55, 0.30)))
    with pytest.raises(SystemExit, match=r"no column for \['delist_loss'\]"):
        same(t.drop(columns='delist_loss'))
    assert same(t.rename(columns={'delist_loss': 'theirs'}), '--rename-b', 'theirs=delist_loss')
