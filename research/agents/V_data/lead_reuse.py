"""How the lead's round-4 chain rule (stocks.py) treats reused symbols; dates only, does not build or write the panel. Also Yahoo coverage after symbol chains."""
import sys, csv, json, re, pathlib, pandas as pd, numpy as np, exchange_calendars as xc
from collections import defaultdict
W=pathlib.Path(sys.argv[1]); src=(W/'research/experiments/stocks.py').read_text(encoding='utf8')
MAN=dict(x.split(':') for x in re.search(r"MAN=dict\(x\.split\(':'\) for x in '([^']*)'",src).group(1).split()); REUSED=set(re.search(r"REUSED=set\('([^']*)'",src).group(1).split())
B=W/'data/research/sp'; rows=[r for r in list(csv.reader(open(B/'intervals.csv',encoding='utf8')))[1:] if not r[3] or r[3]>='2004-01-01']; st=defaultdict(list); [st[x[2]].append(x) for x in rows]
nx={}
for x in rows:
    if x[3]:
        s=[y for y in st[x[3]] if y[0]!=x[0] and y[1].split()[0].lower()==x[1].split()[0].lower()]
        if s: nx[(x[0],x[3])]=s[0]
rng={}
for f in (B/'raw').glob('*.json'):
    ts=json.loads(f.read_text())['chart']['result'][0]['timestamp']; assert max(ts)<1609459200; rng[f.stem]=set(pd.to_datetime(ts,unit='s').normalize())
cal=xc.get_calendar('XNYS',start='2004-01-01',end='2020-12-31').sessions[::21]; tot=defaultdict(int); ok=defaultdict(int); ch={}
for x in rows:
    d=[t for t in cal if x[2]<=str(t.date())<(x[3] or '9999')]
    if not d: continue
    c=x; chain=[x[0]]
    while (c[0],c[3]) in nx and len(chain)<6: c=nx[(c[0],c[3])]; chain.append(c[0])
    chain.append(MAN.get(chain[-1],chain[-1])); best=max(reversed(chain),key=lambda s:sum(t in rng.get(s,()) for t in d)); ch[(x[0],x[1],x[2])]=best; use=best not in REUSED
    for t in d: tot[t.year]+=1; ok[t.year]+=use and t in rng.get(best,())
print('coverage of index member-days after symbol chains and REUSED removal, by year:',{y:round(100*ok[y]/tot[y],1) for y in tot})
print('REUSED list:',sorted(REUSED)); 
for k,v in ch.items():
    if k[0] in('WM','EP','CB','ES','TFC','BBT','KG','CCU','SII','ET','GIC','FTI','FOX','FOXA','TEL','WMI','ACE'): print(k,'-> uses Yahoo file',v,'(excluded)' if v in REUSED else '')
