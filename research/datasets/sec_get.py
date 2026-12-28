"""Polite downloads from sec.gov: one request at a time, well under the 10 per second limit.

The contact detail that the SEC asks for is read from the user-level environment variable SEC_CONTACT,
which the user sets. It is never printed, logged or stored by this file.

usage: python sec_get.py wait                 (returns once the variable exists)
       python sec_get.py bulk <out_dir>       (submissions.zip, companyfacts.zip, ticker files)
"""
import os
import pathlib
import sys
import time

import requests

GAP = 0.15  # seconds between requests
BULK = {
    'submissions.zip': 'https://www.sec.gov/Archives/edgar/daily-index/bulkdata/submissions.zip',
    'companyfacts.zip': 'https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip',
    'company_tickers_exchange.json': 'https://www.sec.gov/files/company_tickers_exchange.json',
}


def contact():
    v = os.environ.get('SEC_CONTACT')
    if not v and os.name == 'nt':  # a variable set after this shell started is only in the registry
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as k:
                v = winreg.QueryValueEx(k, 'SEC_CONTACT')[0]
        except OSError:
            v = None
    return v if v and '@' in v else None


def session():
    c = contact()
    if not c:
        raise SystemExit('SEC_CONTACT is not set; the user has to set it')
    s = requests.Session()
    s.headers['User-Agent'] = f'individual academic research {c}'
    return s


def get(s, url, tries=4, **kw):
    for k in range(tries):
        time.sleep(GAP)
        try:
            r = s.get(url, timeout=60, **kw)
        except requests.RequestException as e:
            print('retry', type(e).__name__, flush=True)
            time.sleep(5 * (k + 1))
            continue
        if r.status_code in (403, 429):  # over the limit or refused: slow down, never disguise
            print(r.status_code, 'pause', flush=True)
            time.sleep(60 * (k + 1))
            continue
        return r
    raise RuntimeError('gave up on ' + url)


def bulk(out):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    s = session()
    for name, url in BULK.items():
        f = out / name
        if f.exists():
            continue
        r = get(s, url, stream=True)
        if r.status_code != 200:
            print(name, 'status', r.status_code, flush=True)
            continue
        part = f.with_suffix('.part')
        n = 0
        with open(part, 'wb') as h:
            for b in r.iter_content(1 << 20):
                h.write(b)
                n += len(b)
        want = int(r.headers.get('content-length') or n)  # size on the wire; not comparable when gzipped
        if n != want and not r.headers.get('content-encoding'):
            raise RuntimeError(f'{name}: {n} of {want} bytes')
        part.rename(f)
        print(name, n, r.headers.get('last-modified'), flush=True)


if __name__ == '__main__':
    if sys.argv[1] == 'wait':
        while not contact():
            time.sleep(10)
        print('contact is set')
    else:
        bulk(sys.argv[2])
