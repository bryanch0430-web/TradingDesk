"""Step 4: value factors, running factor `adj`, flags; the yearly files, side tables and the list of changes.

python finish.py factors          value factor = last close / first price of the day (reading 29), after the share factor -> factors.parquet
python finish.py part <k> ...     one part of the securities -> stage/part_kk.parquet (new and old values and the rule of each change)
python finish.py year <y> ...     stage/bars_YYYY.parquet and stage/changes_YYYY.parquet
python finish.py tables           the other files of the panel and changes.parquet
"""

import sys

import pandas as pd

from common import FLAG, HERE, NEW, OLD, OUT, PARTS, STAGE, YEARS, bars, connect, ns, sessions

VALUE_MAX = 30.0  # largest labelled one: HLSS 2015-04-28, 25.3 (company wound up, cash paid out)


def factors() -> None:
    """One factor per event: share splits as given, value days from the repaired prices (reading 37)."""
    import numpy as np

    c = connect()
    c.register('ev', pd.read_parquet(OUT / 'events.parquet'))
    x = c.execute(f"""
      select ev.*, p.d, p.pc, p.open1, p.o, p.af, p.close1, p.vw, p.mdv, p.mad, p.gap, p.bad
      from ev join '{(OUT / 'px_*.parquet').as_posix()}' p using (sid, si)""").df()
    assert len(x) == len(pd.read_parquet(OUT / 'events.parquet'))
    odd_val = x.value & x.af.notna() & x.open1.notna() & (x.af > 0) & (x.open1 > 0) & (np.abs(np.log(x.open1 / x.af)) > np.log(1.05))
    x['val_open'] = np.where(odd_val, x.af, np.nan)
    x['first'] = np.where(odd_val, x.af, x.open1.fillna(x.af).fillna(x.vw))
    s = x[x.f.notna()].assign(factor=lambda t: t.f, action='share_split')
    v = x[x.value].assign(factor=lambda t: t.pc / t['first'], action='value')
    odd = v[~v.factor.between(1.0, VALUE_MAX)]
    print('value days', len(v), 'odd first print replaced (reading 37)', int(odd_val.sum()), 'below 1 or above', VALUE_MAX, len(odd))
    print(odd[['symbol', 'd', 'pc', 'first', 'factor']].to_string())
    v = v[v.factor.between(1.0, VALUE_MAX)]
    pd.concat([s, v]).sort_values(['sid', 'si', 'action']).to_parquet(OUT / 'factors.parquet')


def rules_sql() -> str:
    f = FLAG
    drop = sum(f[k] for k in 'OPEN_LATE OPEN_VWAP OPEN_BAD OPEN_THIN EXDATE EX_LOWCONF LINK_DAY FIRST CLOSE_SUSPECT HI_BAD LO_BAD'.split())
    how = sum(f[k] for k in ('CLOSE_LAST', 'CLOSE_NO16', 'CLOSE_ONLY16', 'CLOSE_VWAP'))
    jump = f['JUMP'] + f['UNRESOLVED']
    return f"""
    ((flags0 & ~{drop}) & ~(case when rc <> '' then {how} else 0 end) & ~(case when ev or cut then {jump} else 0 end))
    + case when open1 is null and not bad then {f['OPEN_LATE']} else 0 end
    + case when bad then {f['OPEN_VWAP'] + f['OPEN_BAD']} else 0 end
    + case when open1 is not null and s5 < 0.003 then {f['OPEN_THIN']} else 0 end
    + case when ev then {f['EXDATE']} else 0 end
    + case when ev and flags0 & {f['EX_LOWCONF']} > 0 then {f['EX_LOWCONF']} else 0 end
    + case when flags0 & {f['LINK_DAY']} > 0 and not new_first or joined then {f['LINK_DAY']} else 0 end
    + case when first then {f['FIRST']} else 0 end
    + case when abs(ln(close1 / vw)) > 0.2 then {f['CLOSE_SUSPECT']} else 0 end
    + case when hi > 1.15 * greatest(close1, vw, coalesce(open1, vw)) then {f['HI_BAD']} else 0 end
    + case when lo * 1.15 < least(close1, vw, coalesce(open1, vw)) then {f['LO_BAD']} else 0 end
    + case when rc <> '' and close1 is distinct from pc then {f['CLOSE_FIXED']} else 0 end
    + case when rc <> '' and close1 = pc then {f['CLOSE_CARRIED']} else 0 end"""


def part(k: int) -> None:
    c = connect()
    fac = pd.read_parquet(OUT / 'factors.parquet')[['sid', 'si', 'factor', 'val_open']]
    c.register('fac', fac)
    c.register('joins', pd.read_parquet(OUT / 'joins.parquet')[['sid', 'si']])
    pc = pd.read_parquet(OUT / 'pieces.parquet')
    c.register('cuts', pc[pc.lo > pc.groupby('sid0').lo.transform('min')][['sid0', 'lo']])
    src, out = (OUT / f'px_{k:02d}.parquet').as_posix(), (STAGE / f'part_{k:02d}.parquet').as_posix()
    c.execute(f"""
    copy (
      with e as (select sid, si, product(factor) f, max(val_open) val_open from fac group by 1, 2), a as (
        select p.* replace (coalesce(e.val_open, p.open1) as open1, (p.bad or e.val_open is not null) as bad,
                            (p.by_ten or e.val_open is not null) as by_ten),
          e.f is not null ev, e.val_open is not null val_fixed, j.si is not null joined, u.lo is not null cut,
          product(coalesce(e.f, 1.0)) over (partition by p.sid order by p.si) adj1,
          row_number() over (partition by p.sid order by p.si) = 1 first
        from (select * from '{src}' where rc <> 'X') p left join e using (sid, si) left join joins j using (sid, si)
        left join cuts u on u.sid0 = p.sid0 and u.lo = p.si
      ), b as (select *, first and cut new_first from a)
      select sid::int sid, sid0::int sid0, symbol, d, open1, close1, hi, lo, vol, dv, n, adj1,
        ({rules_sql()})::int flags1, open0, close0, adj0, flags0,
        case when open0 is not distinct from open1 then ''
          when val_fixed then 'open: value day odd first print, half-hour average (reading 37)'
          when bad and open1 is null then 'open: only junk prints, no opening' when bad and not by_ten then 'open: misprint, no sound average 09:35-10:00, rest of the day'
          when bad then 'open: misprint, average 09:35-10:00 (reading 28)' when open0 is null then 'open: first trade before 10:00 (reading 28)'
          when open1 is null then 'open: no trade by 10:00' else 'open: real print instead of an average (reading 28)' end r_open,
        case rc when '' then '' when 'H' then 'close: hand list' when 'B' then 'close: ten times too high'
          when 'C' then 'close: only junk prints' when 'F' then 'close: first row, placeholder or junk print' else 'close: far from the day and the last close' end || case when rc <> '' and close1 = pc then ', last close carried' else '' end r_close
      from b order by sid, d
    ) to '{out}' (format parquet, compression zstd, row_group_size 60000)""")
    q = c.execute(
        f"select count(*), count(*) filter (r_open <> ''), count(*) filter (close0 <> close1), count(*) filter (close0 <> close1 and r_close = '') from '{out}'"
    )
    r = q.fetchall()[0]
    assert r[3] == 0
    print(k, r, flush=True)


CELLS = {
    'sid': ('sid0', 'sid', "case when sid = sid0 then '' else 'sid: cut or link, see series_changes.csv' end"),
    'open_ok': ('open0', 'open1', 'r_open'),
    'close_ok': ('close0', 'close1', 'r_close'),
    'adj': ('adj0', 'adj1', "'adj: running product of splits.parquet'"),
    'flags': ('flags0', 'flags1', "'flags: set anew'"),
}


def year(y: int) -> None:
    c = connect()
    src = f"read_parquet('{(STAGE / 'part_*.parquet').as_posix()}')"
    w = f"d between '{y}-01-01' and '{y}-12-31'"
    out, chg = ((STAGE / f'{x}_{y}.parquet').as_posix() for x in ('bars', 'changes'))
    c.execute(f"""copy (select sid, symbol, d, open1 open_ok, close1 close_ok, hi, lo, vol, dv, n, adj1 adj, flags1 flags
      from {src} where {w} order by sid, d) to '{out}' (format parquet, compression zstd)""")
    cell = ' union all '.join(
        f'select sid, symbol, d, \'{k}\' as "column", {a}::double old, {b}::double new, {r} rule from t where {a} is distinct from {b}'
        for k, (a, b, r) in CELLS.items()
    )
    c.execute(f"""create temp table t as select * from {src} where {w} and (sid <> sid0 or open0 is distinct from open1
      or close0 <> close1 or adj0 <> adj1 or flags0 <> flags1)""")
    c.execute(f"copy ({cell}) to '{chg}' (format parquet, compression zstd)")
    print(
        y, c.execute(f"select count(*) from '{out}'").fetchall()[0][0], c.execute(f'select "column", count(*) from \'{chg}\' group by 1').fetchall(), flush=True
    )


def remap(x: pd.DataFrame, pieces: pd.DataFrame) -> pd.DataFrame:
    """New security numbers of rows with (sid, d); rows of removed lines are dropped."""
    si = sessions().set_index('d').si
    x = x.assign(si=ns(x.d).map(si), k=range(len(x)))
    y = x.merge(pieces, left_on='sid', right_on='sid0', suffixes=('_old', ''))
    y = y[(y.si >= y.lo) & (y.si <= y.hi)].sort_values('k')
    return y.assign(sid=y.sid.astype(x.sid.dtype))


def chain(pieces: pd.DataFrame) -> pd.DataFrame:
    """symbol_chain cut at the pieces. A line that starts at a link or cut inside another line keeps its names; link code `R`."""
    ses = sessions()
    si, day = ses.set_index('d').si, ses.set_index('si').d
    ch = pd.read_parquet(OLD / 'symbol_chain.parquet')
    cols = list(ch.columns)
    ch['a'], ch['z'], ch['k'] = ns(ch.first_d).map(si), ns(ch.last_d).map(si), range(len(ch))
    y = ch.merge(pieces, left_on='sid', right_on='sid0', suffixes=('_old', ''))
    y = y[(y.a <= y.hi) & (y.z >= y.lo)]
    lo, hi = y[['a', 'lo']].max(axis=1), y[['z', 'hi']].min(axis=1)
    moved = y.sid != y.sid0
    start = y.groupby('sid').lo.transform('min')
    y['link'] = y.link.where(~(moved & lo.eq(y.lo)), 'R')  # linked by a corporate fact of hand/pieces.csv
    y['link'] = y.link.where(~lo.eq(start), '')
    y['first_d'], y['last_d'] = lo.map(day), hi.map(day)
    return y.assign(x=lo).sort_values(['sid', 'x'])[cols]


def tables() -> None:
    p = pd.read_parquet(OUT / 'pieces.parquet')
    day = sessions().set_index('si').d
    ch = chain(p)
    ch.to_parquet(OUT / 'chain_master.parquet', index=False)  # numbers of the master list; ciks.py writes the final chain

    f = pd.read_parquet(OUT / 'factors.parquet')
    s = remap(pd.read_parquet(OLD / 'splits.parquet'), p)
    keep = 'lowconf share e ld p0 v30 mn kind d_start link_day'.split()
    n = f.merge(s[['sid', 'si', *keep, 'factor']].rename(columns={'factor': 'old'}), on=['sid', 'si'], how='left')
    n['lowconf'] = n.lowconf.eq(True) & n.action.eq('share_split')
    for k in ('d_start', 'link_day'):
        n[k] = n[k].eq(True)
    n['kind'] = n.kind.fillna('plain')
    n['p0'] = n.p0.fillna(n['first'])
    n['close_ok'] = n.close1
    n['source'] = n.source.where(n.action.eq('share_split'), 'label or hand list')
    cols = [c for c in pd.read_parquet(OLD / 'splits.parquet').columns if not c.startswith('__')]
    n['pc'] = n.pc * n.f.fillna(1.0)  # last close as traded, before the share factor
    n = n.sort_values(['d', 'sid', 'action'])
    n[[*cols, 'action', 'source']].to_parquet(STAGE / 'splits.parquet', index=False)

    e = remap(pd.read_parquet(OLD / 'split_evidence.parquet'), p)
    k = n[n.action.eq('share_split')][['sid', 'si', 'factor']]
    e = k.merge(e.drop(columns='factor'), on=['sid', 'si']).sort_values(['d', 'sid'])
    e[[c for c in pd.read_parquet(OLD / 'split_evidence.parquet').columns if not c.startswith('__')]].to_parquet(STAGE / 'split_evidence.parquet', index=False)

    u = remap(pd.read_parquet(OLD / 'unresolved.parquet'), p)
    done = pd.concat([f[['sid', 'si']], p[['sid', 'lo']].rename(columns={'lo': 'si'})]).drop_duplicates()
    u = u.merge(done, on=['sid', 'si'], how='left', indicator=True)
    u = u[u._merge.eq('left_only')]
    u[[c for c in pd.read_parquet(OLD / 'unresolved.parquet').columns if not c.startswith('__')]].to_parquet(STAGE / 'unresolved.parquet', index=False)
    pd.read_parquet(OLD / 'sessions.parquet').to_parquet(STAGE / 'sessions.parquet', index=False)

    c = connect()
    g = pd.read_parquet(OUT / 'removed.parquet')
    c.register('g', g[['sid']].drop_duplicates())
    c.execute(f"""copy (select * from (
      select * from '{(OLD / 'excluded.parquet').as_posix()}' union all
      select symbol, d, dv, n, dv / vol px, 'test symbol' reason from {bars(OLD)} where sid in (select sid from g) union all
      select symbol, d, dv, n, dv / vol px, 'no sound price' reason from '{(OUT / 'px_*.parquet').as_posix()}' where rc = 'X'
      ) order by symbol, d, reason, dv)
      to '{(STAGE / 'excluded.parquet').as_posix()}' (format parquet, compression zstd)""")
    spikes(c)
    c.execute(f"""copy (select * from read_parquet('{(STAGE / 'changes_????.parquet').as_posix()}') order by sid, d, "column")
      to '{(STAGE / 'changes.parquet').as_posix()}' (format parquet, compression zstd)""")
    series_table(p, g, day)
    print('chain', len(ch), 'splits', n.action.value_counts().to_dict(), 'evidence', len(e), 'unresolved', len(u))


def spikes(c) -> None:
    """P2's list of closes that the next session undoes, on the new table (his rule, unchanged; reads the next day)."""
    for k in range(PARTS):
        c.execute(f"""create {'or replace temp table sp as' if k == 0 else 'temp table s2 as'}
        with a as (select sid, symbol, d, close1 close_ok, close1 * adj1 p, coalesce(open1, close1) * adj1 o, dv, n, flags1 flags,
          median(dv) over (partition by sid order by d rows between 20 preceding and 1 preceding) mdv from '{(STAGE / f'part_{k:02d}.parquet').as_posix()}'),
        b as (select *, lag(p) over w p0, lead(p) over w p2, lead(o) over w o2 from a window w as (partition by sid order by d))
        select sid, symbol, d::timestamp d, close_ok, p / p0 ratio, dv, mdv, n, flags, flags & {FLAG['CLOSE_SUSPECT']} > 0 suspect from b
        where abs(ln(p / p0)) > 0.25 and flags & {FLAG['EXDATE']} = 0 and abs(ln(p2 / p0)) < 0.25 * abs(ln(p / p0))
          and abs(ln(o2 / p0)) < 0.25 * abs(ln(p / p0))""")
        if k:
            c.execute('insert into sp select * from s2; drop table s2')
    c.execute(f"copy (select * from sp order by d, sid) to '{(STAGE / 'spikes_not_point_in_time.parquet').as_posix()}' (format parquet)")


def series_table(p: pd.DataFrame, g: pd.DataFrame, day: pd.Series) -> None:
    """series_changes.csv: every cut, link and removal with the fact behind it."""
    h = pd.read_csv(HERE / 'hand/pieces.csv')
    h['lo'] = ns(h.from_d).map(sessions().set_index('d').si)
    x = h.merge(p, on=['sid0', 'lo'], how='left')
    assert x.sid.notna().all() and len(x) == len(h)
    first = p.groupby('sid0').lo.min()
    x['action'] = ['cut, new number' if t == 'NEW' else ('link' if lo == first[s] else 'cut and link') for s, lo, t in zip(x.sid0, x.lo, x.to, strict=False)]
    x['rows_to'] = x.hi.map(day).dt.strftime('%Y-%m-%d')
    x = x.rename(columns={'sid0': 'old_sid', 'from_d': 'rows_from', 'share': 'share_factor', 'value': 'value_day'})
    x['new_sid'] = x.sid.astype(int)
    r = g.rename(columns={'sid': 'old_sid', 'first_d': 'rows_from', 'last_d': 'rows_to'}).assign(action='removed')
    for k in ('rows_from', 'rows_to'):
        r[k] = ns(r[k]).dt.strftime('%Y-%m-%d')
    cols = ['action', 'old_sid', 'new_sid', 'symbol', 'rows_from', 'rows_to', 'share_factor', 'value_day', 'why']
    pd.concat([x, r])[cols].astype({'new_sid': 'Int64', 'value_day': 'Int64'}).to_csv(STAGE / 'series_changes.csv', index=False)


if __name__ == '__main__':
    STAGE.mkdir(parents=True, exist_ok=True)
    what, rest = sys.argv[1], [int(a) for a in sys.argv[2:]]
    if what == 'factors':
        factors()
    elif what == 'tables':
        tables()
    else:
        assert what in ('part', 'year') and (what == 'part' or set(rest) <= set(YEARS)) and NEW != OLD
        for a in rest:
            {'part': part, 'year': year}[what](a)
