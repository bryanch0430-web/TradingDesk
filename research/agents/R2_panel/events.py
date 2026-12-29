"""Step 2: share splits and days with a value factor.

Share splits = P2's splits, less the false ones (label F) and those that were a spin-off or dividend (label A), with the factors of
hand/shares.csv; plus labels M and N (Q2's census); plus splits read from restated share counts (Q2's restated.parquet) where the price
agrees; plus the same split for the other share class; reverse splits below 5 dollars take the factor of the filings.
Value days = labels O, A, C, the days of hand/shares.csv and hand/pieces.csv marked `value`; their factor is worked out later.
Writes events.parquet (sid, sid0, symbol, si, f, source, value) and event_notes.csv (what was dropped, changed, found and refused).
"""

from fractions import Fraction

import numpy as np
import pandas as pd

from common import CUT, HAND, LABELS, OLD, OUT, Q2, SEC, base, connect, ns, sessions

SEC_WHOLE = 0.015  # the filings' factor must be 1 / whole number within 1.5%
STEP, STEP_DV = 0.60, 20000  # a step to look up in the filings: log distance of average price and close, dollars traded per day
SEC_STEP = 0.70  # and the price step must agree with it within this log distance


def nice(f: float) -> float:
    """Written-out label factor to the fraction it means: 1.667 is 5/3."""
    x = Fraction(f).limit_denominator(12)
    return float(x) if abs(float(x) / f - 1) < 0.002 else float(f)


def steps(c, k: pd.DataFrame) -> pd.DataFrame:
    """Prices around the days (sid0, si): last close, first price, half hour, average, close, 20-day dollar volume."""
    c.register('k', k[['sid0', 'si']].drop_duplicates())
    cols = 'sid0,symbol,si,d,o,m0,v30,q30,close0,dv,vol,n'
    return c.execute(f"""
      with a as (select *, lag(close0) over w pc, si - lag(si) over w gap,
        median(dv) over (partition by sid0 order by si rows between 20 preceding and 1 preceding) mdv
        from {base(cols, 'sid0 in (select sid0 from k)')} window w as (partition by sid0 order by si))
      select a.* from a join k using (sid0, si)""").df()


def fits(x: pd.DataFrame, f, tight: float) -> pd.Series:
    """Price step pc / price close to the factor f, both at the open (or half hour) and at the end of the day."""
    e = [np.log(x.pc / x[k] / f).abs() for k in ('o', 'v30', 'close0')]
    first = pd.concat(e[:2], axis=1).min(axis=1).fillna(e[2])
    return (first <= tight) & (e[2] <= 1.5 * tight)


def tolerance(f) -> np.ndarray:
    """A quarter of the way from no split to a small split, a half to a large one, at most 0.35 in logs."""
    w = np.abs(np.log(f))
    return np.minimum(0.35, np.where(w < 0.6, 0.25, 0.5) * w)


def whole(k: pd.Series) -> pd.Series:
    """Nearest whole number; above 20 a multiple of five within 2% is preferred (filings give 39.5 or 55.9)."""
    five = (k / 5).round() * 5
    return five.where((k > 20) & ((k / five - 1).abs() < 0.02), k.round())


def main() -> None:
    m = sessions().set_index('d').si
    c = connect()
    notes = []

    def note(kind, x, **k):
        for r in x.itertuples():
            notes.append({'kind': kind, 'sid0': r.sid0, 'symbol': r.symbol, 'si': r.si, **{a: getattr(r, b) for a, b in k.items()}})

    s = pd.read_parquet(OLD / 'splits.parquet').rename(columns={'sid': 'sid0', 'factor': 'f'})
    s['si'] = ns(s.d).map(m)
    lab = pd.read_csv(LABELS)
    lab['si'] = ns(lab.d).map(m)
    x = steps_labels(c, lab)
    s = s.merge(x[['sid0', 'si', 'label']], on=['sid0', 'si'], how='left')
    s['source'] = np.where(s.label.notna(), 'P2, label ' + s.label.fillna(''), 'P2')
    hand = pd.read_csv(HAND / 'shares.csv')
    hand['si'] = ns(hand.d).map(m)
    pieces = pd.read_csv(HAND / 'pieces.csv')
    pieces['si'] = ns(pieces.from_d).map(m)
    key = ['sid0', 'si']

    def has(a, b):
        return pd.MultiIndex.from_frame(a[key]).isin(pd.MultiIndex.from_frame(b[key]))

    at_cut = has(s, pieces)
    note('dropped at a cut or link', s[at_cut], old='f')
    s = s[~at_cut]
    x = x[~has(x, pieces)]
    for lt, why in (('F', 'dropped, no split (label F)'), ('A', 'turned into a value day (label A)')):
        note(why, s[s.label.eq(lt)], old='f')
    both = s.label.isin(['C', 'W']) & ~has(s, hand)
    note('turned into a value day (label C or W)', s[both], old='f')
    s = s[~s.label.isin(['F', 'A']) & ~both]
    h0 = hand.merge(s[[*key, 'f']], on=key, how='left')
    note('factor set by hand/shares.csv', h0, old='f', new='share')
    s = s[~has(s, hand)]
    h1 = hand[hand.share.ne(1)].assign(f=hand.share, source='hand/shares.csv')
    mn = x[x.label.isin(['M', 'N'])]
    mn = mn[~has(mn, s)].assign(f=mn.factor.map(nice), source='label ' + mn.label)
    note('added, label M or N', mn, new='f')
    s = pd.concat([s[[*key, 'symbol', 'f', 'source']], h1[[*key, 'symbol', 'f', 'source']], mn[[*key, 'symbol', 'f', 'source']]])
    value = pd.concat([x[x.label.isin(list('OAC'))], x[x.label.eq('W') & ~has(x, hand)], hand[hand.value.eq(1)]])[[*key, 'symbol']]
    value = value.drop_duplicates(key)

    s, extra = from_filings(c, s, value, note)
    s = pd.concat([s, extra])
    s = pd.concat([s, jumps(c, s, value, note)])
    sis = sisters(c, s, value, note)
    s = pd.concat([s, sis])
    assert not s.duplicated(key).any()

    link = pd.read_parquet(OUT / 'joins.parquet')
    p = pd.read_parquet(OUT / 'pieces.parquet')
    lk = link.merge(pieces[[*key, 'symbol']], on=key)
    s = pd.concat([s, lk[lk.share.ne(1)].assign(f=lk.share, source='hand/pieces.csv')[[*key, 'symbol', 'f', 'source']]])
    value = pd.concat([value, lk[lk.value.eq(1)][[*key, 'symbol']]])
    ev = s.merge(value.assign(value=True).drop(columns='symbol'), on=key, how='outer')
    ev['symbol'] = ev.symbol.fillna(ev[key].merge(value, on=key, how='left').symbol)
    ev['value'] = ev.value.eq(True)
    q = ev.merge(p, on='sid0')
    q = q[(q.si >= q.lo) & (q.si <= q.hi)].drop(columns=['lo', 'hi'])
    assert len(q) == len(ev) and not q.duplicated(['sid', 'si']).any()
    q.sort_values(['sid', 'si']).to_parquet(OUT / 'events.parquet')
    q[q.f.notna()][['sid', 'si', 'f']].to_parquet(OUT / 'shares.parquet')
    n = pd.DataFrame(notes)
    n['d'] = n.si.map(sessions().set_index('si').d).dt.strftime('%Y-%m-%d')
    n.sort_values(['kind', 'd']).to_csv(OUT / 'event_notes.csv', index=False)
    print(n.kind.value_counts().to_string())
    print('share splits', int(q.f.notna().sum()), 'value days', int(q.value.sum()))


def steps_labels(c, lab: pd.DataFrame) -> pd.DataFrame:
    """Labels with the old security number of their symbol and day."""
    c.register('lab', lab)
    x = c.execute(f'select b.sid0, lab.symbol, lab.si, label, factor from lab join {base("sid0,symbol,si")} b using (symbol, si)').df()
    assert len(x) == len(lab)
    return x


def from_filings(c, s, value, note):
    """Reverse splits below 5 dollars get the filings' factor; splits that only the filings show are added where the price agrees."""
    v = pd.read_parquet(Q2 / 'all_splits_verdict.parquet').rename(columns={'sid': 'sid0'})
    m = sessions().set_index('d').si
    v['si'] = ns(v.d).map(m)
    v = v[(v.factor < 1) & (v.pc < 5) & v.sec.notna() & (v.sec > 0)]
    v['k'] = 1 / v.sec.astype(float)
    v['whole'] = whole(v.k)
    ok = (v.k.between(1.9, 210)) & ((v.k / v.k.round() - 1).abs() <= SEC_WHOLE) & (v.sec_n.fillna(0).ge(1) | v.eps_n.fillna(0).ge(3))
    ok &= np.log(v.pc / v.p0 * v.whole).abs() <= SEC_STEP
    v = v[ok & (np.log(v.whole * v.factor).abs() > 0.02)]
    s = s.merge(v[['sid0', 'si', 'whole']], on=['sid0', 'si'], how='left')
    near = s.merge(s[['sid0', 'si', 'f']], on='sid0', suffixes=('', '_b'))
    near = near[(near.si != near.si_b) & ((near.si - near.si_b).abs() < 270)]
    near = near[np.log(near.f * near.f_b * near.whole).abs() < 0.03]  # the filings show the product of both
    twice = s.set_index(['sid0', 'si']).index.isin(near.set_index(['sid0', 'si']).index)
    use = s.whole.notna() & s.source.eq('P2')
    note('factor kept, the filings show two splits at once', s[use & twice].assign(sec=1 / s.whole), old='f', new='sec')
    use &= ~twice
    note('factor taken from the filings', s[use].assign(sec=1 / s.whole), old='f', new='sec')
    s.loc[use, 'f'] = 1 / s.whole[use]
    s.loc[use, 'source'] = 'P2, factor of the filings'
    s = s.drop(columns='whole')

    r = pd.read_parquet(Q2 / 'restated.parquet').rename(columns={'sid': 'sid0'})
    r = r[~r.right & r.panel.isna()]
    r['si'] = ns(r.d).map(m)
    r['a'], r['z'] = (ns(r[k]).map(lambda t: int(m[m.index <= t].iloc[-1])) for k in ('f0', 'filed'))
    old = pd.concat([s, value])[['sid0', 'si']].rename(columns={'si': 'so'})
    t = r[['sid0', 'a', 'z']].reset_index().merge(old, on='sid0')
    r = r[~r.index.isin(t[(t.so >= t.a - 5) & (t.so <= t.z + 5)]['index'])]
    r = r.sort_values('k', ascending=False).drop_duplicates(['sid0', 'si'])
    p = steps(c, r).merge(r[['sid0', 'si', 'factor']], on=['sid0', 'si'])
    p['f'] = p.factor.map(nice)
    good = fits(p, p.f, tolerance(p.f)) & (p.gap <= 5) & (np.log(p.f).abs() > 0.15)
    note('split of the filings refused, no price step', p[~good], new='f')
    note('added, filings and price agree', p[good], new='f')
    return s, p[good].assign(source='filings')[['sid0', 'si', 'symbol', 'f', 'source']].drop_duplicates(['sid0', 'si'])


def jumps(c, s, value, note):
    """Large price steps without an event (they stay on all day) where share counts restated in filings show the split."""
    old = pd.concat([s, value])[['sid0', 'si']].drop_duplicates()
    c.register('old', old)
    q = f"""with a as (select sid0, symbol, si, d, o, m0, v30, close0, n, dv, dv / vol vw, lag(close0) over w pc, si - lag(si) over w gap,
        median(dv) over (partition by sid0 order by si rows between 20 preceding and 1 preceding) mdv
        from {base('sid0,symbol,si,d,o,m0,v30,close0,n,dv,vol', 'sid0 % 8 = {k}')} window w as (partition by sid0 order by si))
      select * from a where gap <= 20 and mdv >= {STEP_DV} and ln(vw / pc) * ln(close0 / pc) > 0
        and least(abs(ln(vw / pc)), abs(ln(close0 / pc))) >= {STEP}
        and not exists (select 1 from old where old.sid0 = a.sid0 and abs(old.si - a.si) <= 3)"""
    x = pd.concat([c.execute(q.replace('{k}', str(k))).df() for k in range(8)], ignore_index=True)
    ch = pd.read_parquet(OLD / 'symbol_chain.parquet')
    ch = ch[ch.kind.isin(['plain', 'class', 'other', 'letter'])]
    x = x.merge(ch[['sid', 'symbol', 'cik', 'first_d', 'last_d']], left_on=['sid0', 'symbol'], right_on=['sid', 'symbol'])
    x = x[(ns(x.first_d) <= ns(x.d)) & (ns(x.last_d) >= ns(x.d))].drop_duplicates(['sid0', 'si']).reset_index(drop=True)
    x['i'] = x.index
    f = pd.read_parquet(SEC / 'facts.parquet', columns=['cik', 'tag', 'start', 'end', 'val', 'filed'])
    f = f[f.cik.isin(x.cik.dropna().astype('int64')) & f.tag.eq('shd') & (f.val > 0) & (f.filed < CUT)]
    x = x.merge(restated(x, f), left_on='i', right_index=True, how='left')
    x['step'] = np.log(x.pc / x[['v30', 'vw']].bfill(axis=1).iloc[:, 0])
    x['k'] = np.where(x.q < 1, 1 / x.q, x.q)
    x['w'] = whole(x.k)
    x['f'] = np.where(x.q < 1, 1 / x.w, x.w)
    ok = x.q.notna() & (np.log(x.k) > 0.6) & ((x.k / x.w - 1).abs() < 0.03) & ((x.step - np.log(x.f)).abs() < 0.5) & (x.hi / x.lo < 1.1)
    note('added, large step and restated share counts agree', x[ok], new='f', step='step')
    note('large step, filings show another ratio or none', x[~ok], sec='q', step='step')
    return x[ok].assign(source='filings')[['sid0', 'si', 'symbol', 'f', 'source']]


def restated(x: pd.DataFrame, f: pd.DataFrame) -> pd.DataFrame:
    """Ratio of the diluted shares of the same period, first report after the day / last report before it: median, least, most."""
    f = f.assign(filed=ns(f.filed))
    m = x[['i', 'd', 'cik']].dropna().merge(f, on='cik')
    key = ['i', 'start', 'end']
    a = m[m.filed < m.d].sort_values('filed').drop_duplicates(key, keep='last')
    b = m[(m.filed >= m.d) & (m.filed <= m.d + pd.Timedelta(days=500))].sort_values('filed').drop_duplicates(key)
    z = a.merge(b[[*key, 'val']], on=key, suffixes=('', '2'))
    z['q'] = z.val2 / z.val
    return z.groupby('i').q.agg(q='median', lo='min', hi='max')


def sisters(c, s, value, note):
    """The split of one share class on the other classes of the company, if the price of the other class stepped alike."""
    m = sessions().set_index('d').si
    ch = pd.read_parquet(OLD / 'symbol_chain.parquet')
    ch = ch[ch.kind.isin(['plain', 'class', 'other', 'letter', 'preferred'])]
    ch['root'] = ch.symbol.str.split('.').str[0]
    ch['a'], ch['z'] = ns(ch.first_d).map(m), ns(ch.last_d).map(m)
    a = s.merge(ch[['sid', 'cik', 'root', 'a', 'z']], left_on='sid0', right_on='sid')
    a = a[(a.si >= a.a) & (a.si <= a.z)]
    b = [a[a[k].notna()][['sid0', 'si', 'f', k]].merge(ch[['sid', 'symbol', k, 'a', 'z']], on=k) for k in ('cik', 'root')]
    b = pd.concat(b)[['sid0', 'sid', 'symbol', 'si', 'f', 'a', 'z']].reset_index(drop=True)
    b = b[(b.sid != b.sid0) & (b.si > b.a) & (b.si <= b.z)]
    old = pd.concat([s, value])[['sid0', 'si']].rename(columns={'sid0': 'sid', 'si': 'so'})
    t = b.reset_index()[['index', 'sid', 'si']].merge(old, on='sid')
    b = b[~b.index.isin(t[(t.si - t.so).abs() <= 5]['index'])].drop(columns='sid0').rename(columns={'sid': 'sid0'})
    b = b.drop_duplicates(['sid0', 'si'])
    p = steps(c, b).merge(b[['sid0', 'si', 'f']], on=['sid0', 'si'])
    good = fits(p, p.f, tolerance(p.f))
    note('sister class refused, no price step', p[~good], new='f')
    note('added, split of the sister class', p[good], new='f')
    return p[good].assign(source='sister class')[['sid0', 'si', 'symbol', 'f', 'source']]


if __name__ == '__main__':
    main()
