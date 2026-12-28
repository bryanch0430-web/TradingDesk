"""Development-only Yahoo daily bars. The 2021+ stock holdout is never written to disk.

Three guards, all at the loading level:
1. the request ends at 2021-01-01 00:00 UTC;
2. any bar or event stamped on or after that moment is dropped, and counted;
3. Yahoo's `meta` block (live price, 52-week range) and `adjclose` (scaled by later dividends) are removed.

usage: python fetch_dev.py <out_dir> <tickers.txt>
"""
import json
import pathlib
import sys
import time

import requests

CUT = 1609459200  # 2021-01-01T00:00:00Z
BAN = {'QQQ', 'TQQQ', 'SQQQ', 'QLD', 'QID', 'PSQ', 'QQQM', 'ONEQ', 'NDX', '^NDX', '^IXIC',
       'QQQE', 'QQEW', 'QTEC'}
BARS = ('open', 'high', 'low', 'close', 'volume')
KEEP_META = ('symbol', 'currency', 'exchangeName', 'instrumentType', 'gmtoffset')


def strip(payload):
    """Return (clean payload, number of dropped bars)."""
    r = payload['chart']['result'][0]
    ts = r['timestamp']
    keep = [i for i, t in enumerate(ts) if t < CUT]
    q = r['indicators']['quote'][0]
    out = {
        'meta': {k: r['meta'].get(k) for k in KEEP_META},
        'timestamp': [ts[i] for i in keep],
        'indicators': {'quote': [{k: [q[k][i] for i in keep] for k in BARS}]},
        'events': {},
    }
    for kind, ev in (r.get('events') or {}).items():
        out['events'][kind] = {k: v for k, v in ev.items() if v['date'] < CUT}
    return {'chart': {'result': [out], 'error': None}}, len(ts) - len(keep)


def main(out, tickers):
    out = pathlib.Path(out)
    (out / 'raw').mkdir(parents=True, exist_ok=True)
    missf = out / 'missing.json'
    miss = json.loads(missf.read_text()) if missf.exists() else {}
    names = [x.strip() for x in pathlib.Path(tickers).read_text().split() if x.strip()]
    print('tickers', len(names), flush=True)
    dropped = 0
    web = requests.Session()  # one connection, one request at a time
    web.headers['User-Agent'] = 'Mozilla/5.0'
    for n, s in enumerate(names):
        assert s not in BAN, s
        f = out / 'raw' / f"{s.replace('^', '_')}.json"
        if f.exists() or s in miss:
            continue
        y = s.replace('.', '-').replace('^', '%5E')
        u = (f'https://query1.finance.yahoo.com/v8/finance/chart/{y}'
             f'?period1=0&period2={CUT}&interval=1d&events=div%2Csplit')
        for k in range(5):
            try:
                a = web.get(u, timeout=30)
                if a.status_code == 429:
                    print('429', s, flush=True)
                    time.sleep(60 * (k + 1))
                    continue
                if a.status_code != 200:
                    miss[s] = a.status_code
                    break
                p, d = strip(a.json())
                dropped += d
                if not p['chart']['result'][0]['timestamp']:
                    miss[s] = 'no bars before 2021'
                else:
                    f.write_text(json.dumps(p))
                break
            except (KeyError, TypeError):
                miss[s] = 'empty'
                break
            except requests.RequestException as e:
                print(s, repr(e), flush=True)
                time.sleep(5)
        missf.write_text(json.dumps(miss))
        if n % 100 == 0:
            print(n, s, 'missing', len(miss), 'dropped bars', dropped, flush=True)
        time.sleep(.4)
    print('done', len(list((out / 'raw').glob('*.json'))), 'missing', len(miss), 'dropped bars', dropped)


if __name__ == '__main__':
    main(*sys.argv[1:3])
