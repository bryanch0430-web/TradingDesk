"""Sessions around an 8-K, from its acceptance second and the report date printed on the form. Dates only."""

import cal
import numpy as np
import pandas as pd

PRE, IN, AFTER, CLOSED = 'before_open', 'in_session', 'after_close', 'no_session_day'


def timing(accepted_ny: pd.Series, report: pd.Series) -> pd.DataFrame:
    """One row per event, in input order. Session columns are indices into cal.days().

    accepted_ny  naive New York wall time; report  date on the form, NaT when missing
    session      before 09:30 / 09:30:00 to the last second before the close / from the close on / no session
    r            first session whose close comes strictly after acceptance
    lag          sessions s with report < s <= acceptance date (negative when the report date is later)
    base         report date = acceptance date: last close at or before acceptance (r - 1);
                 earlier report date: last close before the report date
    base_d0      last close before the report date, whatever the clock says (never later than base)
    entry        session after r
    """
    day, close = cal.days(), cal.sessions()[2]
    acc = accepted_ny.to_numpy('datetime64[s]')
    ad = acc.astype('datetime64[D]')
    sec = (acc - ad).astype(int)
    rep = report.to_numpy('datetime64[D]')
    i = cal.first_on_or_after(ad)
    open_day = day[i] == ad
    after = open_day & (sec >= close[i] * 60)
    r = i + after
    session = np.select([~open_day, sec < 570 * 60, ~after], [CLOSED, PRE, IN], AFTER)
    has = ~np.isnat(rep)
    safe = np.where(has, rep, ad)
    lag = np.where(has, cal.sessions_between(safe, ad), 0)
    base = np.where(safe < ad, cal.last_before(safe), r - 1)
    base_d0 = np.minimum(base, cal.last_before(safe))
    drop = np.select([~has, safe > ad, lag > 1], ['no_report_date', 'report_after_acceptance', 'stale'], '')
    return pd.DataFrame(
        {
            'session': session,
            'r': r,
            'lag': lag,
            'base': base,
            'base_d0': base_d0,
            'entry': r + 1,
            'timing_drop': drop,
        },
        index=accepted_ny.index,
    )


def repeats(cik: pd.Series, accepted_ny: pd.Series, accession: pd.Series, window: int = 45) -> pd.DataFrame:
    """Days since the previous event of the company (literal reading) and whether the greedy reading drops it.

    literal: any earlier event within `window` calendar days, kept or not.
    greedy:  an earlier KEPT event within `window` calendar days.
    """
    d = pd.DataFrame({'cik': cik, 't': accepted_ny, 'a': accession}).sort_values(['cik', 't', 'a'])
    x = d.t.to_numpy('datetime64[D]').astype(int)
    c = d.cik.to_numpy()
    prev = np.full(len(d), -1)
    if len(d) > 1:
        same = c[1:] == c[:-1]
        prev[1:] = np.where(same, x[1:] - x[:-1], -1)
    greedy = np.zeros(len(d), bool)
    last_c, last_x = None, 0
    for k, (ci, xi) in enumerate(zip(c, x, strict=True)):
        if ci == last_c and xi - last_x <= window:
            greedy[k] = True
        else:
            last_c, last_x = ci, xi
    out = pd.DataFrame(
        {'prev_days': prev, 'repeat': (prev >= 0) & (prev <= window), 'repeat_greedy': greedy}, d.index
    )
    return out.reindex(cik.index)
