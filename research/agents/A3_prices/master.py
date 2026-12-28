"""Free Sharadar security master: universe size by year, share later delisted, famous names. No prices in this file.
usage: master.py tickers.csv"""
import sys, pandas as pd
d = pd.read_csv(sys.argv[1], dtype=str, keep_default_na=False)
for c in ('firstpricedate', 'lastpricedate'): d[c] = pd.to_datetime(d[c], errors='coerce')
print('rows', len(d), 'unique permaticker', d.permaticker.nunique(), 'delisted', (d.isdelisted == 'Y').sum(), 'with CIK', d.secfilings.str.contains(r'CIK=\d+', case=False).mean().round(3), 'with CUSIP', (d.cusips != '').mean().round(3))
print(d.category.value_counts().to_string()); print(d.exchange.value_counts().to_string())
com = d[d.category.str.contains('Common Stock') & (d.exchange != 'OTC') | (d.category.str.contains('Common Stock') & (d.isdelisted == 'Y'))]
r = []
for y in range(2004, 2021):
    t = pd.Timestamp(y, 6, 30); a = com[(com.firstpricedate <= t) & (com.lastpricedate >= t)]
    dom = a[a.category.str.startswith('Domestic')]
    e = com[(com.lastpricedate >= f'{y}-01-01') & (com.lastpricedate <= f'{y}-12-31')]
    r.append((y, len(a), len(dom), round(100 * (a.lastpricedate <= '2020-12-31').mean(), 1), round(100 * (a.isdelisted == 'Y').mean(), 1), len(e)))
print(pd.DataFrame(r, columns=['year', 'common_all', 'common_domestic', '%gone_by_2020-12-31', '%not_listed_today', 'ended_in_year']).to_string(index=False))
want = 'LEHMQ WB1 BSC BSC1 CFC CFC1 WAMUQ WM1 DNA1 DNA WYE JAVA JAVA1 EMC EMC1 DELL DELL1 HNZ CCTYQ CC1 ENRNQ WCOEQ YHOO FMCC FNMA'.split()
print(d[d.ticker.isin(want)][['ticker', 'name', 'exchange', 'isdelisted', 'category', 'firstpricedate', 'lastpricedate']].to_string())
print(d[d.name.str.contains('WACHOVIA|GENENTECH|SUN MICRO|EMC CORP|DELL INC|CIRCUIT CITY|WASHINGTON MUTUAL|COUNTRYWIDE|BEAR STEARNS|ENRON|WORLDCOM', regex=True)][['ticker', 'name', 'category', 'firstpricedate', 'lastpricedate']].to_string())
