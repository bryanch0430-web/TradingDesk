"""Step 7: every input row that is not in the panel, with the reason.

  test symbol      exchange test tickers (ZVZZ.T, ZTEST, ...)
  over the counter  stocks that the set holds only on five days at the end of 2020 (spelling.py)
  spelled twice    a second copy of a row under another spelling, 2020-04-29 and 30 (spelling.py)
  no session       a day on which SPY did not trade
  double form      the same security under two spellings on one day (ARBA and ARBA.D); the busier row is kept
usage: python excluded.py <year> [<year> ...] | python excluded.py merge
"""

import sys

import pandas as pd
from common import OUT, PANEL, TEST, connect, month_files

SQL = """
create table x as
select h.ticker symbol, h.d, h.dv, h.n, coalesce(h.c16, h.lc) px,
  case when h.ticker like 'OTC:%' then 'over the counter'
    when h.ticker like 'DUP:%' then 'spelled twice'
    when regexp_matches(h.ticker, '{test}') then 'test symbol'
    when h.d not in (select d from '{ses}') then 'no session' else 'double form' end reason
from read_parquet({files}) h left join (select symbol, d from read_parquet('{panel}')) p
  on p.symbol = h.ticker and p.d = h.d where p.symbol is null
"""


def one_year(y: int, dst: str) -> None:
    c = connect()
    f = [x for x in month_files() if f'/d_{y}-' in x]
    c.execute(
        SQL.format(
            test=TEST, ses=(OUT / 'sessions.parquet').as_posix(), files=f, panel=f'{dst}/bars_{y}.parquet'
        )
    )
    c.execute(f"copy (select * from x order by d, symbol) to '{(OUT / f'excluded_{y}.parquet').as_posix()}'")
    n = c.execute(f'select count(*) from read_parquet({f})').fetchone()[0]
    k = c.execute(f"select count(*) from '{dst}/bars_{y}.parquet'").fetchone()[0]
    e = c.execute('select count(*) from x').fetchone()[0]
    assert n == k + e, (y, n, k, e)
    print(
        y,
        'input',
        n,
        'panel',
        k,
        'excluded',
        c.execute('select reason, count(*) from x group by 1').fetchall(),
    )


def merge() -> None:
    d = pd.concat([pd.read_parquet(f) for f in sorted(OUT.glob('excluded_20??.parquet'))], ignore_index=True)
    d.to_parquet((PANEL if OUT.name == 'P2_series' else OUT) / 'excluded.parquet')
    print(d.groupby([pd.to_datetime(d.d).dt.year, 'reason']).size().unstack(fill_value=0).to_string())


if __name__ == '__main__':
    if sys.argv[1] == 'merge':
        merge()
    else:
        for yy in sys.argv[1:]:
            one_year(int(yy), (PANEL if OUT.name == 'P2_series' else OUT).as_posix())
