"""Step 3: opening and closing price of every row, one part of the securities at a time.

The previous close `pc` is the repaired one, divided by the share factor of the day. Noise of a stock on a day:
  nn = sqrt(mad^2 + (2 x market)^2 + (0.01 / pc)^2)
mad = median absolute change of the close over 40 sessions, market = median absolute move of the liquid stocks that day (none on the first session).
All distances are absolute logs. A last close ten times above the median of the last five (or at a cent) is itself taken for junk. "Excursion" ex of a price p = the smaller one of its distances to pc and to the other
prices of the day, 0 if p lies between them.

CLOSE. s = price of the day (average 09:35-10:00, first five minutes, first price) nearest to pc; vwx = average price of the
day without the 16:00 print. The close is a misprint if one of these holds:
  A  ex >= min(max(C_LO, C_K nn), C_HI), the average of the rest of the day stayed at pc (less than C_M of the way), dollar volume not
     above C_DV times normal (else ex >= ln 10), and no second print agrees: the last regular price is far from the 16:00 price,
     or there is only one. If both agree: ex >= C_TWO, ex >= 5 nn and less than C_S16 of the volume at 16:00
  B  ten times above pc, and either above 900 dollars, or less than C_DV times the normal shares and some price of the day still near pc
  C  ten times off pc, day with less than C_THIN of the normal shares and dollars, or fifty times off and less than C_FAR of the dollars: the row holds only junk (not in the first five rows of a line)
  F  first row of a line with a close outside of FIRST: the next price of the row inside of it (last regular price, 16:00, averages, low)
  X  first row with nothing but placeholder prices (HOLDER, or above 3,000 dollars): no close, the row leaves the table
hand/closes.csv names three closes by hand (H, or kept). Replaced by: the last regular price if only the 16:00 print is false; else vwx, or s if false prints pull vwx; else pc (carried).
OPEN (reading 28). On the first day of a series only a print twice or half the rest counts. The first price if the first trade comes before 10:00, else null. It is a misprint if
  ex >= min(max(O_LO, O_K nn), max(O_HI, O_KH nn)), with O_K3 instead of O_K if the first five minutes hold less than O_THIN of a
  normal day's dollar volume (counted at pc), and no solid trading at that level: at least O_SOLID of a normal day in the first five
  minutes at an average nearer to the print than to the rest, and ex < O_MAX.
A lone first print (less than O_THIN and no average of 09:35-10:00) gets no wider cap from the market's move: nn without market in O_KH nn.
Also, whatever its volume, a first price O_WILD times off both pc and the repaired close while these two lie within a factor of two.
Replaced by the average price of 09:35-10:00; if there is none (or it is junk), by the rest of the day; null if the
day holds only junk and its close is the carried one.
usage: python prices.py noise | python prices.py <part>
"""

import sys

import pandas as pd

from common import FLAG, HAND, OUT, PARTS, base, connect, ns, sessions

C_LO, C_K, C_HI, C_M, C_DV, C_TWO, C_S16, C_THIN = 0.15, 7.0, 1.0, 0.30, 3.0, 0.30, 0.005, 0.01
C_FAR = 0.05  # 16:00 price and last regular price disagree; dollars of a junk day
O_LO, O_K, O_K3, O_HI, O_KH, O_THIN, O_SOLID, O_MAX, O_WILD = 0.10, 6.0, 3.0, 0.25, 2.5, 0.001, 0.03, 0.40, 4.0
JUNK = 0.25
FIRST = (0.02, 900.0)  # range in which a price of a first row is believed
HOLDER = (199999.99, 199000.0, 99999.99, 19999.99, 9999.99, 9999.0, 1999.99, 999.99, 0.01)  # placeholder prices of the exchanges
JUNK1 = "(close0 in ({holder}) or close0 >= 3000 and symbol not like 'BRK%')"  # no other line starts above 3,000 dollars

COLS = 'sid0,symbol,d,si,open0,close0,hi,lo,vol,dv,n,adj0,flags0,o,m0,v5,q5,v30,q30,lc,m1,c16,q16'

SQL = """
with q as (
  select p.sid, b.*, coalesce(f.f, 1.0) f, coalesce(dd.mo, 0) mo, coalesce(dd.mc, 0) mc, h.act from {src} b
  join pieces p on p.sid0 = b.sid0 and b.si between p.lo and p.hi
  left join hand h on h.symbol = b.symbol and h.si = b.si
  left join shares f on f.sid = p.sid and f.si = b.si left join noise dd on dd.si = b.si
), r0 as (
  select *, [x for x in [close0, lc, c16, case when q30 - q5 > 0 then (v30 * q30 - v5 * q5) / (q30 - q5) end, v5, o, lo] if x between {low} and {high}][1] fx,
    row_number() over (partition by sid order by si) rn, product(f) over (partition by sid order by si) cf from q
), r1 as (
  select *, cf * case when rn > 1 then close0 when fx is null and {junk1} then null else coalesce(fx, close0) end cx from r0
), r as (
  select *, lag(cx ignore nulls) over w / cf p1, median(cx) over (partition by sid order by si rows between 5 preceding and 1 preceding) / cf p5
  from r1 window w as (partition by sid order by si)
), a as (
  select *, case when p1 >= 10 * p5 or p1 <= 0.011 and p1 <= 0.1 * p5 then p5 else p1 end pc0, si - lag(si) over w gap, dv / vol vw,
    case when c16 is null then dv / vol when vol - q16 > 0 then (dv - c16 * q16) / (vol - q16) end vwx,
    case when q30 - q5 > 0 then (v30 * q30 - v5 * q5) / (q30 - q5) end af,
    median(dv) over m20 mdv, median(vol) over m20 mvol
  from r window w as (partition by sid order by si),
    m20 as (partition by sid order by si rows between 20 preceding and 1 preceding)
), b0 as (
  select *, median(abs(ln(close0 / pc0))) over (partition by sid order by si rows between 40 preceding and 1 preceding) mad,
    coalesce(pc0, fx, close0) px
  from a
), b as (
  select *, sqrt(greatest(coalesce(mad, 0.02), 0.004) ** 2 + (2 * mc) ** 2 + (0.01 / px) ** 2) nc,
    sqrt(greatest(coalesce(mad, 0.02), 0.004) ** 2 + (2 * mo) ** 2 + (0.01 / px) ** 2) no,
    sqrt(greatest(coalesce(mad, 0.02), 0.004) ** 2 + (0.01 / px) ** 2) own,
    list_sort([struct_pack(k := abs(ln(x / px)), x := x) for x in [af, v5, o] if x > 0])[1].x s0,
    c16 is not null and lc is not null and abs(ln(c16 / lc)) <= {far} two,
    lc is not null and c16 is not null and close0 = c16 and abs(ln(c16 / lc)) > {far} only16
  from b0
), c as (
  select *, ln(close0 / px) xp, ln(close0 / coalesce(vwx, vw)) xv, ln(coalesce(vwx, vw) / px) xm,
    dv > {dv} * coalesce(mdv, 1e18) busy, coalesce(s0, px) s
  from b
), d as (
  select *, case when xp * xv > 0 then least(abs(xp), abs(xv)) else 0 end ex from c
), e as (
  select *, case when act = 'keep' then '' when act is not null then 'H'
    when pc0 is null then case when fx is null and {junk1} then 'X' when close0 <> px then 'F' else '' end
    when close0 >= 10 * px and (close0 >= {high} or px >= 0.5 and vol < {dv} * coalesce(mvol, 1e18) and abs(ln(s / px)) <= 0.7) then 'B'
    when rn > 5 and pc0 is not null and abs(xp) >= ln(10) and vol < {thin} * mvol and dv < {thin} * mdv then 'C'
    when rn > 5 and pc0 is not null and abs(xp) >= ln(50) and px between 0.5 and {high} and dv < {far} * mdv then 'C'
    when ex >= least(greatest({ck} * nc, {clo}), {chi}) and abs(xm) < {cm} * abs(xp) and (not busy or ex >= ln(10))
      and (not two or (ex >= greatest({ctwo}, 5 * nc) and q16 < {s16} * vol)) then 'A' else '' end rc
  from d
), g as (
  select *, case when rc = '' then close0
    when act = 'vwx' then vwx when act = 's' then s when act = 'lc' then lc when act = 'pc' then px when rc = 'F' then px when rc = 'X' then null
    when only16 and abs(ln(lc / px)) < 0.5 * abs(xp) then lc
    when abs(ln(s / px)) > 0.7 then px
    when rc = 'A' and (abs(ln(s / px)) > 0.5 * abs(xp) or abs(ln(vwx / s)) < 0.02 or (vwx - s) / nullif(close0 - s, 0) not between 0 and 0.25) then vwx
    else s end close1 from e
), h as (
  select *, lag(close1) over (partition by sid order by si) / f pc from g
), i as (
  select *, coalesce(pc, close1) py,
    coalesce(af, case when v5 is null and abs(ln(v30 / o)) > 0.005 then v30 end) r1,
    case when v5 is not null and vol - q5 > 0 then (dv - v5 * q5) / (vol - q5)
      when v5 is null and vol - q30 > 0 then (dv - v30 * q30) / (vol - q30) end r2
  from h
), j as (
  select *, case when r2 > 0 and abs(ln(r2 / o)) < abs(ln(close1 / o)) then r2 else close1 end r3,
    case when r2 > 0 and abs(ln(r2 / py)) < abs(ln(close1 / py)) then r2 else close1 end r4
  from i
), k as (
  select *, case when r1 > 0 and least(abs(ln(r1 / r4)), abs(ln(r1 / py))) <= {junk} then r1 end r1ok from j
), l as (
  select *, coalesce(r1ok, r3) ref, coalesce(r1ok, r4) rep, coalesce(q5 * py / mdv, 0) s5 from k
), m as (
  select *, case when ln(o / py) * ln(o / ref) > 0 then least(abs(ln(o / py)), abs(ln(o / ref))) else 0 end eo from l
), n as (
  select *, coalesce(m0 < 600, false) early,
    coalesce(m0 < 575, false) and (
      (s5 >= {solid} and v5 is not null and v5 <> o and abs(ln(v5 / o)) < 0.5 * eo
        and (eo < {omax} or (af is not null and af > 0 and abs(ln(af / py)) > 0.20)))
      or (s5 >= {solid} and v5 is not null and v5 > 0 and v5 <> o and q5 * py >= 100000 and abs(ln(v5 / o)) <= ln(1.07))
      or (af is not null and af > 0 and abs(ln(af / o)) <= ln(1.07))
    ) solid,
    coalesce(m0 < 600 and pc > 0 and v5 > 0 and af > 0
      and abs(ln(o / pc)) > ln(1.07) and abs(ln(o / v5)) > ln(1.07) and abs(ln(o / af)) > ln(1.07)
      and abs(ln(v5 / pc)) <= ln(1.03) and abs(ln(af / pc)) <= ln(1.03) and abs(ln(af / v5)) <= ln(1.03), false) odd_first,
    case when pc is null then ln(2) else least(greatest({olo}, case when s5 < {othin} then {ok3} else {ok} end * no), greatest({ohi}, {okh} * case when s5 < {othin} and af is null then own else no end)) end lim
  from m
), d_fix as (
  select *,
    list_sort([struct_pack(k := abs(ln(x / py)), x := x) for x in [
      case when v5 > 0 and abs(ln(v5 / o)) > 0.05 then v5 end,
      case when r2 > 0 then r2 end
    ] if x is not null])[1].x d_alt
  from n
), z as (
  select *, early and (eo >= lim and not coalesce(solid, false) or odd_first or coalesce(wild, false)) bad,
    r1ok is null and rep = close1 and close1 = pc and rc <> '' carried,
    case when r1ok is not null and d_alt is not null
      and abs(ln(r1ok / py)) > ln(1.05) and abs(ln(r1ok / d_alt)) > ln(1.03) and abs(ln(d_alt / py)) <= ln(1.15)
      then d_alt when odd_first then af else rep end rep_final
  from (select *, pc >= 0.05 and abs(ln(o / pc)) >= ln({wild}) and abs(ln(o / close1)) >= ln({wild}) and abs(ln(close1 / pc)) <= ln(2) wild from d_fix)
)
select sid, sid0, symbol, d, si, close1, case when not early or bad and carried then null when bad then rep_final else o end open1, rc, bad, r1ok is not null by_ten, early, o, m0, pc, gap,
  s5, eo, ex, no, mdv, mad, open0, close0, adj0, flags0, hi, lo, vol, dv, n, v5, af, lc, c16, vw
from z
"""

NOISE = """
with a as (
  select si, o, m0, close0, lag(close0 * adj0) over w / adj0 pc,
    median(dv) over (partition by sid0 order by si rows between 20 preceding and 1 preceding) mdv
  from {src} window w as (partition by sid0 order by si)
)
select si, median(abs(ln(o / pc))) filter (m0 < 600) mo, median(abs(ln(close0 / pc))) mc, count(*) n
from a where pc >= 5 and mdv >= 1e6 group by 1
"""


def sql(src: str) -> str:
    """The price rules over any source with the columns COLS; needs the tables pieces, shares, hand and noise."""
    return SQL.format(
        src=src, far=C_FAR, dv=C_DV, thin=C_THIN, clo=C_LO, ck=C_K, chi=C_HI, cm=C_M, ctwo=C_TWO, s16=C_S16, junk=JUNK,
        solid=O_SOLID, low=FIRST[0], high=FIRST[1], junk1=JUNK1.format(holder=', '.join(map(str, HOLDER))), omax=O_MAX, olo=O_LO, othin=O_THIN, ok3=O_K3, ok=O_K, ohi=O_HI, okh=O_KH, wild=O_WILD,
    )  # fmt: skip


def noise() -> None:
    """Median move of the liquid stocks per session, from every fifth security (the others change nothing)."""
    c = connect()
    src = base('sid0,si,o,m0,close0,dv,adj0', "sid0 % 5 = 0 and symbol not like '%.%'")
    c.execute(f"copy ({NOISE.format(src=src)}) to '{(OUT / 'noise.parquet').as_posix()}' (format parquet)")
    n, k = c.execute(f"select count(*), min(n) from '{(OUT / 'noise.parquet').as_posix()}'").fetchall()[0]
    assert n >= 4279 and k >= 50, (n, k)


def limits(p: pd.DataFrame) -> pd.Series:
    """Part of each new security number, about equal numbers of rows."""
    n = p.assign(w=p.hi - p.lo + 1).groupby('sid').w.sum().sort_index()
    return (n.cumsum() * PARTS // (n.sum() + 1)).astype(int)


def main(k: int) -> None:
    c = connect()
    p = pd.read_parquet(OUT / 'pieces.parquet')
    part = limits(p)
    p = p[p.sid.map(part) == k]
    c.register('pieces', p)
    c.register('shares', pd.read_parquet(OUT / 'shares.parquet'))
    h = pd.read_csv(HAND / 'closes.csv')
    h['si'] = ns(h.d).map(sessions().set_index('d').si)
    c.register('hand', h[['symbol', 'si', 'act']])
    c.execute(f"create table noise as select * from '{(OUT / 'noise.parquet').as_posix()}'")
    ids = sorted(p.sid0.unique())
    lo, hi = p.sid0.quantile(0.002, 'lower'), p.sid0.quantile(0.998, 'higher')  # contiguous range, the few others by name
    far = [int(x) for x in ids if not lo <= x <= hi]
    where = f'sid0 between {lo} and {hi}' + (f' or sid0 in ({",".join(map(str, far))})' if far else '')
    out = (OUT / f'px_{k:02d}.parquet').as_posix()
    c.execute(f"copy ({sql(base(COLS, where))} order by sid, si) to '{out}' (format parquet, compression zstd, row_group_size 60000)")
    want = c.execute(f'select count(*) from {base("sid0,si", where)} b join pieces p on p.sid0 = b.sid0 and b.si between p.lo and p.hi').fetchone()[0]
    assert c.execute(f"select count(*) from '{out}'").fetchone()[0] == want, 'rows lost'
    print(k, c.execute(f"select count(*), count(distinct sid), count(*) filter (bad), count(*) filter (rc <> '') from '{out}'").fetchall(), flush=True)


if __name__ == '__main__':
    assert FLAG['OPEN_LATE'] == 1
    if sys.argv[1] == 'noise':
        noise()
    else:
        for a in sys.argv[1:]:
            main(int(a))
