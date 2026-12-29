"""Which security an event belongs to on its last close before the news. Repaired copy of P3's symbols.py.

Changes: the panel's own `sid` and bars are used (no re-joined numbers, no raw files); dollar volume is the MEDIAN
of 60 sessions with missing days as zero, at the last close before acceptance. Nothing after that close is read.
"""

import re

import numpy as np
import pandas as pd

import cal
from config import INPUTS, PANEL, YEARS, db

WINDOW = 60
STOCK_KINDS = ('plain', 'class')
NOT_COMMON = re.compile(r'^[A-Z]+(-P|\.P)[A-Z]*$|[.-](UN|WS|WT|U|RT)[A-Z]*$')
FIRST_BAR = int(np.searchsorted(cal.days(), np.datetime64('2004-01-02')))


def key(t: str | None) -> str:
    """'brk-b' -> 'BRKB', 'CBKM.OB' -> 'CBKM'; preferred, unit, right and warrant symbols -> ''."""
    if not isinstance(t, str) or not t:
        return ''
    t = re.sub(r'\.(OB|PK|OTC|OQ)$', '', t.strip().upper())
    return '' if NOT_COMMON.search(t) else re.sub(r'[^A-Z0-9]', '', t)


def trim(d: pd.DataFrame, last_bar: pd.Series) -> pd.DataFrame:
    """Ends every security at its last bar: for 305 of them the chain runs up to 14 days beyond it."""
    z = d.sid.map(last_bar)
    d = d[d.first_d <= z].copy()
    d['last_d'] = d.last_d.where(d.last_d <= z, z)
    return d


def load_chain() -> pd.DataFrame:
    """Every stretch of the panel chain; s0, s1 index cal.days(). Asserts one security per symbol and day."""
    d = pd.read_parquet(INPUTS['panel_chain'])
    final = pd.read_parquet(INPUTS['chain_final'], columns=['sid', 'symbol', 'first_d', 'last_d'])
    same = ['sid', 'symbol', 'first_d', 'last_d']
    a, b = (x[same].sort_values(same, ignore_index=True) for x in (d, final))
    if PANEL.name == 'panel':
        assert a.equals(b), 'panel/symbol_chain and symbol_chain_final are not of one build'
    else:
        both = len(a.merge(b, on=same))
        print(f'{PANEL.name}: {len(a)} stretches, {both} of them as in symbol_chain_final ({len(b)})', flush=True)
    files = [INPUTS[f'bars_{y}'].as_posix() for y in YEARS]
    last = db().execute(f'select sid, max(d)::timestamp z from read_parquet({files}) group by 1').df()
    assert set(last.sid) <= set(d.sid), 'bars contain sids missing from chain'
    if extra := set(d.sid) - set(last.sid):
        print(f'{PANEL.name}: dropping {len(extra)} chain-only sids without bars (e.g. rc=X placeholder)', flush=True)
        d = d[d.sid.isin(last.sid)].copy()
    d = trim(d, last.set_index('sid').z)
    if 'cik_periods' in INPUTS and INPUTS['cik_periods'].exists():
        cp = pd.read_parquet(INPUTS['cik_periods'])
        cp['from_d'] = pd.to_datetime(cp['from_d']).astype(d['first_d'].dtype)
        cp['to_d'] = pd.to_datetime(cp['to_d']).astype(d['last_d'].dtype)
        m = d.merge(cp[['sid', 'cik', 'from_d', 'to_d', 'evidence']].rename(columns={'cik': 'cik_p'}), on='sid')
        m = m[(m['first_d'] <= m['to_d']) & (m['last_d'] >= m['from_d'])].copy()
        m['first_d'] = m[['first_d', 'from_d']].max(axis=1)
        m['last_d'] = m[['last_d', 'to_d']].min(axis=1)
        override = ~m['evidence'].isin(['master list', 'no number in the master list'])
        m['cik_p_f'] = m['cik_p'].astype('float64')
        m['cik_zip'] = m['cik_zip'].where(~override, m['cik_p_f'])
        m['cik_master'] = m['cik_master'].where(~override, m['cik_p_f'])
        m['cik'] = m['cik_p_f']
        d = m.drop(columns=['from_d', 'to_d', 'evidence', 'cik_p', 'cik_p_f'])
    day = cal.days()
    d['s0'] = np.searchsorted(day, d.first_d.to_numpy('datetime64[D]'), side='left')
    d['s1'] = np.searchsorted(day, d.last_d.to_numpy('datetime64[D]'), side='right') - 1
    d = d[d.s0 <= d.s1].copy()
    d['key'] = d.symbol.str.replace('.', '', regex=False)
    d['permaticker'] = d.permaticker.astype('string')
    x = d.sort_values(['symbol', 's0'])
    clash = (x.symbol == x.symbol.shift()) & (x.s0 <= x.s1.shift())
    assert not clash.any(), 'a symbol belongs to two securities on one day'
    return d.sort_values(['sid', 's0'], ignore_index=True)


def candidates(ev: pd.DataFrame, chain: pd.DataFrame) -> pd.DataFrame:
    """All (event, security) pairs with evidence on the event's session `at`, `rank` = weight of the evidence.

    ev: eid, cik, zkey (key of the filing-day ticker), mkey and perma (last ticker and number that the master gives
    this filer's own security), as_of (bool), at (session index). Weights as in P3's module: ticker observed that
    day 20; filer observed with this security on another day 6; filer's history in the master 6 or 3; filer number
    of the symbol 2; master alone 2; carried ticker 1. A different filer on the symbol voids all but the ticker.
    """
    c = db()
    c.register('ev', ev)
    c.register('ch', chain)
    live = 'ev.at between ch.s0 and ch.s1'
    d = c.execute(f"""
    with anchor as (
      select distinct ch.sid, ev.cik from ev join ch on ch.key = ev.zkey
      where ev.zkey <> '' and ev.as_of and {live}),
    j as (
      select ev.eid, ch.sid from ev join ch on ch.key = ev.zkey where ev.zkey <> '' and {live}
      union select ev.eid, ch.sid from ev join ch on ch.key = ev.mkey where ev.mkey <> '' and {live}
      union select ev.eid, ch.sid from ev join ch on ch.permaticker = ev.perma where ev.perma <> '' and {live}
      union select ev.eid, ch.sid from ev join ch on ch.cik_zip = ev.cik where {live}
      union select ev.eid, ch.sid from ev join ch on ch.cik_master = ev.cik where {live})
    select ev.eid, ev.cik, ev.at, ch.sid, ch.symbol, ch.kind, ch.category, ch.exchange, ch.permaticker, ch.name,
           ch.cik_master, ch.cik_zip, (ev.zkey <> '' and ch.key = ev.zkey) by_ticker,
           coalesce(ch.cik_zip = ev.cik, false) by_filer, (ev.mkey <> '' and ch.key = ev.mkey) by_own,
           coalesce(ev.perma <> '' and ch.permaticker = ev.perma, false) by_perma,
           coalesce(ch.cik_master = ev.cik, false) by_master, ch.cik_zip is null no_filer, ev.as_of,
           exists (from anchor a where a.sid = ch.sid and a.cik = ev.cik) anchored
    from j join ev using (eid) join ch on ch.sid = j.sid and ev.at between ch.s0 and ch.s1""").df()
    d = d[~(~d.no_filer & ~d.by_filer & ~d.by_ticker)].copy()
    master = d.by_perma | d.by_master | d.by_own
    today = d.by_own | (d.by_master & ~d.by_perma & d.no_filer)
    d['rank'] = (
        d.by_ticker * np.where(d.as_of, 20, 1)
        + 6 * d.anchored
        + np.where(d.by_filer, 6, 3) * (d.by_perma & ~d.by_own)
        + 2 * d.by_filer
        + 2 * (d.by_master & ~today)
        + 2 * (master & today)
    )
    d['observed'] = d.by_ticker & d.as_of
    return d.reset_index(drop=True)


def volume(q: pd.DataFrame) -> pd.DataFrame:
    """q: eid, sid, at. Median dollar volume of the 60 sessions ending at `at`, days without a bar as zero, the
    number of traded days, whether a bar exists on `at` and the panel's symbol there."""
    first = np.datetime64('2004-01-02')
    yr = cal.days()[q['at'].to_numpy()].astype('datetime64[Y]').astype(int) + 1970
    out = []
    for y in np.unique(yr):
        files = [INPUTS[f'bars_{x}'].as_posix() for x in (y - 1, y) if x in YEARS]
        c = db()
        c.register('qdf', q.loc[yr == y, ['eid', 'sid', 'at']])
        c.register('days', pd.DataFrame({'d': cal.days().astype('datetime64[us]'), 'si': np.arange(len(cal.days()))}))
        c.execute(f"""create table p as select b.sid, s.si, b.symbol, coalesce(b.dv, 0) dv
            from read_parquet({files}) b join (select d::date d, si from days) s using (d)
            where b.d >= '{max(first, np.datetime64(f'{y - 1}-09-01'))}' and b.sid in (select sid from qdf)""")
        out.append(
            c.execute(f"""with g as (select q.eid, q.sid, count(*)::int traded, list(p.dv order by p.dv desc) l,
                  bool_or(p.si = q.at) has_bar, any_value(p.symbol) filter (p.si = q.at) bar_symbol
                from qdf q join p on p.sid = q.sid and p.si between q.at - {WINDOW - 1} and q.at group by 1, 2)
              select eid, sid, traded, has_bar, bar_symbol,
                coalesce((l[{WINDOW // 2}] + coalesce(l[{WINDOW // 2 + 1}], 0)) / 2, 0) med from g""").df()
        )
        c.close()
    return pd.concat(out, ignore_index=True)


CLASS_LETTERS = 'ABCKL'


def same_letters(a: str, b: str) -> bool:
    """Two symbols that differ by a class letter only: GOOG and GOOGL, CENT and CENT.A, BF.A and BF.B."""
    a, b = sorted((a.replace('.', ''), b.replace('.', '')), key=len)
    if len(a) == len(b):
        return a == b or (len(a) > 2 and a[:-1] == b[:-1] and a[-1] in CLASS_LETTERS and b[-1] in CLASS_LETTERS)
    return b[:-1] == a and b[-1] in CLASS_LETTERS
