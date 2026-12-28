"""Test which clock the 'acceptanceDateTime' digits are in, using only EDGAR's own rules:
EDGAR accepts 06:00-22:00 ET on business days; live filings started after 17:30 ET get the next business day's filingDate."""
import json,sys,datetime as dt,collections
from zoneinfo import ZoneInfo
NY=ZoneInfo("America/New_York")
def load(p):
    d=json.load(open(p,encoding='utf8')); r=d['filings']['recent'] if 'filings' in d else d
    return [(r['form'][i],r['filingDate'][i],r['acceptanceDateTime'][i],r['items'][i] if 'items' in r else '',r.get('reportDate',['']*10**6)[i]) for i in range(len(r['form']))]
def cand(ts,k):
    """k=-1: digits are ET wall time; 0: digits are true UTC; 1: digits are UTC plus one more ET offset"""
    t=dt.datetime.fromisoformat(ts[:19])
    if k==-1: return t
    u=t.replace(tzinfo=dt.timezone.utc).astimezone(NY)
    if k==0: return u.replace(tzinfo=None)
    off=-u.utcoffset(); return (u-off).replace(tzinfo=None)
if __name__=='__main__':
    for p in sys.argv[1:]:
        rows=[r for r in load(p) if r[0].split('/')[0] in('8-K','10-Q','10-K') and r[2]]
        print(p,'8-K/10-Q/10-K rows',len(rows),min(r[1] for r in rows),max(r[1] for r in rows))
        for k in(-1,0,1):
            bad_h=bad_d=0
            for f,fd,ts,it,rd in rows:
                e=cand(ts,k); h=e.hour+e.minute/60
                if not 6<=h<=22.05: bad_h+=1
                same=fd==e.date().isoformat()
                if same!=(h<17.55) : bad_d+=1
            print('  k=%+d outside 06-22: %d  breaks 17:30 filingDate rule: %d'%(k,bad_h,bad_d))
