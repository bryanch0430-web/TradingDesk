"""1) trading days present in the HF set (one row group per month, two months a year) against the NYSE calendar.
2) last trade date in the HF sample against the free master's last price date. 3) completeness of the master against the 2007-06 Nasdaq directory."""
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import numpy as np, pandas as pd, exchange_calendars as xc
import remote as R
D = pathlib.Path(sys.argv[1]); cal = xc.get_calendar('XNYS', start='2003-12-01', end='2021-01-10')
bad = []
for y in range(2004, 2021):
    for m in (3, 10):
        f = R.month(f'{y}-{m:02d}'); t = f.read_row_group(0, columns=['timestamp'], use_threads=False).to_pandas().timestamp
        d = pd.DatetimeIndex(np.unique(t.dt.tz_convert(None).values.astype('datetime64[D]'))); d = d[d.dayofweek < 5]
        s = cal.sessions_in_range(f'{y}-{m:02d}-01', (pd.Timestamp(y, m, 1) + pd.offsets.MonthEnd(0)).strftime('%Y-%m-%d'))
        miss, extra = s.difference(d), d.difference(s)
        if len(miss) or len(extra): bad.append((y, m, [str(x.date()) for x in miss], [str(x.date()) for x in extra]))
print('34 months checked; months with missing or extra weekdays:', bad, R.COUNT)
mm = pd.read_csv(D / 'vendor/shar_tickers_stocks.csv', dtype=str, keep_default_na=False)
for c in ('firstpricedate', 'lastpricedate'): mm[c] = pd.to_datetime(mm[c])
mm['base'] = mm.ticker.str.replace(r'\d+$', '', regex=True)
for ym in ('2005-03', '2008-09', '2014-06', '2019-03'):
    h = pd.read_parquet(D / f'hf_daily/part_{ym}.parquet'); h = h[h.sess == 'R'].groupby('ticker').date.max(); end = h.max()
    e = mm[(mm.lastpricedate.dt.strftime('%Y-%m') == ym) & (mm.lastpricedate < end) & mm.category.str.contains('Common') & mm.base.isin(h.index)]
    df = [(h[b] - l).days for b, l in zip(e.base, e.lastpricedate)]
    print(ym, 'stocks the master says ended inside the month and that are in the sample:', len(e), 'same last day', sum(x == 0 for x in df), 'days difference', dict(pd.Series(df).value_counts()))
