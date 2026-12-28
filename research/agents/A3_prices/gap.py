"""Survivorship gap by year. Reference = free Sharadar master (common stocks, NYSE/AMEX/Nasdaq, on a price window).
'dying' = live in mid June and last price date within the next 12 months. Coverage is by symbol, so symbol differences count against the source.
usage: gap.py data_dir"""
import pathlib, sys
import pandas as pd
D = pathlib.Path(sys.argv[1])
m = pd.read_csv(D / 'vendor/shar_tickers_stocks.csv', dtype=str, keep_default_na=False); m = m[m.category.str.contains('Common Stock') & m.exchange.isin(['NYSE', 'NASDAQ', 'NYSEMKT'])].copy()
for c in ('firstpricedate', 'lastpricedate'): m[c] = pd.to_datetime(m[c])
m['base'] = m.ticker.str.replace(r'\d+$', '', regex=True); m['q'] = m.base.str.match(r'^[A-Z]{4}Q$')
t = pd.read_csv(D / 'misc/tiingo_supported.zip', dtype=str, keep_default_na=False); t = t[(t.startDate != '')]
W = pd.read_csv(D / 'misc/wiki_dates.csv'); hi = 'ZZZZZZ'
nq = lambda s: s if len(s) != 5 else s[:4] + '.' + s[4]
rows = []
for y in range(2004, 2021):
    d = pd.Timestamp(y, 6, 15); a = m[(m.firstpricedate <= d) & (m.lastpricedate >= d)]; dy = a[(a.lastpricedate <= d + pd.DateOffset(years=1)) & (a.lastpricedate < '2021-01-01')]
    h = set(pd.read_csv(D / f'hf_ticks/tick_{y}-06.csv', keep_default_na=False).ticker); inh = lambda s: s.map(lambda x: x in h or nq(x) in h or x.replace('-', '.') in h)
    tl = set(t[(t.startDate <= str(d.date())) & (t.endDate >= str(d.date()))].ticker); inw = set(W[(W['first'] <= str(d.date())) & (W['last'] >= str(d.date()))].ticker)
    aw, dw = a[a.base <= hi], dy[dy.base <= hi]
    rows.append((y, len(a), round(100 * inh(a.base).mean(), 1), round(100 * a.base.isin(tl).mean(), 1), round(100 * aw.base.isin(inw).mean(), 1), len(dy), round(100 * inh(dy.base).mean(), 1), round(100 * dy.base.isin(tl).mean(), 1), round(100 * dw.base.isin(inw).mean(), 1), int(a.q.sum())))
print(pd.DataFrame(rows, columns=['June', 'live', 'HF%', 'Tiingo%', 'WIKI%', 'dying in 12m', 'HF dying%', 'Tiingo dying%', 'WIKI dying%', 'bankrupt Q symbols live']).to_string(index=False))
