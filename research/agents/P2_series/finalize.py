"""Step 5: cut series at unexplained jumps, build the forward split factor and write the yearly panels.

A series is cut (new sid) before a day when
  D     the Nasdaq "D" marker proves a corporate action and no usual factor fits (exchange ratio, conversion)
  LINK  the symbol changed and the price moved more than 25% without an accepted split
  GAP   no trade for 2 to 10 sessions, then a move of more than 50% without a split, and the security has no
        permanent id that covers both days
adj on day d = shares held on d from one share bought on the first day of the series. A split with ex-date d
is in adj from d on, so price * adj is comparable over time and never uses a later split.
usage: python finalize.py cut | python finalize.py panel <year> [...] | python finalize.py tables
"""

import sys

import numpy as np
import pandas as pd
from chain import identify, load_master, load_zip, names_from_master
from clean import BITS
from common import BAN, OUT, PANEL, connect
from splits import PLAIN

J_D, J_LINK, J_GAP = 0.10, 0.25, np.log(1.5)


def find_cuts(x: pd.DataFrame, ch: pd.DataFrame) -> pd.DataFrame:
    """Rows of the candidate table before which the series must be cut, with the reason."""
    x = x[~x.split].copy()
    ident = ch.drop_duplicates('sid').set_index('sid')
    known = x.sid.map(ident.permaticker).notna()
    big = x.r.abs()
    x['cut'] = np.select(
        [x.d_start & (big > J_D), x.link_day & (big > J_LINK), (x.gap > 1) & (big > J_GAP) & ~known],
        ['D', 'LINK', 'GAP'],
        '',
    )
    return x[x.cut != ''][['sid', 'symbol', 'd', 'si', 'pc', 'p0', 'r', 'ld', 'gap', 'cut']]


def apply_cuts(ch: pd.DataFrame, cuts: pd.DataFrame) -> pd.DataFrame:
    """Give every part of a cut series its own provisional number and renumber by first day and symbol."""
    rows, by = [], cuts.groupby('sid').si.apply(sorted).to_dict()
    for c in ch.to_dict('records'):
        pts = [s for s in by.get(c['sid'], []) if c['sa'] < s <= c['sz']]
        edges = [c['sa'], *pts, c['sz'] + 1]
        for lo, hi in zip(edges[:-1], edges[1:], strict=True):
            part = sum(s <= lo for s in by.get(c['sid'], []))
            link = '' if lo in by.get(c['sid'], []) else c['link']
            rows.append({**c, 'sa': lo, 'sz': hi - 1, 'part': part, 'link': link, 'sid0': c['sid']})
    out = pd.DataFrame(rows)
    first = out.sort_values(['sa', 'symbol']).drop_duplicates(['sid0', 'part'])[['sid0', 'part']]
    first['sid'] = np.arange(1, len(first) + 1)
    out = out.drop(columns='sid').merge(first, on=['sid0', 'part'])
    return out.sort_values(['sid', 'sa']).reset_index(drop=True)


def adj_table(ch: pd.DataFrame, s: pd.DataFrame) -> pd.DataFrame:
    """Intervals of constant adj: (sid, lo, hi, adj)."""
    span = ch.groupby('sid').agg(lo=('sa', 'min'), hi=('sz', 'max')).reset_index()
    e = pd.concat(
        [span[['sid', 'lo']].assign(factor=1.0), s[['sid', 'si', 'factor']].rename(columns={'si': 'lo'})]
    )
    e = e.sort_values(['sid', 'lo']).reset_index(drop=True)
    e['adj'] = e.groupby('sid').factor.cumprod()
    e['hi'] = e.groupby('sid').lo.shift(-1) - 1
    e['hi'] = e.hi.fillna(e.sid.map(span.set_index('sid').hi)).astype(int)
    return e[['sid', 'lo', 'hi', 'adj']]


def cut_step() -> None:
    ch0 = pd.read_parquet(OUT / 'symbol_chain.parquet')
    x = pd.read_parquet(OUT / 'split_candidates.parquet')
    x.loc[~x.kind.isin(PLAIN), 'split'] = False
    cuts = find_cuts(x[x.kind.isin(PLAIN)], ch0)
    keep = ['sid', 'symbol', 'sa', 'sz', 'link', 'kind', 'mdv']
    ch = apply_cuts(ch0[keep], cuts)
    ses = pd.read_parquet(OUT / 'sessions.parquet').set_index('si').d
    ch['first_d'], ch['last_d'] = pd.to_datetime(ch.sa.map(ses)), pd.to_datetime(ch.sz.map(ses))
    ch = identify(ch, names_from_master(load_master()), load_zip())
    ch.to_parquet(OUT / 'symbol_chain_final.parquet')
    key = ch[['sid', 'sid0', 'sa', 'sz']]
    s = x[x.split].rename(columns={'sid': 'sid0'}).merge(key, on='sid0')
    s = s[(s.si >= s.sa) & (s.si <= s.sz)].drop(columns=['sa', 'sz', 'why', 'split'])
    s.to_parquet(OUT / 'splits.parquet')
    adj_table(ch, s).to_parquet(OUT / 'adj.parquet')
    cuts.to_csv(OUT / 'cuts.csv', index=False)
    j = x[~x.split & (x.r.abs() > np.log(1.4))].rename(columns={'sid': 'sid0'})[['sid0', 'si']]
    j.to_parquet(OUT / 'jumps.parquet')
    print(
        'series',
        ch0.sid.nunique(),
        '->',
        ch.sid.nunique(),
        'cuts',
        cuts.cut.value_counts().to_dict(),
        'splits',
        len(s),
        'with permanent id',
        ch.drop_duplicates('sid').permaticker.notna().sum(),
    )


PANEL_SQL = """
copy (
  select c.sid::int sid, h.symbol, h.d, h.open_ok, h.close_ok, h.hi, h.lo, h.vol, h.dv, h.n::int n, a.adj,
    (h.flags + case when s.si is not null then {ex} else 0 end + case when s.lowconf then {low} else 0 end
     + case when h.link_day and h.si = c.sa and c.link <> '' then {link} else 0 end
     + case when j.si is not null then {jump} else 0 end
     + case when u.si is not null then {unres} else 0 end
     + case when h.si = f.first_si and h.pc is not null then {first} else 0 end)::int flags
  from read_parquet('{src}') h
  join '{chain}' c on c.sid0 = h.sid and h.si between c.sa and c.sz
  join (select sid, min(sa) first_si from '{chain}' group by 1) f on f.sid = c.sid
  join '{adj}' a on a.sid = c.sid and h.si between a.lo and a.hi
  left join '{splits}' s on s.sid = c.sid and s.si = h.si
  left join '{jumps}' j on j.sid0 = h.sid and j.si = h.si
  left join '{unresolved}' u on u.sid = c.sid and u.si = h.si
  where h.d between '{y}-01-01' and '{y}-12-31'
  order by sid, d
) to '{out}' (format parquet, compression zstd)
"""


def panel_step(y: int) -> None:
    c = connect()
    p = {
        k: (OUT / f'{v}.parquet').as_posix()
        for k, v in {
            'chain': 'symbol_chain_final',
            'adj': 'adj',
            'splits': 'splits',
            'jumps': 'jumps',
            'unresolved': 'unresolved',
            'src': 'clean_?',
        }.items()
    }
    dst = PANEL if OUT.name == 'P2_series' else OUT
    dst.mkdir(parents=True, exist_ok=True)
    out = (dst / f'bars_{y}.parquet').as_posix()
    c.execute(
        PANEL_SQL.format(
            y=y,
            out=out,
            ex=BITS['EXDATE'],
            low=BITS['EX_LOWCONF'],
            link=BITS['LINK_DAY'],
            jump=BITS['JUMP'],
            first=BITS['FIRST'],
            unres=BITS['UNRESOLVED'],
            **p,
        )
    )
    q = 'select count(*), count(distinct sid), min(d), max(d), count(*) - count(distinct (sid, d))'
    q += f" from '{out}'"
    info = c.execute(q).fetchone()
    names = {r[0] for r in c.execute(f"select distinct symbol from '{out}'").fetchall()}
    assert not names & BAN and str(info[3]) < '2021-01-01' and info[4] == 0
    print(y, *info, flush=True)


def tables_step() -> None:
    """Side tables next to the yearly files."""
    ch = pd.read_parquet(OUT / 'symbol_chain_final.parquet').drop(columns=['sid0', 'part', 'sa', 'sz', 'mdv'])
    ch['cik'] = ch.cik_zip.fillna(ch.cik_master)
    ch.to_parquet(PANEL / 'symbol_chain.parquet')
    s = pd.read_parquet(OUT / 'splits.parquet')
    cols = [
        'sid',
        'symbol',
        'd',
        'factor',
        'lowconf',
        'share',
        'e',
        'ld',
        'pc',
        'p0',
        'v30',
        'close_ok',
        'mdv',
        'mad',
        'mn',
        'kind',
        'd_start',
        'link_day',
    ]
    s[cols].sort_values(['d', 'sid']).to_parquet(PANEL / 'splits.parquet')
    pd.read_parquet(OUT / 'unresolved.parquet').drop(columns=['si', 'sid0']).to_parquet(
        PANEL / 'unresolved.parquet'
    )
    pd.read_parquet(OUT / 'sessions.parquet').to_parquet(PANEL / 'sessions.parquet')
    print('securities', ch.sid.nunique(), 'splits', len(s))


if __name__ == '__main__':
    if sys.argv[1] == 'tables':
        tables_step()
    elif sys.argv[1] == 'cut':
        cut_step()
    else:
        for yy in sys.argv[2:]:
            panel_step(int(yy))
