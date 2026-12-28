"""Print raw daily rows around a day. usage: python look.py SYMBOL YYYY-MM-DD [days before] [days after]"""

import sys

import pandas as pd

from q2 import connect, raw_files


def look(c, sym: str, day: str, before: int = 5, after: int = 3) -> pd.DataFrame:
    t = pd.Timestamp(day)
    a, z = t - pd.Timedelta(days=2 * before + 3), t + pd.Timedelta(days=2 * after + 3)
    f = [
        x
        for x in raw_files(range(max(a.year, 2004), min(z.year, 2020) + 1))
        if f'{a:%Y-%m}' <= x[-15:-8] <= f'{z:%Y-%m}'
    ]
    alt = [sym, sym + '.D', sym.replace('.', '')]
    q = f"""select ticker, d, o, m0, v5, v30, hi, lo, lc, c16, dv / vol vw, vol, n from read_parquet({f})
        where ticker in (select unnest(?)) and d between ? and ? order by d"""
    x = c.execute(q, [alt, a.date(), z.date()]).df()
    k = int((x.d < t).sum())
    num = x.select_dtypes('number').columns
    return x.assign(**{v: x[v].round(3) for v in num}).iloc[max(0, k - before) : k + after + 1]


if __name__ == '__main__':
    c = connect()
    for spec in sys.argv[1:]:
        s, d = spec.split('@')
        print(look(c, s, d).to_string())
