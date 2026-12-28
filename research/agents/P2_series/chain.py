"""Step 2: join runs of different symbols into one security when identity, price and volume all agree.

Identity evidence for "symbol A became symbol B" (roots; the letters D, E, Q were folded in step 1):
  M  one permanent id of the security master carries both names and its price dates cover the change
  Z  one SEC company number used A, then B, in the dated tickers of the announcement table
  F  a class share got a Nasdaq status letter in place of its class letter (MOLX.A -> MOLA.E)
  S  both are share classes of one company by their spelling (UA.C -> UA)
  P  the master says B's company traded before B's first day under a name nobody else claims, and exactly one
     symbol ended the day before at the same price and dollar volume
Without evidence nothing is joined. If B was already in use by another company, its run is cut first (T).
usage: python chain.py
"""

import re

import numpy as np
import pandas as pd
from common import MASTER, OUT, ROOT_SQL, ZIP, connect, kind, month_files, norm, split_flag

TOL = 0.25  # largest |log(first price of B / last close of A)| accepted at a change of symbol
TOL_TAKE = 0.15  # the same when B was already in use by another company
TOL_P = 0.03  # the same without a name match (evidence P)
MAXGAP = 10  # sessions between the last day of A and the first day of B
SLACK = pd.Timedelta(days=30)
KINDS = {'plain', 'class', 'letter'}
FACTORS = np.array(
    [2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 25, 30, 35, 40, 50, 60, 75, 80, 100, 1.5, 4 / 3, 1.25]
)
LOGF = np.log(np.concatenate([FACTORS, 1 / FACTORS]))
EDGE = ['rid', 't', 'a', 'z', 'sa', 'sz', 'n', 'fp0', 'c1', 'mdv0', 'mdv1']


def root(sym: str) -> str:
    return split_flag(sym)[0]


def names_from_master(m: pd.DataFrame) -> pd.DataFrame:
    """One row per (permaticker, root symbol): the last symbol (own) and every related one."""
    m = m.assign(sym=[[t, *r.split()] for t, r in zip(m.ticker, m.relatedtickers, strict=True)]).explode(
        'sym'
    )
    m['own'] = m.sym == m.ticker
    m['sym'] = m.sym.map(norm).map(root)
    m = m.sort_values(['own', 'permaticker'], ascending=[False, True]).drop_duplicates(['permaticker', 'sym'])
    return m[['permaticker', 'cik', 'sym', 'own', 'first', 'last', 'category', 'exchange', 'name']]


def load_master() -> pd.DataFrame:
    m = pd.read_csv(MASTER, dtype=str, keep_default_na=False)
    m['cik'] = pd.to_numeric(m.secfilings.str.extract(r'CIK=0*(\d+)')[0])
    m['first'], m['last'] = pd.to_datetime(m.firstpricedate), pd.to_datetime(m.lastpricedate)
    return m


def load_zip() -> pd.DataFrame:
    """Company number, root symbol and date of each announcement; `asof` marks symbols recorded on the day."""
    z = pd.read_parquet(ZIP, columns=['cik', 'ticker', 'ticker_confidence', 'announced_date_et'])
    z = z[z.ticker.notna()].copy()
    z['cik'], z['sym'] = z.cik.astype('int64'), z.ticker.map(norm).map(root)
    z['d'] = pd.to_datetime(z.announced_date_et)
    z['asof'] = z.ticker_confidence == 'as_of'
    return z[['cik', 'sym', 'd', 'asof']]


def flag_pairs(syms: list[str]) -> pd.DataFrame:
    """MOLX.A -> MOLA.E and back. MOLA is the folded root of MOLA.E."""
    s = pd.DataFrame({'t': syms})
    c = s[s.t.str.fullmatch(r'[A-Z]{4}\.[A-CK]')].assign(k=lambda x: x.t.str[:3] + x.t.str[5])
    p = c.merge(s[s.t.str.fullmatch(r'[A-Z]{4}')].assign(k=lambda x: x.t), on='k', suffixes=('a', 'b'))[
        ['ta', 'tb']
    ]
    return pd.concat([p, p.rename(columns={'ta': 'tb', 'tb': 'ta'})], ignore_index=True).assign(ev='F')


def class_pairs(syms: list[str]) -> pd.DataFrame:
    """UA.C and UA, one company by their spelling, both ways. Joined only if the price carries on."""
    have = set(syms)
    s = [t for t in syms if re.fullmatch(r'[A-Z]{1,4}\.[A-CFKSY]', t) and t.partition('.')[0] in have]
    p = pd.DataFrame({'ta': s, 'tb': [t.partition('.')[0] for t in s]})
    return pd.concat([p, p.rename(columns={'ta': 'tb', 'tb': 'ta'})], ignore_index=True).assign(ev='S')


def zip_pairs(z: pd.DataFrame) -> pd.DataFrame:
    """from = first day A was seen, to = last day B was seen."""
    g = z.groupby(['cik', 'sym']).d.agg(['min', 'max']).reset_index()
    p = g.merge(g, on='cik', suffixes=('a', 'b'))
    p = p[(p.syma != p.symb) & (p['maxb'] > p['mina'])]
    return p.rename(columns={'syma': 'ta', 'symb': 'tb', 'mina': 'lo', 'maxb': 'hi'})[
        ['ta', 'tb', 'lo', 'hi']
    ].assign(ev='Z')


def master_pairs(nm: pd.DataFrame) -> pd.DataFrame:
    n = nm[['permaticker', 'sym', 'first', 'last']]
    p = n.merge(n[['permaticker', 'sym']], on='permaticker', suffixes=('a', 'b'))
    p = p[p.syma != p.symb]
    return p.rename(columns={'syma': 'ta', 'symb': 'tb', 'first': 'lo', 'last': 'hi'})[
        ['ta', 'tb', 'lo', 'hi']
    ].assign(ev='M')


def nearest_factor(lr: np.ndarray) -> np.ndarray:
    """log of the usual split factor nearest to the price ratio A/B."""
    return LOGF[np.abs(-lr[:, None] - LOGF[None, :]).argmin(1)] if len(lr) else lr


def candidates(r: pd.DataFrame, pairs: pd.DataFrame) -> pd.DataFrame:
    """Every pair of runs in which B starts 1 to MAXGAP sessions after A ends and some evidence names both."""
    r = r[r.t.map(kind).isin(KINDS)]
    a = r[['rid', 't', 'z', 'sz', 'c1', 'mdv1', 'n']].add_suffix('_a').rename(columns={'t_a': 'ta'})
    b = r[['rid', 't', 'a', 'sa', 'fp0', 'mdv0', 'n']].add_suffix('_b').rename(columns={'t_b': 'tb'})
    x = a.merge(pairs, on='ta').merge(b, on='tb')
    x['gap'] = x.sa_b - x.sz_a
    x = x[x.gap.between(1, MAXGAP)]
    x = x[x.lo.isna() | ((x.lo <= x.z_a + SLACK) & (x.hi >= x.a_b - SLACK))].copy()
    x['lr'] = np.log((x.fp0_b / x.c1_a).astype(float))
    x['lv'] = np.log(((x.mdv0_b + 1) / (x.mdv1_a + 1)).astype(float))
    return judge(x)


def judge(x: pd.DataFrame) -> pd.DataFrame:
    """Collapse the evidence per pair of runs and judge price continuity."""
    g = x.sort_values('ev').groupby(['rid_a', 'rid_b'])
    y = g.first()
    y['ev'] = g.ev.agg(lambda s: ''.join(sorted(set(s))))
    y = y.reset_index().drop(columns=['lo', 'hi'])
    lf = nearest_factor(y.lr.to_numpy())
    y['cont'] = y.lr.abs() <= TOL
    y['splitlike'] = ~y.cont & ((y.lr + lf).abs() <= 0.15) & ((y.lv.abs() <= 1.6) | (y.mdv1_a < 50_000))
    y['ok'] = y.cont | y.splitlike
    y['cost'] = np.where(y.cont, y.lr.abs(), 0.5) + 0.05 * y.lv.abs() + 0.05 * (y.gap - 1)
    return y


def pick(y: pd.DataFrame, a: str = 'rid_a', b: str = 'rid_b') -> pd.DataFrame:
    """One successor per run and one predecessor per run, cheapest pair first."""
    used_a, used_b, keep = set(), set(), []
    z = y[y.ok].sort_values(['cost', a, b])
    for i, ra, rb in zip(z.index, z[a], z[b], strict=True):
        if ra not in used_a and rb not in used_b:
            used_a.add(ra)
            used_b.add(rb)
            keep.append(i)
    return y.loc[keep]


def day_rows(c, syms: list[str]) -> pd.DataFrame:
    """Daily prices of a few roots with the previous close."""
    q = f"""with a as (select ticker, {ROOT_SQL} t, h.d, s.si, coalesce(o, v30, c16) o, v30,
        coalesce(lc, c16) c, dv
        from read_parquet({month_files()}) h join '{(OUT / 'sessions.parquet').as_posix()}' s on s.d = h.d
        where {ROOT_SQL} in (select unnest(?)))
        select * from a qualify row_number() over (partition by t, d order by dv desc, ticker) = 1 order by t,
        d"""
    d = c.execute(q, [syms]).df()
    d['fp'] = np.where(np.log(d.o / d.v30).abs() > 0.1, d.v30, d.o)
    d['pc'], d['ps'] = d.groupby('t').c.shift(), d.groupby('t').si.shift()
    return d


def takeovers(c, r: pd.DataFrame, pairs: pd.DataFrame, done: set[int]) -> pd.DataFrame:
    """A ends for good without a successor while B, named by the evidence, is in use: does B carry on at A's
    price?
    """
    r = r[r.t.map(kind).isin(KINDS)]
    last = r.groupby('t').sz.max()
    a = r[~r.rid.isin(done) & (r.sz < r.sz.max() - MAXGAP) & (r.sz == r.t.map(last))]
    a = a[['rid', 't', 'z', 'sz', 'c1', 'mdv1']].rename(columns={'t': 'ta'})
    b = r[['rid', 't', 'sa', 'sz']].add_suffix('_b').rename(columns={'t_b': 'tb'})
    x = a.merge(pairs, on='ta').merge(b, on='tb')
    x = x[(x.sa_b <= x.sz) & (x.sz_b > x.sz)]
    x = x[x.lo.isna() | ((x.lo <= x.z + SLACK) & (x.hi >= x.z))]
    x = x.drop_duplicates(['rid', 'rid_b'])
    d = day_rows(c, sorted(x.tb.unique())).rename(columns={'t': 'tb'})
    y = x.merge(d[['tb', 'd', 'si', 'fp', 'pc', 'ps', 'dv']], on='tb')
    y = y[(y.si > y.sz) & (y.si <= y.sz + 5)].sort_values('si').drop_duplicates(['rid', 'rid_b'])
    y['lr_a'], y['lr_b'] = np.log((y.fp / y.c1).astype(float)), np.log((y.fp / y.pc).astype(float))
    y['ok'] = (y.lr_a.abs() <= TOL_TAKE) & (y.lr_b.abs() >= 0.04) & (y.lr_a.abs() * 1.5 < y.lr_b.abs())
    y['close_call'] = ~y.ok & (y.lr_a.abs() <= TOL_TAKE)
    return y


def displaced(c, r: pd.DataFrame, pairs: pd.DataFrame, done: set[int]) -> pd.DataFrame:
    """B starts, its master entry or company number used A until then, and A trades on at another price: A was
    given
    to somebody else (FOXA took over from NWSA, a new NWSA was listed the same day)."""
    r = r[r.t.map(kind).isin(KINDS)]
    b = r[~r.rid.isin(done) & (r.sa > 1)][['rid', 't', 'a', 'sa', 'fp0', 'mdv0']].rename(columns={'t': 'tb'})
    a = r[['rid', 't', 'sa', 'sz', 'mdv']].add_suffix('_a').rename(columns={'t_a': 'ta'})
    x = b.merge(pairs, on='tb').merge(a, on='ta')
    x = x[(x.sa_a < x.sa) & (x.sz_a >= x.sa) & (x.lo <= x.a - SLACK) & (x.hi >= x.a)]
    x = x.drop_duplicates(['rid', 'rid_a'])
    d = day_rows(c, sorted(x.ta.unique())).rename(columns={'t': 'ta'})
    y = x.merge(d[['ta', 'd', 'si', 'fp', 'pc', 'ps', 'dv']], on='ta')
    y = y[(y.si >= y.sa) & (y.si <= y.sa + 1)].sort_values('si').drop_duplicates(['rid', 'rid_a'])
    y['lr_b'] = np.log((y.fp0 / y.pc).astype(float))
    y['lr_a'] = np.log((y.fp / y.pc).astype(float))
    y['ok'] = (y.lr_b.abs() <= TOL) & (y.lr_a.abs() >= 0.25) & (y.lr_b.abs() * 1.5 < y.lr_a.abs())
    y['cost'] = y.lr_b.abs() + 0.05 * np.log(((y.mdv0 + 1) / (y.mdv_a + 1)).astype(float)).abs()
    return y.reset_index(drop=True)


def reused_without_gap(c, r: pd.DataFrame, nm: pd.DataFrame) -> pd.DataFrame:
    """A dead company of the master owned the symbol, and the symbol trades on at once at another price."""
    m = nm[nm.own & (nm['last'] < '2020-12-20') & (nm['last'] >= '2004-01-05')]
    x = r.merge(m[['sym', 'permaticker', 'first', 'last']], left_on='t', right_on='sym')
    x = x[(x.a <= x['last']) & (x.z > x['last'] + pd.Timedelta(days=10))]
    d = day_rows(c, sorted(x.t.unique()))
    y = x[['rid', 't', 'permaticker', 'last']].merge(d[['t', 'd', 'si', 'fp', 'pc', 'ps', 'dv']], on='t')
    y = y[(y.d > y['last']) & (y.d <= y['last'] + pd.Timedelta(days=15))].sort_values('si')
    y['lr_b'] = np.log(y.fp / y.pc)
    y = y.sort_values('lr_b', key=np.abs, ascending=False).drop_duplicates('rid')
    starts = set(zip(r.t, r.sa, strict=True))
    fresh = np.array([k not in starts for k in zip(y.t, y.si, strict=True)], dtype=bool)
    y['ok'] = (y.lr_b.abs() >= 0.15) & fresh
    return y.rename(columns={'rid': 'rid_b'})


def cut_runs(r: pd.DataFrame, cuts: pd.DataFrame) -> tuple[pd.DataFrame, list[int]]:
    """Split run rid_b before session `si`. Returns the runs and the ids of the later parts, in the order of
    `cuts`.
    """
    r, new = r.copy(), []
    for k in cuts.itertuples():
        i = r.index[(r.t == r.t[r.rid == k.rid_b].iloc[0]) & (r.sa < k.si) & (r.sz >= k.si)][0]
        q = r.loc[i].copy()
        q['rid'], q['sa'], q['a'], q['fp0'] = int(r.rid.max()) + 1, int(k.si), k.d, k.fp
        r.loc[i, ['sz', 'c1']] = [int(k.ps), k.pc]
        r = pd.concat([r, q.to_frame().T], ignore_index=True).astype(r.dtypes.to_dict())
        new.append(int(q.rid))
    return r, new


def by_elimination(r: pd.DataFrame, nm: pd.DataFrame, la: set[int], lb: set[int]) -> pd.DataFrame:
    """Evidence P. `open_a`: no master entry explains why A stopped; `need`: the master wants a predecessor
    for B.

    Common stocks only, neither symbol used within a year on its other side, and no prices near 10 or 25
    dollars,
    where blank-check shares and small bonds make equal prices common.
    """
    r = r[r.t.map(kind).isin(KINDS)].sort_values(['t', 'sa'])
    fresh_b = (r.sa - r.groupby('t').sz.shift()).fillna(999) > 250
    gone_a = (r.groupby('t').sa.shift(-1) - r.sz).fillna(999) > 250
    n = nm[nm.category.str.contains('Common')][['sym', 'own', 'first', 'last']]
    a = r[gone_a & ~r.rid.isin(la) & (r.mdv1 > 20_000)][EDGE]
    k = a.merge(nm[nm.own], left_on='t', right_on='sym')
    dead = set(k.rid[(k['last'] - k.z).abs() <= SLACK])
    b = r[fresh_b & ~r.rid.isin(lb) & (r.mdv0 > 20_000)][EDGE]
    k = b.merge(n, left_on='t', right_on='sym')
    need = set(k.rid[(k['first'] < k.a - 2 * SLACK) & (k['last'] > k.a)])
    x = a.assign(si=a.sz + 1).merge(b, left_on='si', right_on='sa', suffixes=('_a', '_b'))
    x['lr'] = np.log((x.fp0_b / x.c1_a).astype(float))
    x['lv'] = np.log((x.mdv0_b / x.mdv1_a).astype(float))
    x = x[(x.lr.abs() <= TOL_P) & (x.lv.abs() <= 1.2)].copy()
    x['round'] = x.c1_a.between(9.5, 10.7) | x.c1_a.between(23.5, 27)
    x['open_a'], x['need'] = ~x.rid_a.isin(dead), x.rid_b.isin(need)
    x['single'] = ~x.rid_b.duplicated(keep=False) & ~x.rid_a.duplicated(keep=False)
    x['ok'] = x.open_a & x.need & x.single & ~x['round']
    return x.rename(columns={'t_a': 'ta', 't_b': 'tb'})


def assign_sid(r: pd.DataFrame, links: list[tuple[int, int]]) -> pd.Series:
    """Security number per run: linked runs share one; numbers follow first day and symbol."""
    nxt = dict(links)
    has_prev = {b for _, b in links}
    sid, out = 0, {}
    for x in r.sort_values(['sa', 't']).rid:
        if x in has_prev:
            continue
        sid += 1
        while x is not None:
            out[x] = sid
            x = nxt.get(x)
    return r.rid.map(out).astype(int)


def master_scores(ch: pd.DataFrame, nm: pd.DataFrame, cik: pd.Series) -> pd.DataFrame:
    """Every plausible (sid, permaticker): dates of the id cover half of the security's days or more.

    `rank`: 0 the SEC company number seen in dated announcements is the id's, 1 no such number, 2 another
    number.
    """
    s = ch[ch.kind.isin(KINDS)][['sid', 'symbol', 'first_d', 'last_d', 'mdv']]
    x = s.merge(nm, left_on='symbol', right_on='sym')
    lo, hi = x[['first_d', 'first']].max(axis=1), x[['last_d', 'last']].min(axis=1)
    x['days'] = ((hi - lo).dt.days + 1).clip(lower=0)
    x['pts'] = x.days * np.where(x.own, 1.2, 1)
    g = (
        x[x.days > 0]
        .groupby(['sid', 'permaticker'], as_index=False)
        .agg(pts=('pts', 'sum'), days=('days', 'sum'), mdv=('mdv', 'max'))
    )
    span = s.assign(span=(s.last_d - s.first_d).dt.days + 1).groupby('sid').span.sum()
    g['cover'] = g.days / g.sid.map(span)
    g = g[g.cover >= 0.5].merge(
        nm.drop_duplicates('permaticker')[['permaticker', 'cik', 'category', 'exchange', 'name']],
        on='permaticker',
    )
    z = g.sid.map(cik)
    g['rank'] = np.select([z == g.cik, z.isna() | g.cik.isna()], [0, 1], 2)
    return g


def siblings(a: str, b: str) -> bool:
    """Two share classes of one company by their spelling: ADVN.A and ADVN.B, FOX and FOXA, but not BPOP and
    BPOP.M.
    """
    if 'letter' in (kind(a), kind(b)):
        return False
    a, b = a.partition('.')[0], b.partition('.')[0]
    return (
        a == b
        or (a.startswith(b) or b.startswith(a))
        and abs(len(a) - len(b)) == 1
        and min(len(a), len(b)) > 1
    )


def attach_master(ch: pd.DataFrame, nm: pd.DataFrame, cik: pd.Series) -> pd.DataFrame:
    """One permanent id per security, best evidence first.

    The master lists old and present symbols without their dates, so AGN (Allergan Inc) also looks like the
    later
    Allergan plc. An id already given to a security trading at the same time goes to a second one only if both
    are
    share classes of one company; otherwise the second one falls back to its next candidate, or gets none.
    Without a
    matching company number the busier security goes first: its rivals are mostly notes and closed-end funds.
    """
    g = master_scores(ch, nm, cik)
    g['sure'] = g['rank'] == 0
    g['size'] = (np.log10(g.mdv.fillna(0) + 1) - 0.5 * (g['rank'] == 2)).round(1)
    g = g.sort_values(['sure', 'size', 'pts', 'permaticker'], ascending=[False, False, False, True])
    span = ch.groupby('sid').agg(a=('first_d', 'min'), z=('last_d', 'max'), s=('symbol', 'last'))
    a, z, sym = span.a.to_dict(), span.z.to_dict(), span.s.to_dict()
    held, got, keep = {}, set(), []
    for i, sid, pid in zip(g.index, g.sid, g.permaticker, strict=True):
        if sid in got:
            continue
        rivals = [q for q in held.get(pid, []) if a[q] <= z[sid] - SLACK and a[sid] <= z[q] - SLACK]
        if any(not siblings(sym[q], sym[sid]) for q in rivals):
            continue
        held.setdefault(pid, []).append(sid)
        got.add(sid)
        keep.append(i)
    return g.loc[keep, ['sid', 'permaticker', 'cik', 'category', 'exchange', 'name', 'cover', 'rank']]


def attach_zip(ch: pd.DataFrame, z: pd.DataFrame) -> pd.Series:
    """SEC company number most often seen with the security's symbol inside its dates."""
    s = ch[ch.kind.isin(KINDS)][['sid', 'symbol', 'first_d', 'last_d']]
    x = s.merge(z, left_on='symbol', right_on='sym')
    x = x[(x.d >= x.first_d) & (x.d <= x.last_d + pd.Timedelta(days=5))]
    g = x.groupby(['sid', 'cik']).agg(k=('d', 'size'), q=('asof', 'sum')).reset_index()
    g = g.sort_values(['q', 'k', 'cik'], ascending=[False, False, True]).drop_duplicates('sid')
    return g.set_index('sid').cik


def identify(ch: pd.DataFrame, nm: pd.DataFrame, z: pd.DataFrame) -> pd.DataFrame:
    """Company numbers and master id of every security; `id_conflict`: the two sources name different
    companies.
    """
    cik = attach_zip(ch, z)
    m = attach_master(ch, nm, cik).rename(columns={'cik': 'cik_master'})
    m['id_conflict'] = m.pop('rank') == 2
    ch = ch.merge(m, on='sid', how='left')
    ch['cik_zip'] = ch.sid.map(cik)
    ch['id_conflict'] = ch.id_conflict.fillna(False).astype(bool)
    return ch


def build(c, r: pd.DataFrame, nm: pd.DataFrame, z: pd.DataFrame) -> tuple[pd.DataFrame, list, dict]:
    """All joins. Returns runs (cut where needed), links and the audit tables."""
    pairs = pd.concat(
        [flag_pairs(list(r.t.unique())), class_pairs(sorted(r.t.unique())), zip_pairs(z), master_pairs(nm)],
        ignore_index=True,
    )
    first = pick(candidates(r, pairs))
    t = takeovers(c, r, pairs, set(first.rid_a))
    tk = t[t.ok].sort_values('lr_a', key=np.abs).drop_duplicates('rid').drop_duplicates(['tb', 'si'])
    r, new = cut_runs(r, tk)
    links = list(zip(tk.rid, new, strict=True))
    v = displaced(c, r, pairs, set(first.rid_b) | set(new))
    vk = pick(v, 'rid_a', 'rid')
    r, _ = cut_runs(r, vk.rename(columns={'rid': 'rid_new', 'rid_a': 'rid_b'}))
    links += list(zip(vk.rid_a, vk.rid, strict=True))
    u = reused_without_gap(c, r, nm)
    r, _ = cut_runs(r, u[u.ok])
    ta, tb = {a for a, _ in links}, {b for _, b in links}
    y = candidates(r, pairs)
    y.loc[y.rid_b.isin(tb) | y.rid_a.isin(ta), 'ok'] = False
    k = pick(y)
    y['linked'] = y.index.isin(k.index)
    links += list(zip(k.rid_a, k.rid_b, strict=True))
    p = by_elimination(r, nm, {a for a, _ in links}, {b for _, b in links})
    links += list(zip(p[p.ok].rid_a, p[p.ok].rid_b, strict=True))
    ev = {
        **dict(zip(k.rid_b, k.ev, strict=True)),
        **dict.fromkeys(new, 'T'),
        **dict.fromkeys(vk.rid, 'T'),
        **dict.fromkeys(p[p.ok].rid_b, 'P'),
    }
    return r, links, {'pairs': y, 'takeover': t, 'displaced': v, 'reused': u, 'elimination': p, 'ev': ev}


def main() -> None:
    c = connect()
    r = pd.read_parquet(OUT / 'runs.parquet')
    r['a'], r['z'], r['rid'] = pd.to_datetime(r.a), pd.to_datetime(r.z), np.arange(len(r))
    n0 = len(r)
    nm, z = names_from_master(load_master()), load_zip()
    r, links, audit = build(c, r, nm, z)
    r['sid'] = assign_sid(r, links)
    ses = pd.read_parquet(OUT / 'sessions.parquet').set_index('si').d
    ch = r[['sid', 't', 'sa', 'sz', 'rid', 'mdv']].rename(columns={'t': 'symbol'})
    ch['first_d'], ch['last_d'] = pd.to_datetime(ch.sa.map(ses)), pd.to_datetime(ch.sz.map(ses))
    ch['link'] = ch.rid.map(audit['ev']).fillna('')
    ch['kind'] = ch.symbol.map(kind)
    ch = ch.drop(columns='rid').sort_values(['sid', 'sa']).reset_index(drop=True)
    ch = identify(ch, nm, z)
    ch.to_parquet(OUT / 'symbol_chain.parquet')
    for name in ('pairs', 'takeover', 'displaced', 'reused', 'elimination'):
        audit[name].to_csv(OUT / f'links_{name}.csv', index=False)
    print(
        'runs',
        n0,
        '->',
        len(r),
        'links',
        len(links),
        pd.Series(audit['ev']).value_counts().to_dict(),
        'securities',
        ch.sid.nunique(),
    )
    print(
        'named pairs refused',
        int((~audit['pairs'].linked).sum()),
        'reused at once, cut',
        int(audit['reused'].ok.sum()),
        'of',
        len(audit['reused']),
    )


if __name__ == '__main__':
    main()
