"""Bars with zero volume: engine.py line 24 keeps them and line 49 lets the simulator trade on them."""
from common import *
import json, collections
c = collections.Counter(); tot = collections.Counter(); flat = 0; n = 0
for lab, p in (('funds', e.RAW), ('stocks', ROOT / 'data/research/sp/raw')):
    c.clear(); tot = 0; flat = 0
    for f in p.glob('*.json'):
        if f.stem.startswith('_'): continue
        r = json.loads(f.read_text())['chart']['result'][0]; q = r['indicators']['quote'][0]
        for t, o, h, l, cl, v in zip(r['timestamp'], q['open'], q['high'], q['low'], q['close'], q['volume']):
            if None in (o, h, l, cl) or t < 946684800: continue
            tot += 1
            if not v: c[f.stem] += 1; flat += h == l
    print(lab, 'bars since 2000', tot, 'zero-volume', sum(c.values()), 'of which high==low', flat, 'top symbols', c.most_common(8))
