"""Daily bars for every US symbol from a public 1-minute set, one month at a time. 2021 and later are refused.

Source: Hugging Face dataset mito0o852/OHLCV-1m (1-minute bars, unadjusted, symbol of the day, delisted names
included). The set states no licence and credits a vendor whose terms restrict redistribution; the user
chose to use it on 2026-12-28 knowing this. Nothing from it may be committed or passed on: only derived
statistics.

Each monthly file is downloaded, reduced to one row per symbol and day, and deleted.
  o, m0     first regular-session price and its minute (570 = 09:30 New York)
  v5, v30   volume-weighted price of the first 5 and 30 minutes, with their share volume in q5, q30
  hi, lo, lc, m1, n   regular-session high, low, last price, its minute, number of 1-minute bars
  c16, q16  first price at 16:00-16:15 and that bar's volume (usually the closing auction)
  vol, dv   shares and dollars traded from 09:30 to 16:15

usage: python hf_daily.py <out_dir> <first YYYY-MM> <last YYYY-MM>
"""
import os
import pathlib
import re
import sys
import time

import duckdb
import requests

URL = 'https://huggingface.co/datasets/mito0o852/OHLCV-1m/resolve/main/data/ohlcv_{}.parquet'
BAN = tuple(("QQQ QQQQ TQQQ SQQQ QLD QID PSQ QQQM ONEQ NDX QQQE QQEW QTEC QQXT QQQX QYLD "
             "QQQA QQQJ QQQN NUSI").split())
SQL = """
copy (
  with a as (
    select ticker, timezone('America/New_York', timestamp) t, open, high, low, close, volume v
    from read_parquet('{src}') where ticker not in {ban}
  ), b as (
    select ticker, t::date d, (hour(t) * 60 + minute(t))::int m, open, high, low, close, v from a
    where hour(t) between 9 and 16 and open > 0 and close > 0
  )
  select ticker, d,
    arg_min(open, m) filter (m between 570 and 959) o,
    min(m) filter (m between 570 and 959) m0,
    sum(close * v) filter (m between 570 and 574) / nullif(sum(v) filter (m between 570 and 574), 0) v5,
    sum(v) filter (m between 570 and 574) q5,
    sum(close * v) filter (m between 570 and 599) / nullif(sum(v) filter (m between 570 and 599), 0) v30,
    sum(v) filter (m between 570 and 599) q30,
    max(high) filter (m between 570 and 959) hi,
    min(low) filter (m between 570 and 959) lo,
    arg_max(close, m) filter (m between 570 and 959) lc,
    max(m) filter (m between 570 and 959) m1,
    count(*) filter (m between 570 and 959) n,
    arg_min(open, m) filter (m between 960 and 975) c16,
    arg_min(v, m) filter (m between 960 and 975) q16,
    sum(v) filter (m between 570 and 975) vol,
    sum(close * v) filter (m between 570 and 975) dv
  from b where d < date '2021-01-01'
  group by ticker, d having count(*) filter (m between 570 and 975) > 0
  order by ticker, d
) to '{dst}' (format parquet, compression zstd)
"""


def allowed(ym):
    return bool(re.fullmatch(r'(200\d|201\d|2020)-(0[1-9]|1[0-2])', ym))


def months(a, z):
    y, m = map(int, a.split('-'))
    while f'{y}-{m:02d}' <= z:
        yield f'{y}-{m:02d}'
        y, m = (y, m + 1) if m < 12 else (y + 1, 1)


def fetch(s, ym, f):
    """Download with resume: a stalled or dropped connection continues from the bytes already on disk."""
    total, stall = None, 0
    while stall < 12:
        have = f.stat().st_size if f.exists() else 0
        if total and have == total:
            return total
        try:
            rng = {"Range": f"bytes={have}-"}
            with s.get(URL.format(ym), stream=True, timeout=(15, 20), headers=rng) as r:
                if r.status_code == 429:
                    time.sleep(60)
                    stall += 1
                    continue
                if r.status_code == 416:
                    f.unlink()
                    continue
                r.raise_for_status()
                total = int(r.headers['content-range'].split('/')[1])
                with open(f, 'ab') as h:
                    for x in r.iter_content(1 << 20):
                        h.write(x)
        except requests.RequestException as e:
            print(ym, 'resume after', type(e).__name__, flush=True)
            time.sleep(3)
        stall = 0 if f.exists() and f.stat().st_size > have else stall + 1
    raise RuntimeError('could not download ' + ym)


def reduce(src, dst, threads=4):
    c = duckdb.connect()
    c.execute(f"set threads={threads}; set memory_limit='6GB'")
    c.execute(SQL.format(src=pathlib.Path(src).as_posix(), dst=pathlib.Path(dst).as_posix(), ban=BAN))
    f = pathlib.Path(dst).as_posix()
    q = "select count(*), count(distinct ticker), min(d), max(d) from read_parquet(?)"
    return c.execute(q, [f]).fetchone()


def main(out, a, z):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    s = requests.Session()
    s.headers['User-Agent'] = 'python-requests research'
    for ym in months(a, z):
        if not allowed(ym):
            raise SystemExit('closed holdout or bad month: ' + ym)
        # the process number keeps two runs from writing into one file (it happened on 2019-09)
        dst, raw = out / f'd_{ym}.parquet', out / f'raw_{ym}_{os.getpid()}.tmp'
        if dst.exists():
            continue
        t = time.time()
        n = fetch(s, ym, raw)
        t1 = time.time()
        tmp = dst.with_suffix(f'.part{os.getpid()}')
        info = reduce(raw, tmp)
        tmp.replace(dst)
        raw.unlink()
        t2 = time.time()
        print(ym, f'{n / 1e6:.0f} MB, download {t1 - t:.0f}s, reduce {t2 - t1:.0f}s', *info, flush=True)


if __name__ == '__main__':
    main(*sys.argv[1:4])
