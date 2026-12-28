"""Which replacement tickers does stocks.build need that the development folder does not have?"""
from common import *
import json, csv, stocks
R = ROOT / 'data/research/sp'; have = {f.stem for f in (R / 'raw').glob('*.json')}; asked = set((R / 'tickers.txt').read_text().split()); miss = json.loads((R / 'missing.json').read_text())
tg = {b: a for a, b in stocks.MAN.items()}
print('replacement tickers in stocks.MAN:', len(set(stocks.MAN.values())), '| never requested by the development download:', sorted(b for b in tg if b not in asked), '| requested but missing:', {b: miss[b] for b in tg if b in miss})
rows = [r for r in list(csv.reader(open(R / 'intervals.csv', encoding='utf-8')))[1:] if not r[3] or r[3] >= '2000-01-01']; allt = {r[0] for r in rows}
print('tickers in the membership file since 2000:', len(allt), '| not requested:', len(allt - asked - {b for b in have}), sorted(allt - asked)[:60])
cur = {r[0] for r in rows if r[2] <= '2020-12-31' and (not r[3] or r[3] > '2020-12-31')}; print('members on 2020-12-31:', len(cur), 'without a file:', sorted(cur - have))
