"""A1-08/09/10 on the real companyfacts data. KHC and MA; how common Q4 tagged EPS is; how often split basis differs across filings. Rows filed <2021 only."""
import sys, json, zipfile, pandas as pd, numpy as np
S=sys.argv[1]
with zipfile.ZipFile(S+'/companyfacts.zip') as z:
    j=json.loads(z.read('CIK0001637459.json'))
r=[x for x in j['facts']['us-gaap']['NetIncomeLoss']['units']['USD'] if x['start']=='2017-01-01' and x['end']=='2017-04-01' and x['filed']<'2021']
print('KHC',r)
with zipfile.ZipFile(S+'/companyfacts.zip') as z: j=json.loads(z.read('CIK0001141391.json'))
for tag,u in(('EarningsPerShareDiluted','USD/shares'),('WeightedAverageNumberOfDilutedSharesOutstanding','shares')):
    print(tag,[(x['val'],x['filed'],x['accn'],x.get('frame')) for x in j['facts']['us-gaap'][tag]['units'][u] if x['start']=='2013-01-01' and x['end']=='2013-03-31' and x['filed']<'2021'])
# population: frame label vs last filed, 300 random members
import random; random.seed(7)
with zipfile.ZipFile(S+'/companyfacts.zip') as z:
    N=[n for n in z.namelist() if n.startswith('CIK')]; print('members',len(N)); tot=lastf=multi=chg=0
    for n in random.sample(N,1500):
        g=json.loads(z.read(n)).get('facts',{}).get('us-gaap',{}).get('NetIncomeLoss',{}).get('units',{}).get('USD',[])
        d={}
        for x in g:
            if 'start' in x: d.setdefault((x['start'],x['end']),[]).append(x)
        for k,v in d.items():
            if max(x['filed'] for x in v)>='2021' or len(v)<2: continue
            fr=[x for x in v if x.get('frame')]
            if not fr: continue
            multi+=1; m=max(x['filed'] for x in v); lastf+=fr[-1]['filed']==m; f0=min(v,key=lambda x:x['filed']); chg+=fr[-1]['val']!=f0['val']
print('periods with >=2 filings and a frame',multi,'frame on the last-filed row %.1f%%'%(100*lastf/multi),'frame value differs from first-filed %.1f%%'%(100*chg/multi))
