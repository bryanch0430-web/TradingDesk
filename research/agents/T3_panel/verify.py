"""Independent verification (T3) of repaired data/research/panel2 against T2's repairs.csv and Readings 36-37."""
import hashlib
from pathlib import Path

import duckdb
import pandas as pd

W = Path('C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead')
P2 = W / 'data/research/panel2'
REP = W / 'data/research/agents/T2_panel/repairs.csv'
BANNED = ('QQQ', 'QQQQ', 'TQQQ', 'SQQQ', 'QLD', 'QID', 'PSQ', 'QQQM', 'ONEQ')


def main() -> int:
    c = duckdb.connect()
    c.execute('set threads=3')
    rep = pd.read_csv(REP)
    rep['d_ts'] = pd.to_datetime(rep['d'])

    print('=== 1. CERTAIN OPEN/CLOSE REPAIRS (A, B, D, E) ===')
    abde = rep[(rep['status'] == 'certain') & (rep['kind'].str.match(r'^[ABDE] '))]
    c.register('abde', abde[['kind', 'symbol', 'sid', 'd', 'd_ts', 'column', 'now', 'should_be']])
    res = c.execute(f"""
        select r.kind, r.symbol, r.d, r.column, r.now, r.should_be, b.open_ok, b.close_ok
        from abde r
        left join read_parquet('{(P2 / "bars_*.parquet").as_posix()}') b
          on b.sid = r.sid and b.d::date = r.d_ts::date
        order by r.kind, r.symbol, r.d
    """).df()
    print(res.to_string(index=False))

    print('\n=== 2. CERTAIN SPLIT REPAIRS (F, G) ===')
    fg = rep[(rep['status'] == 'certain') & (rep['kind'].str.match(r'^[FG] '))]
    c.register('fg', fg[['kind', 'symbol', 'sid', 'd', 'd_ts', 'now', 'should_be']])
    sres = c.execute(f"""
        select r.kind, r.symbol, r.d, r.now, r.should_be, s.factor, s.action
        from fg r
        left join read_parquet('{(P2 / "splits.parquet").as_posix()}') s
          on s.sid = r.sid and s.d::date = r.d_ts::date
        order by r.kind, r.symbol, r.d
    """).df()
    print(sres.to_string(index=False))

    print('\n=== 3. DWDP cik_periods (sid 1976) ===')
    dwdp = c.execute(f"""
        select * from '{(P2 / "cik_periods.parquet").as_posix()}' where sid = 1976 order by from_d
    """).df()
    print(dwdp.to_string(index=False))

    print('\n=== 4. WBD / DISC.B cut (old sid 7348) ===')
    wbd = c.execute(f"""
        select distinct sid, symbol, min(d)::date first_d, max(d)::date last_d, count(*) n
        from read_parquet('{(P2 / "bars_*.parquet").as_posix()}')
        where sid = 7348 or (symbol = 'DISC.B' and d::date between date '2011-06-01' and date '2011-06-15')
        group by 1, 2 order by 1, 3
    """).df()
    print(wbd.to_string(index=False))
    disc_sid = c.execute(f"""
        select distinct sid from '{(P2 / "bars_2011.parquet").as_posix()}'
        where symbol = 'DISC.B' and d::date = date '2011-06-08'
    """).fetchall()
    if disc_sid:
        print('DISC.B new sid cik_periods:')
        print(c.execute(f"""
            select * from '{(P2 / "cik_periods.parquet").as_posix()}' where sid = {disc_sid[0][0]}
        """).df().to_string(index=False))

    print('\n=== 5. KIND K SURVIVOR-ONLY SPIN-OFFS ADDED AS VALUE DAYS (MUST BE 0) ===')
    kdf = rep[rep['kind'].str.startswith('K ')]
    c.register('kdf', kdf[['symbol', 'sid', 'd', 'd_ts']])
    k_hit = c.execute(f"""
        select count(*) from kdf k
        join read_parquet('{(P2 / "splits.parquet").as_posix()}') s
          on s.sid = k.sid and s.d::date = k.d_ts::date and s.action = 'value'
    """).fetchone()[0]
    print('k_hit =', k_hit)
    assert k_hit == 0, f'Expected 0 kind-K rows, got {k_hit}'

    print('\n=== 6. DATE BOUND & BANNED SYMBOLS ===')
    max_d, n_ban = c.execute(f"""
        select max(d)::date, count(*) filter (symbol in {BANNED})
        from read_parquet('{(P2 / "bars_*.parquet").as_posix()}')
    """).fetchone()
    print('max_d =', max_d, 'banned_rows =', n_ban)
    assert str(max_d) <= '2020-12-31' and n_ban == 0

    print('\n=== 7. DETERMINISTIC SORT OF changes.parquet & excluded.parquet ===')
    ch_bad = c.execute(f"""
        with x as (
            select sid, d, "column" col,
                   lag(sid) over () ps, lag(d) over () pd, lag("column") over () pc
            from '{(P2 / "changes.parquet").as_posix()}'
        )
        select count(*) from x
        where ps is not null and (sid < ps or (sid = ps and d < pd) or (sid = ps and d = pd and col < pc))
    """).fetchone()[0]
    ex_bad = c.execute(f"""
        with x as (
            select symbol, d, reason, dv,
                   lag(symbol) over () ps, lag(d) over () pd, lag(reason) over () pr, lag(dv) over () pv
            from '{(P2 / "excluded.parquet").as_posix()}'
        )
        select count(*) from x
        where ps is not null and (
            symbol < ps or (symbol = ps and d < pd)
            or (symbol = ps and d = pd and reason < pr)
            or (symbol = ps and d = pd and reason = pr and dv < pv)
        )
    """).fetchone()[0]
    print('changes out_of_order =', ch_bad, 'excluded out_of_order =', ex_bad)
    assert ch_bad == 0 and ex_bad == 0

    print('\n=== 8. VALUE DAYS (KIND J, READING 37) ===')
    c2 = c.cursor()
    jdf = rep[rep['kind'].str.startswith('J ')]
    c2.register('jdf', jdf[['symbol', 'sid', 'd', 'd_ts', 'now', 'should_be']])
    jres = c2.execute(f"""
        select j.symbol, j.d, j.now, j.should_be, s.factor, b.open_ok
        from jdf j
        left join read_parquet('{(P2 / "splits.parquet").as_posix()}') s
          on s.sid = j.sid and s.d::date = j.d_ts::date and s.action = 'value'
        left join read_parquet('{(P2 / "bars_*.parquet").as_posix()}') b
          on b.sid = j.sid and b.d::date = j.d_ts::date
        order by j.symbol, j.d
    """).df()
    print(jres.to_string(index=False))

    print('\n=== 9. MHS / AMG / VXF 2X MISPRINTS REPAIRED ===')
    print(c2.execute(f"""
        select symbol, d::date d, open_ok, close_ok
        from read_parquet('{(P2 / "bars_*.parquet").as_posix()}')
        where (symbol='MHS' and d::date=date '2004-02-12')
           or (symbol='AMG' and d::date=date '2007-01-25')
           or (symbol='VXF' and d::date=date '2008-09-19')
        order by symbol
    """).df().to_string(index=False))

    print('\n=== 10. CHECKSUMS OF panel2/bars_*.parquet ===')
    for name in ('bars_2004.parquet', 'bars_2010.parquet', 'bars_2014.parquet', 'bars_2020.parquet',
                 'splits.parquet', 'cik_periods.parquet', 'changes.parquet', 'excluded.parquet'):
        h = hashlib.file_digest(open(P2 / name, 'rb'), 'sha256').hexdigest()
        print(f'{h}  {name}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
