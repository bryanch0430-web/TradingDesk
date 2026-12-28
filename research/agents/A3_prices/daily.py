"""Turn one month of remote 1-minute bars into daily bars (streams row groups, keeps nothing of the raw file).
Regular session = bars stamped 09:30 to 15:59 New York; the 16:00 bar is kept apart because closing-auction prints land there.
usage: daily.py out_dir YYYY-MM [row groups, comma separated; default all]"""
import pathlib, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import numpy as np, pandas as pd
import remote as R
BAN = {'QQQ', 'QQQQ', 'TQQQ', 'SQQQ', 'QLD', 'QID', 'PSQ', 'QQQM', 'ONEQ', 'NDX', 'QQQE', 'QQEW', 'QTEC', 'QQXT', 'QQQX'}
COLS = ['timestamp', 'open', 'high', 'low', 'close', 'volume', 'ticker']

def build(ym, only=None, groups=None):
    f = R.month(ym); parts = []
    off = {}  # UTC offset by UTC date
    for i in (groups or range(f.num_row_groups)):
        t = f.read_row_group(i, columns=COLS, use_threads=False)
        d = t.to_pandas()
        d = d[~d.ticker.isin(BAN)]  # protocol rule 4: no Nasdaq-100 product is ever aggregated
        if only is not None: d = d[d.ticker.isin(only)]
        if d.empty: continue
        ts = d.timestamp.dt.tz_convert('UTC').dt.tz_localize(None).astype('datetime64[s]')
        day = ts.values.astype('datetime64[D]')
        for u in np.unique(day):
            if u not in off:
                off[u] = pd.Timestamp(u, tz='UTC').replace(hour=17).tz_convert('America/New_York').utcoffset()
        o = pd.Series(day).map({k: np.timedelta64(int(v.total_seconds()), 's') for k, v in off.items()}).values
        loc = ts.values + o
        d['date'] = loc.astype('datetime64[D]'); mins = (loc - d['date'].values).astype('timedelta64[m]').astype(int)
        d['m'] = mins
        d['sess'] = np.select([(mins >= 570) & (mins < 960), mins == 960, mins < 570], ['R', 'C', 'P'], 'A')
        d = d.sort_values(['ticker', 'date', 'sess', 'm'], kind='stable')
        g = d.groupby(['ticker', 'date', 'sess'], observed=True, sort=False)
        parts.append(g.agg(m0=('m', 'first'), open=('open', 'first'), high=('high', 'max'), low=('low', 'min'), m1=('m', 'last'), close=('close', 'last'), vol=('volume', 'sum'), n=('m', 'size')).reset_index())
    p = pd.concat(parts, ignore_index=True)
    k = ['ticker', 'date', 'sess']
    a = p.sort_values(k + ['m0'], kind='stable').groupby(k, sort=False).agg(m0=('m0', 'first'), open=('open', 'first'), high=('high', 'max'), low=('low', 'min'), vol=('vol', 'sum'), n=('n', 'sum'))
    b = p.sort_values(k + ['m1'], kind='stable').groupby(k, sort=False).agg(m1=('m1', 'last'), close=('close', 'last'))
    return a.join(b).reset_index()

if __name__ == '__main__':
    out = pathlib.Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
    t = time.time(); d = build(sys.argv[2], None, [int(x) for x in sys.argv[3].split(',')] if len(sys.argv) > 3 else None)
    assert d.date.max() < pd.Timestamp('2021-01-01')
    d.to_parquet(out / f'daily_{sys.argv[2]}.parquet')
    print(sys.argv[2], len(d), d.ticker.nunique(), d.date.nunique(), 'sec', round(time.time() - t), R.COUNT)
