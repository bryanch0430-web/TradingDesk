"""Share of the listed common stocks on a date (Nasdaq Trader directory, Wayback copy) that have trades in the HF minute set that month.
usage: coverage.py data_dir"""
import io, pathlib, re, sys
import pandas as pd
D = pathlib.Path(sys.argv[1]); W = D / 'wayback'; T = D / 'hf_ticks'
SNAP = [  # month, nasdaq file, nyse/amex file
 ('2004-06','nasdaq_20040605','cqssym_20040604'),('2005-06','nasdaq_20050603','cqssym_20050608'),('2006-06','nasdaq_20060701','cqssym_20060701'),
 ('2007-04',None,'cqssym_20070402'),('2007-06','nasdaq_20070614',None),('2008-01','nasdaqlisted_20080105',None),('2008-09','nasdaqlisted_20080924','otherlisted_20080921'),
 ('2009-02','nasdaqlisted_20090219','otherlisted_20090202'),('2010-09',None,'otherlisted_20100915'),('2011-01','nasdaqlisted_20110101',None),
 ('2011-11','nasdaqlisted_20111109','otherlisted_20111124'),('2012-06','nasdaqlisted_20120623',None),('2013-10','nasdaqlisted_20131031','otherlisted_20131023'),
 ('2014-04','nasdaqtraded_20140424','nasdaqtraded_20140424'),('2015-07','nasdaqtraded_20150713','nasdaqtraded_20150713'),('2016-06','nasdaqlisted_20160623',None),
 ('2017-09','nasdaqlisted_20170921','otherlisted_20170922'),('2018-06','nasdaqlisted_20180605','otherlisted_20180610'),
 ('2019-06','nasdaqlisted_20190614','otherlisted_20190614'),('2020-02','nasdaqtraded_20200208','nasdaqtraded_20200208')]
NOT = re.compile(r'warrant|\bwt\b|\bwts\b|\bright|\bunit|preferred|\bpfd|\bpf\b|depositary sh|\bnotes?\b|debenture|\bbond|\bfund\b|\bfd\b|\btrust\b|\btr\b|ishares|holdrs|spdr|\betf\b|\betn\b|index|when.?issued|\bwi\b|test|%|income|municipal|muni|due \d|subordinated|quarterly|trups|corts|saturns|perpetual|convertible|\bcv\b|\bser\b|portfolio|powershares|proshares|\bpr\b|capital sec', re.I)

def read(name, side):
    t = [x for x in (W / f'{name}.txt').read_text(encoding='latin1').splitlines() if x.strip()]
    d = pd.read_csv(io.StringIO('\n'.join(x for x in t if not x.startswith('File Creation'))), sep='|', dtype=str, keep_default_na=False)
    d.columns = [c.strip() for c in d.columns]
    if name.startswith('nasdaqtraded'):
        d = d[(d['Listing Exchange'] == 'Q') if side == 'Q' else d['Listing Exchange'].isin(['N', 'A'])]
    elif side == 'N':
        d = d[d['Exchange'].str.strip().isin(['N', 'A', 'NYSE', 'AMEX', 'NYSE MKT', 'ASE'])]
    s = d['Symbol'] if 'Symbol' in d else d['ACT Symbol']
    o = pd.DataFrame({'sym': s.str.strip(), 'name': d['Security Name'].str.strip()})
    for c in ('Test Issue', 'ETF'):
        if c in d: o = o[d[c].str.strip().reindex(o.index) != 'Y']
    return o

def common(o):
    c = ~o.name.str.contains(NOT) & ~o.sym.str.contains(r'[\$\+\=\^\*#!-]') 
    return o[c]

rows = []; miss = []
for ym, q, n in SNAP:
    f = T / f'tick_{ym}.csv'
    if not f.exists(): print('need', ym); continue
    tk = pd.read_csv(f, keep_default_na=False).set_index('ticker').bars; have = set(tk.index); r = {'month': ym}
    for lab, nm, side in (('nasdaq', q, 'Q'), ('nyse_amex', n, 'N')):
        if nm is None: continue
        o = common(read(nm, side)).drop_duplicates('sym'); alt = o.sym.where(o.sym.str.len() != 5, o.sym.str[:4] + '.' + o.sym.str[4]); hit = o.sym.isin(have) | alt.isin(have)  # HF writes AMSWA as AMSW.A
        r[lab] = len(o); r[lab + '_hit'] = int(hit.sum()); r[lab + '_pct'] = round(100 * hit.mean(), 1)
        n_bar = pd.Series([max(tk.get(x, 0), tk.get(y, 0)) for x, y in zip(o.sym, alt)]); r[lab + '_100bars'] = round(100 * (n_bar >= 100).mean(), 1); r[lab + '_1000bars'] = round(100 * (n_bar >= 1000).mean(), 1)
        miss.append(o[~hit].assign(month=ym, side=lab))
    rows.append(r)
print(pd.DataFrame(rows).to_string()); m = pd.concat(miss); m.to_csv(D / 'coverage_missing.csv', index=False)
print(m.groupby(['month', 'side']).head(6).to_string())
