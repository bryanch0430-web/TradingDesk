"""Filings -> dated events -> eligible events with EAR -> signals (section 3)."""
from collections.abc import Mapping

import numpy as np
import pandas as pd

from .config import (
    EVENT_FROM,
    EVENT_TO,
    MIN_CLOSE,
    MIN_DOLLAR_VOLUME,
    MIN_THRESHOLD_EVENTS,
    MIN_TRADED,
    QUIET_DAYS,
    Setting,
)
from .market import Market
from .sessions import Sessions


def new_york_day(ns: np.ndarray) -> np.ndarray:
    local = pd.DatetimeIndex(pd.to_datetime(ns, unit='ns', utc=True)).tz_convert('America/New_York')
    return local.tz_localize(None).to_numpy().astype('datetime64[D]')


def date_events(known: np.ndarray, acc_ns: np.ndarray, filing_day: np.ndarray, report_day: np.ndarray,
                sess: Sessions) -> dict[str, np.ndarray]:
    """Base session b, reaction session R and the distance in sessions from report date to acceptance.

    known time   : R = first close strictly after acceptance; last close strictly before acceptance.
    unknown time : as if accepted after the close of the filing date, so R = the session after that date.
    distance k   : sessions s with report date < s <= acceptance date. k = 1 moves b before the report date.
    """
    day = np.where(known, new_york_day(np.where(known, acc_ns, 0)), filing_day.astype('datetime64[D]'))
    after = np.where(known, np.searchsorted(sess.close_ns, acc_ns, 'right'), sess.last_on_or_before(day) + 1)
    before = np.where(known, np.searchsorted(sess.close_ns, acc_ns, 'left') - 1, sess.last_on_or_before(day))
    k = sess.last_on_or_before(day) - sess.last_on_or_before(report_day)
    b = np.where(k == 1, sess.last_before(report_day), before)
    return {'day': day, 'R': np.where(after < len(sess), after, -1), 'b': b, 'k': np.maximum(k, 0)}


def not_first_news(cik: np.ndarray, day: np.ndarray, order_ns: np.ndarray,
                   accession: np.ndarray) -> np.ndarray:
    """True if the company had another Item 2.02 filing in the 45 calendar days before (that one may itself be
    a dropped one). Of several filings on one day the first stays."""
    f = pd.DataFrame({'cik': cik, 'day': day.astype('datetime64[D]').astype(np.int64), 'ns': order_ns,
                      'acc': accession, 'row': np.arange(len(cik))})
    f = f.drop_duplicates(['cik', 'acc'], keep='first')
    f = f.sort_values(['cik', 'day', 'ns', 'acc'], kind='stable')
    same = f.cik.to_numpy()[1:] == f.cik.to_numpy()[:-1]
    gap = np.r_[False, same & (np.diff(f.day.to_numpy()) <= QUIET_DAYS)]
    late = {(c, a) for c, a in zip(f.cik[gap], f.acc[gap], strict=True)}
    return np.fromiter(((c, a) in late for c, a in zip(cik, accession, strict=True)), bool, len(cik))


def surprise(eps: pd.DataFrame, accession: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """'eps', 'unreadable' or 'not_read' (no row at all), and whether the figure rose."""
    e = eps.set_index('accession').reindex(accession)
    now, ago = e.eps.to_numpy(float), e.eps_year_ago.to_numpy(float)
    has = np.isfinite(now) & np.isfinite(ago)
    read = np.isin(accession.astype(str), eps.accession.to_numpy().astype(str))
    return np.where(has, 'eps', np.where(read, 'unreadable', 'not_read')), has & (now > ago)


def build_events(filings: pd.DataFrame, eps: pd.DataFrame, m: Market,
                 shift: int = 0) -> tuple[pd.DataFrame, dict[str, int]]:
    """All eligible events. `shift` moves b and R by that many sessions (fake dates, test 7)."""
    f = filings.reset_index(drop=True)
    known = f.known.to_numpy(bool)
    d = date_events(known, f.acc_ns.to_numpy(np.int64), f.filing_day.to_numpy(), f.report_day.to_numpy(),
                    m.sess)
    f = f.assign(day=d['day'], b=d['b'], R=d['R'], k=d['k'])
    order = np.where(known, f.acc_ns, np.iinfo(np.int64).max)      # unknown time: last of its day
    f['repeat'] = not_first_news(f.cik.to_numpy(), d['day'], order, f.accession.to_numpy())
    funnel = {'rows': len(f)}

    def keep(name: str, ok: np.ndarray) -> None:
        nonlocal f
        funnel['drop: ' + name] = int(len(f) - np.count_nonzero(ok))
        f = f[ok].reset_index(drop=True)

    keep('not a form 8-K with Item 2.02', f.is_8k.to_numpy(bool))
    keep('outside 2004-08-23 to 2020-12-31', ((f.day >= EVENT_FROM) & (f.day <= EVENT_TO)).to_numpy())
    keep('not a listed US common stock', f.allowed.to_numpy(bool) & (f.sid >= 0).to_numpy())
    keep('no report date', f.report_day.notna().to_numpy())
    keep('stale', (f.k <= 1).to_numpy())
    keep('not first news', ~f.repeat.to_numpy(bool))
    keep('no session', ((f.R >= 0) & (f.b >= 0)).to_numpy())
    f['b'], f['R'] = f.b + shift, f.R + shift
    f['real'] = shift == 0
    keep('after the loaded prices', ((f.R <= m.end) & (f.b >= 0)).to_numpy())
    f['dv60'], f['traded60'] = m.bars.liquidity(f.sid.to_numpy(), f.b.to_numpy())
    f = f.sort_values(['cik', 'accession', 'dv60', 'sid'], ascending=[True, True, False, True], kind='stable')
    keep('other share class', ~f.duplicated(['cik', 'accession'], keep='first').to_numpy())
    keep('same stock, second company number', ~f.duplicated(['accession', 'sid'], keep='first').to_numpy())
    sid, b, r = f.sid.to_numpy(), f.b.to_numpy(), f.R.to_numpy()
    c0, c1 = _close(m, sid, b), _close(m, sid, r)
    f['close_b'] = c0[0]
    f['ear'] = c1[1] / c0[1] - _close(m, m.spy, r)[1] / _close(m, m.spy, b)[1]
    keep('close at b missing or below 5', (f.close_b >= MIN_CLOSE).to_numpy())
    keep('fewer than 55 of 60 days', (f.traded60 >= MIN_TRADED).to_numpy())
    keep('volume below 10 million', (f.dv60 >= MIN_DOLLAR_VOLUME).to_numpy())
    keep('no price on R', np.isfinite(f.ear.to_numpy(float)))
    keep('after the last trading day', m.last_day[f.sid.to_numpy()] >= f.R.to_numpy())    # reading 20
    f['kind'], f['up'] = surprise(eps, f.accession.to_numpy())
    f['quarter'] = m.sess.quarter[f.R.to_numpy()]
    funnel['eligible'] = len(f)
    return f.sort_values(['R', 'accession', 'sid'], kind='stable').reset_index(drop=True), funnel


def _close(m: Market, sid: np.ndarray | int, t: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Closing price of that very day, unadjusted and split-corrected (nan if there is none)."""
    row = m.bars.at(np.broadcast_to(sid, np.shape(t)), t)
    p = np.where(row >= 0, m.bars.close[row], np.nan)
    return p, p * m.bars.adj[row]


def linear_quantile(x: np.ndarray, q: float) -> float:
    s = np.sort(x)
    pos = (len(s) - 1) * q
    lo = int(pos)
    return float(s[lo] + (pos - lo) * (s[min(lo + 1, len(s) - 1)] - s[lo]))


def thresholds(events: pd.DataFrame, q: float) -> dict[int, float]:
    """Quarter -> cut-off, taken from the eligible events with R in the quarter before."""
    return {int(k) + 1: linear_quantile(g.to_numpy(float), q)
            for k, g in events.groupby('quarter').ear if len(g) >= MIN_THRESHOLD_EVENTS}


class NotReadError(RuntimeError):
    """Events above the cut-off whose press release was never read (section 12a, reading 26)."""

    def __init__(self, rows: pd.DataFrame) -> None:
        self.rows = rows
        names = sorted(set(rows.accession))
        super().__init__(f'{len(names)} filings are above the cut-off and have no row in eps.parquet: '
                         + ' '.join(names))


def above(events: pd.DataFrame, s: Setting, cuts: Mapping[int, float] | None = None) -> pd.DataFrame:
    """Events whose EAR is above the cut-off of their quarter and above zero, whatever the earnings."""
    cuts = thresholds(events, s.quantile) if cuts is None else cuts
    thr = np.array([cuts.get(int(q), np.nan) for q in events.quarter], float)
    ear = events.ear.to_numpy(float)
    return events.assign(threshold=thr)[(ear > thr) & (ear > 0)].reset_index(drop=True)


def signals(a: pd.DataFrame, group: str) -> pd.DataFrame:
    """The rows of `above` with the wanted earnings. Stops if a release that is needed was never read."""
    if group == 'any':
        return a
    lost = (a.kind == 'not_read').to_numpy()
    if lost.any():
        raise NotReadError(a[lost])
    ok = a.kind == 'unreadable' if group == 'unreadable' else (a.kind == 'eps') & (a.up == (group == 'up'))
    return a[ok].reset_index(drop=True)
