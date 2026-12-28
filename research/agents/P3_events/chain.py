"""P2's symbol_chain, frozen once into this module's folder and checked before use."""

import functools
import hashlib
import shutil

import cal
import numpy as np
import pandas as pd
from paths import OUT, P2, VD, db, hf_files

NEED = [
    'sid',
    'symbol',
    'first_d',
    'last_d',
    'kind',
    'permaticker',
    'cik_master',
    'category',
    'exchange',
    'name',
    'cik_zip',
]
STOCK_KINDS = ('plain', 'class')  # preferred, warrant, unit, right and when-issued stretches are left out
COPY = OUT / 'symbol_chain_used.parquet'


def freeze(without_p2: bool = False) -> str:
    """Copy the published chain, or build the fallback; return its SHA-256 for the report."""
    if without_p2:
        fallback()[NEED].to_parquet(COPY, index=False)
    else:
        shutil.copyfile(P2 / 'symbol_chain.parquet', COPY)
    load_stretches.cache_clear()
    return hashlib.sha256(COPY.read_bytes()).hexdigest()


# The vendor wrote share classes without the dot, or left them out, inside these windows (CMCS.A as CMCSA).
WINDOWS = (('2017-10-18', '2017-11-06'), ('2020-04-28', '2020-05-01'))
DOTLESS_FROM = '2020-12-15'
SLACK = 5  # sessions by which a thin stock may miss the edge of a window
FACTS = ['permaticker', 'cik_master', 'category', 'exchange', 'name', 'cik_zip']


def _pairs(d: pd.DataFrame) -> tuple[list[tuple[int, int]], set[int]]:
    """Row pairs that belong together, and the inner rows. d is sorted; its index is 0..n-1."""
    day = cal.days()
    windows = [tuple(int(np.searchsorted(day, np.datetime64(x))) for x in w) for w in WINDOWS]

    def across(end: int, start: int) -> bool:
        return start > end and any(
            end >= a - SLACK and start <= b + SLACK and start - end <= b - a + SLACK for a, b in windows
        )

    pairs, inner, spelled = [], set(), set()
    n = d.groupby('key').key.transform('size')
    for _, g in d[n > 1].groupby('key', sort=False):
        rows = list(zip(g.index, g.symbol, g.s0, g.s1, g.permaticker, strict=True))
        for i, (m1, symbol1, _, end1, perma1) in enumerate(rows):
            for m2, symbol2, s2, end2, perma2 in rows[i + 1 :]:
                same = pd.isna(perma1) or pd.isna(perma2) or perma1 == perma2 or '.' in symbol1 + symbol2
                if same and across(end1, s2):
                    pairs.append((m1, m2))
                    spelled |= {m1, m2}
                    break
                inside = s2 <= end1 and any(s2 >= a - 1 and end2 <= b + 1 for a, b in windows)
                if symbol1 != symbol2 and inside:
                    pairs.append((m1, m2))
                    inner.add(m2)
    for _, g in d[d.groupby('sid').sid.transform('size') > 1].sort_values(['sid', 's0']).groupby('sid'):
        rows = list(zip(g.index, g.key, g.s0, g.s1, strict=True))
        for (m1, key1, _, end1), (m2, key2, s2, _) in zip(rows, rows[1:], strict=False):
            if not (key1 != key2 and across(end1, s2) and {m1, m2} & spelled):
                pairs.append((m1, m2))
    return pairs, inner


def join_spellings(d: pd.DataFrame) -> pd.DataFrame:
    """Undo the splits that the vendor's change of spelling causes in the chain.

    `sid` becomes the smallest sid of the joined stretches, `sid_p2` keeps the published one. Joined are two
    stretches with the same letters on the two sides of a window, unless the master knows them as different
    securities (for dotted symbols the letters decide: the master mixes up the classes). There the letters
    also overrule a link of the chain to other letters (CRD.A to CRD.B). `inner` marks a dotless stretch
    inside the life of its own dotted symbol: its bars count, but it is no candidate. Facts missing inside a
    window are taken from the joined stretches.
    """
    d = d.sort_values(['key', 's0', 's1'], ignore_index=True)
    pairs, inner = _pairs(d)
    parent = list(range(len(d)))

    def root(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for x, y in pairs:
        parent[max(root(x), root(y))] = min(root(x), root(y))
    group = pd.Series([root(x) for x in range(len(d))], d.index)
    d = d.assign(sid_p2=d.sid, group=group, inner=d.index.isin(list(inner)))
    d['sid'] = d.groupby('group').sid_p2.transform('min')
    taken = d.drop_duplicates('group').sort_values(['sid', 's0'])
    again = taken[taken.duplicated('sid')].group  # one published sid cut in two: the later part gets a new id
    new = pd.Series(np.arange(len(again)) + int(d.sid_p2.max()) + 1, again.to_numpy())
    d['sid'] = d.group.map(new).fillna(d.sid).astype(int)
    d = d.drop(columns='group').sort_values(['sid', 's0'], ignore_index=True)
    joined = d.groupby('sid').sid_p2.transform('nunique') > 1
    for k in FACTS:
        filled = d.groupby('sid')[k].ffill().fillna(d.groupby('sid')[k].bfill())
        d[k] = d[k].where(~joined, filled)
    return d


@functools.cache
def load_stretches() -> pd.DataFrame:
    """One row per symbol stretch of a common-type security; s0, s1 index cal.days(); key has no dots."""
    d = pd.read_parquet(COPY)
    missing = [c for c in NEED if c not in d]
    assert not missing, f'symbol_chain misses {missing}'
    day = cal.days()
    d['s0'] = np.searchsorted(day, d.first_d.to_numpy('datetime64[D]'))
    d['s1'] = np.searchsorted(day, d.last_d.to_numpy('datetime64[D]'))
    d['key'] = d.symbol.str.replace('.', '', regex=False)
    d['permaticker'] = d.permaticker.astype('string')
    d = d[d.kind.isin(STOCK_KINDS)]
    assert (d.s0 <= d.s1).all(), 'a stretch ends before it starts'
    x = d.sort_values(['symbol', 's0'])
    clash = (x.symbol == x.symbol.shift()) & (x.s0 <= x.s1.shift())
    assert not clash.any(), 'a symbol belongs to two securities on one day'
    return join_spellings(d[NEED + ['s0', 's1', 'key']].reset_index(drop=True))


def load_chain() -> pd.DataFrame:
    d = load_stretches()
    return d[~d.inner].reset_index(drop=True)


def spellings(d: pd.DataFrame) -> pd.DataFrame:
    """sid, symbol, s0, s1: under which spelling the bars of a security stand in the price files. A dotted
    symbol is also looked up without the dot inside the windows and from DOTLESS_FROM on, unless those letters
    are a symbol of their own that lives beyond the window."""
    day = cal.days()
    spans = [tuple(int(np.searchsorted(day, np.datetime64(x))) for x in w) for w in WINDOWS]
    spans.append((int(np.searchsorted(day, np.datetime64(DOTLESS_FROM))), len(day) - 1))
    d = d[['sid', 'symbol', 'key', 's0', 's1']]
    dotted, plain = d[d.symbol.ne(d.key)], d[d.symbol.eq(d.key)]
    out = [d]
    for a, b in spans:
        x = dotted[(dotted.s1 >= a) & (dotted.s0 <= b)]
        own = plain[(plain.s1 >= a) & (plain.s0 <= b) & ((plain.s0 < a - SLACK) | (plain.s1 > b + SLACK))]
        x = x[~x.key.isin(own.key)]
        out.append(x.assign(symbol=x.key, s0=x.s0.clip(lower=a), s1=x.s1.clip(upper=b)))
    return pd.concat(out, ignore_index=True).drop(columns='key').drop_duplicates(ignore_index=True)


def load_bars() -> pd.DataFrame:
    return spellings(load_stretches())


GAP = 20  # sessions without a bar that end a stretch in the fallback


def fallback() -> pd.DataFrame:
    """Same columns without P2: every unbroken stretch of a symbol is its own security, nothing is linked, no
    master is used. The filer is the one whose ticker of the day was observed most often in the stretch."""
    c = db()
    d = cal.days()
    c.register('cal_df', pd.DataFrame({'d': d.astype('datetime64[us]'), 'si': np.arange(len(d))}))
    r = c.execute(f"""
    with a as (select p.ticker symbol, cal_df.si from read_parquet({hf_files()}) p
               join cal_df on cal_df.d::date = p.d),
    b as (select *, coalesce(si - lag(si) over w > {GAP}, false)::int cut from a
          window w as (partition by symbol order by si)),
    g as (select *, sum(cut) over (partition by symbol order by si) run from b)
    select symbol, min(si)::int s0, max(si)::int s1 from g group by symbol, run order by symbol, s0""").df()
    suffix = r.symbol.str.extract(r'\.(.*)$')[0].fillna('')
    r = r[suffix.isin(['', 'A', 'B', 'C', 'K', 'J', 'D', 'E', 'Q'])].reset_index(drop=True)
    r['sid'], r['key'] = r.index + 1, r.symbol.str.replace('.', '', regex=False)
    z = pd.read_parquet(
        VD / 'zip_announcements.parquet', columns=['cik', 'ticker', 'ticker_confidence', 'filed_date']
    )
    z = z[z.ticker_confidence.eq('as_of')]
    c.register(
        'z',
        pd.DataFrame(
            {
                'cik': z.cik.astype(float),
                'key': z.ticker.str.replace(r'[^A-Z0-9]', '', regex=True),
                'si': np.searchsorted(d, z.filed_date.to_numpy('datetime64[D]')),
            }
        ),
    )
    c.register('r', r)
    v = (
        c.execute("""with n as (select r.sid, z.cik, count(*) n from r join z on z.key = r.key
                     and z.si between r.s0 and r.s1 group by 1, 2)
                     select sid, arg_max(cik, n) cik from n group by 1""")
        .df()
        .set_index('sid')
        .cik
    )
    r['cik_zip'], r['cik_master'] = r.sid.map(v), np.nan
    r['permaticker'] = pd.array([None] * len(r), 'string')
    r['category'] = r['exchange'] = r['name'] = None
    r['kind'], r['first_d'], r['last_d'] = 'plain', d[r.s0], d[r.s1]
    return r[[*NEED, 's0', 's1', 'key']]
