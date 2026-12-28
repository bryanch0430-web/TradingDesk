"""How well do point-in-time directory symbols join the free Sharadar master (permaticker, CIK)? Symbol plus date window, then a name check."""
import re, sys, pathlib
import pandas as pd
sys.argv = [sys.argv[0], sys.argv[1]]; sys.path.insert(0, str(pathlib.Path(__file__).parent))
import contextlib, io
with contextlib.redirect_stdout(io.StringIO()): import coverage as K
m = pd.read_csv(K.D / 'vendor/shar_tickers_stocks.csv', dtype=str, keep_default_na=False)
for c in ('firstpricedate', 'lastpricedate'): m[c] = pd.to_datetime(m[c])
m['base'] = m.ticker.str.replace(r'\d+$', '', regex=True).str.replace('.', '', regex=False).str.replace('-', '', regex=False)
w = lambda s: set(re.sub(r'[^A-Z ]', ' ', s.upper()).split()[:1])
for ym, q, n in K.SNAP:
    t = pd.Timestamp(ym + '-15'); o = pd.concat([K.common(K.read(x, s)) for x, s in ((q, 'Q'), (n, 'N')) if x])
    o['base'] = o.sym.str.replace('.', '', regex=False); live = m[(m.firstpricedate <= t) & (m.lastpricedate >= t)]
    j = o.merge(live, on='base', how='left', suffixes=('', '_s')); j = j.drop_duplicates('sym')
    ok = j.name_s.notna(); same = [bool(w(a) & w(b)) if isinstance(b, str) else False for a, b in zip(j.name, j.name_s)]
    print(ym, 'directory commons', len(j), 'symbol+date match', round(100 * ok.mean(), 1), '% ; first word of name also agrees', round(100 * sum(same) / len(j), 1), '%')
