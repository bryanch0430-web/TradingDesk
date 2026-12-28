"""Join my list of moves with what the panel did, form the strata, and draw the sample to be judged.

detected   the panel changes adj on the day
like       not detected, ratio within 6% of a usual factor and dollar volume at most e^0.7 times its median
other      not detected, the rest
cut        the last close belongs to another panel security (all of them are read by hand)
Exchange test symbols have no panel row and leave the frame, as do lines that are neither plain nor class
symbols.
Dead = the panel security ends before 2020-12-01. The drawn table for judging carries no verdict of the
builder.
usage: python strata.py
"""

import numpy as np
import pandas as pd

from q2 import OUT, PANEL, SEED, YEARS, connect, panel

SIZE = {
    ('detected', True): 30,
    ('detected', False): 25,
    ('like', True): 25,
    ('like', False): 25,
    ('other', True): 25,
    ('other', False): 20,
}


def joined(c) -> pd.DataFrame:
    """Moves with sid, factor and flags of the panel; `same` = the last close belongs to the same sid."""
    x = pd.read_parquet(OUT / 'moves.parquet')
    x = x[x.gap <= 10].reset_index(drop=True)
    x['i'] = x.index
    r = pd.read_parquet(OUT / 'respelled.parquet')
    r['names'] = [list(n) for n in r.names]
    r = r.explode('names')[['names', 'd', 'sid']].rename(columns={'names': 'ticker', 'sid': 'sid_r'})
    c.register('x', x[['i', 'ticker', 'd', 't0', 'd0']])
    c.register('r', r)
    c.execute(f"""create table pan as select symbol, d, sid, adj, flags, open_ok, close_ok from {panel()}
    where symbol in
        (select ticker from x union select t0 from x) or sid in (select sid_r from r)""")
    q = """select x.i, a.sid sid1, a.adj adj1, a.flags, a.open_ok, b.sid sid0, b.adj adj0, b.close_ok close0
    from x
        left join r ra on ra.ticker = x.ticker and ra.d = x.d left join r rb on rb.ticker = x.t0 and rb.d =
        x.d0
        left join pan a on a.d = x.d and (a.sid = ra.sid_r or (ra.sid_r is null and a.symbol = x.ticker))
        left join pan b on b.d = x.d0 and (b.sid = rb.sid_r or (rb.sid_r is null and b.symbol = x.t0))"""
    x = x.merge(c.execute(q).df().drop_duplicates('i'), on='i', how='left')
    x['same'] = (x.sid1.astype(float) == x.sid0.astype(float)).to_numpy(dtype=bool)
    x['f_p'] = np.where(x.same, x.adj1.astype(float) / x.adj0.astype(float), np.nan)
    ch = pd.read_parquet(PANEL / 'symbol_chain.parquet').sort_values('last_d')
    last = ch.groupby('sid').agg(
        z=('last_d', 'max'),
        name=('name', 'last'),
        category=('category', 'last'),
        cik=('cik', 'last'),
        kind=('kind', 'last'),
    )
    x = x.join(last, on='sid1')
    x['dead'] = x.z < '2020-12-01'
    like = (x.miss.abs() <= 0.06) & (x.ld <= 0.7)
    x['stratum'] = np.select(
        [~x.same, x.f_p.fillna(1).sub(1).abs() > 1e-9, like], ['cut', 'detected', 'like'], 'other'
    )
    return x


def main() -> None:
    x = joined(connect())
    print(
        'moves',
        len(x),
        'no panel row',
        int(x.sid1.isna().sum()),
        'not plain or class',
        int((~x.kind.isin(['plain', 'class'])).sum()),
    )
    x = x[x.sid1.notna() & x.kind.isin(['plain', 'class'])]
    x.to_parquet(OUT / 'moves_joined.parquet')
    print('frame', len(x))
    print(x.groupby(['stratum', 'dead']).size().unstack())
    print(
        'with a company name',
        x.groupby(['stratum', 'dead']).name.apply(lambda s: s.notna().mean()).round(2).to_dict(),
    )
    print(x.groupby([x.d.dt.year, 'stratum']).size().unstack(fill_value=0).to_string())
    out = [
        g.sample(min(SIZE[k], len(g)), random_state=SEED).assign(weight=len(g) / min(SIZE[k], len(g)))
        for k, g in x[x.stratum != 'cut'].groupby(['stratum', 'dead'])
    ]
    s = pd.concat(out).sample(frac=1, random_state=SEED).reset_index(drop=True)
    s['j'] = s.index
    s.to_parquet(OUT / 'sample150_key.parquet')
    blind = [
        'j',
        'i',
        'root',
        'ticker',
        't0',
        'd',
        'c0',
        'o',
        'v30',
        'vw',
        'c',
        'ratio',
        'near',
        'miss',
        'ld',
        'lv',
        'n',
        'mn',
        'gap',
        'sid1',
        'name',
        'category',
        'cik',
    ]
    s[blind].to_parquet(OUT / 'sample150_blind.parquet')
    assert max(YEARS) == 2020


if __name__ == '__main__':
    main()
