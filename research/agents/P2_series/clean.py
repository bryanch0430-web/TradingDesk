"""Step 3: rows with a security number, one robust open and one robust close per day.

open_ok uses only prices known by 09:35 New York on the day, and earlier days:
  no trade by 09:34                                                   null, OPEN_LATE
  first price inside [last close, 5-minute VWAP], widened by XO       first price
  else, VWAP within GO of the last close, or solid volume             5-minute VWAP, OPEN_VWAP
  else, or a jump of more than GO on next to no dollar volume         null, OPEN_BAD
close_ok uses the whole day, first case that holds:
  half day, last regular price off the day's VWAP by more than XH and by more than XR of the day's log range
  (at most XM), 16:00 price no better, VWAP within XV of the first half hour's: thin prints after 13:00
                                                                             VWAP, CLOSE_VWAP
  first price of 16:00-16:15 within XC of the last regular price (or 0.3 of the day's log range, at most
  0.05) and S16 of the day's volume or more at that minute                   16:00 price
  S16B of the volume or more, inside the day's range widened by a tenth      16:00 price
  last regular price more than XV off the VWAP, 16:00 price half as far      16:00 price
  else                                                                       last regular price, CLOSE_LAST
Closes more than 0.2 off the VWAP are kept and flagged CLOSE_SUSPECT: most of them are real.
usage: python clean.py <bucket>
"""

import sys

from common import BUCKETS, OUT, ROOT_SQL, TEST, connect, month_files

XO, GO, S5, XC, XV, XH, XR, XM = 0.07, 0.10, 0.003, 0.01, 0.10, 0.02, 0.7, 0.15
S16, S16B = 0.0005, 0.02
BITS = {
    'OPEN_LATE': 1,
    'OPEN_VWAP': 2,
    'OPEN_BAD': 4,
    'OPEN_THIN': 8,
    'CLOSE_LAST': 16,
    'CLOSE_NO16': 32,
    'CLOSE_ONLY16': 64,
    'HALF_DAY': 128,
    'HI_BAD': 256,
    'LO_BAD': 512,
    'THIN': 1024,
    'GAP': 2048,
    'EXDATE': 4096,
    'EX_LOWCONF': 8192,
    'LINK_DAY': 16384,
    'JUMP': 32768,
    'FIRST': 65536,
    'UNRESOLVED': 131072,
    'CLOSE_SUSPECT': 262144,
    'CLOSE_VWAP': 524288,
}
FLAGS_SQL = ' + '.join(
    f"(case when {{{k}}} then {v} else 0 end)"
    for k, v in BITS.items()
    if k not in ('EXDATE', 'EX_LOWCONF', 'LINK_DAY', 'JUMP', 'UNRESOLVED')
)

PRICE_SQL = """
b as (
  select *, lag(close_ok) over w pc, si - lag(si) over w gap, dv / vol vw,
    median(dv) over (partition by sid order by si rows between 20 preceding and 1 preceding) mdv,
    median(vol) over (partition by sid order by si rows between 20 preceding and 1 preceding) mvol,
    count(*) over (partition by sid order by si rows between 20 preceding and 1 preceding) nprev
  from a window w as (partition by sid order by si)
), p as (
  select *, m0 <= 574 and v5 is not null early,
    greatest(o / greatest(coalesce(pc, v5), v5), least(coalesce(pc, v5), v5) / o) - 1 ex,
    greatest(o / v5, v5 / o) - 1 dev5, greatest(v5 / pc, pc / v5) - 1 gap5, greatest(o / pc, pc / o) - 1 gapo,
    v5 * q5 / nullif(mdv, 0) s5
  from b
), q as (
  select *,
    early and ((ex > {xo} and gap5 > {go} and not (s5 >= 0.05 and dev5 <= 0.25))
      or (coalesce(s5, 1) < {s5} and greatest(coalesce(gap5, 0), coalesce(gapo, 0)) > {go})) bad
  from p
), r as (
  select *, case when not early or bad then null when ex > {xo} then v5 else o end open_ok from q
)"""

CLOSE_SQL = """case when lc is null then c16
    when half and abs(ln(lc / (dv / vol))) > greatest({xh}, least({xr} * ln(hi / lo), {xm}))
      and (c16 is null or abs(ln(c16 / (dv / vol))) > {xv})
      and coalesce(abs(ln(v30 / (dv / vol))), 0) <= {xv} then dv / vol
    when c16 is null then lc
    when abs(ln(c16 / lc)) <= greatest({xc}, wild) and (half or q16 >= {s16} * vol) then c16
    when c16 not between lo / 1.1 and hi * 1.1 then lc
    when not half and q16 >= {s16b} * vol then c16
    when abs(ln(lc / (dv / vol))) > {xv}
      and abs(ln(c16 / (dv / vol))) < 0.5 * abs(ln(lc / (dv / vol))) then c16
    else lc end"""

SQL = """
copy (
with h as (
  select {root} t, h.*, s.si, s.half from read_parquet({files}) h join ses s on s.d = h.d
), j as (
  select h.*, c.sid, c.link <> '' and h.si = c.sa link_day from h join chain c on c.symbol = h.t
    and h.si between c.sa and c.sz where c.sid % {k} = {b}
), a as (
  select *, {close} close_ok from (select *, {wild} wild from j)
  qualify row_number() over (partition by sid, si order by dv desc, ticker) = 1
), {price}
select sid, ticker symbol, d, si, open_ok, close_ok, hi, lo, vol, dv, n, o, m0, v5, v30, lc, c16, pc, gap,
mdv, mvol,
  nprev, vw, link_day, lag(pc) over w pc2,
  median(abs(ln(close_ok / pc))) over (partition by sid order by si rows between 40 preceding and 1 preceding)
  mad,
  median(n) over (partition by sid order by si rows between 20 preceding and 1 preceding) mn, {flags} flags
from r window w as (partition by sid order by si) order by sid, si
) to '{out}' (format parquet, row_group_size 200000)
"""

COND = {
    'OPEN_LATE': 'not coalesce(early, false)',
    'OPEN_VWAP': 'early and not bad and ex > {xo}',
    'OPEN_BAD': 'early and bad',
    'OPEN_THIN': 'early and coalesce(s5, 0) < {s5}',
    'CLOSE_LAST': 'lc is not null and c16 is not null and close_ok <> c16',
    'CLOSE_NO16': 'c16 is null',
    'CLOSE_ONLY16': 'lc is null',
    'HALF_DAY': 'half',
    'HI_BAD': 'hi > 1.15 * greatest(close_ok, vw, coalesce(open_ok, vw))',
    'LO_BAD': 'lo * 1.15 < least(close_ok, vw, coalesce(open_ok, vw))',
    'CLOSE_SUSPECT': 'abs(ln(close_ok / vw)) > 0.2',
    'CLOSE_VWAP': 'half and close_ok <> lc and close_ok is distinct from c16',
    'THIN': 'n < 20',
    'GAP': 'gap > 1',
    'FIRST': 'pc is null',
}
WILD = 'least(0.3 * ln(hi / lo), 0.05)'


def flags_sql() -> str:
    """Sum of the flag bits that need only the day's row and the past."""
    return FLAGS_SQL.format(**{k: v.format(xo=XO, s5=S5) for k, v in COND.items()})


def price_sql() -> str:
    return PRICE_SQL.format(xo=XO, go=GO, s5=S5)


def close_sql() -> str:
    return CLOSE_SQL.format(xc=XC, xv=XV, xh=XH, xr=XR, xm=XM, s16=S16, s16b=S16B)


def calendar(c) -> None:
    """Sessions with New York early closes marked."""
    import exchange_calendars as xc
    import pandas as pd

    cal = xc.get_calendar('XNYS', start='2003-12-01', end='2020-12-31')
    half = pd.DataFrame({'hd': pd.to_datetime(cal.early_closes).tz_localize(None)})
    c.register('half_df', half)
    c.execute(f"""create table ses as select s.d, s.si, h.hd is not null half
        from '{(OUT / 'sessions.parquet').as_posix()}' s left join half_df h on h.hd::date = s.d""")


def main(b: int) -> None:
    c = connect()
    calendar(c)
    c.execute(f"create table chain as select * from '{(OUT / 'symbol_chain.parquet').as_posix()}'")
    out = (OUT / f'clean_{b}.parquet').as_posix()
    c.execute(
        SQL.format(
            root=ROOT_SQL,
            files=month_files(),
            k=BUCKETS,
            b=b,
            close=close_sql(),
            price=price_sql(),
            flags=flags_sql(),
            out=out,
            wild=WILD,
            test=TEST,
        )
    )
    print(
        b,
        c.execute(f"select count(*), count(distinct sid), min(d), max(d) from '{out}'").fetchone(),
        flush=True,
    )


if __name__ == '__main__':
    main(int(sys.argv[1]))
