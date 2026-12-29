"""Step 6: which filer number (cik) stands behind every line on every day -> cik_periods.parquet.

Start: the number of the master list for every stretch of the chain. Then, in this order:
1. hand/cik_lines.csv  named lines whose letters were given the number of a later or other company; the whole line is replaced
2. hand/cik_pairs.csv  a company that went on under a new number (holding company, move abroad, second step of a savings bank).
   Old number before the date, new number from it. No date given: the first 8-K, 10-Q or 10-K of the new number after the last 10-Q or 10-K of the old one.
   Applied to every common line that carries one of the two numbers.
3. two common lines with one number at the same time that shared letters at different times: the line with fewer days loses the number
4. a common line that trades more than 400 days before the first paper of its filer, or starts more than 400 days after its last report: number unknown for that part
A null number means unknown: no paper may be joined to the line in that period.
"""

import re

import pandas as pd

from common import HAND, OUT, SEC, STAGE, connect, ns

FAR = pd.Timedelta(days=400)
DAY = pd.Timedelta(days=1)


def periods(chain: pd.DataFrame) -> pd.DataFrame:
    """Chain stretches with neighbours of the same number put together."""
    c = chain.sort_values(['sid', 'first_d', 'last_d'])[['sid', 'symbol', 'kind', 'category', 'first_d', 'last_d', 'cik']]
    new = (c.sid != c.sid.shift()) | (c.cik.fillna(-1) != c.cik.fillna(-1).groupby(c.sid).shift())
    g = c.groupby(new.cumsum())
    p = g.agg(sid=('sid', 'first'), cik=('cik', 'first'), from_d=('first_d', 'min'), to_d=('last_d', 'max'))
    common = c.kind.isin(['plain', 'class']) & c.category.fillna('Common').str.contains('Common')
    p['common'] = common.groupby(new.cumsum()).any()
    p['evidence'] = p.cik.notna().map({True: 'master list', False: 'no number in the master list'})
    return p.reset_index(drop=True)


def replace_lines(p: pd.DataFrame, chain: pd.DataFrame, lines: pd.DataFrame) -> tuple[pd.DataFrame, set]:
    """Rule 1. A line is named by its letters on a day."""
    done, out = set(), []
    span = p.groupby('sid').agg(a=('from_d', 'min'), z=('to_d', 'max'))
    for (sym, on), g in lines.groupby(['symbol', 'on_d'], sort=False):
        hit = chain[(chain.symbol == sym) & (chain.first_d <= on) & (chain.last_d >= on)].sid.unique()
        assert len(hit) == 1, (sym, on, hit)
        sid = int(hit[0])
        assert sid not in done, (sym, on)
        done.add(sid)
        a, z = span.loc[sid]
        starts = g.from_d.fillna(a).clip(lower=a).tolist() + [z + DAY]
        for r, s, e in zip(g.itertuples(), starts, starts[1:], strict=False):
            if s < e and s <= z:
                out.append((sid, r.cik, s, min(e - DAY, z), True, f'by hand: {r.why}'))
    q = pd.DataFrame(out, columns=['sid', 'cik', 'from_d', 'to_d', 'common', 'evidence'])
    return pd.concat([p[~p.sid.isin(done)], q], ignore_index=True), done


def switch_dates(pairs: pd.DataFrame, filers: pd.DataFrame, papers) -> pd.DataFrame:
    """Date of every change of number that has none by hand."""
    p = pairs.copy()
    for i in p.index[p.date.isna()]:
        last = filers.last_rep[int(p.old[i])]
        d = papers.execute(
            "select min(filingDate) from f where cik = ? and filingDate > ? and form in ('8-K', '10-Q', '10-K')", [int(p.new[i]), last]
        ).fetchone()[0]
        assert d, tuple(p.loc[i])
        p.loc[i, 'date'] = pd.Timestamp(d)
    return p


def split(p: pd.DataFrame, pick: pd.Series, date: pd.Timestamp, before: bool, cik, why: str) -> pd.DataFrame:
    """Give the part of the picked periods before (or from) the date another number."""
    x = p[pick].copy()
    x['cik'], x['evidence'] = cik, why
    keep = p.copy()
    if before:
        x['to_d'] = x.to_d.clip(upper=date - DAY)
        keep.loc[pick, 'from_d'] = keep.from_d[pick].clip(lower=date)
    else:
        x['from_d'] = x.from_d.clip(lower=date)
        keep.loc[pick, 'to_d'] = keep.to_d[pick].clip(upper=date - DAY)
    r = pd.concat([keep, x], ignore_index=True)
    return r[r.from_d <= r.to_d].reset_index(drop=True)


def apply_pairs(p: pd.DataFrame, pairs: pd.DataFrame, fixed: set) -> pd.DataFrame:
    """Rule 2: backwards from the newest change, then forwards from the oldest."""
    for before, q in ((True, pairs.sort_values('date', ascending=False)), (False, pairs.sort_values('date'))):
        for r in q.itertuples():
            have, get = (r.new, r.old) if before else (r.old, r.new)
            edge = p.from_d < r.date if before else p.to_d >= r.date
            pick = p.common & ~p.sid.isin(fixed) & (p.cik == have) & edge
            if pick.any():
                p = split(p, pick, r.date, before, get, f'change of number {r.old} -> {r.new} on {r.date.date()}: {r.why}')
    return p


def drop_doubles(p: pd.DataFrame, chain: pd.DataFrame, fixed: set) -> pd.DataFrame:
    """Rule 3."""
    letters = chain[chain.kind == 'plain'].groupby('sid').symbol.agg(set)
    c = p[p.common & p.cik.notna() & p.sid.isin(letters.index)]
    g = c.groupby(['cik', 'sid']).agg(a=('from_d', 'min'), z=('to_d', 'max')).reset_index()
    j = g.merge(g, on='cik', suffixes=('', '2'))
    j = j[(j.sid != j.sid2) & (j.a <= j.z2) & (j.a2 <= j.z)]
    j = j[[bool(letters[a] & letters[b]) for a, b in zip(j.sid, j.sid2, strict=False)]]
    lose = j[((j.z - j.a) < (j.z2 - j.a2)) & ~j.sid.isin(fixed)]
    hit = pd.MultiIndex.from_frame(p[['sid', 'cik']]).isin(pd.MultiIndex.from_frame(lose[['sid', 'cik']])) & p.common
    p.loc[hit, 'evidence'] = 'number ' + p.cik[hit].astype('Int64').astype(str) + ' belongs to another line with these letters'
    p.loc[hit, 'cik'] = None
    return p


def outside_papers(p: pd.DataFrame, filers: pd.DataFrame, fixed: set) -> pd.DataFrame:
    """Rule 4."""
    first, last = (ns(pd.to_datetime(p.cik.map(filers[c]), errors='coerce')) for c in ('first', 'last_rep'))
    ok = p.common & ~p.sid.isin(fixed)
    late = ok & (p.from_d > last + FAR)
    p.loc[late, 'evidence'] = 'last report of the number ' + p.cik[late].astype('Int64').astype(str) + ' is more than 400 days older'
    p.loc[late, 'cik'] = None
    rows = []
    for i in p.index[ok & ~late & (p.from_d < first - FAR)]:
        d, z = first[i], p.to_d[i]
        why = f'first paper of the number {int(p.cik[i])} is of {d.date()}'
        if d <= z:
            rows.append((p.sid[i], p.cik[i], d, z, True, p.evidence[i]))
            p.loc[i, 'to_d'] = d - DAY
        p.loc[i, ['cik', 'evidence']] = [None, why]
    return pd.concat([p, pd.DataFrame(rows, columns=p.columns)], ignore_index=True) if rows else p


def main() -> None:
    chain = pd.read_parquet(OUT / 'chain_master.parquet')
    chain['first_d'], chain['last_d'] = ns(chain.first_d), ns(chain.last_d)
    filers = pd.read_parquet(OUT / 'filers.parquet').set_index('cik')
    lines = pd.read_csv(HAND / 'cik_lines.csv', keep_default_na=False, na_values={'cik': [''], 'from_d': ['']}, parse_dates=['on_d', 'from_d'])
    lines['from_d'], lines['on_d'] = ns(lines.from_d), ns(lines.on_d)
    pairs = pd.read_csv(HAND / 'cik_pairs.csv', parse_dates=['date'])
    c = connect()
    c.execute(f"create view f as select * from '{(SEC / 'filings.parquet').as_posix()}'")
    pairs = switch_dates(pairs, filers, c)
    p = periods(chain)
    n0 = p.cik.notna().sum()
    p, fixed = replace_lines(p, chain, lines)
    p = apply_pairs(p, pairs, fixed)
    p = drop_doubles(p, chain, fixed)
    p = outside_papers(p, filers, fixed)
    p = p.sort_values(['sid', 'from_d']).reset_index(drop=True)
    assert (p.from_d <= p.to_d).all() and not ((p.sid == p.sid.shift()) & (p.from_d <= p.to_d.shift())).any()
    kinds = p.evidence.map(lambda e: re.split(r'[:\d]', e)[0].strip()).value_counts()
    print('stretches with a number before', n0, '| periods now', len(p), 'with a number', p.cik.notna().sum())
    print(kinds.to_string())
    p['cik'] = p.cik.astype('Int64')
    p[['sid', 'cik', 'from_d', 'to_d', 'evidence']].to_parquet(STAGE / 'cik_periods.parquet', index=False)
    # the chain has one number per stretch: the one that holds for most of its days
    x = chain.reset_index()[['index', 'sid', 'first_d', 'last_d']].merge(p, on='sid')
    x['n'] = (x[['last_d', 'to_d']].min(axis=1) - x[['first_d', 'from_d']].max(axis=1)).dt.days + 1
    best = x[x.n > 0].sort_values('n').groupby('index').tail(1).set_index('index').cik
    was = chain.cik.copy()
    chain['cik'] = best.reindex(chain.index).astype('float64')
    # funds with the letters of a company, and lines that lost their number to another line: name and category were those of the other company
    other = p[p.cik.isna() & p.evidence.str.contains(r'^by hand: .*\bfund\b|belongs to another line')].sid
    borrowed = chain.sid.isin(other)
    print('lines whose name and category belonged to another company', chain.sid[borrowed].nunique())
    chain.loc[borrowed, ['name', 'category', 'permaticker']] = None
    print(
        'chain stretches whose number changed',
        int((was.fillna(-1) != chain.cik.fillna(-1)).sum()),
        'of these now unknown',
        int((was.notna() & chain.cik.isna()).sum()),
    )
    chain[['first_d', 'last_d']] = chain[['first_d', 'last_d']].astype('datetime64[ms]')  # as in panel/
    chain.to_parquet(STAGE / 'symbol_chain.parquet', index=False)


if __name__ == '__main__':
    main()
