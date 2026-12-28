"""Check delist.parquet against cases written down from general knowledge before looking them up in it.

symbol, last trading day as remembered (approximate), expected group: A = taken over, B = bankruptcy,
D = delisted by the exchange or by choice. usage: python known_cases.py
"""

import cal
import numpy as np
import pandas as pd
from paths import OUT

CASES = """
G 2005-09-30 A Gillette
T 2005-11-18 A AT&T Corp (old)
TOY 2005-07-21 A Toys R Us
MAY 2005-08-30 A May Dept Stores
UCL 2005-08-10 A Unocal
NWAC 2005-09-15 B Northwest Airlines
DAL 2005-10-12 B Delta Air Lines (old)
DPH 2005-10-10 B Delphi
RFX 2005-10-18 B Refco
CPN 2005-12-05 B Calpine
BR 2006-03-31 A Burlington Resources
GDT 2006-04-21 A Guidant
KMG 2006-08-10 A Kerr-McGee
HCA 2006-11-17 A HCA
BLS 2006-12-29 A BellSouth
EOP 2007-02-09 A Equity Office
FDC 2007-09-24 A First Data
TXU 2007-10-10 A TXU
HET 2008-01-28 A Harrah's
BSC 2008-05-30 A Bear Stearns
CFC 2008-06-30 A Countrywide
LEH 2008-09-17 B Lehman
WM 2008-09-26 B Washington Mutual
CC 2008-11-07 B Circuit City
BUD 2008-11-17 A Anheuser-Busch
WB 2008-12-31 A Wachovia
MER 2008-12-31 A Merrill Lynch
NCC 2008-12-31 A National City
DNA 2009-03-26 A Genentech
GM 2009-06-01 B General Motors (old)
WYE 2009-10-15 A Wyeth
CIT 2009-11-02 B CIT Group (old)
SGP 2009-11-03 A Schering-Plough
JAVA 2010-01-26 A Sun Microsystems
FRE 2010-07-07 D Freddie Mac
FNM 2010-07-07 D Fannie Mae
ABK 2010-11-08 B Ambac
BGP 2011-02-16 B Borders
MF 2011-10-31 B MF Global
AMR 2012-01-04 B AMR
EK 2012-01-18 B Eastman Kodak
HNZ 2013-06-07 A Heinz
DELL 2013-10-29 A Dell
RSH 2015-02-02 B RadioShack
EMC 2016-09-06 A EMC
TWX 2018-06-14 A Time Warner
MON 2018-06-06 A Monsanto
SHLD 2018-10-23 B Sears Holdings
AET 2018-11-28 A Aetna
CELG 2019-11-20 A Celgene
APC 2019-08-08 A Anadarko
CHK 2020-06-29 B Chesapeake (old)
HTZ 2020-10-29 B Hertz (old)
"""
GROUPS = {
    'A': {'acquisition', 'acquisition_docs'},
    'B': {'bankruptcy'},
    'D': {'delisting_notice', 'form_25_15'},
}


def parse() -> pd.DataFrame:
    rows = [x.split(' ', 3) for x in CASES.strip().replace('\n', '|').split('|')]
    d = pd.DataFrame(rows, columns=['symbol', 'expected_last', 'group', 'company'])
    d['expected_last'] = pd.to_datetime(d.expected_last)
    return d


def check() -> pd.DataFrame:
    d, t = parse(), pd.read_parquet(OUT / 'delist.parquet')
    day = cal.days()
    out = []
    for c in d.itertuples():
        x = t[t.symbol.str.split('.').str[0].eq(c.symbol)]
        x = x.assign(off=(x.last_day - c.expected_last).dt.days)
        x = x[x.off.abs() <= 60].sort_values('off', key=abs)
        if x.empty:
            out.append([c.symbol, c.company, c.expected_last, None, None, None, 'NOT FOUND'])
            continue
        r = x.iloc[0]
        s = np.searchsorted(day, np.array([r.last_day, c.expected_last], 'datetime64[D]'))
        verdict = 'ok' if r.reason in GROUPS[c.group] and r.end_type == 'ended' else 'DIFFERENT'
        out.append(
            [
                c.symbol,
                c.company,
                c.expected_last,
                r['name'],
                r.last_day,
                int(s[0] - s[1]),
                f'{verdict}: {r.reason}/{r.end_type}',
            ]
        )
    return pd.DataFrame(
        out, columns=['symbol', 'case', 'expected', 'name', 'last_day', 'sessions_off', 'result']
    )


if __name__ == '__main__':
    r = check()
    print(r.to_string())
    print(len(r), 'cases;', r.result.str.startswith('ok').sum(), 'agree')
    r.to_csv(OUT / 'known_cases.csv', index=False)
