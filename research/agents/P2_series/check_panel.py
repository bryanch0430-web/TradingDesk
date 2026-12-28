"""Step 9: the finished panel against its own rules, the exchange calendar and a list of known symbol changes.

usage: python check_panel.py
"""

import exchange_calendars as xc
import pandas as pd
from clean import BITS
from common import BAN, PANEL, W, connect
from yahoo import read

# old symbol, new symbol, first day of the new one, is it one security?
CASES = [
    ('ACE', 'CB', '2016-01-15', True),
    ('GDI', 'IR', '2020-03-02', True),
    ('IR', 'TT', '2020-03-02', True),
    ('UA', 'UAA', '2016-12-07', True),
    ('UA.C', 'UA', '2016-12-07', True),
    ('GOOG', 'GOOGL', '2014-04-03', False),  # GOOG goes on as class C after a 2 for 1, GOOGL starts
    ('HEI.A', 'HEI.A', '2017-10-19', True),  # spelled HEIA for 12 sessions
    ('PBR.A', 'PBR.A', '2017-11-06', True),
    ('CMCS.A', 'CMCS.A', '2020-04-29', True),  # spelled twice for two days
    ('CMCS.A', 'CMCS.A', '2020-12-15', True),
    ('SBC', 'T', '2005-12-01', True),
    ('PCLN', 'BKNG', '2018-02-27', True),
    ('KFT', 'MDLZ', '2012-10-02', True),
    ('HANS', 'MNST', '2012-01-09', True),
    ('WM', 'WMI', '2008-09-29', False),
    ('GM', 'GM', '2010-11-18', False),
    ('T', 'T', '2005-11-21', False),
]


def rules(c) -> None:
    ban = ','.join(f"'{x}'" for x in sorted(BAN))
    q = f"""select year(d) y, count(*) n, count(distinct sid) sids, count(*) - count(distinct (sid, d)) twice,
      count(*) filter (d >= date '2021-01-01' or symbol in ({ban})) forbidden,
      count(*) filter (close_ok is null or close_ok <= 0 or open_ok <= 0 or adj <= 0 or hi < lo) broken,
      avg((open_ok is null)::int) no_open, avg((open_ok is null)::int) filter (dv > 1e6) no_open_1m,
      count(*) filter (flags & {BITS['CLOSE_SUSPECT']} > 0) close_suspect,
      count(*) filter (flags & {BITS['EXDATE']} > 0) exdates from p group by 1 order by 1"""
    x = c.execute(q).df()
    print(x.round(4).to_string())
    assert x[['twice', 'forbidden', 'broken']].sum().sum() == 0


def calendar(c) -> None:
    d = pd.DatetimeIndex(c.execute("select d::timestamp d from p where symbol = 'SPY' order by d").df().d)
    k = xc.get_calendar('XNYS', start='2003-01-01').sessions_in_range('2004-01-02', '2020-12-31')
    print('SPY days', len(d), 'exchange sessions', len(k), 'equal', bool(len(d) == len(k) and (d == k).all()))


def jumps(c) -> None:
    """Split-adjusted close changes beyond a factor of 1.5: how many are left, by size of the stock."""
    q = f"""with a as (select sid, symbol, d, flags, close_ok, close_ok * adj p, dv,
        lag(close_ok * adj) over w p0, lag(close_ok) over w c0
        from p window w as (partition by sid order by d))
      select year(d) y, count(*) filter (abs(ln(p / p0)) > ln(1.5) and c0 >= 5 and dv > 1e6) moves,
        count(*) filter (abs(ln(p / p0)) > ln(1.5) and flags & {BITS['EXDATE']} > 0) on_exdates,
        count(*) filter (c0 >= 5 and dv > 1e6) rows_liquid from a where p0 is not null group by 1 order by
        1"""
    print(c.execute(q).df().to_string())


def cases(c) -> None:
    ch = pd.read_parquet(PANEL / 'symbol_chain.parquet')
    for old, new, day, same in CASES:
        t = pd.Timestamp(day)
        a = ch[(ch.symbol == old) & (ch.first_d < t)].sort_values('last_d')
        b = ch[(ch.symbol == new) & (ch.first_d <= t) & (ch.last_d >= t)]
        got = bool(len(a) and len(b) and a.sid.iloc[-1] == b.sid.iloc[0])
        end = a.last_d.max().date() if len(a) else None
        name = b.name.iloc[0] if len(b) else None
        print(
            'ok ' if got == same else 'BAD',
            old,
            '->',
            new,
            day,
            'joined',
            got,
            '| old ends',
            end,
            '| new is',
            name,
        )


def benchmarks(c) -> None:
    """SPY's daily close change, ours and Yahoo's, against the index itself; first days of 2004."""
    raw = W / 'data/research/macro/raw'
    y = pd.DataFrame({k: read(raw / f'{k}.json')[0].set_index('d').close for k in ('SPY', '_GSPC')})
    a = (
        c.execute("select d::timestamp d, close_ok from p where symbol = 'SPY' order by d")
        .df()
        .set_index('d')
    )
    r = 1e4 * a.join(y).pct_change(fill_method=None)
    x = pd.DataFrame({'ours': (r.close_ok - r['_GSPC']).abs(), 'yahoo': (r.SPY - r['_GSPC']).abs()})
    print('mean absolute difference from the index, basis points')
    print(x.groupby(x.index.year).mean().round(1).T.to_string())
    q = """select symbol, d::date d, open_ok, close_ok, hi, lo, vol, n, flags from p
      where symbol in ('SPY', 'IBM') and d < date '2004-01-08' order by symbol, d"""
    print(c.execute(q).df().to_string())


def main() -> None:
    c = connect()
    c.execute(f"create view p as select * from read_parquet('{PANEL.as_posix()}/bars_*.parquet')")
    rules(c), calendar(c), jumps(c), cases(c), benchmarks(c)


if __name__ == '__main__':
    main()
