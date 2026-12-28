"""List the filings whose press release must be read: announcement return in the top quarter of recent ones.

The study itself uses the top tenth and, as a neighbour, the top fifth; the wider net leaves room for small
repairs of the price data. Only prices up to the reaction session are read for an event. No later price is used.

usage: python pead_candidates.py <panel folder> <events.parquet> <out.csv>
"""
import sys

import duckdb
import numpy as np
import pandas as pd

MIN_PRICE, MIN_VOLUME, MIN_DAYS, SHARE = 5.0, 10e6, 55, 0.75


def load(panel, events):
    c = duckdb.connect()
    c.execute("set threads=3; set memory_limit='3GB'")
    ev = c.execute(f"""select cik, accession, sid, symbol, base_date b, r_date r from read_parquet('{events}')
        where stock_set='main' and sid is not null and r_date is not null""").df()
    c.register('ev', ev)
    c.execute(f"""create table p as select sid, d, close_ok c, dv, adj
        from read_parquet('{panel}/bars_*.parquet') where sid in (select sid from ev) or symbol='SPY'""")
    q = f"select distinct sid from read_parquet('{panel}/bars_2010.parquet') where symbol='SPY'"
    spy = c.execute(q).fetchall()
    assert len(spy) == 1
    days = np.sort(c.execute('select distinct d from p').df().d.to_numpy())
    px = c.execute('select * from p order by sid, d').df()
    return ev, px, days, spy[0][0]


def build(ev, px, days, spy):
    day = np.searchsorted(days, px.d.to_numpy())
    out = []
    ev = ev.assign(ib=np.searchsorted(days, ev.b.to_numpy()), ir=np.searchsorted(days, ev.r.to_numpy()))
    ev = ev[(ev.ir < len(days)) & (ev.ib >= 59)]
    groups = {s: (day[i], px.c.to_numpy()[i], px.dv.to_numpy()[i], px.adj.to_numpy()[i])
              for s, i in px.groupby('sid').indices.items()}
    m = np.full(len(days), np.nan)
    m[groups[spy][0]] = groups[spy][1]
    for s, e in ev.groupby('sid'):
        if s not in groups:
            continue
        g = groups[s]
        close, dollars, adj = np.full(len(days), np.nan), np.zeros(len(days)), np.full(len(days), np.nan)
        close[g[0]], dollars[g[0]], adj[g[0]] = g[1], g[2], g[3]
        for x in e.itertuples():
            w = dollars[x.ib - 59:x.ib + 1]
            ok = close[x.ib] >= MIN_PRICE and np.median(w) >= MIN_VOLUME and (w > 0).sum() >= MIN_DAYS
            if ok and close[x.ir] > 0:
                ear = close[x.ir] * adj[x.ir] / (close[x.ib] * adj[x.ib]) - m[x.ir] / m[x.ib]
                out.append((x.cik, x.accession, x.symbol, s, x.b, x.r, ear))
    return pd.DataFrame(out, columns=['cik', 'accession', 'symbol', 'sid', 'b', 'r', 'ear'])


def main(panel, events, out):
    d = build(*load(panel, events))
    d['q'] = pd.PeriodIndex(d.r, freq='Q')
    cut = d.groupby('q').ear.quantile(SHARE)
    n = d.groupby('q').size()
    d['cut'] = (d.q - 1).map(cut)
    keep = d[(d.ear > d.cut) & (d.ear > 0)]
    keep[['cik', 'accession', 'symbol', 'sid', 'b', 'r']].to_csv(out, index=False)
    print('eligible events', len(d), 'to read', len(keep), 'companies', keep.cik.nunique())
    print('eligible events a quarter', n.describe().round(0).to_dict())
    print(d.groupby(d.r.dt.year).size().to_dict())


if __name__ == '__main__':
    main(*sys.argv[1:4])
