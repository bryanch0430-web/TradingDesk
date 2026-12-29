"""Reading helper: symbols around a day. usage: python look2.py YYYY-MM-DD SYM,SYM [n before] [n after]  (several groups: d SYMS / d SYMS)"""

import sys

from common import base, connect, pd, sessions

pd.set_option('display.width', 250)
pd.set_option('display.max_rows', 900)
pd.set_option('display.max_columns', 40)


def main(groups, nb=2, na=2):
    s = sessions()
    m = pd.Series(s.si.values, index=s.d)
    w = []
    for d, syms in groups:
        si = int(m[m.index >= d].iloc[0])
        w += [(f'{d} {syms[:18]}', x, si - nb, si + na - 1) for x in syms.split(',')]
    c = connect()
    c.register('w', pd.DataFrame(w, columns=['g', 'symbol', 'a', 'z']))
    q = f"""select g, b.sid0, b.symbol, strftime(d,'%Y-%m-%d') d, o, m0, round(v30,2) v30, lc, c16, vol, n, open0, close0, round(adj0,4) adj0, flags0 from {base('sid0,symbol,d,si,o,m0,v30,lc,c16,vol,n,open0,close0,adj0,flags0')} b join w on b.symbol=w.symbol and si between a and z order by g, b.symbol, si"""
    for g, x in c.execute(q).df().groupby('g'):
        print(x.drop(columns='g').to_string(index=False, header=(g == g)))


if __name__ == '__main__':
    a = sys.argv[1:]
    main([(a[i], a[i + 1]) for i in range(0, len(a), 2)])
