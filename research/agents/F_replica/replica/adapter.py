"""The only module that knows file and column names of the frozen input. Everything unknown stops the run.

Refuses any price, filing or delisting dated 2021-01-01 or later, and any Nasdaq-100 product.
"""
import json
import pathlib
import re
from dataclasses import dataclass

import duckdb
import numpy as np
import pandas as pd
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .bars import STEP, Bars
from .config import BANNED, EVENT_TO, FIRST_CLOSED_DAY, HAIRCUT_NASDAQ, HAIRCUT_OTHER, ClosedHoldoutError
from .costs import SpreadTable
from .market import NEVER, Market
from .sessions import Sessions, nyse

# standard name -> names accepted in the files, first match wins
EVENT_COLUMNS = {
    'accession': ('accession', 'accession_number', 'acc_no'), 'cik': ('cik',), 'sid': ('sid',),
    'category': ('category', 'security_type'), 'exchange': ('exchange', 'exch'),
    'acc_utc': ('acceptance_utc', 'accepted_utc', 'acc_utc', 'acceptance_time_utc'),
    'acc_ny': ('acceptance_ny', 'accepted_ny', 'acc_ny', 'acceptance_time_ny'),
    'report_date': ('report_date', 'reportdate', 'period_of_report'), 'items': ('items', 'form_items'),
    'filing_date': ('filing_date', 'filingdate', 'filed'), 'form': ('form', 'form_type'),
    'reason': ('drop_reason', 'reasons', 'reason', 'drop'),
}
OPTIONAL_EVENT_COLUMNS = ('acc_ny', 'items', 'filing_date', 'form', 'reason')
DELIST_COLUMNS = {'sid': ('sid',), 'last': ('last_day', 'last_trading_day', 'last_date', 'last'),
                  'reason': ('reason',), 'exchange': ('exchange', 'exch')}
SPREAD_COLUMNS = {'from': ('date_from', 'year_from', 'from', 'start'),
                  'to': ('date_to', 'year_to', 'to', 'end'),
                  'dv_from': ('dv_from', 'dv_lo', 'dv_min'), 'dv_to': ('dv_to', 'dv_hi', 'dv_max'),
                  'bps': ('half_spread_bps', 'bps', 'bps_per_side')}
COMMON = frozenset({'common', 'common stock', 'common_stock', 'us common', 'us_common', 'cs'})
NOT_COMMON = frozenset({'', 'adr', 'ads', 'canadian', 'foreign', 'partnership', 'lp', 'fund', 'etf', 'etn',
                        'cef', 'closed-end fund', 'preferred', 'warrant', 'right', 'unit', 'note', 'other',
                        'unknown'})
NYSE = frozenset({'NYSE', 'NEW YORK STOCK EXCHANGE'})
AMEX = frozenset({'AMEX', 'NYSE AMERICAN', 'NYSE MKT', 'NYSEAMERICAN', 'NYSEMKT', 'AMERICAN STOCK EXCHANGE'})
OTHER_EXCHANGE = frozenset({'', 'NYSE ARCA', 'NYSEARCA', 'ARCA', 'BATS', 'CBOE', 'IEX', 'OTC', 'OTCBB',
                            'PINK', 'NONE', 'UNKNOWN', 'OTHER'})
READABLE = frozenset({'ok'})                              # eps.status: figures may be used
UNREADABLE = frozenset({'', 'unreadable', 'missing', 'failed', 'not_found'})      # figures are ignored
TAKEOVER = frozenset({'takeover', 'merger', 'acquired', 'acquisition'})
NO_REASON = frozenset({'', 'unknown', 'none'})
OTHER_DELISTING = NO_REASON | frozenset({'bankruptcy', 'bankrupt', 'removal for cause', 'removal', 'cause',
                                         'for cause'})         # last price minus 30% or 55%
# Reasons in the event file for rules that this program applies itself; rows with only these are kept.
OWN_REASONS = frozenset({'stale', 'not_first', 'repeat', 'repeat_45d', 'quiet_45d', 'no_price', 'no_r',
                         'no_b', 'price_below_5', 'low_volume', 'not_eligible'})
# Reasons about the security or the form: the row can never be an event, but it still counts as a filing.
SECURITY_REASONS = frozenset({'not_common', 'adr', 'canadian', 'partnership', 'fund', 'not_listed', 'otc',
                              'no_sid', 'no_symbol', 'not_8k', 'other_share_class'})


@dataclass(frozen=True)
class Inputs:
    """Paths of the frozen input. Optional files may be None; the tests that need them are then left out."""
    bars: pathlib.Path
    events: pathlib.Path
    delist: pathlib.Path
    eps: pathlib.Path
    irx: pathlib.Path
    spread: pathlib.Path
    companies: pathlib.Path
    securities: pathlib.Path | None = None
    spy_dividends: pathlib.Path | None = None
    factors: pathlib.Path | None = None

    def files(self) -> list[pathlib.Path]:
        rest = [v for k, v in self.__dict__.items() if k != 'bars' and v is not None]
        return [*sorted(self.bars.glob('bars_*.parquet')), *rest]


@dataclass(frozen=True)
class Loaded:
    market: Market
    filings: pd.DataFrame
    eps: pd.DataFrame
    notes: dict[str, object]


def rename(df: pd.DataFrame, names: dict[str, tuple[str, ...]],
           optional: tuple[str, ...] = ()) -> pd.DataFrame:
    lower = {c.lower(): c for c in df.columns}
    out = {}
    for std, options in names.items():
        found = next((lower[o] for o in options if o in lower), None)
        if found is None and std not in optional:
            raise KeyError(f'column for {std!r} not found; file has {list(df.columns)}')
        if found is not None:
            out[std] = df[found]
    return pd.DataFrame(out)


def refuse_closed(days: pd.Series | np.ndarray, what: str) -> None:
    d = np.asarray(days, 'datetime64[D]')
    d = d[~np.isnat(d)]
    if len(d) and d.max() >= FIRST_CLOSED_DAY:
        raise ClosedHoldoutError(f'{what}: {int(np.sum(d >= FIRST_CLOSED_DAY))} rows dated 2021 or later')


def exchange_name(x: pd.Series) -> pd.Series:
    """NYSE, AMEX, NASDAQ or '' (NYSE Arca and other places that do not count)."""
    u = x.astype('string').fillna('').astype(str).str.upper().str.strip()
    nasdaq = u.str.startswith('NASDAQ')
    known_values(u[~nasdaq], NYSE | AMEX | OTHER_EXCHANGE, 'exchange')
    name = np.where(nasdaq, 'NASDAQ', np.where(u.isin(AMEX), 'AMEX', np.where(u.isin(NYSE), 'NYSE', '')))
    return pd.Series(name, index=x.index)


def loss(exchange: pd.Series) -> np.ndarray:
    """Loss on a delisting that is not a takeover. An exchange that is not known counts as Nasdaq."""
    return np.where(exchange.isin(['NYSE', 'AMEX']), HAIRCUT_OTHER, HAIRCUT_NASDAQ)


def sid_text(x: pd.Series) -> pd.Series:
    """Security numbers as text, '' if there is none. A column of whole numbers with a gap is read as 1001.0,
    which would match no price."""
    if pd.api.types.is_float_dtype(x):
        x = x.astype('Int64')
    return x.astype('string').fillna('').astype(object)


def known_values(x: pd.Series, allowed: frozenset[str], what: str) -> None:
    unknown = sorted(set(x) - allowed)
    if unknown:
        raise ValueError(f'{what}: values that adapter.py does not know: {unknown}')


def is_common(category: pd.Series) -> pd.Series:
    c = category.astype('string').fillna('').astype(str).str.lower().str.strip()
    known_values(c, COMMON | NOT_COMMON, 'category')
    return c.isin(COMMON)


def read_eps(path: pathlib.Path) -> tuple[pd.DataFrame, dict[str, int]]:
    """Figures of releases that were read from a table (section 12a, reading 1). Those of all others are
    removed, even if the file has some; so is every net income: the fallback of section 3 is not used."""
    e = pd.read_parquet(path)
    status = e.status.astype('string').fillna('').astype(str).str.lower().str.strip()
    known_values(status, READABLE | UNREADABLE, 'eps status')
    if 'method' not in e:
        raise KeyError("the earnings file has no column 'method'; section 12a counts only 'table:...'")
    table = e.method.astype('string').fillna('').str.startswith('table:').astype(bool)
    figures = ['eps', 'eps_year_ago']
    e[figures] = e[figures].astype(float).where(status.isin(READABLE) & table, np.nan)
    e[['net_income', 'net_income_year_ago']] = np.nan
    e['accession'] = e.accession.astype(str)
    if e.accession.duplicated().any():
        raise ValueError('two rows of earnings figures for one filing')
    return e, status.where(table, status + ', not from a table').value_counts().to_dict()


def read_filings(path: pathlib.Path, until: np.datetime64) -> tuple[pd.DataFrame, dict[str, object]]:
    e = rename(pd.read_parquet(path), EVENT_COLUMNS, OPTIONAL_EVENT_COLUMNS)
    utc = pd.to_datetime(e.acc_utc, utc=True)
    ny = utc.dt.tz_convert('America/New_York').dt.tz_localize(None)
    if 'acc_ny' in e:
        given = pd.to_datetime(e.acc_ny)
        given = given.dt.tz_localize(None) if given.dt.tz is not None else given
        wrong = int(((given - ny).abs() > pd.Timedelta('1s')).sum())
        if wrong:
            raise ValueError(f'{wrong} rows where UTC and New York acceptance times do not agree')
    known = utc.notna().to_numpy()
    acc_day = ny.dt.normalize()
    filed = pd.to_datetime(e.filing_date) if 'filing_date' in e else acc_day
    if 'filing_date' not in e and not known.all():
        raise KeyError('some acceptance times are missing and there is no filing date')
    if np.any(~known & filed.isna().to_numpy()):
        raise ValueError('a filing has neither an acceptance time nor a filing date')
    day = acc_day.where(known, filed).to_numpy().astype('datetime64[D]')
    refuse_closed(day, 'event file')
    reasons = e.reason.fillna('').astype(str) if 'reason' in e else pd.Series('', index=e.index)
    parts = reasons.map(lambda r: frozenset(x.strip().lower() for x in re.split(r'[;|,]', r) if x.strip()))
    known_values(pd.Series(sorted(frozenset().union(*parts)), dtype=object), OWN_REASONS | SECURITY_REASONS,
                 'drop reason')
    out = pd.DataFrame({
        'accession': e.accession.astype(str), 'cik': e.cik.astype(np.int64),
        'name': sid_text(e.sid), 'known': known,
        'acc_ns': utc.astype('datetime64[ns, UTC]').astype('int64').where(known, 0),
        'filing_day': filed.where(filed.notna(), acc_day).to_numpy().astype('datetime64[s]'),
        'report_day': pd.to_datetime(e.report_date, errors='coerce').to_numpy().astype('datetime64[s]'),
        'is_8k': (e.form.astype(str).str.strip() == '8-K') if 'form' in e else True,
        'exchange': exchange_name(e.exchange), 'common': is_common(e.category)})
    out['allowed'] = out.common & (out.exchange != '') & ~parts.map(lambda p: bool(p & SECURITY_REASONS))
    if 'items' in e and not e['items'].astype(str).str.contains('2.02', regex=False).all():
        raise ValueError('the event file has rows without Item 2.02')
    notes = {'reasons': reasons.value_counts().to_dict(), 'unknown acceptance time': int(np.sum(~known))}
    return out[day <= min(until, EVENT_TO)].reset_index(drop=True), notes


def read_bars(folder: pathlib.Path, sess: Sessions, first_year: int, until: np.datetime64,
              wanted: set[str]) -> tuple[np.ndarray, int, Bars, dict[str, object]]:
    """Reads only the years needed, and of the last year only days up to `until`."""
    files = {int(f.stem.split('_')[1]): f for f in folder.glob('bars_*.parquet')}
    if any(y >= 2021 for y in files):
        raise ClosedHoldoutError('the price folder holds a file of 2021 or later')
    last_year = int(str(until)[:4])
    use = [files[y] for y in sorted(files) if first_year <= y <= last_year]
    if len(use) != last_year - first_year + 1:
        raise FileNotFoundError(f'price files missing between {first_year} and {last_year}')
    con = duckdb.connect()
    con.execute("set threads=4; set memory_limit='2GB'")
    names = [f.as_posix() for f in use]
    top = con.execute('select max(d)::date from read_parquet(?)', [names]).fetchone()[0]
    refuse_closed(np.array([top], 'datetime64[D]'), 'price files')
    bad = con.execute('select distinct symbol from read_parquet(?) where symbol in (select unnest(?))',
                      [names, sorted(BANNED)]).fetchall()
    if bad:
        raise ValueError(f'Nasdaq-100 products in the price files: {bad}')
    spy = con.execute("select distinct sid::varchar from read_parquet(?) where symbol = 'SPY'",
                      [names]).fetchall()
    if len(spy) != 1:
        raise ValueError(f'SPY must be exactly one security, found {spy}')
    wanted = wanted | {spy[0][0]}
    listed = con.execute('select distinct sid::varchar from read_parquet(?)', [names]).fetchall()
    sids = np.array(sorted(wanted.intersection(r[0] for r in listed)), object)
    con.close()
    code = {s: i for i, s in enumerate(sids)}
    cols: list[tuple[np.ndarray | None, ...]] = []
    dropped = 0
    for f in use:
        t = pq.read_table(f, columns=['sid', 'd', 'open_ok', 'close_ok', 'dv', 'adj'])
        if any(str(t.schema.field(c).type) == 'bool' for c in ('open_ok', 'close_ok')):
            raise TypeError('open_ok and close_ok must be prices, not flags')
        s = pc.cast(t['sid'], 'string').combine_chunks().dictionary_encode()
        lut = np.array([code.get(x, -1) for x in s.dictionary.to_pylist()], np.int64)
        sid = lut[s.indices.to_numpy(zero_copy_only=False)]
        day = pc.cast(t['d'], 'date32').to_numpy().astype('datetime64[D]')
        i = sess.exact(day)
        dropped += int(np.sum((i < 0) & (sid >= 0)))
        ok = (sid >= 0) & (i >= 0) & (day <= until)
        # whole hundredths of a cent: 12.80 may be stored as 12.80000019, and 1280 / 12.80 is 100 shares
        values = (np.round(t[c].to_numpy()[ok].astype(float), 4) if c in ('open_ok', 'close_ok') else
                  t[c].to_numpy()[ok].astype(float) for c in ('open_ok', 'close_ok', 'adj', 'dv'))
        cols.append((sid[ok], i[ok], *values))
    joined = []
    for k in range(6):                                  # one column at a time, to keep the memory peak low
        joined.append(np.concatenate([c[k] for c in cols]))
        cols = [(*c[:k], None, *c[k + 1:]) for c in cols]
    return sids, code[spy[0][0]], Bars.build(*joined), {'bars on days that are not sessions': dropped}


def read_irx(path: pathlib.Path, sess: Sessions) -> np.ndarray:
    """One day's interest: the last known close before that session, in percent a year, / 252."""
    r = json.loads(path.read_text(encoding='utf-8'))['chart']['result'][0]
    sec = np.array(r['timestamp'], np.int64) + int(r['meta'].get('gmtoffset', 0))
    day = sec.astype('datetime64[s]').astype('datetime64[D]')
    refuse_closed(day, '^IRX')
    close = np.array([np.nan if v is None else v for v in r['indicators']['quote'][0]['close']], float)
    ok = np.isfinite(close)
    i = np.searchsorted(day[ok], sess.day, 'left') - 1
    if i.min() < 0:
        raise ValueError('^IRX starts after the first session')
    return close[ok][i] / 100 / 252


def read_spread(path: pathlib.Path) -> SpreadTable:
    s = rename(pd.read_csv(path), SPREAD_COLUMNS)

    def day(x: pd.Series, tail: str) -> np.ndarray:
        text = x.astype(str).str.replace(r'\.0$', '', regex=True)
        return np.array([v + tail if len(v) == 4 else v for v in text], 'datetime64[D]')

    hi = s.dv_to.fillna(np.inf).to_numpy(float)
    lo = s.dv_from.fillna(0).to_numpy(float)
    return SpreadTable(day(s['from'], '-01-01'), day(s['to'], '-12-31'), lo, hi, s.bps.to_numpy(float))


def security_table(inputs: Inputs, filings: pd.DataFrame) -> tuple[pd.DataFrame, str]:
    """One row per sid: cik, exchange, common stock or not. Without a securities file only stocks with
    at least one Item 2.02 filing are known, so the basket would miss the others; the notes say so."""
    if inputs.securities is not None:
        s = pd.read_parquet(inputs.securities)
        s = pd.DataFrame({'name': sid_text(s.sid), 'cik': s.cik.fillna(-1).astype(np.int64),
                          'exchange': exchange_name(s.exchange), 'common': is_common(s.category)})
        s['common'] &= s.exchange != ''
        source = 'securities file'
    else:
        s = filings.loc[filings.name != '', ['name', 'cik', 'exchange']].assign(common=filings.allowed)
        source = 'event file only (stocks that never filed an Item 2.02 are missing)'
    s = s.sort_values(['name', 'common', 'cik'], ascending=[True, False, True], kind='stable')
    return s.drop_duplicates('name').set_index('name'), source


def load(inputs: Inputs, first_year: int, until: np.datetime64) -> Loaded:
    """Nothing after `until` is read into memory. `until` is the last day of the period being tested."""
    if until >= FIRST_CLOSED_DAY:
        raise ClosedHoldoutError('2021 and later is closed')
    sess = nyse()
    filings, notes = read_filings(inputs.events, until)
    table, source = security_table(inputs, filings)
    wanted = set(table.index[table.common]) | set(filings.name[filings.allowed])
    sids, spy, bars, more = read_bars(inputs.bars, sess, first_year, until, wanted)
    index = pd.Index(sids)
    info = table.reindex(index)
    filings['sid'] = index.get_indexer(filings.name)
    d = rename(pd.read_parquet(inputs.delist), DELIST_COLUMNS)
    refuse_closed(d['last'].to_numpy(), 'delisting file')
    reason = d.reason.astype('string').fillna('').astype(str).str.lower().str.replace('[_-]', ' ', regex=True)
    d['reason'] = reason.str.strip()
    known_values(d.reason, TAKEOVER | OTHER_DELISTING, 'delisting reason')
    d['code'] = index.get_indexer(sid_text(d.sid))
    d = d[d.code >= 0]
    if d['last'].isna().any():
        raise ValueError('a delisting has no last trading day')
    if d.code.duplicated().any():
        raise ValueError('two delisting rows for one security')
    last_day = np.full(len(sids), NEVER, np.int64)
    haircut, no_reason = np.zeros(len(sids)), np.zeros(len(sids), bool)
    no_reason[d.code] = d.reason.isin(NO_REASON)
    last_day[d.code] = sess.last_on_or_before(d['last'].to_numpy().astype('datetime64[D]'))
    taken = d.reason.isin(TAKEOVER).to_numpy()
    haircut[d.code] = np.where(taken, 0.0, loss(exchange_name(d.exchange)))
    end = int(sess.last_on_or_before(until))
    # section 12a, reading 10: a series that ends before the loaded data, without a delisting row
    final = _last_session(bars, len(sids))
    silent = (last_day == NEVER) & (final < end) & (np.arange(len(sids)) != spy)
    last_day[silent], no_reason[silent] = final[silent], True
    haircut[silent] = loss(info.exchange)[silent]
    c = pd.read_parquet(inputs.companies, columns=['cik', 'sic']).drop_duplicates('cik').set_index('cik').sic
    cik = info.cik.fillna(-1).to_numpy().astype(np.int64)
    sic = pd.to_numeric(c.reindex(cik), errors='coerce').fillna(-100).to_numpy()
    m = Market(sess, bars, end, sids, spy, info.common.eq(True).to_numpy(bool), cik, last_day, haircut,
               (sic // 100).astype(np.int64), read_spread(inputs.spread), read_irx(inputs.irx, sess),
               no_reason)
    after = bars.first_from(np.arange(len(sids)), np.minimum(last_day, len(sess) - 1) + 1, at_close=True)
    clash = int(np.sum((last_day < NEVER) & (after >= 0)))
    notes |= more | {'common stocks from': source, 'securities loaded': len(sids),
                     'bars loaded': len(bars.key),
                     'securities with bars after their delisting day': clash,
                     'stocks whose bars stop before the end without a delisting row, taken as delisted':
                         int(silent.sum()),
                     'the first 200 of them': sids[silent][:200].tolist()}
    eps, notes['eps status'] = read_eps(inputs.eps)
    return Loaded(m, filings.drop(columns=['name', 'common']), eps, notes)


def _last_session(bars: Bars, n: int) -> np.ndarray:
    """Session of the last bar of each security."""
    i = np.searchsorted(bars.key, (np.arange(n, dtype=np.int64) + 1) * STEP) - 1
    return bars.key[i] % STEP


def read_spy_dividends(path: pathlib.Path, sess: Sessions, after_tax: float = 0.70) -> np.ndarray:
    """csv with `date` (ex-date) and `amount` in USD, or the Yahoo JSON. 30% tax is taken off here."""
    if path.suffix == '.json':
        r = json.loads(path.read_text(encoding='utf-8'))['chart']['result'][0]
        v = r['events']['dividends'].values()
        day = np.array([x['date'] for x in v], 'datetime64[s]').astype('datetime64[D]')
        amount = np.array([x['amount'] for x in v], float)
    else:
        s = pd.read_csv(path)
        day, amount = s.date.to_numpy().astype('datetime64[D]'), s.amount.to_numpy(float)
    refuse_closed(day, 'SPY dividends')
    i = sess.exact(day)
    if np.any((i < 0) & (day >= sess.day[0])):
        raise ValueError('an ex-date is not a session')
    out = np.zeros(len(sess))
    np.add.at(out, i[i >= 0], amount[i >= 0] * after_tax)
    return out


def read_factors(path: pathlib.Path, sess: Sessions) -> np.ndarray:
    """csv in percent a day with columns date, mktrf, smb, umd (Kenneth French library, made by the lead)."""
    s = pd.read_csv(path)
    day = pd.to_datetime(s.date.astype(str)).to_numpy().astype('datetime64[D]')
    refuse_closed(day, 'factor file')
    i = sess.exact(day)
    out = np.full((len(sess), 3), np.nan)
    out[i[i >= 0]] = s[['mktrf', 'smb', 'umd']].to_numpy(float)[i >= 0] / 100
    return out
