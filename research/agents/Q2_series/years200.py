"""200 random security-years rebuilt from the monthly raw files with naive prices, then compared with the
panel.

Half of the frame is panel securities (plain and class symbols), half is raw symbols that look like stocks,
so that rows
missing from the panel can show up. Six per year and state; dead = last trade before 2020-12-01.
My series: open = first price if traded by 09:34, close = 16:00 print, else last regular price. No cleaning
at all.
usage: python years200.py draw|compare
"""

import sys

import numpy as np
import pandas as pd

from q2 import OUT, PANEL, SEED, YEARS, connect, nearest, panel, raw_files

pd.set_option('display.width', 250, 'display.max_columns', 40, 'display.max_rows', 500)


def spelled(sym: str) -> set[str]:
    """Three spellings of one symbol in the raw files (CMCS.A, CMCSA; JPM.PRC, JPMpC; ABR.PRA, ABRPR.A)."""
    flat = sym.replace('.', '')
    out = {sym, flat, sym.replace('.PR', 'p')}
    if len(flat) > 5:
        out.add(flat[:5] + '.' + flat[5:])
    return out


def draw(c) -> None:
    """Two frames, equal parts, fixed seed."""
    p = PANEL.as_posix()
    rng = np.random.default_rng(SEED)
    a = c.execute(f"""with k as (select sid, max(last_d) z from '{p}/symbol_chain.parquet' where kind in
    ('plain', 'class') group by 1)
        select b.sid, year(b.d) y, k.z < date '2020-12-01' dead, count(*) n, arg_max(b.symbol, b.d) symbol
        from {panel()} b join k using (sid) group by all order by all""").df()
    b = c.execute(f"""with r as (select ticker, year(d) y, count(*) n, max(d) z from
    read_parquet({raw_files()})
        where regexp_matches(ticker, '^[A-Z]{{1,4}}([.][A-CK])?$') group by all)
        select ticker symbol, y, max(z) over (partition by ticker) < date '2020-12-01' dead, n from r order
        by all""").df()
    out = []
    for frame, x in (('panel', a), ('raw', b)):
        for y in YEARS:
            for dead in (True, False):
                z = x[(x.y == y) & (x.dead == dead)]
                out.append(z.iloc[np.sort(rng.choice(len(z), 3, replace=False))].assign(frame=frame))
    s = pd.concat(out, ignore_index=True)
    s = s.sample(200, random_state=SEED).sort_values(['frame', 'y', 'symbol']).reset_index(drop=True)
    s['k'] = s.index
    s.to_parquet(OUT / 'years200.parquet')
    print(s.groupby(['frame', 'dead']).size(), len(s))


def compare(c) -> None:
    s = pd.read_parquet(OUT / 'years200.parquet')
    ch = pd.read_parquet(PANEL / 'symbol_chain.parquet')
    ch['y0'], ch['y1'] = ch.first_d.dt.year, ch.last_d.dt.year
    raw, pan = [], []
    for y, g in s.groupby('y'):
        want = []
        for r in g.itertuples():
            syms = (
                {r.symbol}
                if r.frame == 'raw'
                else set(ch.symbol[(ch.sid == r.sid) & (ch.y0 <= y) & (ch.y1 >= y)])
            )
            syms |= {f'{x}.{q}' for x in syms for q in 'DEQ' if len(x) == 4}
            want += [(r.k, v) for x in syms for v in spelled(x)]
        w = pd.DataFrame(want, columns=['k', 'ticker'])
        c.register('w', w)
        raw.append(
            c.execute(f"""select w.k, r.ticker, r.d, r.o, r.m0, r.lc, r.c16, r.vol, r.dv, r.n
            from read_parquet({raw_files([y])}) r join w using (ticker)""").df()
        )
        w2 = pd.DataFrame(
            [(r.k, None if r.frame == 'raw' else r.sid, r.symbol) for r in g.itertuples()],
            columns=['k', 'sid', 'symbol'],
        )
        c.register('w2', w2)
        pan.append(
            c.execute(f"""select w2.k, p.sid, p.symbol, p.d, p.open_ok, p.close_ok, p.adj, p.vol, p.n, p.flags
            from {panel([y])} p join w2 on (w2.sid is not null and p.sid = w2.sid) or (w2.sid is null and
            (p.symbol = w2.symbol
            or (length(w2.symbol) = 4 and p.symbol in (w2.symbol || '.D', w2.symbol || '.E', w2.symbol ||
            '.Q'))))""").df()
        )
    r, p = pd.concat(raw, ignore_index=True), pd.concat(pan, ignore_index=True)
    r['mo'], r['mc'] = r.o.where(r.m0 <= 574), r.c16.fillna(r.lc)
    r = r.sort_values(['k', 'd', 'vol']).drop_duplicates(['k', 'd'], keep='last')
    x = r.merge(p, on=['k', 'd'], how='outer', suffixes=('', '_p'), indicator=True)
    x = x.merge(s[['k', 'frame', 'dead', 'y']], on='k').sort_values(['k', 'd']).reset_index(drop=True)
    x.to_parquet(OUT / 'years200_days.parquet')
    print('rows', len(x), x._merge.value_counts().to_dict())
    print(
        x[x._merge != 'both']
        .groupby(['k', 'frame', 'ticker', 'symbol', '_merge'], observed=True, dropna=False)
        .size()
    )
    b = x[x._merge == 'both'].copy()
    print('volume equal', int((b.vol == b.vol_p).sum()), 'of', len(b))
    print('sids per raw symbol-year', b[b.frame == 'raw'].groupby('k').sid.nunique().value_counts().to_dict())
    for m, q in (('mo', 'open_ok'), ('mc', 'close_ok')):
        e = (b[q] / b[m] - 1).abs()
        z = pd.DataFrame(
            {
                'n': e.notna(),
                'gt10bp': e > 1e-3,
                'gt1pc': e > 0.01,
                'gt5pc': e > 0.05,
                'null_theirs': b[m].notna() & b[q].isna(),
                'null_mine': b[m].isna() & b[q].notna(),
            }
        )
        print(q, z.groupby([b.frame, b.dead]).sum().to_string(), sep='\n')
    g = b.groupby(['k', 'sid'])
    b['f_p'] = b.adj / g.adj.shift()
    b['raw_ratio'] = g.mc.shift() / b.mo.fillna(b.lc).fillna(b.mc)
    b['ret_mine_raw'], b['ret_p'] = (
        b.mc / g.mc.shift() - 1,
        b.close_ok * b.adj / (g.close_ok.shift() * g.adj.shift()) - 1,
    )
    f, miss = nearest(b.raw_ratio.fillna(1).to_numpy())
    b['near'], b['miss'] = f, miss
    big = b[(np.log(b.raw_ratio).abs() > np.log(1.2)) | (b.f_p.fillna(1) != 1)]
    print(
        'raw overnight ratios above 1.2 or detected splits',
        len(big),
        'panel splits',
        int((b.f_p.fillna(1) != 1).sum()),
    )
    n0 = b.groupby('k').n.median()
    big = big.assign(med_n=big.k.map(n0), med_v=big.k.map(b.groupby('k').vol.median()))
    big['px0'] = big.raw_ratio * big.mo.fillna(big.lc)
    big.to_csv(OUT / 'years200_big.csv', index=False)
    show = big[(big.px0 >= 1) & (big.med_n >= 10) | (big.f_p.fillna(1) != 1)]
    print(
        show[
            [
                'k',
                'ticker',
                'symbol',
                'd',
                'px0',
                'mo',
                'mc',
                'raw_ratio',
                'near',
                'miss',
                'f_p',
                'vol',
                'med_v',
                'n',
                'med_n',
            ]
        ]
        .round(3)
        .to_string()
    )
    e = (b.ret_p - (b.mc * b.adj / (g.mc.shift() * g.adj.shift()) - 1)).abs()
    print(
        'daily return differs by more than 1 point',
        int((e > 0.01).sum()),
        'of',
        int(e.notna().sum()),
        '; more than 5',
        int((e > 0.05).sum()),
    )


if __name__ == '__main__':
    {'draw': draw, 'compare': compare}[sys.argv[1]](connect())
