"""Facts about the development stock files that decide what the engine can and cannot model (bars up to 2020-12-31 only)."""
from common import *
import json, csv
t = {r[0] for r in list(csv.reader(open(ROOT / 'data/research/sp/intervals.csv', encoding='utf-8')))[1:]}
print('S&P 500 tickers that are also in the ETF spread tables (they would get the ETF spread):', sorted(t & (set(e.SP) | e.LEV)))
for s_ in ('AMZN', 'GOOGL', 'AAPL', 'BKNG', 'NVR', 'AZO', 'CMG'):
    f = ROOT / f'data/research/sp/raw/{s_}.json'
    if not f.exists(): print(s_, 'not in the folder yet'); continue
    r = json.loads(f.read_text())['chart']['result'][0]; q = r['indicators']['quote'][0]; d = lambda x: e.dt.datetime.fromtimestamp(x, e.dt.timezone.utc).date().isoformat(); assert d(r['timestamp'][-1]) < '2021-01-01'
    print(s_, 'last bar', d(r['timestamp'][-1]), 'close', round(q['close'][-1], 3), '| splits listed in the file:', [(d(x['date']), x['splitRatio']) for x in r['events'].get('splits', {}).values()][-2:])
