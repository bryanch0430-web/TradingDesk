"""Step 1: which rows belong to which security number.

hand/pieces.csv lists every cut and link: from `from_d` on the rows of the old number `sid0` belong to `to` (a new number, or the old
number of the predecessor). hand/remove.csv lists lines that are no securities. Writes pieces.parquet (sid0, lo, hi, sid),
joins.parquet (the links: sid, si, share factor, value yes or no) and removed.parquet.
"""

import pandas as pd

from common import HAND, OLD, OUT, base, connect, ns, sessions


def assign(span: pd.DataFrame, h: pd.DataFrame, first_new: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Cut the spans (sid0, lo, hi) at the days of h (sid0, si, to, share, value); returns the pieces and the links."""
    h = h.reset_index(drop=True)
    new = h.to.eq('NEW')
    h['sid'] = pd.to_numeric(h.to.where(~new))
    h.loc[new, 'sid'] = range(first_new, first_new + int(new.sum()))
    h['sid'] = h.sid.astype(int)
    out, by = [], {k: g.sort_values('si') for k, g in h.groupby('sid0')}
    for r in span.itertuples():
        a, sid = r.lo, r.sid0
        for x in by.get(r.sid0, h.iloc[:0]).itertuples():
            assert r.lo <= x.si <= r.hi, (r, x)
            if x.si > a:
                out.append((r.sid0, a, x.si - 1, sid))
            a, sid = x.si, x.sid
        out.append((r.sid0, a, r.hi, sid))
    p = pd.DataFrame(out, columns=['sid0', 'lo', 'hi', 'sid']).sort_values(['sid', 'lo']).reset_index(drop=True)
    prev = p.groupby('sid').hi.shift()
    assert (prev.isna() | (p.lo > prev)).all(), p[p.lo <= prev]
    links = h[~new][['sid0', 'sid', 'si', 'share', 'value', 'why']]
    known = p.merge(links, left_on=['sid', 'lo'], right_on=['sid', 'si'])
    assert len(known) == len(links) == int(prev.notna().sum()), ('a link without an earlier piece', len(known), len(links), int(prev.notna().sum()))
    return p, links


def main() -> None:
    m = sessions().set_index('d').si
    c = connect()
    span = c.execute(f'select sid0, min(si) lo, max(si) hi from {base("sid0,si")} group by 1 order by 1').df()
    ch = pd.read_parquet(OLD / 'symbol_chain.parquet')
    gone = []
    for r in pd.read_csv(HAND / 'remove.csv').itertuples():
        k = ch.symbol.str.endswith(r.symbol[1:]) if r.symbol[0] == '*' else ch.symbol.eq(r.symbol)
        k &= ns(ch.first_d).ge(r.from_d) & ns(ch.last_d).le(r.to_d)
        assert k.any(), r
        gone.append(ch[k].assign(why=r.why)[['sid', 'symbol', 'first_d', 'last_d', 'why']])
    gone = pd.concat(gone)
    assert not ch[ch.sid.isin(gone.sid)].merge(gone, on=['sid', 'symbol'], how='left').why.isna().any()
    gone.to_parquet(OUT / 'removed.parquet')
    h = pd.read_csv(HAND / 'pieces.csv')
    h['si'] = ns(h.from_d).map(m)
    p, links = assign(span[~span.sid0.isin(gone.sid)], h, int(ch.sid.max()) + 1)
    p.to_parquet(OUT / 'pieces.parquet')
    links.to_parquet(OUT / 'joins.parquet')
    print(len(span), 'old numbers,', len(gone), 'removed,', p.sid.nunique(), 'numbers now,', len(links), 'links,', (h.to == 'NEW').sum(), 'new')


if __name__ == '__main__':
    main()
