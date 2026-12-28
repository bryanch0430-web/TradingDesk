"""Made-up input in the layout of the real files. Nothing in here comes from a market.

  python -m replica.fake OUT [--stocks 600] [--first 2004] [--last 2014] [--drift 0.0] [--seed 1]

`drift` is the planted gain per position over the 20 sessions after entry, for events with a large jump and
higher earnings. Some stocks split, stop trading for some days, are taken over or go bankrupt.
"""
import argparse
import json
import pathlib
from dataclasses import dataclass

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from .sessions import nyse


@dataclass(frozen=True)
class Plan:
    stocks: int = 600
    first: int = 2004
    last: int = 2014
    drift: float = 0.0
    seed: int = 1
    volume: float = 60e6     # typical dollar volume a day


def write(out: pathlib.Path, p: Plan) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / 'panel').mkdir(exist_ok=True)
    (out / 'MADE_UP').write_text('made-up data, not a market\n', encoding='utf-8')
    rng, sess = np.random.default_rng(p.seed), nyse()
    y = sess.day.astype('datetime64[Y]').astype(int) + 1970
    t0, t1 = int(np.argmax(y == p.first)), int(len(y) - np.argmax(y[::-1] == p.last))
    n, k = t1 - t0, p.stocks
    market = np.column_stack([rng.normal(0.0001, 0.004, n), rng.normal(0.0002, 0.009, n)])    # night, day
    beta = rng.uniform(0.6, 1.4, k)
    # one earnings filing a quarter: acceptance mostly before the open or after the close
    q0 = np.arange(5 + 0, n - 5, 63)
    ev_t = q0[None, :] + rng.integers(0, 45, (k, len(q0)))
    ev_t = np.where(ev_t < n - 3, ev_t, -1)
    when = rng.choice(4, ev_t.shape, p=[.45, .45, .06, .04])  # pre-open, post-close, in session, unknown
    jump = rng.normal(0, 0.05, ev_t.shape)
    rises = rng.random(ev_t.shape) < 0.55
    planted = (jump > 0.05) & rises & (ev_t >= 0)
    react = ev_t + np.isin(when, [1, 3])                          # first session that can react
    night = beta[:, None] * market[None, :, 0] + rng.normal(0, 0.007, (k, n))
    day = beta[:, None] * market[None, :, 1] + rng.normal(0, 0.017, (k, n))
    i, j = np.nonzero(ev_t >= 0)
    np.add.at(night, (i, react[i, j]), jump[i, j])
    for a, b in zip(*np.nonzero(planted), strict=True):          # planted gain while a position would be open
        s = react[a, b] + 1
        day[a, s:s + 20] += p.drift / 20
    start = rng.uniform(np.log(12), np.log(120), k)
    path = np.cumsum(night + day, axis=1)
    close = np.exp(start[:, None] + path)
    opening = np.exp(start[:, None] + path - day)
    adj = np.ones((k, n))
    for a in np.flatnonzero(rng.random(k) < 0.35):
        f = rng.choice([2.0, 3.0, 1.5, 0.1, 0.25], p=[.5, .15, .15, .1, .1])
        adj[a, rng.integers(60, n - 1):] = f
    trades = rng.random((k, n)) > 0.0015                         # a day without a trade now and then
    for a in np.flatnonzero(rng.random(k) < 0.05):               # a halt of some weeks
        s = rng.integers(60, n - 40)
        trades[a, s:s + rng.integers(3, 30)] = False
    gone = np.full(k, n)
    leaves = np.flatnonzero(rng.random(k) < 0.25)
    gone[leaves] = rng.integers(120, n - 1, len(leaves))
    trades &= np.arange(n)[None, :] <= gone[:, None]
    volume = p.volume * np.exp(rng.normal(0, 1.0, k))[:, None] * np.exp(rng.normal(0, .35, (k, n)))
    raw_c, raw_o = np.round(close / adj, 4), np.round(opening / adj, 4)
    name = np.array([f'S{a:05d}' for a in range(k)])
    exch = rng.choice(['NYSE', 'AMEX', 'NASDAQ'], k, p=[.45, .05, .5])
    reason = np.where(rng.random(k) < .6, 'takeover', np.where(rng.random(k) < .5, 'bankruptcy', 'unknown'))
    spy_c = 100 * np.exp(np.cumsum(market.sum(axis=1)))
    spy_o = spy_c / np.exp(market[:, 1])
    days = sess.day[t0:t1]
    for year in range(p.first, p.last + 1):
        c = np.flatnonzero(y[t0:t1] == year)
        a, b = np.nonzero(trades[:, c])
        b = c[b]
        lines = {'sid': np.r_[name[a], np.repeat('SPYX', len(c))],
                 'symbol': np.r_[name[a], np.repeat('SPY', len(c))], 'd': np.r_[days[b], days[c]],
                 'open_ok': np.r_[raw_o[a, b], spy_o[c]], 'close_ok': np.r_[raw_c[a, b], spy_c[c]],
                 'adj': np.r_[adj[a, b], np.ones(len(c))], 'dv': np.r_[volume[a, b], np.full(len(c), 1e10)]}
        lines['hi'] = np.maximum(lines['open_ok'], lines['close_ok'])
        lines['lo'] = np.minimum(lines['open_ok'], lines['close_ok'])
        lines['vol'] = lines['dv'] / lines['close_ok']
        lines['n'] = np.full(len(lines['dv']), 390)
        lines['flags'] = np.zeros(len(lines['dv']), np.int32)
        pq.write_table(pa.table(lines), out / 'panel' / f'bars_{year}.parquet')
    ses = ev_t[i, j] + t0
    w = when[i, j]
    hour = 3600 * 10**9
    ns = np.select([w == 0, w == 1, w == 2], [sess.open_ns[ses] - 2 * hour, sess.close_ns[ses] + hour // 3,
                                              sess.open_ns[ses] + 2 * hour], 0)
    utc = pd.Series(pd.to_datetime(ns, utc=True)).where(w != 3)
    acc = np.array([f'{a:010d}-{e:06d}' for a, e in zip(i, j, strict=True)])
    pd.DataFrame({
        'event_id': np.arange(len(i)), 'cik': 1000 + i, 'accession': acc, 'symbol': name[i], 'sid': name[i],
        'category': 'common', 'exchange': exch[i], 'acceptance_utc': utc,
        'acceptance_ny': utc.dt.tz_convert('America/New_York').dt.tz_localize(None),
        'filing_date': sess.day[ses], 'report_date': sess.day[ses], 'form': '8-K', 'items': '2.02,9.01',
        'drop_reason': ''}).to_parquet(out / 'events.parquet')
    ago = np.round(rng.normal(.5, .3, len(i)), 2)
    now = np.where(rises[i, j], ago + .05, ago - .05).round(2)
    blank = rng.random(len(i))
    eps = pd.DataFrame({'accession': acc, 'eps': now, 'eps_year_ago': ago, 'net_income': now * 1e7,
                        'net_income_year_ago': ago * 1e7, 'status': 'ok', 'method': 'table:eps'})
    eps.loc[blank < .10, ['eps', 'eps_year_ago']] = np.nan
    eps.loc[blank < .04, ['net_income', 'net_income_year_ago']] = np.nan
    eps.loc[blank < .04, 'status'] = 'unreadable'
    eps.to_parquet(out / 'eps.parquet')
    out_of = leaves
    pd.DataFrame({'sid': name[out_of], 'last_day': [days[np.flatnonzero(trades[a])[-1]] for a in out_of],
                  'reason': reason[out_of], 'exchange': exch[out_of]}).to_parquet(out / 'delist.parquet')
    pd.DataFrame({'sid': name, 'cik': 1000 + np.arange(k), 'category': 'common',
                  'exchange': exch}).to_parquet(out / 'securities.parquet')
    pd.DataFrame({'cik': 1000 + np.arange(k), 'sic': rng.choice(['2834', '7372', '6022', '3674', '1311'], k)}
                 ).to_parquet(out / 'companies.parquet')
    sec = (sess.day.astype('datetime64[s]').astype(np.int64) + 48_000).tolist()
    level = (2 + np.cumsum(rng.normal(0, .02, len(sess)))).clip(.05, 6).tolist()
    level[7] = None
    before = int(sec[0]) - 86_400
    (out / 'irx.json').write_text(json.dumps({'chart': {'result': [{
        'meta': {'symbol': 'MADEUP', 'gmtoffset': -21600}, 'timestamp': [before, *sec],
        'indicators': {'quote': [{'close': [2.0, *level]}]}}]}}), encoding='utf-8')
    rows = [(a, b, lo, hi, bps * f) for a, b, f in ((2003, 2009, 1.4), (2010, 2020, 1.0))
            for lo, hi, bps in ((0, 25e6, 14.0), (25e6, 100e6, 7.0), (100e6, '', 3.5))]
    pd.DataFrame(rows, columns=['year_from', 'year_to', 'dv_from', 'dv_to', 'half_spread_bps']
                 ).to_csv(out / 'spread.csv', index=False)
    ex = days[np.arange(50, n, 63)]
    pd.DataFrame({'date': ex, 'amount': .5}).to_csv(out / 'spy_dividends.csv', index=False)
    fac = np.column_stack([market.sum(axis=1), rng.normal(0, .005, (n, 2))]) * 100
    pd.DataFrame(fac, columns=['mktrf', 'smb', 'umd']).assign(date=days).to_csv(
        out / 'factors.csv', index=False)


def main() -> None:
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument('out', type=pathlib.Path)
    a.add_argument('--stocks', type=int, default=600)
    a.add_argument('--first', type=int, default=2004)
    a.add_argument('--last', type=int, default=2014)
    a.add_argument('--drift', type=float, default=0.0)
    a.add_argument('--seed', type=int, default=1)
    o = a.parse_args()
    write(o.out, Plan(o.stocks, o.first, o.last, o.drift, o.seed))


if __name__ == '__main__':
    main()
