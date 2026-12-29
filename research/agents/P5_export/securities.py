"""securities.parquet: one row for every security of the panel, and the word of a security on a given day.

The word starts from the vendor's master, hand/categories.csv comes first where it applies. Two facts of the SEC
narrow 'common': incorporation in Canada, and a partnership by the company's legal name of that day (reading 23).
"""

import numpy as np
import pandas as pd

import cal
from config import HAND, lost_hand_lines
from mapping import STOCK_KINDS
from words import Companies, exchange_word, master_word, mode_later

STEP = 63  # sessions between the days on which a security's word is read
KEEP_SECOND = ('GOOG', 'GOOGL')  # both classes trade without a dot


def second_lines(chain: pd.DataFrame) -> pd.Series:
    """The master's notes, units and strangers filed under a company (DUKB, AIZP): a plain symbol that no filer ever
    used, trading at the same time as the security of the same permaticker that a filer did use."""
    c = chain[['sid', 'symbol', 'kind', 'permaticker', 'cik_zip', 's0', 's1']].reset_index(names='row')
    known = c[c.cik_zip.notna() & c.permaticker.notna()]
    x = c[c.cik_zip.isna() & c.kind.eq('plain')].merge(known, on='permaticker', suffixes=('', '_o'))
    x = x[x.sid.ne(x.sid_o) & ~x.symbol.isin(KEEP_SECOND)]
    over = x[['s1', 's1_o']].min(axis=1) - x[['s0', 's0_o']].max(axis=1)
    return pd.Series(chain.index.isin(x.row[over >= 5]), chain.index)


def with_words(chain: pd.DataFrame) -> pd.DataFrame:
    """Adds to every stretch: `base` (our category word before SEC facts), `ex` (exchange word), `by_hand`."""
    h = pd.read_csv(HAND / 'categories.csv', parse_dates=['first', 'last'], keep_default_na=False)
    c = chain.copy()
    c['base'] = [master_word(x) for x in c.category]
    c['ex'] = [exchange_word(e, s) if w else '' for e, s, w in zip(c.exchange, c.symbol, c.base, strict=True)]
    lines = second_lines(c) | ~c.kind.isin(STOCK_KINDS)  # .Z and the like: certificates, notes
    c.loc[lines & c.base.eq('common'), 'base'] = 'other'
    c['by_hand'] = False
    for r in h.itertuples():
        hit = c.symbol.eq(r.symbol) & c.first_d.between(r.first, r.last)
        if r.only_without_master:
            hit &= c.category.isna()
        if not hit.any():
            lost_hand_lines(f'hand/categories.csv: {r.symbol} matches nothing in the panel')
        c.loc[hit, ['base', 'by_hand']] = [r.category, True]
        c.loc[hit, 'ex'] = r.exchange or exchange_word(None, r.symbol)
        if not r.only_without_master and not r.exchange:
            c.loc[hit, 'ex'] = [exchange_word(e, s) for e, s in zip(c.exchange[hit], c.symbol[hit], strict=True)]
    return c


def filers(chain: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """SEC number of each security: filer of its last event, else the ticker table's filer, else the master's company.

    When the ticker table's filer and the master disagree and that filer trades on elsewhere, the master is right:
    the symbol was carried to a time when another company used it. A number of the master alone is doubtful when the
    company trades under another symbol at that time and the master knows only one class.
    """
    one = chain.sort_values('s1').drop_duplicates('sid', keep='last').set_index('sid')
    good = events[events.sid.notna()].sort_values(['filing_date', 'accession'])
    last = good.drop_duplicates('sid', keep='last').set_index(good.drop_duplicates('sid', keep='last').sid.astype(int))
    end = one.groupby('cik_zip').s1.max()
    wrong = one.cik_master.notna() & one.cik_zip.ne(one.cik_master) & (one.cik_zip.map(end) > one.s1 + 5)
    x = pd.DataFrame({'event': last.cik.reindex(one.index).astype(float), 'filer': one.cik_zip.mask(wrong)})
    x['master'] = one.cik_master
    x['cik'] = x.event.fillna(x.filer).fillna(x.master)
    x['src'] = np.select([x.event.notna(), x.filer.notna(), x.master.notna()], ['event', 'filer', 'master'], '')
    x['n_events'] = good.groupby(good.sid.astype(int)).size().reindex(one.index).fillna(0).astype(int)
    return x


def table(chain: pd.DataFrame, events: pd.DataFrame, facts: Companies) -> pd.DataFrame:
    """chain from `with_words`. One row per sid; the category is the one of most of its days."""
    who = filers(chain, events)
    near = {}
    for sid, g in events[events.sid.notna()].sort_values('k').groupby('sid'):
        near[int(sid)] = (g.k.to_numpy(), g.cik.to_numpy())
    day = cal.days()
    rows = []
    for sid, g in chain.sort_values(['sid', 's0']).groupby('sid', sort=True):
        cik, words = who.cik.get(sid), []
        for a, b, base, cp in zip(g.s0, g.s1, g.base, g['cik'] if 'cik' in g.columns else [cik] * len(g), strict=True):
            points = np.unique(np.r_[np.arange(a, b, STEP), b])
            if base != 'common':
                words += [base or 'other'] * len(points)
                continue
            for p in points:
                c = cp if pd.notna(cp) else cik
                if pd.isna(cp) and sid in near:
                    at, num = near[sid]
                    c = num[np.abs(at - p).argmin()]
                words.append(facts.word(c, str(day[p]), base))
        x = g.iloc[-1]
        rows.append((sid, cik, x.symbol, mode_later(words), x.ex, len(set(words)) > 1))
    d = pd.DataFrame(rows, columns=['sid', 'cik', 'symbol', 'category', 'exchange', 'mixed'])
    d['is_common'] = d.category.eq('common') & d.exchange.ne('')
    return d.merge(who[['src', 'n_events']], left_on='sid', right_index=True, how='left')
