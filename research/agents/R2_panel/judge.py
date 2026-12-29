"""The changed closes against the next session's close (used only to judge the rule, never in it). usage: python judge.py"""

import numpy as np
import pandas as pd

from common import OUT, connect

pd.set_option('display.width', 250, 'display.max_columns', 40, 'display.max_rows', 500)


def main() -> None:
    src = f"read_parquet('{(OUT / 'px_*.parquet').as_posix()}')"
    q = f"""with s as (select distinct sid from {src} where rc <> ''),
      a as (select sid, symbol, d, si, close0, close1, rc, pc, o, vw, vol, mdv, lead(close0) over w nx, lead(si) over w ni
        from {src} where sid in (select sid from s) window w as (partition by sid order by si)) select * from a where rc <> ''"""
    x = connect().execute(q).df()
    x['before'], x['after'] = np.log(x.close0 / x.nx).abs(), np.log(x.close1 / x.nx).abs()
    x['nearer'] = x.after < x.before - 0.01
    x['farther'] = x.after > x.before + 0.01
    x['size'] = np.where((x.mdv >= 1e6) & (x.pc >= 5), 'liquid', np.where(x.mdv >= 1e5, 'middle', 'small'))
    print('changed closes by rule', x.rc.value_counts().to_dict())
    y = x[(x.ni - x.si <= 5) & x.rc.ne('X')]
    print(y.groupby(['rc', 'size']).agg(n=('nearer', 'size'), nearer=('nearer', 'sum'), farther=('farther', 'sum')).to_string())
    k = y[y.farther & y['size'].ne('small')]
    print(k[['rc', 'symbol', 'd', 'pc', 'o', 'vw', 'close0', 'close1', 'nx', 'mdv']].to_string(index=False))
    x.to_parquet(OUT / 'judge.parquet')
    x[x.farther].sort_values('mdv', ascending=False).to_csv(OUT / 'closes_farther.csv', index=False)


if __name__ == '__main__':
    main()
