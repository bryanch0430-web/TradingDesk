"""How a series ends (section 12a, readings 9, 10, 11, 19, 27), from the files to the money. Stock 1001 costs
50.00 until its last bar on Friday 9 December 2005 and 40.00 on that day; bought on 1 December, planned sale
on 30 December 2005, the last session of the made-up period. Security 1002 trades to the end at 50.00."""
import pathlib
import re
from dataclasses import replace

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from replica import bench, fake
from replica.adapter import Loaded, load
from replica.config import MAIN, Period
from replica.study import touched
from replica.trades import Run, run

END = np.datetime64('2005-12-31')
LAST = np.datetime64('2005-12-09')


def stock(folder: pathlib.Path, year: int, sid: int, stop: np.datetime64 | None = None) -> None:
    f = folder / f'bars_{year}.parquet'
    t = pq.read_table(f).to_pandas()
    day = t.d.to_numpy().astype('datetime64[D]')
    own = pd.DataFrame({'d': np.unique(day)}).assign(
        sid=np.int32(sid), symbol='X', open_ok=50.0, close_ok=50.0, dv=5e7, adj=1.0, hi=50.0, lo=50.0,
        vol=1e6)
    if stop is not None:
        own = own[own.d <= stop]
        own.loc[own.d == stop, 'close_ok'] = 40.0
    t = pd.concat([t[t.sid != sid], own], ignore_index=True)
    pq.write_table(pa.Table.from_pandas(t, schema=fake.SCHEMA, preserve_index=False), f)


@pytest.fixture
def folder(tmp_path: pathlib.Path) -> pathlib.Path:
    fake.write(tmp_path, fake.Plan(stocks=30, first=2004, last=2006))
    for name, columns in (('delist.parquet', {}), ('securities.parquet', {
            'category': 'common', 'is_common': True, 'exchange': 'NYSE'})):
        t = pd.read_parquet(tmp_path / name)
        k = t.sid.isin([1001, 1002])
        new = {c: t[c].mask(k, v) for c, v in columns.items()}
        t = t[~k] if name == 'delist.parquet' else t.assign(**new)
        t.to_parquet(tmp_path / name)
    for y in (2004, 2005, 2006):
        stock(tmp_path, y, 1002)
    stock(tmp_path, 2004, 1001)
    stock(tmp_path, 2005, 1001, LAST)
    stock(tmp_path, 2006, 1001, np.datetime64('2005-01-01'))                # no bar at all in 2006
    return tmp_path


def trade(x: Loaded, at_close: bool = False) -> Run:
    m = x.market
    r = int(m.sess.exact(np.array(['2005-11-30'], 'M8[D]'))[0])
    ev = pd.DataFrame([{
        'accession': f'{s}', 'cik': s, 'sid': int(np.flatnonzero(m.sids == s)[0]), 'b': r - 1, 'R': r,
        'ear': .1,
        'dv60': 5e7, 'close_b': 50.0, 'kind': 'eps', 'up': True, 'quarter': m.sess.quarter[r], 'known': True,
        'acc_ns': m.sess.close_ns[r - 1] + 1, 'filing_day': m.sess.day[r - 1].astype('M8[s]'), 'real': True}
        for s in (1001, 1002)])
    p = Period('discovery', np.datetime64('2005-01-03'), END, 2.0)
    s = replace(MAIN, cost_mult=0.0, at_close=at_close)
    return run(m, ev, s, p, {int(q): .05 for q in np.unique(m.sess.quarter)})


def basket(x: Loaded) -> float:
    """December return of the basket if it held only the two stocks."""
    m = x.market
    u = bench.universe(m, m.end - 30, m.end)
    two = np.flatnonzero(np.isin(m.sids, [1001, 1002]))
    assert np.isin(two, u.members[0]).all()
    b = bench.equal_weight(m, bench.Universe(u.ends[:1], [two], [np.zeros(2)]), m.end)
    return float(np.prod(1 + b.cc[u.ends[0] + 1:]) - 1)


def test_ended_without_a_row_is_an_end_without_a_known_reason(folder: pathlib.Path) -> None:
    """Reading 10: 25 shares, 40.00 less 30% = 28.00 on Monday 12 December. Basket (0.8 x 0.7 + 1) / 2."""
    x = load(folder, 2004, END)
    s = x.silent.set_index('sid').loc[1001]
    assert (s.taken_as, str(s.last_bar)[:10]) == ('ended', '2005-12-09')
    assert re.search(r"no row in delist\.parquet: .*'ended': 1", x.warnings[0])
    r = trade(x)
    t = r.trades.set_index('sid')
    assert (t.exit_kind[1001], str(t.exit_date[1001])[:10]) == ('delisted', '2005-12-12')
    assert t.net[1001] == pytest.approx(25 * 28 - 1250)
    assert (t.exit_kind[1002], str(t.exit_date[1002])[:10]) == ('sold', '2005-12-30')
    assert basket(x) == pytest.approx(-.22)
    assert x.market.no_reason[np.flatnonzero(x.market.sids == 1001)[0]]
    u = bench.universe(x.market, x.market.end - 30, x.market.end)
    line = touched(x, r.trades, u).set_index('sid').loc[1001]
    assert (line.main_trades_open_then, line.in_the_basket_then) == (1, True)


def test_halted_over_the_end_of_the_period_is_no_end(folder: pathlib.Path) -> None:
    """Reading 19: it trades again in 2006, so reading 11 applies: closed at 40.00 on 30 December. Of the
    later file only the security numbers are read: it holds nothing else here. Basket: 0.9."""
    pq.write_table(pa.table({'sid': pa.array([1001, 1002], pa.int32())}), folder / 'bars_2006.parquet')
    x = load(folder, 2004, END)
    assert x.silent.set_index('sid').taken_as[1001] == 'halted'
    t = trade(x).trades.set_index('sid')
    assert (t.exit_kind[1001], str(t.exit_date[1001])[:10]) == ('period_end', '2005-12-30')
    assert t.exit_price[1001] == 40
    assert t.net[1001] == -250
    assert basket(x) == pytest.approx(-.1)


def test_a_known_gap_in_the_data_is_no_end(folder: pathlib.Path) -> None:
    """Reading 27: GOOGL after 14 December 2020 is missing data."""
    sec = pd.read_parquet(folder / 'securities.parquet')
    sec.assign(symbol=sec.symbol.mask(sec.sid == 1001, 'GOOGL')).to_parquet(folder / 'securities.parquet')
    x = load(folder, 2004, END)
    assert x.silent.set_index('sid').taken_as[1001] == 'gap'
    assert trade(x).trades.set_index('sid').net[1001] == -250


@pytest.mark.parametrize(('day', 'reason', 'exchange', 'price', 'warned'), [
    ('2005-12-09', 'takeover', 'NASDAQ', 40, False), ('2005-12-09', 'cause', 'NYSE', 28, False),
    ('2005-12-09', 'bankruptcy', 'NASDAQ', 18, False), ('2005-12-12', 'unknown', 'AMEX', 28, True)])
def test_with_a_row(folder: pathlib.Path, day: str, reason: str, exchange: str, price: float,
                    warned: bool) -> None:
    """The row decides, with its own exchange. A last_day that is not the day of the last bar is reported."""
    d = pd.read_parquet(folder / 'delist.parquet')
    d.loc[len(d) + 99] = [1001, np.datetime64(day), reason, exchange]
    d.astype({'sid': 'int32'}).to_parquet(folder / 'delist.parquet')
    x = load(folder, 2004, END)
    assert 1001 not in x.silent.sid.tolist()
    assert any('not the last session with a bar' in w for w in x.warnings) == warned
    t = trade(x).trades.set_index('sid')
    assert (t.exit_kind[1001], t.net[1001]) == ('delisted', pytest.approx(25 * price - 1250))


def test_a_row_dated_after_the_period_is_no_end_inside_it(folder: pathlib.Path) -> None:
    """Last bar of all in 2006: nothing is lost in 2005, and nothing is reported."""
    stock(folder, 2006, 1001, np.datetime64('2006-02-10'))
    d = pd.read_parquet(folder / 'delist.parquet')
    d.loc[len(d) + 99] = [1001, np.datetime64('2006-02-10'), 'bankruptcy', 'NASDAQ']
    d.astype({'sid': 'int32'}).to_parquet(folder / 'delist.parquet')
    x = load(folder, 2004, END)
    assert 1001 not in x.silent.sid.tolist()
    assert trade(x).trades.set_index('sid').net[1001] == -250


def test_the_last_trade_on_the_last_session_of_the_period(folder: pathlib.Path) -> None:
    """The money of a delisting on 30 December would come on the first session of 2006: no loss in 2005."""
    stock(folder, 2005, 1001, np.datetime64('2005-12-30'))
    x = load(folder, 2004, END)
    assert 1001 not in x.silent.sid.tolist()     # "the end of the loaded data is never a delisting"
    assert trade(x, at_close=False).trades.set_index('sid').exit_kind[1001] == 'sold'
