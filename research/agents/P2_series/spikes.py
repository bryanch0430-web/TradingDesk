"""Extra table: closes that look false because the next session undoes them. NOT point in time: it reads the
next day.

A row is listed when the close moved more than 25% from the last close, no split was found, and the next
session's first price and close are both back within a quarter of that move. The panel is not changed by this
table.
usage: python spikes.py
"""

import pandas as pd
from clean import BITS
from common import OUT, PANEL, connect

SQL = """
with a as (
  select sid, symbol, d, close_ok * adj p, coalesce(open_ok, close_ok) * adj o, close_ok, dv, n, flags,
    median(dv) over (partition by sid order by d rows between 20 preceding and 1 preceding) mdv
  from read_parquet('{src}')
), b as (
  select *, lag(p) over w p0, lead(p) over w p2, lead(o) over w o2 from a window w as (partition by sid order
  by d)
)
select sid, symbol, d, close_ok, p / p0 ratio, dv, mdv, n, flags, flags & {sus} > 0 suspect from b
where abs(ln(p / p0)) > 0.25 and flags & {ex} = 0
  and abs(ln(p2 / p0)) < 0.25 * abs(ln(p / p0)) and abs(ln(o2 / p0)) < 0.25 * abs(ln(p / p0)) order by d, sid
"""


def main() -> None:
    dst = PANEL if OUT.name == 'P2_series' else OUT
    q = SQL.format(src=f'{dst.as_posix()}/bars_*.parquet', sus=BITS['CLOSE_SUSPECT'], ex=BITS['EXDATE'])
    x = connect().execute(q).df()
    x.to_parquet(dst / 'spikes_not_point_in_time.parquet')
    x['y'] = pd.to_datetime(x.d).dt.year
    x['liquid'] = (x.mdv >= 1e6) & (x.close_ok / x.ratio >= 5)
    print(
        x.groupby('y')
        .agg(rows=('d', 'size'), suspect=('suspect', 'sum'), liquid=('liquid', 'sum'))
        .to_string()
    )
    print(x[x.liquid].drop(columns=['sid', 'y', 'liquid', 'flags']).round(3).to_string())


if __name__ == '__main__':
    main()
