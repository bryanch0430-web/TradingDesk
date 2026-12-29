"""List the filings whose press release must be read: announcement return in the top quarter of recent ones.

Reads `frozen/events.parquet` directly (never the older P3 event table), computes base session `b` and
reaction session `R` from `acceptance`, `filing_date`, and `report_date` by readings 2, 3, and 5 on the
NYSE calendar, and reads prices only up to `R` (never after `R`).

The study itself uses the top tenth and, as a neighbour, the top fifth; the wider 75th-percentile net
(including events near period ends such as after 2014-12-16, reading 40) leaves room so no unread release
above any threshold can occur.

usage:
    python pead_candidates.py <frozen folder> <events.parquet> <out.csv> [--check-old <old_events.parquet>]
"""
import argparse
import sys

import duckdb
import exchange_calendars as xc
import numpy as np
import pandas as pd

MIN_PRICE, MIN_VOLUME, MIN_DAYS, SHARE = 5.0, 10e6, 55, 0.75
QUIET_DAYS = 45
FIRST_ITEM_202 = np.datetime64('2004-08-23')
ONE_DAY = np.timedelta64(1, 'D')
NY = 'America/New_York'


def nyse_calendar(start: str = '2003-06-02', end: str = '2021-12-31') -> tuple[np.ndarray, np.ndarray]:
    """Return session dates (datetime64[D]) and close timestamps in naive UTC (datetime64[ns])."""
    sched = xc.get_calendar('XNYS', start=start, end=end).schedule
    days = sched.index.to_numpy().astype('datetime64[D]')
    closes = sched['close'].dt.tz_convert('UTC').dt.tz_localize(None).to_numpy().astype('datetime64[ns]')
    return days, closes


def date_filings(ev: pd.DataFrame, days: np.ndarray, closes: np.ndarray) -> pd.DataFrame:
    """Compute session indices ib, ir, distance, and public_day by readings 2, 3, and 5."""
    acc = pd.to_datetime(ev['acceptance'], utc=True)
    known = acc.notna().to_numpy()
    acc_utc = acc.dt.tz_localize(None).to_numpy().astype('datetime64[ns]')
    filed = pd.to_datetime(ev['filing_date']).to_numpy().astype('datetime64[D]')
    report = pd.to_datetime(ev['report_date']).to_numpy().astype('datetime64[D]')
    ny_day = acc.dt.tz_convert(NY).dt.tz_localize(None).to_numpy().astype('datetime64[D]')
    pub_day = np.where(known, ny_day, filed)

    # Reading 3: strict on both sides
    r_clock = np.searchsorted(closes, np.where(known, acc_utc, closes[0]), side='right')
    k_clock = np.searchsorted(closes, np.where(known, acc_utc, closes[0]), side='left') - 1
    # Reading 5: missing acceptance time treated as after the close of filing_date
    r_date = np.searchsorted(days, filed, side='right')
    k_date = np.searchsorted(days, filed, side='right') - 1
    ir = np.where(known, r_clock, r_date)
    k = np.where(known, k_clock, k_date)

    # Reading 2: sessions s with report_date < s <= public_day
    has_rep = ~np.isnat(report)
    rep_safe = np.where(has_rep, report, pub_day)
    dist = np.searchsorted(days, pub_day, side='right') - np.searchsorted(days, rep_safe, side='right')
    dist = np.where(has_rep, dist, -1)
    before_rep = np.searchsorted(days, rep_safe, side='left') - 1
    ib = np.where(dist == 1, np.minimum(before_rep, k), k)

    return ev.assign(
        public_day=pub_day,
        ib=ib.astype(np.int64),
        ir=ir.astype(np.int64),
        distance=dist.astype(np.int64),
        acc_utc=acc_utc,
        has_acc=known,
    )


def first_news_mask(ev: pd.DataFrame) -> np.ndarray:
    """Reading 4: every Item 2.02 filing of the company counts (amendments and dropped rows too)."""
    pub = pd.to_datetime(ev['public_day'])
    end_of_day = (ev['public_day'] + ONE_DAY).astype('datetime64[ns]') + np.timedelta64(5, 'h')
    moment = np.where(ev['has_acc'], ev['acc_utc'], end_of_day)
    frame = pd.DataFrame({'cik': ev['cik'], 'moment': moment, 'accession': ev['accession'], 'day': pub})
    frame = frame.sort_values(['cik', 'moment', 'accession'], kind='stable')
    gap = frame.groupby('cik')['day'].diff().dt.days
    return (~(gap <= QUIET_DAYS)).reindex(ev.index).to_numpy(bool)


def cross_check_old(dated: pd.DataFrame, old_path: str, days: np.ndarray) -> None:
    """Verify computed b and R against the older event table on shared accessions (never taking old sid)."""
    old = pd.read_parquet(old_path, columns=['accession', 'base_date', 'r_date'])
    dups = int(old['accession'].duplicated().sum())
    old = old.drop_duplicates('accession')
    m = dated[['accession', 'ib', 'ir', 'distance']].merge(old, on='accession', how='inner')
    valid_old = m['base_date'].notna() & m['r_date'].notna()
    m_in = m[(m['ib'] >= 0) & (m['ir'] < len(days)) & valid_old].copy()
    my_b = days[m_in['ib'].to_numpy()]
    my_r = days[m_in['ir'].to_numpy()]
    old_b = pd.to_datetime(m_in['base_date']).to_numpy().astype('datetime64[D]')
    old_r = pd.to_datetime(m_in['r_date']).to_numpy().astype('datetime64[D]')
    b_diff = int((my_b != old_b).sum())
    r_diff = int((my_r != old_r).sum())
    print(f'cross-check vs old table: old_dups_dropped={dups}, shared={len(m)}, compared={len(m_in)}, '
          f'b_diff={b_diff}, r_diff={r_diff}')
    if b_diff or r_diff:
        bad = m_in[(my_b != old_b) | (my_r != old_r)].head(10).copy()
        bad['my_b'] = days[bad['ib'].to_numpy()]
        bad['my_r'] = days[bad['ir'].to_numpy()]
        print(bad[['accession', 'distance', 'my_b', 'base_date', 'my_r', 'r_date']].to_string(index=False))


def load(panel: str, events_path: str, check_old: str | None = None):
    days, closes = nyse_calendar()
    c = duckdb.connect()
    c.execute("set threads=3; set memory_limit='3GB'")
    ev_all = c.execute(f"""
        select cik::bigint cik, accession, form, sid, symbol, category, exchange,
               acceptance, filing_date, report_date, items, coalesce(drop_reason, '') drop_reason
        from read_parquet('{events_path}')
        order by accession
    """).df()
    assert not ev_all['accession'].duplicated().any(), 'duplicate accession in events.parquet'
    dated = date_filings(ev_all, days, closes)
    if check_old:
        cross_check_old(dated, check_old, days)

    is_first = first_news_mask(dated)
    has_item_202 = dated['items'].fillna('').astype(str).str.contains('2.02', regex=False).to_numpy()
    keep = (
        dated['form'].eq('8-K').to_numpy()
        & (dated['public_day'] >= FIRST_ITEM_202)
        & has_item_202
        & dated['category'].eq('common').to_numpy()
        & dated['exchange'].fillna('').ne('').to_numpy()
        & dated['drop_reason'].eq('').to_numpy()
        & dated['sid'].notna().to_numpy()
        & is_first
        & (dated['distance'].to_numpy() >= 0)
        & (dated['distance'].to_numpy() <= 1)
    )
    ev = dated.loc[keep, ['cik', 'accession', 'sid', 'symbol', 'ib', 'ir', 'public_day']].copy()
    ev['sid'] = ev['sid'].astype(np.int64)
    c.register('ev', ev[['sid']])
    bar_glob = f'{panel}/bars_*.parquet'
    # Never read bars after the max reaction session in 2020-12-31
    c.execute(f"""create table p as select sid::bigint sid, d::date d, close_ok c, coalesce(dv, 0.0) dv, adj
        from read_parquet('{bar_glob}')
        where d::date <= date '2020-12-31' and (sid in (select sid from ev) or symbol='SPY')""")
    spy = c.execute(f"select distinct sid::bigint from read_parquet('{panel}/bars_2010.parquet') "
                    "where symbol='SPY'").fetchall()
    assert len(spy) == 1
    bar_days = np.sort(c.execute('select distinct d from p').df()['d'].to_numpy().astype('datetime64[D]'))
    px = c.execute('select * from p order by sid, d').df()
    # Map ib, ir onto bar_days index space (only sessions <= 2020-12-31)
    ev = ev[(ev['ib'] >= 0) & (ev['ir'] < len(days))].copy()
    ev['b'] = days[ev['ib'].to_numpy()]
    ev['r'] = days[ev['ir'].to_numpy()]
    ev = ev[(ev['r'] <= bar_days[-1]) & (ev['b'] >= bar_days[0])].copy()
    ev['ib'] = np.searchsorted(bar_days, ev['b'].to_numpy())
    ev['ir'] = np.searchsorted(bar_days, ev['r'].to_numpy())
    return ev, px, bar_days, int(spy[0][0])


def build(ev: pd.DataFrame, px: pd.DataFrame, days: np.ndarray, spy: int) -> pd.DataFrame:
    day = np.searchsorted(days, px['d'].to_numpy().astype('datetime64[D]'))
    out = []
    ev = ev[(ev['ir'] < len(days)) & (ev['ib'] >= 59)]
    groups = {s: (day[i], px['c'].to_numpy()[i], px['dv'].to_numpy()[i], px['adj'].to_numpy()[i])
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
            # D1: a session counts as traded only with dv > 0
            ok = close[x.ib] >= MIN_PRICE and np.median(w) >= MIN_VOLUME and (w > 0).sum() >= MIN_DAYS
            if ok and close[x.ir] > 0:
                ear = close[x.ir] * adj[x.ir] / (close[x.ib] * adj[x.ib]) - m[x.ir] / m[x.ib]
                out.append((x.cik, x.accession, x.symbol, s, x.b, x.r, ear))
    return pd.DataFrame(out, columns=['cik', 'accession', 'symbol', 'sid', 'b', 'r', 'ear'])


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('panel')
    p.add_argument('events')
    p.add_argument('out')
    p.add_argument('--check-old', default=None)
    args = p.parse_args()
    d = build(*load(args.panel, args.events, args.check_old))
    d['q'] = pd.PeriodIndex(d['r'], freq='Q')
    cut = d.groupby('q')['ear'].quantile(SHARE)
    n = d.groupby('q').size()
    d['cut'] = (d['q'] - 1).map(cut)
    keep = d[(d['ear'] > d['cut']) & (d['ear'] > 0)]
    keep[['cik', 'accession', 'symbol', 'sid', 'b', 'r']].to_csv(args.out, index=False)
    print('eligible events', len(d), 'to read', len(keep), 'companies', keep['cik'].nunique())
    print('eligible events a quarter', n.describe().round(0).to_dict())
    print(d.groupby(pd.DatetimeIndex(d['r']).year).size().to_dict())


if __name__ == '__main__':
    main()
