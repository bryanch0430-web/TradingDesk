"""delist.parquet: why the series of a common stock ends for good, in the words of the format page.

Repaired copy of P3's delist.py. No price is read. In order of weight:
  hand/delist.csv   cases read one by one (key: symbol and last day)
  goes_on           the same company trades on: same symbol again within 180 days, another symbol around the last day,
                    another class, or the panel cut one series into two sids: 'takeover' (readings 22 and 25)
  SEC filings of the company from 120 days before to 30 days after the last day:
    merger papers with a removal from listing (reading 25)   takeover
    8-K item 1.03 (item 3 before 2004-08-23)                 bankruptcy
    8-K item 2.01 or 5.01 (items 2 and 1), see `doubtful`    takeover
    merger papers alone                                      takeover
    8-K item 3.01 alone                                      cause
    a Form 25 or 15 alone, or nothing                        unknown
A bankruptcy is never turned into 'goes_on' by a later series of the same company, and a delisting notice only by a
later series that is itself a listed stock (not by a few bars over the counter).
"""

import numpy as np
import pandas as pd

import cal
from config import HAND, OUT, db, lost_hand_lines

BEFORE, AFTER, DOCS, GAP = 120, 30, 365, 180
MERGER_FORMS = ('DEFM14A', 'DEFM14C', 'PREM14A', 'PREM14C', 'SC TO-T', 'SC 14D9', 'SC 13E3')
LAST = np.datetime64('2020-12-31')
WORD = {
    'goes_on': 'takeover',
    'merger': 'takeover',
    'acquisition': 'takeover',
    'acquisition_docs': 'takeover',
    'bankruptcy': 'bankruptcy',
    'delisting_notice': 'cause',
    'form_25_15': 'unknown',
    'nothing': 'unknown',
    'no_company_number': 'unknown',
}


def ends(chain: pd.DataFrame, sec: pd.DataFrame) -> pd.DataFrame:
    """Last stretch of every security that ends before the last session. sec: `securities.table`."""
    d = chain.sort_values(['sid', 's1']).drop_duplicates('sid', keep='last').set_index('sid')
    day = cal.days()
    d['s0'] = chain.groupby('sid').s0.min()
    d['first_day'], d['last_day'] = day[d.s0].astype('datetime64[s]'), day[d.s1].astype('datetime64[s]')
    d = d[day[d.s1] < LAST][['symbol', 'name', 'permaticker', 's0', 's1', 'first_day', 'last_day']]
    s = sec.set_index('sid')
    return d.join(s[['cik', 'src', 'category', 'exchange', 'n_events']]).reset_index()


def goes_on(d: pd.DataFrame, chain: pd.DataFrame, sec: pd.DataFrame) -> pd.DataFrame:
    """How the company trades on after the end, if it does."""
    o = chain.groupby('sid').agg(s0=('s0', 'min'), s1=('s1', 'max'), sid0=('sid0', 'first')).reset_index()
    last = chain.sort_values('s1').drop_duplicates('sid', keep='last').set_index('sid')
    first = chain.sort_values('s0').drop_duplicates('sid').set_index('sid')
    o['symbol'], o['permaticker'] = o.sid.map(first.symbol), o.sid.map(last.permaticker)
    o['cik'], o['stock'] = o.sid.map(sec.set_index('sid').cik), o.sid.map(sec.set_index('sid').category).ne('other')
    c = db()
    c.register(
        'd', d.assign(sid0=d.sid.map(o.set_index('sid').sid0))[['sid', 'sid0', 'symbol', 'cik', 'permaticker', 's1']]
    )
    c.register('o', o)
    same = '(o.cik = d.cik or o.permaticker = d.permaticker)'
    # a piece without any company number: the same symbol again within 40 sessions is taken as the same stock
    blank = """(o.symbol = d.symbol and o.s0 between d.s1 + 1 and d.s1 + 40 and
                (coalesce(o.cik::varchar, o.permaticker) is null or coalesce(d.cik::varchar, d.permaticker) is null))"""
    q = c.execute(f"""select d.sid,
        min(o.s0) filter (o.symbol = d.symbol and o.s0 > d.s1 and ({same} or {blank})) resume,
        arg_min(o.stock, o.s0) filter (o.symbol = d.symbol and o.s0 > d.s1 and ({same} or {blank})) resume_stock,
        bool_or({same} and o.stock and o.s0 <= d.s1 - 20 and o.s1 > d.s1 + 5) other_class,
        bool_or({same} and o.stock and o.symbol <> d.symbol and o.s0 between d.s1 - 19 and d.s1 + 25
                and o.s1 > d.s1 + 5) renamed,
        bool_or(o.sid0 = d.sid0 and o.s0 between d.s1 and d.s1 + 25) cut,
        arg_min(o.sid, abs(o.s0 - d.s1)) filter (o.s1 > d.s1 + 5 and (o.stock or o.sid0 = d.sid0)) next_sid
        from (select d.sid, o.sid other from d join o using (cik) union
              select d.sid, o.sid from d join o using (permaticker) union
              select d.sid, o.sid from d join o using (sid0) union
              select d.sid, o.sid from d join o using (symbol) where {blank}) u
        join d using (sid) join o on o.sid = u.other where o.sid <> d.sid group by 1""").df()
    q = q.set_index('sid').reindex(d.sid)
    day = cal.days()
    s2 = q.resume.fillna(0).astype(int).to_numpy()
    d['resumes_on'] = pd.Series(day[s2].astype('datetime64[s]'), d.index).where(s2 > 0)
    flag = {k: q[k].eq(True).fillna(False).to_numpy(bool) for k in ('other_class', 'renamed', 'cut')}
    gap = ((d.resumes_on - d.last_day).dt.days <= GAP).to_numpy()
    d['how'] = np.select(
        [flag['cut'], gap, flag['renamed'], flag['other_class']], ['cut', 'gap', 'renamed', 'class'], ''
    )
    # the later bars belong to no listed stock of the master: trading over the counter after a removal
    d['off_list'] = d.how.eq('gap') & q.resume_stock.eq(False).fillna(False).to_numpy(bool)
    d['next_sid'] = pd.Series(q.next_sid.to_numpy(), d.index).where(d.how.ne('')).astype('Int64')
    return d


def evidence(d: pd.DataFrame, items: pd.DataFrame) -> pd.DataFrame:
    """Days from the last day to the nearest filing of each kind (null when none lies in its window)."""
    c = db()
    c.register('d', d.loc[d.cik.notna(), ['sid', 'cik', 'last_day']].astype({'cik': 'int64'}))
    c.register('i', items)
    item = "form = '8-K' and (list_contains(codes, '{}') or (old and list_contains(codes, '{}')))"
    kinds = {
        'd_103': (item.format('1.03', '3'), -BEFORE, AFTER),
        'd_201': (item.format('2.01', '2'), -BEFORE, AFTER),
        'd_501': (item.format('5.01', '1'), -BEFORE, AFTER),
        'd_301': (item.format('3.01', '3.01'), -BEFORE, AFTER),
        'd_docs': (f'form in {MERGER_FORMS}', -DOCS, AFTER),
        'd_425': ("form = '425'", -DOCS, AFTER),
        'd_25': ("form in ('25', '25-NSE')", -15, AFTER),
        'd_15': ("form like '15%'", -15, AFTER),
        'd_late': ("form like 'NT 10%'", -DOCS, AFTER),
    }
    cols = ', '.join(
        f'arg_min(dd, abs(dd)) filter ({w} and dd between {a} and {b}) {k}' for k, (w, a, b) in kinds.items()
    )
    q = f"""with j as (select d.sid, i.form, string_split(replace(i.items, ' ', ''), ',') codes,
                         i.filed::varchar < '2004-08-23' old,
                         date_diff('day', d.last_day::date, i.filed::date) dd from d join i on i.cik = d.cik)
            select sid, {cols} from j where dd between -{DOCS} and {AFTER} group by sid"""
    return d.merge(c.execute(q).df(), on='sid', how='left')


def doubtful(d: pd.DataFrame) -> pd.Series:
    """One takeover item beside a delisting notice and no merger papers: usually the sale of a business or a change
    of control before a failure. A closing files both on one day, 0 to 4 days after the last trade."""
    one = d.d_201.notna() ^ d.d_501.notna()
    item = d.d_201.fillna(d.d_501)
    closing = item.eq(d.d_301).fillna(False) & item.between(0, 4).fillna(False)
    return one & d.d_301.notna() & d.d_docs.isna() & d.d_425.isna() & ~closing.astype(bool)


def classify(d: pd.DataFrame) -> pd.DataFrame:
    h = {k: d[k].notna() for k in ('d_103', 'd_201', 'd_501', 'd_301', 'd_docs', 'd_425', 'd_25', 'd_15')}
    removed = h['d_25'] | h['d_15']
    closed = d[['d_201', 'd_501']].ge(-5).any(axis=1)  # the closing item comes at the end, not months before
    d['found'] = np.select(
        [
            d.cik.isna(),
            h['d_103'] & (h['d_docs'] | h['d_425']) & removed & closed,
            h['d_103'],
            (h['d_201'] | h['d_501']) & ~doubtful(d),
            h['d_docs'] | (h['d_425'] & removed),
            h['d_301'],
            removed,
        ],
        [
            'no_company_number',
            'merger',
            'bankruptcy',
            'acquisition',
            'acquisition_docs',
            'delisting_notice',
            'form_25_15',
        ],
        'nothing',
    )
    taken = d.found.isin(['merger', 'acquisition', 'acquisition_docs']) & d.how.eq('class')
    failed = d.found.eq('bankruptcy') & d.how.ne('cut') | d.found.eq('delisting_notice') & d.off_list
    d['cause'] = d.found.where(d.how.eq('') | failed | taken, 'goes_on')
    d['reason'] = d.cause.map(WORD)
    return d


def by_hand(d: pd.DataFrame) -> pd.DataFrame:
    """hand/delist.csv: symbol, last_day, reason, evidence. A line that matches no end stops the build."""
    h = pd.read_csv(HAND / 'delist.csv', parse_dates=['last_day']).drop_duplicates(['symbol', 'last_day'])
    m = d.reset_index(names='row').merge(h, on=['symbol', 'last_day'], suffixes=('', '_hand'))
    lost = h[
        ~pd.MultiIndex.from_frame(h[['symbol', 'last_day']]).isin(pd.MultiIndex.from_frame(m[['symbol', 'last_day']]))
    ]
    if len(lost):
        lost_hand_lines(f'hand/delist.csv names ends that the panel does not have:\n{lost.to_string()}')
    d['by_hand'] = d.index.isin(m.row)
    d['reason_by_rule'] = d.reason
    d.loc[m.row, 'reason'] = m.reason_hand.to_numpy()
    d.loc[m.row, 'evidence'] = m.evidence.to_numpy()
    return d


def build(chain: pd.DataFrame, sec: pd.DataFrame) -> pd.DataFrame:
    items = pd.read_parquet(OUT / 'sec_items.parquet')
    return by_hand(classify(evidence(goes_on(ends(chain, sec), chain, sec), items)))
