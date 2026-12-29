"""Reading helper: chain rows and bars of a few symbols. usage: python look.py SYM[,SYM] [from] [to]"""

import sys

import pandas as pd

from common import NEW, OLD, base, connect

pd.set_option('display.width', 250, 'display.max_columns', 40, 'display.max_rows', 400)


def main(syms: list[str], a: str | None, z: str | None) -> None:
    ch = pd.read_parquet(OLD / 'symbol_chain.parquet')
    s = ch[ch.symbol.isin(syms)].sid.unique()
    cols = ['sid', 'symbol', 'first_d', 'last_d', 'link', 'permaticker', 'cik_master', 'cik_zip', 'name', 'id_conflict']
    print(ch[ch.sid.isin(s)][cols].sort_values(['sid', 'first_d']).to_string(index=False))
    if a:
        c = connect()
        c.register('s', pd.DataFrame({'symbol': syms}))
        q = f"""select sid0, symbol, d, o, m0, round(v5, 3) v5, q5, round(v30, 3) v30, lc, m1, c16, q16,
            round(dv / vol, 3) vw, vol, round(dv / 1e6, 2) dvm, n, open0, close0, adj0
            from {base(where=f"d between '{a}' and '{z or a}'")} semi join s using (symbol) order by symbol, d"""
        print(c.execute(q).df().to_string(index=False))


if __name__ == '__main__':
    x = sys.argv[1:] + [None, None]
    assert str(x[2] or x[1] or '') < '2021', NEW
    main(x[0].split(','), x[1], x[2])
