"""Compare the numbers printed in FAILED_EXPERIMENTS.md and the two reports with the stored results. Round 4 VAL per-trade fields are not read."""
import json,re
W='C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead/research/';J=lambda f:json.load(open(W+'results/'+f,encoding='utf-8'));ref={}
for i in(1,2,3):
    for x in J(f'round{i}.json'):
        if (x[3],x[4],x[5])==('fixed',1,0):ref.setdefault((x[0],x[6]),x[7])
num=lambda s:[float(v) for v in re.findall(r'[-+]?\d+\.\d+',s)];bad=ok=0
for l in open(W+'FAILED_EXPERIMENTS.md',encoding='utf-8'):
    c=[y.strip() for y in l.split('|')]
    if len(c)>4 and re.match(r'\**(E(0[2-9]|1[0-3])|F0|G0)',c[1]):
        k=re.search(r'[EFG]\d\d',c[1]).group()
        for g,v in(('DISC',c[2]),('VAL',c[3])):
            n=num(v)[:2];z=ref[(k,g)];d=max(abs(n[0]-z['alpha']),abs(n[1]-z['t']))
            if d>.051:bad+=1;print('mismatch',k,g,n,round(z['alpha'],2),round(z['t'],2))
            else:ok+=1
print('FAILED_EXPERIMENTS.md cells matching:',ok,'mismatching:',bad)
r4={(x[0],x[5]):{q:v for q,v in x[6].items() if not(x[5]=='VAL' and q in('tr','win'))} for x in reversed(J('round4.json')) if x[3]==5 and not x[4]};first={}
for x in J('round4.json'):
    if x[3]==5 and not x[4] and not x[2]:first[(x[0],x[5])]=x[6]
ok=bad=0
for l in open(W+'reports/2026-12-28_round4_stocks.md',encoding='utf-8'):
    c=[y.strip() for y in l.split('|')]
    if len(c)>7 and re.match(r'S0\d',c[1]):
        k=c[1][:3];a,b=first[(k,'DISC')],first[(k,'VAL')]
        for s,v in zip(c[2:8],(a['cagr'],a['t'],a['ewt'],b['cagr'],b['t'],b['ewt'])):
            if abs(num(s)[0]-v)>.051:bad+=1;print('mismatch',k,s,v)
            else:ok+=1
print('round 4 table cells matching:',ok,'mismatching:',bad)
x=[q for q in J('round4.json') if q[0]=='S01' and q[3]==1 and q[5]=='DISC' and not q[4]][0][6];y=[q for q in J('round4.json') if q[0]=='S01' and q[3]==1 and q[5]=='VAL' and not q[4]][0][6];print('S01 one position: DISC cagr %.1f t %.1f/%.1f dd %.0f | VAL cagr %.1f dd %.0f'%(x['cagr'],x['t'],x['ewt'],x['dd'],y['cagr'],y['dd']))
h=J('holdout_F01_F02.json')
for k in('F01 主要','F02 主要','SPY','對照 固定 1/3','F01 成本 2x','F02 成本 2x','F01 去掉 TLT'):print('holdout',k,{q:round(h[k][q],2) for q in('gcagr','cagr','sharpe','pf','dd','alpha','t')})
e1=J('e01.json');v={(o[0],o[1],o[2],o[3]):o for o in e1}
print('E01 BULL:',[(g,s,hh,round(v[(g,s,'BULL',hh)][6],2),round(v[(g,s,'BULL',hh)][7],1),v[(g,s,'BULL',hh)][4]) for g in('LEV','NEW') for s in('DISC','VAL') for hh in(1,20)])
same=sum(len({v[(g,'VAL',k,hh)][4] for hh in(1,3,5,10,20) if (g,'VAL',k,hh) in v})==1 for g in('LEV','NEW') for k in {o[2] for o in e1});print('E01 VAL codes with the same number of events at 1 and 20 days:',same,'of 48 -> no event near 2020-12-31 was dropped, so their returns run into 2021')
