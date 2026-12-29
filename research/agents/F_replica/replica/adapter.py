"""The only module that knows the frozen folder (research/datasets/FROZEN_FORMAT.md). Columns and words are
taken exactly as that page gives them; anything else stops the run.

Refuses any price, filing or series end dated 2021-01-01 or later, and any Nasdaq-100 product.
"""
import json
import pathlib
import re
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .bars import STEP, Bars
from .config import (
    BANNED,
    EVENT_FROM,
    EVENT_TO,
    FIRST_CLOSED_DAY,
    HAIRCUT_NASDAQ,
    HAIRCUT_OTHER,
    MISSING_NOT_ENDED,
    ClosedHoldoutError,
)
from .costs import SpreadTable
from .market import NEVER, Market
from .sessions import Sessions, nyse

BAR_COLUMNS = ('sid', 'symbol', 'd', 'open_ok', 'close_ok', 'dv', 'adj')
EVENT_COLUMNS = ('event_id', 'cik', 'accession', 'form', 'symbol', 'sid', 'category', 'exchange',
                 'acceptance',
                 'filing_date', 'report_date', 'items', 'drop_reason')
SECURITY_COLUMNS = ('sid', 'cik', 'symbol', 'category', 'exchange', 'is_common')
DELIST_COLUMNS = ('sid', 'last_day', 'reason', 'exchange')
EPS_COLUMNS = ('accession', 'eps', 'eps_year_ago', 'method', 'status')
SPREAD_COLUMNS = ('model', 'year', 'adv_usd', 'base_bps', 'surcharge_open_bps', 'surcharge_auction_bps')
FACTORS = ('Mkt-RF', 'SMB', 'Mom')                       # section 9, test 8: market, size and momentum

CATEGORIES = frozenset({'common', 'partnership', 'canadian', 'adr', 'fund', 'other'})
EXCHANGES = frozenset({'NYSE', 'AMEX', 'NASDAQ', ''})
REASONS = frozenset({'takeover', 'bankruptcy', 'cause', 'unknown'})
DROP_REASONS = frozenset({'', 'no_sid', 'other_share_class', 'wrong_company'})
STATUS = frozenset({'ok', 'unreadable'})
FORMS = frozenset({'8-K', '8-K/A'})


@dataclass(frozen=True)
class Loaded:
    market: Market
    filings: pd.DataFrame
    eps: pd.DataFrame
    notes: dict[str, object]
    warnings: list[str] = field(default_factory=list)
    silent: pd.DataFrame = field(default_factory=pd.DataFrame)      # series that stop without a row
    spy_dividends: np.ndarray | None = None
    factors: np.ndarray | None = None


def table(path: pathlib.Path, columns: tuple[str, ...]) -> pd.DataFrame:
    df = pd.read_parquet(path)
    need(path, columns, df.columns)
    return df


def need(path: pathlib.Path, columns: tuple[str, ...], have: object) -> None:
    lost = [c for c in columns if c not in set(have)]
    if lost:
        raise KeyError(f'{path.name}: no column {lost}; it has {list(have)}')


def words(x: pd.Series, allowed: frozenset[str], what: str) -> pd.Series:
    """Text with missing values as ''. A word that the format page does not list stops the run."""
    s = x.astype('string').fillna('').astype(object)
    unknown = sorted(set(s) - allowed)
    if unknown:
        raise ValueError(f'{what}: words that the format does not list: {unknown}')
    return s


def refuse_closed(days: pd.Series | np.ndarray, what: str) -> None:
    d = np.asarray(days, 'datetime64[D]')
    d = d[~np.isnat(d)]
    if len(d) and d.max() >= FIRST_CLOSED_DAY:
        raise ClosedHoldoutError(f'{what}: {int(np.sum(d >= FIRST_CLOSED_DAY))} rows dated 2021 or later')


def loss(exchange: pd.Series) -> np.ndarray:
    """Loss when a series ends and it is no takeover. An empty exchange counts as Nasdaq."""
    return np.where(exchange.isin(['NYSE', 'AMEX']), HAIRCUT_OTHER, HAIRCUT_NASDAQ)


def numbers(x: pd.Series) -> np.ndarray:
    """Security numbers as int64, -1 where there is none (Int32 with nulls, or read back as 1001.0)."""
    return pd.to_numeric(x).astype('Int64').fillna(-1).to_numpy(np.int64)


def read_eps(path: pathlib.Path) -> tuple[pd.DataFrame, dict[str, int]]:
    """Both figures of the releases with status ok; the others stay as rows without figures. Net income is not
    read at all (section 12a, reading 1)."""
    e = table(path, EPS_COLUMNS)
    ok = (words(e.status, STATUS, 'eps status') == 'ok').to_numpy()
    figures = e[['eps', 'eps_year_ago']].astype(float)
    from_table = e.method.astype('string').fillna('').str.startswith('table:').to_numpy(bool)
    good = from_table & np.isfinite(figures).all(axis=1).to_numpy()
    bad = ok & ~good
    if bad.any():
        raise ValueError(f'eps.parquet: {int(bad.sum())} rows say ok without a table or without both '
                         'figures, '
                         f'for example {e.accession[bad].iloc[0]}')
    figures[~ok] = np.nan
    out = figures.assign(accession=e.accession.astype(str))
    if out.accession.duplicated().any():
        raise ValueError('eps.parquet: two rows for one filing')
    return out, {'ok': int(ok.sum()), 'unreadable': int((~ok).sum()),
                 'of these with both figures from a table, not used': int((good & ~ok).sum())}


def read_filings(path: pathlib.Path,
                 until: np.datetime64) -> tuple[pd.DataFrame, dict[str, object], list[str]]:
    e = table(path, EVENT_COLUMNS)
    if e.accession.isna().any() or e.cik.isna().any():
        raise ValueError('events.parquet: a row without accession number or company number')
    utc = pd.to_datetime(e.acceptance, utc=True)
    known = utc.notna().to_numpy()
    filed = pd.to_datetime(e.filing_date)
    if np.any(~known & filed.isna().to_numpy()):
        raise ValueError('events.parquet: a filing has neither an acceptance time nor a filing date')
    acc_day = utc.dt.tz_convert('America/New_York').dt.tz_localize(None).dt.normalize()
    day = acc_day.where(known, filed).to_numpy().astype('datetime64[D]')
    refuse_closed(day, 'events.parquet')
    items = e['items'].astype('string').fillna('').map(lambda v: frozenset(re.findall(r'\d+(?:\.\d+)?', v)))
    new = items.map(lambda v: '2.02' in v).to_numpy(bool)
    if not np.all(new | items.map(lambda v: '12' in v).to_numpy(bool)):
        raise ValueError('events.parquet: a row has neither Item 2.02 nor the old Item 12')
    sid = numbers(e.sid)
    drop = words(e.drop_reason, DROP_REASONS, 'drop_reason')
    category = words(e.category, CATEGORIES | {''}, 'category')       # empty for a row without a security
    exchange = words(e.exchange, EXCHANGES, 'exchange')
    out = pd.DataFrame({
        'accession': e.accession.astype(str), 'cik': e.cik.astype(np.int64), 'number': sid, 'known': known,
        'acc_ns': utc.astype('datetime64[ns, UTC]').astype('int64').where(known, 0),
        'filing_day': filed.where(filed.notna(), acc_day).to_numpy().astype('datetime64[s]'),
        'report_day': pd.to_datetime(e.report_date).to_numpy().astype('datetime64[s]'),
        'is_8k': (words(e.form, FORMS, 'form') == '8-K').to_numpy() & new,
        'allowed': ((category == 'common') & (exchange != '') & (drop == '')).to_numpy() & (sid >= 0)})
    notes = {'drop_reason': drop.value_counts().to_dict(), 'category': category.value_counts().to_dict(),
             'filings without an acceptance time': int(np.sum(~known))}
    loud = []
    for k, text in ((new != (day >= EVENT_FROM),
                     'filings have the item number of the other period (Item 12 from '
                     '2004-08-23 on, or Item 2.02 before)'),
                    ((drop == '').to_numpy() & (sid < 0), 'filings have no security and no drop_reason'),
                    ((drop == 'no_sid').to_numpy() & (sid >= 0), 'filings say no_sid and have a security')):
        if k.any():
            loud.append(f'{int(k.sum())} {text}')
    return out[day <= min(until, EVENT_TO)].reset_index(drop=True), notes, loud


def read_securities(path: pathlib.Path) -> pd.DataFrame:
    s = table(path, SECURITY_COLUMNS)
    category, exchange = words(s.category, CATEGORIES, 'category'), words(s.exchange, EXCHANGES, 'exchange')
    out = pd.DataFrame({'cik': pd.to_numeric(s.cik).astype('Int64').fillna(-1).to_numpy(np.int64),
                        'symbol': s.symbol.astype('string').fillna('').astype(object).to_numpy(),
                        'exchange': exchange.to_numpy(),
                        'common': ((category == 'common') & (exchange != '')).to_numpy()},
                       index=numbers(s.sid))
    clash = (s.is_common.fillna(False).astype(bool) != (category == 'common')) & (exchange != '')
    if clash.any():
        raise ValueError(f'securities.parquet: is_common and category do not agree in {int(clash.sum())} '
                         'rows, '
                         f'for example sid {s.sid[clash].iloc[0]}')
    if out.index.duplicated().any() or (out.index < 0).any():
        raise ValueError('securities.parquet: a security number is missing or appears twice')
    return out


def bar_files(folder: pathlib.Path, first_year: int, last_year: int) -> tuple[list[pathlib.Path],
                                                                              list[pathlib.Path]]:
    """Files of the years needed, and the later ones."""
    files = {int(f.stem.split('_')[1]): f for f in folder.glob('bars_*.parquet')}
    if any(y >= 2021 for y in files):
        raise ClosedHoldoutError('the frozen folder holds a price file of 2021 or later')
    use = [files[y] for y in range(first_year, last_year + 1) if y in files]
    if len(use) != last_year - first_year + 1:
        raise FileNotFoundError(f'price files missing between {first_year} and {last_year}')
    return use, [files[y] for y in sorted(files) if y > last_year]


def check_symbols(files: list[pathlib.Path]) -> int:
    """No Nasdaq-100 product may be in the files; returns the number of the one security called SPY."""
    spy: set[int] = set()
    for f in files:
        need(f, BAR_COLUMNS, pq.read_schema(f).names)
        t = pq.read_table(f, columns=['sid', 'symbol'],
                          filters=pc.field('symbol').isin(pa.array(sorted(BANNED | {'SPY'}))))
        bad = set(t['symbol'].to_pylist()) - {'SPY'}
        if bad:
            raise ValueError(f'{f.name}: Nasdaq-100 products in the price file: {sorted(bad)}')
        spy |= set(t['sid'].to_pylist())
    if len(spy) != 1:
        raise ValueError(f'SPY must be exactly one security, found {sorted(spy)}')
    return spy.pop()


def read_bars(files: list[pathlib.Path], sess: Sessions, until: np.datetime64,
              sids: np.ndarray) -> tuple[np.ndarray, Bars, np.ndarray, int]:
    """Bars of the wanted securities up to `until`. Every row goes straight to its final place, so nothing
    has to be sorted or copied as a whole. Returns the numbers that have bars, the bars, which of them have
    more bars after `until` in the last file, and how many bars were on days without a session."""
    def rows(f: pathlib.Path) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        t = pq.read_table(f, columns=['sid', 'd'])
        sid = t['sid'].to_numpy()
        code = np.minimum(np.searchsorted(sids, sid), len(sids) - 1)
        code = np.where(sids[code] == sid, code, -1)
        day = pc.cast(t['d'], 'date32').to_numpy().astype('datetime64[D]')
        refuse_closed(day, f.name)
        return code, day, sess.exact(day), (code >= 0) & (day <= until)

    count, later, dropped = np.zeros(len(sids), np.int64), np.zeros(len(sids), bool), 0
    for f in files:
        code, day, i, ok = rows(f)
        count += np.bincount(code[ok & (i >= 0)], minlength=len(sids))
        dropped += int(np.sum(ok & (i < 0)))
        later[code[(code >= 0) & (day > until)]] = True
    have = count > 0
    number = np.cumsum(have) - 1
    free = np.r_[0, np.cumsum(count)[:-1]].astype(np.int64)
    n = int(count.sum())
    key, values = np.empty(n, np.int64), {c: np.empty(n) for c in ('open_ok', 'close_ok', 'adj', 'dv')}
    for f in files:
        code, _, i, ok = rows(f)
        pick = np.flatnonzero(ok & (i >= 0))
        k = number[code[pick]] * STEP + i[pick]
        pick, k = (x[np.argsort(k, kind='stable')] for x in (pick, k))
        c = code[pick]
        new = np.flatnonzero(np.r_[True, c[1:] != c[:-1]]) if len(c) else np.zeros(0, np.int64)
        size = np.diff(np.r_[new, len(c)])
        place = free[c] + np.arange(len(c)) - np.repeat(new, size)
        free[c[new]] += size
        key[place] = k
        for name, out in values.items():
            col = pq.read_table(f, columns=[name])[name]
            if not (pa.types.is_floating(col.type) or pa.types.is_integer(col.type)):
                raise TypeError(f'{f.name}: {name} must be a number, it is {col.type}')
            v = col.to_numpy()[pick].astype(float)
            # whole hundredths of a cent: 12.80 may be stored as 12.80000019, and 1280 / 12.80 is 100 shares
            out[place] = np.round(v, 4) if name in ('open_ok', 'close_ok') else v
    bars = Bars.of_sorted(key, values['open_ok'], values['close_ok'], values['adj'], values['dv'])
    return sids[have], bars, later[have], dropped


def split_direction(b: Bars) -> dict[str, int]:
    """On days on which the factor changes, price x factor must run on more smoothly than price / factor."""
    good = bad = 0
    for lo in range(0, len(b.key) - 1, 2_000_000):
        i = np.arange(lo, min(lo + 2_000_000, len(b.key) - 1))
        i = i[(b.adj[i + 1] != b.adj[i]) & (b.key[i + 1] // STEP == b.key[i] // STEP)]
        price, factor = np.log(b.close[i + 1] / b.close[i]), np.log(b.adj[i + 1] / b.adj[i])
        k = np.isfinite(price)
        right = np.abs(price + factor)[k] <= np.abs(price - factor)[k]
        good, bad = good + int(right.sum()), bad + int((~right).sum())
    if bad > good:
        raise ValueError(f'adj looks upside down: price / adj runs on at {bad} of {good + bad} changes')
    return {'price x adj runs on': good, 'price / adj would fit better': bad}


def read_yahoo(path: pathlib.Path) -> tuple[dict, np.ndarray]:
    r = json.loads(path.read_text(encoding='utf-8'))['chart']['result'][0]
    sec = np.array(r['timestamp'], np.int64) + int(r['meta'].get('gmtoffset') or 0)
    day = sec.astype('datetime64[s]').astype('datetime64[D]')
    refuse_closed(day, path.name)
    return r, day


def read_irx(path: pathlib.Path, sess: Sessions) -> np.ndarray:
    """One day's interest: the last known close before that session, in percent a year, / 252."""
    r, day = read_yahoo(path)
    close = np.array([np.nan if v is None else v for v in r['indicators']['quote'][0]['close']], float)
    ok = np.isfinite(close)
    i = np.searchsorted(day[ok], sess.day, 'left') - 1
    if i.min() < 0:
        raise ValueError('^IRX starts after the first session')
    return close[ok][i] / 100 / 252


def read_spy_dividends(path: pathlib.Path, sess: Sessions, after_tax: float = 0.70) -> np.ndarray:
    """USD per share on the ex-date after 30% tax. Only the dividends of the file are used, not its prices."""
    r, _ = read_yahoo(path)
    v = list(r['events']['dividends'].values())
    sec = np.array([x['date'] for x in v], np.int64) + int(r['meta'].get('gmtoffset') or 0)
    day = sec.astype('datetime64[s]').astype('datetime64[D]')
    refuse_closed(day, 'SPY dividends')
    amount, i = np.array([x['amount'] for x in v], float), sess.exact(day)
    if np.any((i < 0) & (day >= sess.day[0])):
        raise ValueError('spy.json: an ex-date is not a session')
    out = np.zeros(len(sess))
    np.add.at(out, i[i >= 0], amount[i >= 0] * after_tax)
    return out


def read_factors(path: pathlib.Path, sess: Sessions) -> np.ndarray:
    """Market, size and momentum, decimals a day. The day is the index of the table."""
    f = table(path, FACTORS)
    day = pd.to_datetime(f.index if isinstance(f.index, pd.DatetimeIndex) or 'd' not in f else f.d)
    day = np.asarray(day, 'datetime64[D]')
    refuse_closed(day, 'factors.parquet')
    i = sess.exact(day)
    out = np.full((len(sess), len(FACTORS)), np.nan)
    out[i[i >= 0]] = f[list(FACTORS)].to_numpy(float)[i >= 0]
    if np.nanstd(out[:, 0]) > 0.1:
        raise ValueError('factors.parquet: the figures look like percent, not decimals')
    return out


def read_spread(path: pathlib.Path) -> SpreadTable:
    s = pd.read_csv(path)
    need(path, SPREAD_COLUMNS, s.columns)
    words(s.model, frozenset({'main', 'second'}), 'spread model')
    v = s[list(SPREAD_COLUMNS[2:])].to_numpy(float)
    if not np.all(np.isfinite(v) & (v > 0)):
        raise ValueError('spread.csv: a volume or a cost is missing or not above zero')
    grid = {}
    for (model, year), g in s.groupby(['model', 'year']):
        x = np.log(g.sort_values('adv_usd')[list(SPREAD_COLUMNS[2:])].to_numpy(float)).T
        if np.any(np.diff(x[0]) <= 0):
            raise ValueError(f'spread.csv: a volume appears twice in {model} {year}')
        grid[str(model), int(year)] = x
    return SpreadTable(grid)


def series_ends(folder: pathlib.Path, sess: Sessions, sids: np.ndarray, info: pd.DataFrame, final: np.ndarray,
                end: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[str]]:
    """Session of the last trade, loss and "no known reason" of every series in delist.parquet."""
    d = table(folder / 'delist.parquet', DELIST_COLUMNS)
    refuse_closed(d.last_day.to_numpy(), 'delist.parquet')
    d['reason'] = words(d.reason, REASONS, 'reason')
    d['exchange'] = words(d.exchange, EXCHANGES, 'exchange')
    d['code'] = pd.Index(sids).get_indexer(numbers(d.sid))
    d = d[d.code >= 0]
    if d.last_day.isna().any():
        raise ValueError('delist.parquet: a row has no last_day')
    if d.code.duplicated().any():
        raise ValueError('delist.parquet: two rows for one security')
    last = np.full(len(sids), NEVER, np.int64)
    haircut, no_reason = np.zeros(len(sids)), np.zeros(len(sids), bool)
    code = d.code.to_numpy()
    last[code] = sess.last_on_or_before(d.last_day.to_numpy().astype('datetime64[D]'))
    haircut[code] = np.where(d.reason == 'takeover', 0.0, loss(d.exchange))
    no_reason[code] = d.reason == 'unknown'
    loud = []
    wrong = (last <= end) & (last != final)
    if wrong.any():
        loud.append(f'{int(wrong.sum())} rows of delist.parquet have a last_day that is not the last session '
                    'with '
                    f'a bar, sid {sids[wrong][:50].tolist()}')
    empty = (d.exchange == '') & (d.reason != 'takeover') & info.common.reindex(sids[d.code]).to_numpy(bool)
    if empty.any():
        loud.append(f'{int(empty.sum())} common stocks ended without an exchange in delist.parquet; 55% is '
                    'taken')
    return last, haircut, no_reason, loud


def silent_series(later_files: list[pathlib.Path], sess: Sessions, sids: np.ndarray, symbol: np.ndarray,
                  exchange: pd.Series, quiet: np.ndarray, later: np.ndarray,
                  final: np.ndarray) -> pd.DataFrame:
    """Series whose bars stop before the end of the period although delist.parquet has no row for them.

    halted : there are bars of the same security after the period (section 12a, reading 19). For this the
             column `sid` of the later price files is read, and nothing else of them.
    gap    : reading 27, missing data (GOOGL).
    ended  : no bar ever again: an end without a known reason (reading 10). The table should have had it.
    """
    code = np.flatnonzero(quiet)
    again = later[code].copy()
    if (~again).any():
        want = pa.array(sids[code[~again]])
        for f in later_files:
            t = pq.read_table(f, columns=['sid'], filters=pc.field('sid').isin(want))
            again |= np.isin(sids[code], t['sid'].to_numpy())
    gap = np.isin(symbol[code], sorted(MISSING_NOT_ENDED))
    what = np.where(again, 'halted', np.where(gap, 'gap', 'ended'))
    return pd.DataFrame({'sid': sids[code], 'symbol': symbol[code], 'exchange': exchange.to_numpy()[code],
                         'last_bar': sess.day[final[code]], 'taken_as': what, 'code': code})


def load(folder: pathlib.Path, first_year: int, until: np.datetime64) -> Loaded:
    """Nothing after `until` is read into memory. `until` is the last day of the period being tested."""
    if until >= FIRST_CLOSED_DAY:
        raise ClosedHoldoutError('2021 and later is closed')
    pa.set_cpu_count(4)
    sess = nyse()
    files, later_files = bar_files(folder, first_year, int(str(until)[:4]))
    filings, notes, loud = read_filings(folder / 'events.parquet', until)
    info = read_securities(folder / 'securities.parquet')
    spy_sid = check_symbols(files)
    wanted = np.unique(np.r_[info.index[info.common], filings.number[filings.allowed], spy_sid])
    sids, bars, later, dropped = read_bars(files, sess, until, wanted)
    spy, end = int(np.searchsorted(sids, spy_sid)), int(sess.last_on_or_before(until))
    info = info.reindex(sids)
    filings['sid'] = pd.Index(sids).get_indexer(filings.number)
    strange = filings.allowed & (filings.sid >= 0) & ~filings.number.isin(info.index[info.common.notna()])
    if strange.any():
        loud.append(f'{int(strange.sum())} events belong to a security that is not in securities.parquet')
    final = bars.key[np.searchsorted(bars.key, (np.arange(len(sids)) + 1) * STEP) - 1] % STEP
    last, haircut, no_reason, more = series_ends(folder, sess, sids, info, final, end)
    loud += more
    quiet = (last == NEVER) & (final < end) & (np.arange(len(sids)) != spy)
    exchange = info.exchange.fillna('')
    silent = silent_series(later_files, sess, sids, info.symbol.fillna('').to_numpy(), exchange, quiet, later,
                           final)
    ended = silent.code[silent.taken_as == 'ended'].to_numpy()
    last[ended], no_reason[ended], haircut[ended] = final[ended], True, loss(exchange)[ended]
    if len(silent):
        n = silent.taken_as.value_counts().to_dict()
        loud.append(f'{len(silent)} series stop before the end of the period and have no row in '
                    f'delist.parquet: {n}. '
                    '"ended" costs 30% or 55%; all of them are in series_without_end_row.csv')
    c = table(folder / 'companies.parquet', ('cik', 'sic')).drop_duplicates('cik').set_index('cik').sic
    cik = info.cik.fillna(-1).to_numpy(np.int64)
    sic = pd.to_numeric(c.reindex(cik), errors='coerce').fillna(-100).to_numpy()
    m = Market(sess, bars, end, sids, spy, info.common.eq(True).to_numpy(bool), cik, last, haircut,
               (sic // 100).astype(np.int64), read_spread(folder / 'spread.csv'),
               read_irx(folder / 'irx.json', sess), no_reason)
    eps, notes['eps status'] = read_eps(folder / 'eps.parquet')
    lost = int(np.sum(filings.allowed & (filings.sid < 0)))
    notes |= {'securities loaded': len(sids), 'bars loaded': len(bars.key), 'splits': split_direction(bars),
              'bars on days that are not sessions': dropped,
              'filings of a security without a single bar in the loaded years': lost,
              'series that end in the loaded years': int(np.sum(last <= end)),
              'series without a row in delist.parquet': silent.taken_as.value_counts().to_dict()}
    return Loaded(m, filings.drop(columns='number'), eps, notes, loud, silent,
                  read_spy_dividends(folder / 'spy.json', sess),
                  read_factors(folder / 'factors.parquet', sess))
