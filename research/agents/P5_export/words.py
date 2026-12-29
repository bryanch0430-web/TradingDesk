"""The words of the format page: category, exchange, reason. Pure functions on names, places and master words."""

import json
import re

import numpy as np
import pandas as pd

CATEGORIES = ('common', 'partnership', 'canadian', 'adr', 'fund', 'other')
EXCHANGES = ('NYSE', 'AMEX', 'NASDAQ')
REASONS = ('takeover', 'bankruptcy', 'cause', 'unknown')
DROPS = ('', 'no_sid', 'other_share_class', 'wrong_company')
CANADA = {'A0', 'A1', 'A2', 'A3', 'A4', 'A5', 'A6', 'A7', 'A8', 'A9', 'B0', 'Z4'}  # codes of the SEC

# "L.P.", "L P", "LP" at the end of the name or before / , ( ; "Limited Partnership" anywhere. Not "S LP" of a
# longer word: a word border stands before the L.
PARTNERSHIP = re.compile(r'\bL\.? ?P\.?(?=\s*(?:$|[,/(]))|\bLTD\.? PARTNERSHIP\b|\bLIMITED PARTNERSHIP\b', re.I)
ROYALTY = re.compile(r'\bROYALTY (?:TR|TRUST)\b', re.I)
MASTER_EXCHANGE = {
    'NYSE': 'NYSE',
    'AMEX': 'AMEX',
    'NYSEMKT': 'AMEX',
    'NYSE MKT': 'AMEX',
    'NYSE AMERICAN': 'AMEX',
    'NASDAQ': 'NASDAQ',
}


def exchange_word(master: str | None, symbol: str) -> str:
    """Reading 24: the master's word if it is one of the three; else by the length of the symbol without its class."""
    if isinstance(master, str) and master.upper() in MASTER_EXCHANGE:
        return MASTER_EXCHANGE[master.upper()]
    return 'NYSE' if len(symbol.split('.')[0]) <= 3 else 'NASDAQ'


def is_partnership(name: str | None) -> bool:
    return bool(name) and bool(PARTNERSHIP.search(str(name)))


def name_on(day: str, name: str, former: str) -> str:
    """Legal name on `day` (yyyy-mm-dd): the former name with the earliest end on or after the day, else today's.
    A name that began and ended on one day is a slip of the SEC file (CrossAmerica Partners LP for CST Brands)."""
    old = [x for x in json.loads(former or '[]') if x.get('to') and x['to'][:10] >= day]
    old = [x for x in old if (x.get('from') or '')[:10] != x['to'][:10]]
    return min(old, key=lambda x: x['to'])['name'] if old else name


def master_word(category: str | None) -> str:
    """The master's category in our words; '' when it has none."""
    c = category if isinstance(category, str) else ''
    if 'Common Stock' not in c:
        return 'other' if c else ''
    return {'Domestic': 'common', 'ADR': 'adr', 'Canadian': 'canadian'}[c.split()[0]]


class Companies:
    """SEC facts by company number."""

    def __init__(self, table: pd.DataFrame) -> None:
        t = table.drop_duplicates('cik').set_index('cik')
        inc, seat = t.inc.fillna(''), t.seat.fillna('')
        self.in_canada = set(t.index[inc.isin(CANADA) | (inc.eq('') & seat.isin(CANADA))])
        self.name = t.name.fillna('').to_dict()
        self.former = t.former.fillna('[]').to_dict()
        lp = [
            c
            for c, n in self.name.items()
            if is_partnership(n) or PARTNERSHIP.search(self.former[c].replace('"', ' , '))
        ]
        self.maybe_lp = set(lp)
        self.bdc_first = t['bdc_first'].dropna().to_dict() if 'bdc_first' in t.columns else {}
        self.bdc_exit = t['bdc_exit_last'].dropna().to_dict() if 'bdc_exit_last' in t.columns else {}

    def is_bdc(self, cik: int, day: str) -> bool:
        """Reading 33: elected under Investment Company Act via Form N-54A and not withdrawn via N-54C."""
        start = self.bdc_first.get(cik)
        if not isinstance(start, str) or day < start:
            return False
        end = self.bdc_exit.get(cik)
        if isinstance(end, str) and end >= start and day >= end:
            return False
        return True

    def name_on(self, cik: int, day: str) -> str:
        return name_on(day, self.name.get(cik, ''), self.former.get(cik, '[]'))

    def names(self, cik: int) -> list[str]:
        return [self.name.get(cik, ''), *[x['name'] for x in json.loads(self.former.get(cik, '[]'))]]

    def word(self, cik: float | None, day: str, base: str) -> str:
        """Category on a day: `base` is the word of the security itself; only 'common' can be narrowed by SEC facts."""
        if base != 'common' or cik is None or pd.isna(cik):
            return base or 'other'
        cik = int(cik)
        if cik in self.in_canada:
            return 'canadian'
        if self.is_bdc(cik, day):
            return 'fund'
        if cik in self.maybe_lp and is_partnership(self.name_on(cik, day)):
            return 'partnership'
        return 'common'


NOISE = set(
    """inc corp co company corporation incorporated ltd limited llc lp plc holdings holding group the of and trust
bancorp bancshares financial international industries partners new de md nv sa ag tr class com common stock systems
technologies technology energy resources services pharmaceuticals therapeutics bank capital american national first
united global enterprises communications realty properties health healthcare medical oil gas software""".split()
)


def _words(name: str | None) -> set[str]:
    text = re.sub(r'/[A-Za-z]{2,3}/?', ' ', str(name or '').lower().replace('&', ' and '))
    text = re.sub(r'[^a-z0-9 ]', ' ', text.replace("'", '').replace('.', ''))
    return {w for w in text.split() if len(w) > 1}


def alike(a: str | None, b: str | None) -> float:
    """Share of the telling words of the shorter name that the other has too (from the checker's names.py)."""
    x, y = _words(a), _words(b)
    legal = {'inc', 'corp', 'co', 'the', 'ltd', 'plc', 'company', 'corporation'}
    if x - legal and ''.join(sorted(x - legal)) == ''.join(sorted(y - legal)):
        return 1.0
    x, y = (x - NOISE) or x, (y - NOISE) or y
    if not x or not y:
        return 0.0
    hit = sum(any(p == q or (len(p) > 3 and len(q) > 3 and (p.startswith(q) or q.startswith(p))) for q in y) for p in x)
    return min(1.0, hit / min(len(x), len(y)))


def mode_later(words: list[str]) -> str:
    """Most frequent word; a tie goes to the later one."""
    x = np.array(words)
    best = max(((x == w).sum(), np.flatnonzero(x == w).max(), w) for w in set(words))
    return str(best[2])
