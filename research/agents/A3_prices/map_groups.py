"""Which row groups of a month hold the wanted tickers. usage: map_groups.py YYYY-MM T1,T2"""
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import pyarrow.compute as pc
import remote as R
f = R.month(sys.argv[1]); want = set(sys.argv[2].split(','))
for i in range(f.num_row_groups):
    u = set(pc.unique(f.read_row_group(i, columns=['ticker'], use_threads=False)['ticker']).to_pylist())
    print(i, len(u), sorted(u & want))
