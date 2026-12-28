"""Which security and symbol an event belongs to on its base session, and whether a bar exists on given days.

Securities come from P2's symbol_chain: one row per symbol stretch of a security `sid`, with `cik_zip`, the
SEC number of the filer that used the symbol, and `cik_master`, that of the master's present company. The
price files write five-letter Nasdaq symbols with a dot (CMCS.A), the SEC-side tables do not (CMCSA); `key`
has no dot.

No look ahead: dollar volume is read only up to the base session. At the reaction and entry sessions only the
existence of a bar is read, as a boolean. No price column leaves this module.
"""

import re

import cal
import numpy as np
import pandas as pd
from paths import db, hf_files

WINDOW = 60  # sessions of dollar volume, ending at the base session
NOT_COMMON = re.compile(r'^[A-Z]+(-P|\.P)[A-Z]*$|[.-](UN|WS|WT|U|RT)[A-Z]*$')


def key(t: str | None) -> str:
    """'brk-b' -> 'BRKB', 'CBKM.OB' -> 'CBKM'; preferred, unit, right and warrant symbols -> ''."""
    if not isinstance(t, str) or not t:
        return ''
    t = re.sub(r'\.(OB|PK|OTC|OQ)$', '', t.strip().upper())
    return '' if NOT_COMMON.search(t) else re.sub(r'[^A-Z0-9]', '', t)


def session_table(c) -> None:
    d = cal.days()
    c.register('cal_df', pd.DataFrame({'d': d.astype('datetime64[us]'), 'si': np.arange(len(d))}))
    c.execute('create or replace table cal as select d::date d, si::int si from cal_df')


def candidates(ev: pd.DataFrame, chain: pd.DataFrame) -> pd.DataFrame:
    """All (event, security) pairs with evidence on the event's map session, `rank` = weight of the evidence.

    ev: eid, cik, zkey (key of the filing-day ticker), mkey and perma (last ticker and number that the master
    gives this filer's own security), as_of (bool), at (session index). Keys are '' when missing.
    by_ticker 20  key = zkey and the ticker was observed that day: it outweighs all the rest, because a
                  spin-off can take the symbol over the next day (AA, ENR, MSG); 1 when carried over
    anchored   6  on another date this filer was observed with a ticker of this very security
    history       same master number although the symbol is not today's: 6 when this filer is known to have
                  used the symbol, else 3 (the master also lists related tickers that belonged to others)
    by_filer   2  cik_zip = cik: the symbol was used by this filer
    by_master  2  cik_master = cik although the symbol is not today's
    present    2  the symbol equals the company's last known ticker (key = mkey, or the master says so)
    Another company may have used today's ticker earlier. So all that comes from the master is void when a
    different filer used the symbol at the time, unless the filing itself carried that ticker.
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
    select ev.eid, ch.sid, ch.sid_p2, ch.symbol, ch.category, ch.exchange, ch.permaticker, ch.cik_master,
           (ev.zkey <> '' and ch.key = ev.zkey) by_ticker, coalesce(ch.cik_zip = ev.cik, false) by_filer,
           (ev.mkey <> '' and ch.key = ev.mkey) by_own,
           coalesce(ev.perma <> '' and ch.permaticker = ev.perma, false) by_perma,
           coalesce(ch.cik_master = ev.cik, false) by_master, ch.cik_zip is null no_filer, ev.as_of,
           exists (from anchor a where a.sid = ch.sid and a.cik = ev.cik) anchored
    from j join ev using (eid) join ch on ch.sid = j.sid and ev.at between ch.s0 and ch.s1""").df()
    other_filer = ~d.no_filer & ~d.by_filer & ~d.by_ticker
    d = d[~other_filer].copy()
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
    return d.drop(columns=['no_filer', 'as_of']).reset_index(drop=True)


def dollar_volume(q: pd.DataFrame) -> pd.DataFrame:
    """q: eid, sid, base. Mean daily dollar volume and traded days in the 60 sessions ending at base."""
    return _by_year(
        q,
        'base',
        """
        select q.eid, q.sid, sum(p.dv) / {w} dv60, count(*)::int n60,
               coalesce(bool_or(p.has_close) filter (p.si = q.base), false) has_base
        from q join p on p.sid = q.sid and p.si between q.base - {w} + 1 and q.base group by 1, 2""",
        4,
        0,
    )


def exists_after(q: pd.DataFrame) -> pd.DataFrame:
    """q: eid, sid, base, r, entry. Booleans only: a close at r, an open at entry."""
    return _by_year(
        q,
        'base',
        """
        select q.eid, q.sid, coalesce(bool_or(p.has_close) filter (p.si = q.r), false) has_r,
               coalesce(bool_or(p.has_open) filter (p.si = q.entry), false) has_entry
        from q join p on p.sid = q.sid and p.si in (q.r, q.entry) group by 1, 2""",
        0,
        1,
    )


def _by_year(q: pd.DataFrame, col: str, sql: str, back: int, ahead: int) -> pd.DataFrame:
    """Run sql for each year of session column `col`; p holds the bars of the chain's symbols by sid."""
    from chain import load_bars

    ch = load_bars()
    d = cal.days()
    yr = d[q[col].to_numpy()].astype('datetime64[Y]').astype(int) + 1970
    out = []
    for y in np.unique(yr):
        files = hf_files(
            f'{y - 1}-{13 - back:02d}' if back else f'{y}-01',
            min(f'{y + ahead}-{2 if ahead else 12:02d}', '2020-12'),
        )
        if not files:
            continue
        c = db()
        session_table(c)
        c.register('qdf', q[yr == y])
        c.register('ch', ch[['sid', 'symbol', 's0', 's1']])
        c.execute(f"""create table p as
            select ch.sid, cal.si, max(p.dv) dv, bool_or(coalesce(p.c16, p.lc) is not null) has_close,
                   bool_or(p.o is not null) has_open
            from read_parquet({files}) p join cal on cal.d = p.d
            join ch on ch.symbol = p.ticker and cal.si between ch.s0 and ch.s1
            where ch.sid in (select sid from qdf) group by 1, 2""")
        out.append(c.execute('with q as (select * from qdf) ' + sql.format(w=WINDOW)).df())
        c.close()
    return pd.concat(out, ignore_index=True)
