"""My own list of large overnight moves in liquid stocks, from the raw files only (no panel file is read
here).

Continuity: symbol of the day, Nasdaq letters D/E/Q folded into the four-letter root; the four spelling
stretches are
folded with my own rule (letters only). Kept: last close 5 dollars or more, 20-day median dollar volume one
million or
more, first price at least 30% lower or 45% higher than the last close with the
day's average price two thirds of the way
there, or the first half hour's average price beyond the limit.
usage: python moves.py
"""

import numpy as np

from q2 import OUT, connect, nearest, raw_files

LOW, HIGH = 0.70, 1.45
KEY = r"""case
  when d between date '2017-10-19' and date '2017-11-03' or d >= date '2020-12-15' then
    case when regexp_matches(ticker, '^[A-Z]{5}$') and ticker not in ('GOOGL') then
      case when substr(ticker, 5, 1) in ('D', 'E', 'Q') then substr(ticker, 1, 4) else ticker end else ticker
      end
  when regexp_matches(ticker, '^[A-Z]{4}[.][DEQ]$') then substr(ticker, 1, 4)
  when regexp_matches(ticker, '^[A-Z]{1,4}[.][A-CK]$') then replace(ticker, '.', '')
  else ticker end"""
SQL = """
with a as (select ticker, {key} root, d, o, m0, v5, q5, v30, lc, c16, hi, lo, vol, dv, n, coalesce(c16, lc) c
    from read_parquet({f}) where regexp_matches(ticker, '^[A-Z]{{1,5}}([.][A-Z])?$')),
b as (select * from a qualify row_number() over (partition by root, d order by dv desc, ticker) = 1),
s as (select d, row_number() over (order by d) si from (select distinct d from b where ticker = 'SPY')),
e as (select b.*, s.si, dv / nullif(vol, 0) vw, lag(c) over w c0, lag(lc) over w lc0, lag(dv / nullif(vol,
0)) over w vw0,
    lag(d) over w d0, lag(ticker) over w t0, si - lag(si) over w gap,
    median(dv) over (w rows between 20 preceding and 1 preceding) mdv,
    median(vol) over (w rows between 20 preceding and 1 preceding) mvol,
    median(n) over (w rows between 20 preceding and 1 preceding) mn,
    count(*) over (w rows between 20 preceding and 1 preceding) k20
  from b join s using (d) window w as (partition by root order by d))
select * from e where c0 >= 5 and mdv >= 1e6 and vw0 >= 0.7 * c0 and vw0 <= 1.45 * c0
  and ((o / c0 < {lo} and vw / c0 < 0.8) or (o / c0 > {hi} and vw / c0 > 1.3) or v30 / c0 < {lo} or v30 / c0
  > {hi})
order by d, root
"""


def main() -> None:
    c = connect()
    x = c.execute(SQL.format(key=KEY, f=raw_files(), lo=LOW, hi=HIGH)).df()
    p1 = np.where((x.o / x.vw - 1).abs() <= 0.15, x.o, x.v30.fillna(x.vw))
    x['ratio'] = x.c0 / p1
    x['near'], x['miss'] = nearest(x.ratio.to_numpy())
    x['ld'], x['lv'] = np.log(x.dv / x.mdv), np.log(x.vol / x.mvol)
    x.to_parquet(OUT / 'moves.parquet')
    print(len(x), 'by year', x.groupby(x.d.dt.year).size().to_dict(), 'gap > 1:', int((x.gap > 1).sum()))
    print('near a usual factor within 6%', int((x.miss.abs() <= 0.06).sum()))


if __name__ == '__main__':
    main()
