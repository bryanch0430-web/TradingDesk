"""Yahoo daily bars for every ticker that was in the S&P 500 at any time from 2000 on. One request at a time; missing tickers are recorded, not hidden."""
import os,sys
if os.environ.get('ALLOW_STOCK_DATA_AFTER_2020')!='lead-authorised-holdout':sys.exit('BLOCKED 2026-12-28: this script exposes single-stock prices after 2020-12-31 (closed holdout). See research/reports/pead/02_engine_audit.md')
import csv,json,sys,time,pathlib,urllib.request,urllib.error
B=pathlib.Path(sys.argv[1]);O=B/'raw';O.mkdir(exist_ok=True);miss=json.loads((B/'missing.json').read_text()) if (B/'missing.json').exists() else {}
rows=list(csv.reader(open(B/'intervals.csv')))[1:];T=sorted({r[0] for r in rows if not r[3] or r[3]>='2000-01-01'});print(len(T),flush=True)
for i,s in enumerate(T):
    f=O/f'{s}.json'
    if f.exists() or s in miss:continue
    u=f"https://query1.finance.yahoo.com/v8/finance/chart/{s.replace('.','-')}?period1=946684800&period2=1798329600&interval=1d&events=div%2Csplit"
    for k in range(5):
        try:
            b=urllib.request.urlopen(urllib.request.Request(u,headers={'User-Agent':'Mozilla/5.0'}),timeout=30).read();json.loads(b)['chart']['result'][0]['timestamp'];f.write_bytes(b);break
        except urllib.error.HTTPError as e:
            if e.code==429:print('429',s,flush=True);time.sleep(60*(k+1));continue
            miss[s]=e.code;break
        except (KeyError,TypeError):miss[s]='empty';break
        except Exception as e:print(s,e,flush=True);time.sleep(3)
    (B/'missing.json').write_text(json.dumps(miss));time.sleep(.45)
print('done',len(list(O.glob('*.json'))),'missing',len(miss))
