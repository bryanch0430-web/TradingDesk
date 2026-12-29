"""Made-up input in exactly the format of research/datasets/FROZEN_FORMAT.md. Nothing in it is from a market.

  python -m replica.fake OUT [--stocks 600] [--first 2004] [--last 2014] [--drift 0.0] [--seed 1]

`drift` is the planted gain per position over the 20 sessions after entry, for events with a large jump and
higher earnings. Some stocks split, stop trading for some days, are taken over or go bankrupt. SPY is 1,
the others are 1001, 1002, ... (company number = security number). Written in blocks of stocks, so memory
stays small. eps.parquet only has rows for events whose jump beat the market, as if the others had not been
read.
"""
import argparse
import hashlib
import json
import pathlib
from dataclasses import dataclass

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from .sessions import Sessions, nyse

BLOCK = 500
SCHEMA = pa.schema([('sid', pa.int32()), ('symbol', pa.string()), ('d', pa.date32()),
                    ('open_ok', pa.float64()),
                    ('close_ok', pa.float64()), ('dv', pa.float64()), ('adj', pa.float64()),
                    ('hi', pa.float64()), ('lo', pa.float64()), ('vol', pa.float64())])
HOUR = 3600 * 10**9


@dataclass(frozen=True)
class Plan:
    stocks: int = 600
    first: int = 2004
    last: int = 2014
    drift: float = 0.0
    seed: int = 1
    volume: float = 60e6     # typical dollar volume a day


def checksums(out: pathlib.Path) -> None:
    lines = [f'{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}\n' for f in sorted(out.iterdir())
             if f.name not in ('checksums.txt', 'MADE_UP')]
    (out / 'checksums.txt').write_text(''.join(lines), encoding='utf-8')


def bars(sid: np.ndarray, symbol: np.ndarray, day: np.ndarray, o: np.ndarray, c: np.ndarray, dv: np.ndarray,
         adj: np.ndarray) -> pa.Table:
    more = {'hi': np.fmax(o, c), 'lo': np.fmin(o, c), 'vol': dv / np.where(np.isnan(c), 1, c)}
    cols = {'sid': sid.astype(np.int32), 'symbol': symbol, 'd': day.astype('datetime64[D]'), 'open_ok': o,
            'close_ok': c, 'dv': dv, 'adj': adj} | more
    return pa.table([pa.array(cols[f.name], f.type, from_pandas=True) for f in SCHEMA], schema=SCHEMA)


def write(out: pathlib.Path, p: Plan) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / 'MADE_UP').write_text('made-up data, not a market\n', encoding='utf-8')
    rng, sess = np.random.default_rng(p.seed), nyse()
    year = sess.day.astype('datetime64[Y]').astype(int) + 1970
    t0, t1 = np.flatnonzero(year == p.first)[0], np.flatnonzero(year == p.last)[-1] + 1
    n, days, year = int(t1 - t0), sess.day[t0:t1], year[t0:t1]
    market = np.column_stack([rng.normal(0.0001, 0.004, n), rng.normal(0.0002, 0.009, n)])    # night, day
    spy_c = 100 * np.exp(np.cumsum(market.sum(axis=1)))
    files = {y: pq.ParquetWriter(out / f'bars_{y}.parquet', SCHEMA) for y in range(p.first, p.last + 1)}
    for y, f in files.items():
        k = year == y
        m = int(k.sum())
        f.write_table(bars(np.full(m, 1), np.full(m, 'SPY', object), days[k],
                           (spy_c / np.exp(market[:, 1]))[k],
                           spy_c[k], np.full(m, 1e10), np.ones(m)))
    parts = [block(p, rng, sess, int(t0), market, spy_c, lo, min(lo + BLOCK, p.stocks), year, files)
             for lo in range(0, p.stocks, BLOCK)]
    for f in files.values():
        f.close()
    names = ('events', 'eps', 'delist', 'securities')
    done = {k: pd.concat([x[k] for x in parts], ignore_index=True) for k in names}
    done['events'].insert(0, 'event_id', np.arange(len(done['events'])))
    done['securities'] = pd.concat([pd.DataFrame({
        'sid': np.array([1], np.int32), 'cik': pd.array([None], 'Int64'), 'symbol': 'SPY', 'category': 'fund',
        'exchange': '', 'is_common': False}), done['securities']], ignore_index=True)
    done['companies'] = pd.DataFrame({'cik': 1001 + np.arange(p.stocks), 'sic': rng.choice(
        [2834, 7372, 6022, 3674, 1311], p.stocks)})
    for k, v in done.items():
        v.to_parquet(out / f'{k}.parquet')
    macro(out, rng, sess, days, market)
    checksums(out)


def block(p: Plan, rng: np.random.Generator, sess: Sessions, t0: int, market: np.ndarray, spy_c: np.ndarray,
          lo: int, hi: int, year: np.ndarray, files: dict[int, pq.ParquetWriter]) -> dict[str, pd.DataFrame]:
    k, n = hi - lo, len(year)
    number = 1001 + np.arange(lo, hi)
    name = np.array([f'S{a:05d}' for a in range(lo, hi)], object)
    days = sess.day[t0:t0 + n]
    beta = rng.uniform(0.6, 1.4, k)
    # one earnings filing a quarter: acceptance mostly before the open or after the close
    q0 = np.arange(5, n - 5, 63)
    ev_t = q0[None, :] + rng.integers(0, 45, (k, len(q0)))
    ev_t = np.where(ev_t < n - 3, ev_t, -1)
    when = rng.choice(4, ev_t.shape, p=[.45, .45, .06, .04])      # pre-open, post-close, in session, unknown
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
    path = rng.uniform(np.log(12), np.log(120), k)[:, None] + np.cumsum(night + day, axis=1)
    adj = np.ones((k, n))
    for a in np.flatnonzero(rng.random(k) < 0.35):
        adj[a, rng.integers(60, n - 1):] = rng.choice([2.0, 3.0, 1.5, 0.1, 0.25], p=[.5, .15, .15, .1, .1])
    trades = rng.random((k, n)) > 0.0015                         # a day without a trade now and then
    for a in np.flatnonzero(rng.random(k) < 0.05):               # a halt of some weeks
        s = rng.integers(60, n - 40)
        trades[a, s:s + rng.integers(3, 30)] = False
    gone = np.full(k, n)
    leaves = np.flatnonzero(rng.random(k) < 0.25)
    gone[leaves] = rng.integers(120, n - 1, len(leaves))
    trades &= np.arange(n)[None, :] <= gone[:, None]
    trades[np.setdiff1d(np.arange(k), leaves), -1] = True        # nobody else stops before the end
    size = p.volume * np.exp(rng.normal(0, 1.0, k))[:, None] * np.exp(rng.normal(0, .35, (k, n)))
    close, opening = np.round(np.exp(path) / adj, 4), np.round(np.exp(path - day) / adj, 4)
    opening[rng.random((k, n)) < 0.001] = np.nan                 # no price by 09:35
    for y, f in files.items():
        c = np.flatnonzero(year == y)
        a, b = np.nonzero(trades[:, c])
        b = c[b]
        f.write_table(bars(number[a], name[a], days[b], opening[a, b], close[a, b], size[a, b], adj[a, b]))

    exch = rng.choice(['NYSE', 'AMEX', 'NASDAQ'], k, p=[.45, .05, .5]).astype(object)
    kind = np.where(rng.random(k) < .04, rng.choice(['adr', 'fund', 'canadian', 'partnership', 'other'], k),
                    'common').astype(object)
    ses, w = ev_t[i, j] + t0, when[i, j]
    ns = np.select([w == 0, w == 1, w == 2], [sess.open_ns[ses] - 2 * HOUR, sess.close_ns[ses] + HOUR // 3,
                                              sess.open_ns[ses] + 2 * HOUR], 0)
    acc = np.array([f'{number[a]:010d}-{e:06d}' for a, e in zip(i, j, strict=True)], object)
    old = sess.day[ses] < np.datetime64('2004-08-23')
    ev = pd.DataFrame({
        'cik': number[i], 'accession': acc, 'form': '8-K', 'symbol': name[i],
        'sid': pd.array(number[i], 'Int32'), 'category': kind[i], 'exchange': exch[i],
        'acceptance': pd.Series(pd.to_datetime(ns, utc=True)).where(w != 3),
        'filing_date': sess.day[ses], 'report_date': sess.day[ses],
        'items': np.where(old, '7,12', '2.02,9.01'), 'drop_reason': ''})
    # rows that can never be an event: amendments a week later, and three facts about the security
    again = ev[rng.random(len(ev)) < .02].copy()
    again['accession'], again['form'] = again.accession + 'A', '8-K/A'
    again['acceptance'] += pd.Timedelta('7D')
    again['filing_date'] += pd.Timedelta('7D')
    again['report_date'] += pd.Timedelta('7D')
    again = again[again.filing_date <= days[-1]]
    again.loc[again.filing_date >= '2004-08-23', 'items'] = '2.02,9.01'
    pick = rng.random(len(ev))
    for word, a in (('wrong_company', .004), ('other_share_class', .008), ('no_sid', .012)):
        ev.loc[(pick < a) & (pick >= a - .004), 'drop_reason'] = word
    ev.loc[ev.drop_reason == 'no_sid', ['sid', 'symbol', 'category', 'exchange']] = [pd.NA, '', '', '']
    r = react[i, j]
    before = np.maximum(r - 1, 0)
    beats = np.exp(path[i, r] - path[i, before]) - 1 > spy_c[r] / spy_c[before] - 1
    ago = np.round(rng.normal(.5, .3, len(i)), 2)
    now = np.where(rises[i, j], ago + .05, ago - .05).round(2)
    blank = rng.random(len(i))
    eps = pd.DataFrame({'accession': acc, 'eps': now, 'eps_year_ago': ago, 'net_income': now * 1e7,
                        'net_income_year_ago': ago * 1e7, 'method': 'table:diluted', 'confidence': 1.0,
                        'status': 'ok'})
    eps.loc[blank < .10, ['method', 'status']] = ['sentence', 'unreadable']
    eps.loc[blank < .04, ['eps', 'eps_year_ago', 'method']] = [np.nan, np.nan, None]
    reason = np.where(rng.random(k) < .6, 'takeover', rng.choice(['bankruptcy', 'cause', 'unknown'], k))
    return {'events': pd.concat([ev, again], ignore_index=True), 'eps': eps[beats],
            'delist': pd.DataFrame({'sid': number[leaves].astype(np.int32),
                                    'last_day': [days[np.flatnonzero(trades[a])[-1]] for a in leaves],
                                    'reason': reason[leaves], 'exchange': exch[leaves]}),
            'securities': pd.DataFrame({'sid': number.astype(np.int32), 'cik': pd.array(number, 'Int64'),
                                        'symbol': name, 'category': kind, 'exchange': exch,
                                        'is_common': kind == 'common'})}


def macro(out: pathlib.Path, rng: np.random.Generator, sess: Sessions, days: np.ndarray,
          market: np.ndarray) -> None:
    sec = (sess.day.astype('datetime64[s]').astype(np.int64) + 48_000).tolist()
    level = (2 + np.cumsum(rng.normal(0, .02, len(sess)))).clip(.05, 6).tolist()
    level[7] = None

    def yahoo(path: pathlib.Path, times: list[int], close: list, offset: int, events: dict) -> None:
        path.write_text(json.dumps({'chart': {'result': [{
            'meta': {'symbol': 'MADEUP', 'gmtoffset': offset}, 'timestamp': times, 'events': events,
            'indicators': {'quote': [{'close': close}]}}], 'error': None}}), encoding='utf-8')

    yahoo(out / 'irx.json', [int(sec[0]) - 86_400, *sec], [2.0, *level], -21600, {})
    ex = days[np.arange(50, len(days), 63)].astype('datetime64[s]').astype(np.int64) + 14 * 3600 + 1800
    yahoo(out / 'spy.json', ex.tolist(), [100.0] * len(ex), -18000,
          {'dividends': {str(v): {'amount': .5, 'date': v} for v in ex.tolist()}})
    v = np.geomspace(1e5, 1e11, 61)
    rows = [pd.DataFrame({'model': m, 'year': y, 'adv_usd': v, 'base_bps': f * 6 * (v / 1e7) ** -.4,
                          'surcharge_open_bps': f * (3 + 4 * (v / 1e7) ** -.5), 'surcharge_auction_bps':
                              f * (2 + 4 * (v / 1e7) ** -.5)})
            for m in ('main', 'second') for y in range(2004, 2021)
            for f in [(1.4 if y < 2010 else 1.0) * (1.6 if m == 'second' and y >= 2018 else 1.0)]]
    pd.concat(rows).to_csv(out / 'spread.csv', index=False)
    f = pd.DataFrame(rng.normal(0, .005, (len(days), 7)), index=pd.DatetimeIndex(days, name='d'),
                     columns=['Mkt-RF', 'SMB', 'HML', 'RMW', 'CMA', 'Mom', 'RF'])
    f['Mkt-RF'], f['RF'] = market.sum(axis=1), .00008
    f.to_parquet(out / 'factors.parquet')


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
