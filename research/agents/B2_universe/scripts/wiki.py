"""Cross-check of membership dates against Wikipedia's change log (a second, partly independent source)."""
import re, html
from collections import Counter
from common import *
t=(EXT/'wiki_hist.html').read_text(encoding='utf8'); rows=[]
for tr in re.findall(r'<tr[^>]*>(.*?)</tr>',t,re.S):
    c=[html.unescape(re.sub(r'<[^>]+>','',x)).strip() for x in re.findall(r'<t[dh][^>]*>(.*?)</t[dh]>',tr,re.S)]
    m=re.match(r'([A-Z][a-z]+ \d{1,2}, \d{4})',c[0]) if c else None
    if m and len(c)>=5: rows.append([dt.datetime.strptime(m[1],'%B %d, %Y').date().isoformat()]+c[1:6])
rows=[r for r in rows if '2000'<=r[0]<'2021']; print('wikipedia rows 2000-2020',len(rows),Counter(r[0][:4] for r in rows)); print(rows[:2])
S={}; E={}
for r in ROWS: S.setdefault(r[0],[]).append(r[2]); E.setdefault(r[0],[]).append(r[3])
al={}
for r in CH: al.setdefault((r['ticker'],r['action']),[]).append(r['date'])
def near(l,d): 
    k=[abs((dt.date.fromisoformat(x)-dt.date.fromisoformat(d)).days) for x in l if x]; return min(k) if k else None
st=Counter(); bad=[]
for d,a,an,rm,rn,*why in rows:
    for tk,nm,act in ((a,an,'add'),(rm,rn,'remove')):
        if not tk: continue
        k=near(al.get((tk,act),[]),d); b='exact' if k==0 else '1-3 days' if k is not None and k<=3 else '4-10 days' if k is not None and k<=10 else 'not found'
        st[(act,b)]+=1
        if b in('not found','4-10 days'): bad.append((d,act,tk,nm,k))
print(st); print(*bad,sep='\n')
