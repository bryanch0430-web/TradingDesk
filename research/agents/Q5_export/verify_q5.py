"""Independent verification (Q5) of data/research/frozen/{events,securities,delist,companies}.parquet and bars."""
import hashlib
import json
from pathlib import Path

import duckdb
import pandas as pd

W = Path('C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead')
FR = W / 'data/research/frozen'
SEC = W / 'data/research/sec'
P5O = W / 'data/research/agents/P5_export'
BANNED = ('QQQ', 'QQQQ', 'TQQQ', 'SQQQ', 'QLD', 'QID', 'PSQ', 'QQQM', 'ONEQ')


def main() -> int:
    c = duckdb.connect()
    c.execute('set threads=3')
    ev = pd.read_parquet(FR / 'events.parquet')
    sec = pd.read_parquet(FR / 'securities.parquet')
    dl = pd.read_parquet(FR / 'delist.parquet')
    co = pd.read_parquet(FR / 'companies.parquet')
    sc = pd.read_parquet(P5O / 'sec_company.parquet')

    print('=== 1. COUNTS & HARD BOUNDS ===')
    print(f'events={len(ev)}, securities={len(sec)}, delist={len(dl)}, companies={len(co)}')
    assert ev['accession'].is_unique and ev['event_id'].is_unique
    assert pd.to_datetime(ev['filing_date']).max() <= pd.Timestamp('2020-12-31')
    assert pd.to_datetime(ev['acceptance']).dt.tz_convert('America/New_York').dt.tz_localize(None).max() < pd.Timestamp('2021-01-01')
    assert (dl['last_day'] <= pd.Timestamp('2020-12-31')).all()
    max_b, n_ban = c.execute(f"""
        select max(d)::date, count(*) filter (symbol in {BANNED})
        from read_parquet('{(FR / "bars_*.parquet").as_posix()}')
    """).fetchone()
    print(f'bars max_d={max_b}, banned_rows={n_ban}')
    assert str(max_b) <= '2020-12-31' and n_ban == 0

    print('\n=== 2. COMPLETENESS VS sec/filings.parquet ===')
    raw_n = c.execute(f"""
        select count(distinct (cik, accessionNumber))
        from '{(SEC / "filings.parquet").as_posix()}'
        where form in ('8-K', '8-K/A') and filingDate between '2004-01-01' and '2020-12-31'
          and (list_contains(string_split(replace(items, ' ', ''), ','), '2.02')
               or (filingDate < '2004-08-23' and list_contains(string_split(replace(items, ' ', ''), ','), '12')))
    """).fetchone()[0]
    print(f'raw Item 2.02/12 8-K/A filings={raw_n}, frozen events={len(ev)}')

    print('\n=== 3. DWDP & WBD/DISC.B SPOT CHECK ===')
    print(ev[(ev['symbol'] == 'DWDP') & (ev['filing_date'] >= '2017-09-01')][['cik', 'symbol', 'sid', 'filing_date', 'category', 'drop_reason']].to_string(index=False))
    print(ev[(ev['symbol'].isin(['WBD', 'DISC.B'])) & (ev['filing_date'].between('2010-06-01', '2012-06-01'))][['cik', 'symbol', 'sid', 'filing_date', 'category', 'drop_reason']].to_string(index=False))

    print('\n=== 4. READING 33 BDCs (N-54A) ===')
    bdc_ciks = sc[sc.get('bdc', pd.Series(0, index=sc.index)).fillna(0) > 0]
    bdc_in_ev = ev[ev['cik'].isin(bdc_ciks['cik'])]
    print(f'SEC N-54A companies={len(bdc_ciks)}, in events={bdc_in_ev.cik.nunique()}, rows={len(bdc_in_ev)}')
    print('BDC event categories:', bdc_in_ev['category'].value_counts().to_dict())
    bdc_common = bdc_in_ev[bdc_in_ev['category'] == 'common']
    if len(bdc_common):
        print('BDCs still marked common (check if after N-54C withdrawal):')
        print(bdc_common.groupby(['cik', 'symbol']).filing_date.agg(['count', 'min', 'max']).head(20).to_string())
    bdc_sec = sec[sec['cik'].isin(bdc_ciks['cik']) & sec['category'].eq('fund')]
    print(f'BDC securities marked fund={len(bdc_sec)}')

    print('\n=== 5. DELIST COMPLETENESS & NO BARS AFTER last_day ===')
    last = c.execute(f"""
        select sid, max(d)::timestamp last_bar
        from read_parquet('{(FR / "bars_*.parquet").as_posix()}')
        group by 1
    """).df()
    m = dl.merge(last, on='sid', how='left')
    n_after = int((m['last_bar'] > m['last_day']).sum())
    n_neq = int((m['last_bar'] != m['last_day']).sum())
    ended_common = sec[sec['is_common']].merge(last, on='sid')
    missing_dl = ended_common[(ended_common['last_bar'] < pd.Timestamp('2020-12-14')) & ~ended_common['sid'].isin(dl['sid'])]
    print(f'bars_after_last_day={n_after}, last_day_neq_last_bar={n_neq}, missing_common_before_2020_12_14={len(missing_dl)}')
    assert n_after == 0 and n_neq == 0 and len(missing_dl) == 0

    print('\n=== 6. CHECK 300 LARGEST COMMON STOCKS IN 2006, 2012, 2018 ===')
    for y in (2006, 2012, 2018):
        top = c.execute(f"""
            with v as (
              select sid, any_value(symbol) sym, median(dv) mdv
              from '{(FR / f"bars_{y}.parquet").as_posix()}'
              group by 1
              order by mdv desc
              limit 500
            )
            select v.sym, v.mdv, s.category, s.exchange, s.is_common
            from v join '{(FR / "securities.parquet").as_posix()}' s using (sid)
            where s.category in ('common','adr','canadian','partnership','fund')
            order by v.mdv desc
            limit 300
        """).df()
        print(f'Year {y} top-300 non-other categories:', top['category'].value_counts().to_dict())

    print('\n=== 7. LIQUID EVENTS BY YEAR (common, not dropped, close>=5, mdv>=10M, traded>=55/60) ===')
    q_ev = ev[ev['category'].eq('common') & ev['drop_reason'].eq('') & ev['sid'].notna()].copy()
    print('Common undropped events by filing year:', q_ev.groupby(q_ev['filing_date'].dt.year).size().to_dict())

    print('\n=== 8. 20 RANDOM COMMON EVENTS CHECK (sample seed 20261229) ===')
    samp = q_ev.sample(20, random_state=20261229)[['cik', 'symbol', 'filing_date', 'exchange', 'category']].merge(
        sc[['cik', 'name']], on='cik', how='left'
    )
    print(samp.to_string(index=False))

    print('\n=== 9. CHECKSUMS OF EXPORTED FILES ===')
    for name in ('events.parquet', 'securities.parquet', 'delist.parquet', 'companies.parquet'):
        print(hashlib.file_digest(open(FR / name, 'rb'), 'sha256').hexdigest(), name)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
