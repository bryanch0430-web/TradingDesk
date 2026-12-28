"""Minutes-bar count per ticker for each requested month (reads only the small ticker column).
usage: tickers_by_month.py out_dir YYYY-MM ..."""
import pathlib, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import pyarrow.compute as pc
import remote as R
out = pathlib.Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
for ym in sys.argv[2:]:
    p = out / f'tick_{ym}.csv'
    if p.exists(): continue
    t = time.time(); f = R.month(ym)
    tab = f.read(columns=['ticker'], use_threads=False)
    vc = pc.value_counts(tab['ticker'])
    d = sorted(((x['values'].as_py(), x['counts'].as_py()) for x in vc), key=lambda x: x[0])
    p.write_text('ticker,bars\n' + '\n'.join(f'{a},{b}' for a, b in d) + '\n')
    print(ym, 'rows', tab.num_rows, 'tickers', len(d), 'sec', round(time.time() - t, 1), R.COUNT, flush=True)
