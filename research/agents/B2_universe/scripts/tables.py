import re
from common import W
O=W/'research/agents/B2_universe/out'
sv=(O/'surv.txt').read_text(encoding='utf8'); cv={m[1]:m.groups()[1:] for m in re.finditer(r'^(20\d\d) (\d+) ([\d.]+) ([\d.]+) ([\d.]+)$',sv,re.M)}
rep=re.search(r'repaired coverage % \[(.*)\]',sv)[1]; rep=re.findall(r'np.float64\(([\d.]+)\)',rep)
b=sv.split('--- uncovered members by technical cause')[1]; t1,t2=b.split('--- uncovered members by what became'); 
def rows(t): return {l[:4]:l.split()[1:] for l in t.splitlines() if re.match(r'20\d\d ',l)}
def head(t): return [x.strip() for x in t.splitlines()[1].split('|')[1:]]
A,B=rows(t1),rows(t2)
print('| Year | Members | Coverage, code | Coverage, right company | After fixing links | Non-member series in panel |'); print('|---|---|---|---|---|---|')
for i,y in enumerate(cv): print(f'| {y} | {cv[y][0]} | {cv[y][1]}% | {cv[y][2]}% | {rep[i]}% | {cv[y][3]} |')
for nm,X,t in(('cause',A,t1),('fate',B,t2)):
    h=head(t); print(); print('| Year | '+' | '.join(h)+' | total |'); print('|'+'---|'*(len(h)+2))
    for y in X: v=X[y]; n=v[:len(h)]; print(f'| {y} | '+' | '.join(n)+f' | {v[-1]} |')
print(); print('| Year | Names | EW code | EW like-for-like | Index | Gap like-for-like | Gap code |'); print('|---|---|---|---|---|---|---|')
for l in (O/'ew.txt').read_text(encoding='utf8').splitlines():
    m=re.match(r'(20\d\d) +(\d+) +(-?[\d.]+) +(-?[\d.]+) +(-?[\d.]+) +(-?[\d.]+) repaired +(-?[\d.]+) +(-?[\d.]+) \| +(\S+) \| +(\S+) +(\S+)',l)
    if m: g=m.groups(); f=lambda x:'n/a' if 'nan' in x else x; print(f'| {g[0]} | {g[1]} | {g[2]} | {g[4]} | {f(g[8])} | {f(g[9])} | {f(g[10])} |')
