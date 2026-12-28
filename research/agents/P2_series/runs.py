"""Step 1: contiguous runs of each symbol with the prices and volumes at both ends.

The Nasdaq status letters D (new issue), E (late filer) and Q (bankrupt) are folded into the four-letter
root, so ARBA, ARBA.D, ARBA is one run. If two forms trade on one day the busier one is kept. A run ends when
the root has no trade for more than GAP sessions.
usage: python runs.py <bucket>|merge
"""

import sys

import pandas as pd
from common import BUCKETS, OUT, ROOT_SQL, TEST, connect, month_files

GAP = 10
SQL = """
copy (
with a0 as (
  select ticker, {root} t, h.d, s.si, vol, dv, n,
    case when o is null then coalesce(v30, c16) when abs(ln(o / v30)) > 0.1 then v30 else o end fp,
    case when lc is null then c16 when c16 is null or abs(ln(c16 / lc)) > 0.1 then lc else c16 end c
  from read_parquet({files}) h join ses s on s.d = h.d where hash({root}) % {k} = {b}
    and not regexp_matches(ticker, '{test}')
), a as (select * from a0 qualify row_number() over (partition by t, d order by dv desc, ticker) = 1
), g as (select *, si - lag(si) over w gap from a window w as (partition by t order by d)
), r as (select *, sum((gap is null or gap > {gap})::int) over (partition by t order by d) run from g
), e as (select *, row_number() over (partition by t, run order by d) i,
          row_number() over (partition by t, run order by d desc) j from r)
select t, run::int run, min(d) a, max(d) z, min(si) sa, max(si) sz, count(*) n, max(gap) filter (i > 1) mg,
  arg_min(fp, d) fp0, arg_min(ticker, d) t0, arg_max(c, d) c1, arg_max(ticker, d) t1,
  median(vol) filter (i <= 10) mv0, median(dv) filter (i <= 10) mdv0,
  median(vol) filter (j <= 10) mv1, median(dv) filter (j <= 10) mdv1, median(dv) mdv, median(c) px
from e group by t, run
) to '{out}' (format parquet)
"""


def sessions(c) -> None:
    """Calendar taken from the files themselves: every day on which SPY traded."""
    c.execute(f"""create table ses as select d, row_number() over (order by d)::int si from
        (select distinct d from read_parquet({month_files()}) where ticker = 'SPY')""")


def main(arg: str) -> None:
    c = connect()
    sessions(c)
    if arg == 'merge':
        d = pd.concat([pd.read_parquet(OUT / f'runs_{b}.parquet') for b in range(BUCKETS)], ignore_index=True)
        d = d.sort_values(['sa', 't', 'run']).reset_index(drop=True)
        d.to_parquet(OUT / 'runs.parquet')
        c.execute(f"copy (select * from ses order by si) to '{(OUT / 'sessions.parquet').as_posix()}'")
        print('runs', len(d), 'symbols', d.t.nunique(), d.a.min(), d.z.max())
        return
    out = (OUT / f'runs_{arg}.parquet').as_posix()
    c.execute(
        SQL.format(files=month_files(), k=BUCKETS, b=int(arg), gap=GAP, out=out, root=ROOT_SQL, test=TEST)
    )


if __name__ == '__main__':
    main(sys.argv[1])
