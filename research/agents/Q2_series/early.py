"""Panel history that is older than Yahoo's history of the same survivor (wrong joins show here), and cases.

usage: python early.py
"""

import pandas as pd

from q2 import OUT, connect, panel, yahoo

pd.set_option('display.width', 220, 'display.max_columns', 40, 'display.max_rows', 300)


def main() -> None:
    bars = pd.concat([yahoo('sp')[0], yahoo('macro')[0]], ignore_index=True).drop_duplicates(['y', 'd'])
    st = bars.groupby('y').d.min().rename('start')
    m = pd.read_parquet(OUT / 'yahoo_panel.parquet', columns=['y', 'sid']).drop_duplicates()
    c = connect()
    c.register('m', m)
    s = c.execute(
        f'select m.y, m.sid, min(d) a, max(d) z, list(distinct symbol) names '
        f'from m join {panel()} p using (sid) group by 1, 2'
    ).df()
    s = s.merge(st, left_on='y', right_index=True)
    s['a'] = s.a.astype('datetime64[ns]')
    e = s[(s.start - s.a).dt.days > 5]
    print('series tested', len(s), 'older than Yahoo by more than 5 days', len(e))
    print(e.to_string())
    q = f"""select sid, symbol, d, open_ok, close_ok, adj, round(dv / 1e6, 1) dv, flags from
    {panel([2010, 2013, 2016])} where
        (symbol in ('AA', 'ARNC') and d between '2016-10-28' and '2016-11-02') or (symbol in ('FAF', 'CLGX')
        and d between '2010-05-28' and '2010-06-03')
        or (symbol in ('NWSA', 'NWS', 'FOXA', 'FOX') and d between '2013-06-27' and '2013-07-02') order by
        symbol, d"""
    print(c.execute(q).df().to_string())


if __name__ == '__main__':
    main()
