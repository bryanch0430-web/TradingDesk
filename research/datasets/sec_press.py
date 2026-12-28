"""Fetch the earnings press releases (exhibit 99 parts) of a list of 8-K filings, one request each.

The full submission text is streamed and cut after MAXB bytes: exhibit 99 comes right after the cover document,
pictures come last. Each filing becomes one gzip file with the cover document and all exhibit 99 parts.

usage: python sec_press.py <list.csv with cik,accession> <out_dir> [threads, at most 4]
"""
import csv
import gzip
import pathlib
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from sec_get import session

MAXB = 3_000_000
RATE = 8.0  # requests per second over all threads; the SEC allows 10
_lock, _next = threading.Lock(), [0.0]
DOC = re.compile(rb'<DOCUMENT>(.*?)(?:</DOCUMENT>|\Z)', re.S)


def turn():
    with _lock:
        now = time.monotonic()
        t = max(now, _next[0])
        _next[0] = t + 1 / RATE
    time.sleep(max(0, t - now))


def keep(raw):
    out = [raw[:raw.find(b'<DOCUMENT>')]]
    for m in DOC.finditer(raw):
        d = m.group(1)
        typ = re.search(rb'<TYPE>([^\s<]+)', d)
        typ = typ.group(1).upper() if typ else b''
        if typ.startswith((b'8-K', b'EX-99')):
            out.append(b'<DOCUMENT>' + d + b'</DOCUMENT>\n')
    return b''.join(out)


def one(s, cik, acc, out):
    f = out / f'{acc}.gz'
    if f.exists():
        return 'have'
    url = f'https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc}.txt'
    for k in range(5):
        turn()
        try:
            with s.get(url, stream=True, timeout=(15, 30)) as r:
                if r.status_code in (403, 429, 503):
                    time.sleep(60 * (k + 1))
                    continue
                if r.status_code != 200:
                    return str(r.status_code)
                b = bytearray()
                for x in r.iter_content(1 << 16):
                    b += x
                    if len(b) > MAXB:
                        break
            f.write_bytes(gzip.compress(keep(bytes(b)), 6))
            return 'ok'
        except requests.RequestException:
            time.sleep(3 * (k + 1))
    return 'failed'


def main(lst, out, threads=4):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader(open(lst)))
    s = session()
    n, t, bad = {}, time.time(), []
    with ThreadPoolExecutor(min(4, int(threads))) as ex:
        for i, (r, v) in enumerate(zip(rows, ex.map(lambda r: one(s, r['cik'], r['accession'], out), rows),
                                       strict=True)):
            n[v] = n.get(v, 0) + 1
            if v not in ('ok', 'have'):
                bad.append((r['accession'], v))
            if i % 500 == 0:
                print(i, n, f'{time.time() - t:.0f}s', flush=True)
    print('done', n, f'{time.time() - t:.0f}s', bad[:20])


if __name__ == '__main__':
    main(*sys.argv[1:])
