"""Is the free Sharadar master complete? Nasdaq directory common stocks matched by symbol or, failing that, by the first two words of the name
(any security in the master whose price window covers the date). The remainder is an upper bound on what is missing, because names also change."""
import contextlib, io, pathlib, re, sys
import pandas as pd
sys.argv = [sys.argv[0], sys.argv[1]]; sys.path.insert(0, str(pathlib.Path(__file__).parent))
with contextlib.redirect_stdout(io.StringIO()): import coverage as K
m = pd.read_csv(K.D / 'vendor/shar_tickers_stocks.csv', dtype=str, keep_default_na=False)
for c in ('firstpricedate', 'lastpricedate'): m[c] = pd.to_datetime(m[c])
m['base'] = m.ticker.str.replace(r'\d+$', '', regex=True).str.replace(r'[.\-]', '', regex=True)
stop = {'INC', 'CORP', 'THE', 'CO', 'LTD', 'COMPANY', 'CORPORATION', 'INCORPORATED', 'LIMITED', 'PLC', 'NEW', 'COM', 'HOLDINGS', 'GROUP', 'DE', 'COMMON', 'STOCK'}
key = lambda s: ' '.join([w for w in re.sub(r'[^A-Z0-9 ]', '', s.upper().replace('-', ' ').replace('&', ' ')).split() if w not in stop][:2])
for ym, q, n in K.SNAP:
    if q is None: continue
    t = pd.Timestamp(ym + '-15'); o = K.common(K.read(q, 'Q')).drop_duplicates('sym'); live = m[(m.firstpricedate <= t) & (m.lastpricedate >= t)]
    a = o.sym.isin(set(live.base)); b = o.name.map(lambda s: key(s.split(' - ')[0])).isin(set(live.name.map(key))); u = o[~(a | b)]
    print(ym, 'Nasdaq commons', len(o), 'symbol', round(100 * a.mean(), 1), 'symbol or name', round(100 * (a | b).mean(), 1), 'e.g. unmatched', list(u.name.str[:28])[:5])
