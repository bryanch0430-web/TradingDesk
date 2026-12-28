"""Step 4: share splits of every security, from prices and volumes up to and including the ex-date.

For each day with a large overnight ratio R = last close / price of the day:
  0. log R is the middle one of three measures: first price, half-hour VWAP, close. First prices on ex-dates
     are often stale or false, and one bad print must not decide;
  1. the best usual factor f has the highest prior weight times closeness (Gaussian in log R);
  2. the day must look like an ordinary day at a new price: |log R - log f| small, VWAP and close at the new
     level, dollar volume near its 20-day median (so share volume moves by about f the opposite way);
  3. small forward factors, low prices, restless stocks, busy days and days on which the whole market gaps
     need closer agreement or are refused, because real falls look the same there.
The first day of a Nasdaq "D" symbol proves a corporate action; it widens the tolerance, not the factor list.
A first price more than 15% off the day's VWAP is replaced by the VWAP of the first half hour, or of the day.
usage: python splits.py
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd
from common import EVENTS, OUT, connect, kind

# new shares per old share, with a prior weight (relative frequency among real splits)
FORWARD = {
    2: 1.0,
    1.5: 0.5,
    3: 0.15,
    4 / 3: 0.08,
    1.25: 0.08,
    4: 0.05,
    5: 0.03,
    10: 0.01,
    7: 0.01,
    6: 0.01,
    2.5: 0.01,
    8: 0.005,
    20: 0.001,
    50: 0.001,
}
REVERSE = {
    10: 1.0,
    5: 0.6,
    4: 0.35,
    20: 0.35,
    3: 0.3,
    15: 0.25,
    8: 0.2,
    2: 0.2,
    6: 0.2,
    7: 0.15,
    25: 0.15,
    30: 0.15,
    12: 0.12,
    50: 0.1,
    40: 0.08,
    100: 0.06,
    35: 0.05,
    60: 0.03,
    9: 0.03,
    80: 0.02,
    75: 0.02,
    200: 0.02,
    150: 0.02,
    2.5: 0.02,
    1.5: 0.02,
}
GRID = pd.DataFrame(
    [(np.log(f), f, np.log(w)) for f, w in FORWARD.items()]
    + [(-np.log(k), 1 / k, np.log(w)) for k, w in REVERSE.items()],
    columns=['lf', 'factor', 'lw'],
)
PLAIN = ('plain', 'class')


@dataclass(frozen=True)
class Rule:
    """Limits of the split rule.

    e = |log R - log f|; ld = log(dollar volume / 20-day median); mad = median of |daily log change| over 40
    days; mn = median number of minutes with trades over 20 days; breadth = share of stocks that gap 7% or
    more that day.
    """

    # scores
    s0: float = 0.02  # width of e, forward
    s0r: float = 0.05  # width of e, reverse
    cap: float = 6.0  # largest penalty of one price measure
    damp: float = 1.5  # the three price measures count as two
    conf: float = 0.80  # share of the weight below which the factor is marked uncertain
    # largest e
    e_small: float = 0.03  # 5/4 and 4/3 (0.04 if the first price is within 0.01)
    e_fwd: float = 0.06  # 3/2 and up; from 2 up plus (mad - 0.015), at most 0.04 more
    e_two: float = 0.08  # 2, if ld <= ld_cheap
    e_rare: float = 0.035  # 5/2, 6, 7, 8, 20, 50 (a spin-off of 85% looks like 7 for 1)
    e_rev2: float = 0.10  # reverse 2 and 2.5
    e_rev: float = 0.20  # other reverse factors
    # largest ld
    ld_small: float = 0.7  # 5/4 and 4/3
    ld_small2: float = 1.3  # the same if mn >= 200, mad <= 0.012 and e <= 0.02
    ld_mid: float = 1.2  # 3/2
    ld_fwd: float = 1.8  # 2 and up
    ld_calm: float = 0.7  # added for 3/2 and up if price >= 20, mad <= 0.015 and e <= 0.04
    ld_crash: float = 1.4  # up to 8 if mn >= 200 (Leap 2007, Tableau 2016 and Luckin 2020 were falls)
    ld_earn: float = 1.2  # factors up to 2 on an earnings day (Green Mountain fell by a third on 2011-11-10)
    e_earn: float = 0.025  # the same; half of it for 5/4 and 4/3
    ld_rev2: float = 1.0  # reverse 2 and 2.5
    ld_rev: float = 2.5  # reverse 3
    ld_rev4: float = 3.3  # reverse 4 and up: news that quadruples a price brings far more volume
    ld_low: float = -3.5  # smallest ld of any split
    busy: float = 1.0  # above this ld a forward split needs price >= px_busy and the close at the level
    px_busy: float = 20.0
    # price, noise and market
    px_fwd: float = 10.0  # below it a forward split needs ld <= ld_cheap, e <= e_small and a certain factor
    ld_cheap: float = 0.7
    px_min: float = 5.0  # no forward split below it
    calm_k: float = 12.0  # log f of a forward split must be this many times mad
    calm_k2: float = 25.0  # the same if breadth > wide
    calm_k3: float = 40.0  # the same for the rare 5/2 (Dendreon fell by 60% on 2007-05-09)
    calm_k4: float = 20.0  # the same for 2 and up if breadth <= panic
    wide: float = 0.02
    panic: float = 0.035  # no factor below 2 if breadth is above this
    # level of the day
    level: float = 0.12  # forward: largest distance of the VWAP from the new level (close: 1.5 times)
    level_rev: float = 0.35  # reverse: the same
    held: float = 0.45  # reverse: half-hour VWAP and close at most this part of |log f| away
    # activity
    n_small: float = 30.0  # smallest mn for 5/4 and 4/3
    n_big: float = 5.0  # smallest mn for forward factors above 2
    n_rev: float = 5.0  # smallest mn for reverse factors
    halt: float = 0.2  # forward: if mn >= 60, trades in this part of mn minutes or more, and before 10:00
    mdv_min: float = 5000.0  # smallest 20-day median dollar volume


FEATURES = """
with a as (
  select sid, symbol, d, si, flags, open_ok, close_ok, vw, v30, n, vol, dv, pc, pc2, gap, mdv, mvol, nprev,
    mad, mn, link_day, coalesce(open_ok, v30, o, c16) p1,
    symbol like '%.D' and coalesce(lag(symbol) over (partition by sid order by si), '') not like '%.D' d_start
  from read_parquet('{src}')
), b as (
  select *, case when abs(ln(p1 / vw)) <= 0.15 then p1
    when v30 is not null and abs(ln(v30 / vw)) <= 0.15 then v30 else vw end p0
  from a where pc is not null
), c as (
  select *, ln(pc / p0) rf, ln(pc / v30) r3, ln(pc / close_ok) rc, ln(pc / vw) rv, ln(vol / mvol) lv,
    ln(dv / mdv) ld
  from b
)
select *, case when v30 is null then rf else rf + r3 + rc - least(rf, r3, rc) - greatest(rf, r3, rc) end r,
  r - ln(pc / pc2) r2
from c where abs(rf) > ln(1.07) or abs(r) > ln(1.07) or d_start or link_day
"""
# share of securities at 5 dollars or more whose first price is 7% or more away from the last close, per day
BREADTH = """
select d, avg((abs(ln(coalesce(open_ok, v30, vw) / pc)) > ln(1.07))::int) b
from read_parquet('{src}') where pc >= 5 and mdv >= 100000 group by d
"""


def best_factor(x: pd.DataFrame, p: Rule) -> pd.DataFrame:
    """Most probable factor of each row, the error e of the middle measure and the factor's share of the
    weight.

    The first price, the half-hour VWAP and the close each vote with a capped Gaussian score, the later ones
    with less weight because the day's own move is in them; the sum is damped because they are not
    independent.
    """
    r, lf = x.r.to_numpy()[:, None], GRID.lf.to_numpy()[None, :]
    noise = (x.mad.fillna(0.02).clip(0, 0.05).to_numpy() + 0.01 / x.pc.to_numpy())[:, None]
    s = np.where(lf > 0, p.s0, p.s0r)
    ll = np.zeros((len(x), lf.shape[1]))
    for col, w in (('rf', 0.5), ('r3', 0.8), ('rc', 1.2)):
        m = x[col].fillna(x.r).to_numpy()[:, None]
        ll -= np.minimum(0.5 * ((m - lf) / (s + w * noise)) ** 2, p.cap)
    ll = GRID.lw.to_numpy()[None, :] + ll / p.damp - np.log(s)
    ll = np.where((r > 0) == (lf > 0), ll - 50 * np.maximum(np.abs(r - lf) - 0.25, 0), -1e9)
    i = ll.argmax(1)
    top = ll[np.arange(len(x)), i]
    share = 1 / np.exp(np.clip(ll - top[:, None], -700, 0)).sum(1)
    return x.assign(factor=GRID.factor.to_numpy()[i], lf=lf[0, i], e=x.r.to_numpy() - lf[0, i], share=share)


def decide(x: pd.DataFrame, p: Rule) -> pd.DataFrame:
    """Accept or refuse the best factor of each row; `why` names the first test that failed."""
    x = best_factor(x, p)
    f, ld, ae, ds = x.factor, x.ld.fillna(0.0), x.e.abs(), x.d_start
    small, mid, rev, rev2 = (f > 1) & (f < 1.45), (f > 1.45) & (f < 1.9), f < 1, (f < 1) & (f > 0.36)
    e_fwd = p.e_fwd + (x.mad.fillna(0) - 0.015).clip(0, 0.04) * (f > 1.9)
    e_fwd = np.where((f == 2) & (ld <= p.ld_cheap), np.maximum(e_fwd, p.e_two), e_fwd)
    first = small & ((x.rf - x.lf).abs() <= 0.01)  # the first price is exact, the rest of the day drifted
    rare = f.isin([2.5, 6, 7, 8, 20, 50])
    e_max = np.select(
        [first, small, rare, rev & ds, rev2, rev],
        [p.e_small + 0.01, p.e_small, p.e_rare, p.e_rev, p.e_rev2, p.e_rev],
        e_fwd,
    )
    steady = small & (x.mn.fillna(0) >= 200) & (ae <= 0.02) & (x.mad.fillna(1) <= 0.012)
    calm = p.ld_calm * ((x.pc >= 20) & (x.mad.fillna(1) <= 0.015) & (ae <= 0.04))
    ld_max = np.select(
        [ds, steady, small, mid, rev2, f < 0.26, rev],
        [9.0, p.ld_small2, p.ld_small, p.ld_mid + calm, p.ld_rev2, p.ld_rev4, p.ld_rev],
        p.ld_fwd + calm,
    )
    far = (x.rc - x.lf).abs()
    lf_size = np.where(small, 0.5, 1.0)
    tests = [
        ('factor', ae <= e_max),
        ('dollar volume high', ld <= ld_max),
        ('dollar volume low', ds | (ld >= p.ld_low)),
        (
            'low price',
            rev
            | ds
            | (x.pc >= p.px_fwd)
            | ((x.pc >= p.px_min) & (ld <= p.ld_cheap) & (ae <= p.e_small) & (x.share >= p.conf)),
        ),
        ('busy', rev | ds | (ld <= p.busy) | ((x.pc >= p.px_busy) & (far <= p.level))),
        ('looks like a crash', rev | ds | (f > 9) | (x.mn.fillna(0) < 200) | (ld <= p.ld_crash)),
        ('earnings day', rev | ds | (f > 2.2) | ~x.earn | ((ld <= p.ld_earn) & (ae <= p.e_earn * lf_size))),
        ('level', (x.rv - x.lf).abs() <= np.where(rev, p.level_rev, p.level)),
        (
            'close level',
            far <= np.where(rev, np.minimum(2 * p.level_rev, p.held * x.lf.abs()), 1.5 * p.level),
        ),
        (
            'half-hour level',
            ds
            | (f > 2.2)
            | ((x.r3.fillna(x.r) - x.lf).abs() <= np.where(rev, p.held * x.lf.abs(), 1.5 * p.level)),
        ),
        ('trading halted', rev | ds | (x.mn.fillna(0) < 60) | ((x.n >= p.halt * x.mn) & x.r3.notna())),
        ('thin reverse', ~rev | ds | (x.mn.fillna(0) >= p.n_rev)),
        ('earlier close', x.r2.isna() | ((np.sign(x.r2) == np.sign(x.lf)) & (x.r2.abs() > 0.5 * x.lf.abs()))),
        (
            'thin',
            ds
            | (
                (~small | (x.mn.fillna(0) >= p.n_small))
                & (x.mdv.fillna(0) >= p.mdv_min)
                & ((f < 2.2) | (x.mn.fillna(0) >= p.n_big))
            ),
        ),
        ('restless stock', rev | ds | (x.lf >= np.where(f == 2.5, p.calm_k3, p.calm_k) * x.mad.fillna(0.02))),
        (
            'wide market move',
            rev
            | ds
            | (x.breadth <= p.wide)
            | (((f > 1.9) | (x.breadth <= p.panic)) & (x.lf >= p.calm_k2 * x.mad.fillna(0.02)))
            | ((f > 1.9) & (x.breadth <= p.panic) & (x.lf >= p.calm_k4 * x.mad.fillna(0.02))),
        ),
        ('history', ds | (x.nprev >= 5) | (ae <= p.e_small)),
        ('1-for-1.5 without D', ds | ((f - 2 / 3).abs() > 0.01)),
    ]
    why = np.full(len(x), '', dtype=object)
    for name, ok in tests:
        why = np.where((why == '') & ~np.asarray(ok, dtype=bool), name, why)
    x['why'] = why
    x['split'] = x.why == ''
    x['lowconf'] = x.split & (x.share < p.conf)
    return x


def earnings_days(sid: pd.Series, si: pd.Series) -> np.ndarray:
    """True on the session of an earnings 8-K of the company and on the session after it (dates only)."""
    c = connect()
    ch = pd.read_parquet(OUT / 'symbol_chain.parquet')
    c.register(
        'ch', ch.assign(cik=ch.cik_zip.fillna(ch.cik_master))[['sid', 'cik']].dropna().drop_duplicates()
    )
    c.execute(f"create table ses as select si, d::date d from '{(OUT / 'sessions.parquet').as_posix()}'")
    c.execute(
        f"create table e as select distinct cik, d::date d from '{EVENTS.as_posix()}' where d < '2021-01-01'"
    )
    e = c.execute('''select distinct ch.sid, s.si + k.k si from e asof join ses s on s.d >= e.d
        join ch on ch.cik = e.cik, (values (0), (1)) k(k)''').df()
    key = pd.MultiIndex.from_frame(e[['sid', 'si']])
    return pd.MultiIndex.from_arrays([sid, si]).isin(key)


def features() -> pd.DataFrame:
    c = connect()
    src = (OUT / 'clean_?.parquet').as_posix()
    x = c.execute(FEATURES.format(src=src)).df()
    x['kind'] = x.symbol.map(kind)
    x['breadth'] = x.d.map(c.execute(BREADTH.format(src=src)).df().set_index('d').b)
    x['earn'] = earnings_days(x.sid, x.si)
    return x.sort_values(['sid', 'si']).reset_index(drop=True)


def main() -> None:
    x = decide(features(), Rule())
    x.to_parquet(OUT / 'split_candidates.parquet')
    s = x[x.split & x.kind.isin(PLAIN)]
    s.to_parquet(OUT / 'splits_raw.parquet')
    print('candidates', len(x), 'splits', len(s), 'uncertain factor', int(s.lowconf.sum()))
    print(s.factor.round(3).value_counts().to_dict())


if __name__ == '__main__':
    main()
