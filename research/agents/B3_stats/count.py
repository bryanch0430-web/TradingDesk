"""Trial counting and claim checks from the stored results only. Reads JSON/CSV; never imports registry.py or e01_analyse.py.
Round 4 VAL per-trade fields (tr, win) are never read out: they contain exits in 2021+."""
import json,csv,collections,math,numpy as np
from statistics import NormalDist
W='C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead/';R=W+'research/results/'
J=lambda f:json.load(open(R+f,encoding='utf-8'))
rows=list(csv.DictReader(open(W+'research/experiment_registry.csv',encoding='utf-8')))
print('registry rows',len(rows),collections.Counter((r['round'],r['segment']) for r in rows))
port=[J(f'round{i}.json') for i in(1,2,3)];tot=0
for i,q in enumerate(port,1):
    main={(x[0],tuple(x[2])) for x in q};allv={(x[0],tuple(x[2]),x[3],x[4],x[5]) for x in q};tot+=len(main);print('round',i,'ids',len({x[0] for x in q}),'param sets',len(main),'with fee/cost/delay variants',len(allv),'json rows',len(q))
q4=J('round4.json');ps={(x[0],tuple(x[2])) for x in q4 if x[3]==5 and not x[4]};pk={(x[0],tuple(x[2]),x[3]) for x in q4 if not x[4]};pa={(x[0],tuple(x[2]),x[3],json.dumps(x[4])) for x in q4}
print('portfolio param sets R1-3',tot);print('round4 param sets at k=5',len(ps),'| incl. position count',len(pk),'| incl. cost/delay',len(pa),'| rows',len(q4))
e1=J('e01.json');cell={(x[0],x[2],x[3]) for x in e1};noag={c for c in cell if c[1] not in('BULL','BEAR')}
print('E01 rows',len(e1),'cells (group,code,horizon)',len(cell),'excluding BULL/BEAR',len(noag),'codes',len({c[1] for c in noag}))
h=J('holdout_F01_F02.json');print('holdout lines',len(h),list(h))
s01={(tuple(x[2]),x[3],json.dumps(x[4])) for x in q4 if x[0]=='S01'};print('S01 (price proxy of PEAD) configurations already run on 2000-2020:',len(s01))
# E01 screen claim
d={(o[0],o[1],o[2],o[3]):o for o in e1};n=0
print('\nE01 screen (Discovery t>=2, excess>0, raw>cost):')
for (g,sg,k,hh),o in d.items():
    if sg=='DISC' and k not in('BULL','BEAR') and o[7]>=2 and o[6]>0 and o[5]>(.27 if g=='LEV' else .24):
        v=d.get((g,'VAL',k,hh));n+=1;print('  ',g,k,hh,'disc ex %.2f t %.1f n %d'%(o[6],o[7],o[4]),'| val',v and 'ex %.2f t %.1f n %d'%(v[6],v[7],v[4]))
print('  count',n,'| expected by luck at one-sided 2.3%:',round(.0228*sum(1 for (g,s,k,_ ) in d if s=='DISC' and k not in('BULL','BEAR')),1))
# DSR benchmark
ND=NormalDist();g=.5772
def E0(sr,N):sd=np.std(sr);return sd*((1-g)*ND.inv_cdf(1-1/N)+g*ND.inv_cdf(1-1/(N*math.e)))
S=[x[7]['sharpe'] for q in port for x in q if x[6]=='DISC' and x[3]=='fixed' and x[4]==1 and x[5]==0];S12=[x[7]['sharpe'] for q in port[:2] for x in q if x[6]=='DISC' and x[3]=='fixed' and x[4]==1 and x[5]==0];S4=[x[6]['sharpe'] for x in q4 if x[5]=='DISC' and not x[4]]
print('\nholdout.py N =',57+220+len(S12),'(len sr',len(S12),') sd of annual Sharpe %.3f'%np.std(S12),'E0 annual %.2f'%E0(S12,57+220+len(S12)))
for lab,sr,N in(('R1-3, N=405',S,405),('R1-4, N=405',S+S4,405),('R1-4, N=427',S+S4,427)):print(lab,'sd %.3f E0 %.2f'%(np.std(sr),E0(sr,N)))
for y in(6,6*1.0,15,21):print(f'pure null, {y} years: SE of annual Sharpe {1/y**.5:.2f}, expected max of 405 independent {((1-g)*ND.inv_cdf(1-1/405)+g*ND.inv_cdf(1-1/(405*math.e)))/y**.5:.2f}')
print('P(estimated Sharpe<1 | true .8, 6y) = %.2f'%ND.cdf((1-.8)/math.sqrt((1+.5*.8**2/252)/6)))
# gates
def gate(z,ew=None):
    dz=z['cagr']>0 and z['alpha']>0 and z['t']>=2;return dz and (ew is None or ew>=2)
print('\nDiscovery passes, main settings only and any setting (fixed, 1x, no delay):')
for i,q in enumerate(port,1):
    a={(x[0],tuple(x[2])):x[7] for x in q if x[6]=='DISC' and (x[3],x[4],x[5])==('fixed',1,0)};b={(x[0],tuple(x[2])):x[7] for x in q if x[6]=='VAL' and (x[3],x[4],x[5])==('fixed',1,0)};first={}
    for k in a:first.setdefault(k[0],k)
    print(' round',i,'main pass DISC:',[k[0] for k in first.values() if gate(a[k])],'| main pass DISC+VAL:',[k[0] for k in first.values() if gate(a[k]) and b[k]['cagr']>0 and b[k]['alpha']>0 and b[k]['t']>=1 and b[k]['sharpe']>=.6],'| any setting pass DISC:',[k for k in a if gate(a[k])])
D4={(x[0],tuple(x[2]),x[3]):x[6] for x in q4 if x[5]=='DISC' and not x[4]};V4={(x[0],tuple(x[2]),x[3]):x[6] for x in q4 if x[5]=='VAL' and not x[4]}
print(' round 4 DISC pass both SPY and EW:',[(k,round(z['t'],1),round(z['ewt'],1),'VAL t',round(V4[k]['t'],1),round(V4[k]['ewt'],1)) for k,z in D4.items() if gate(z,z['ewt'])])
# per-trade rows contaminated by 2021+ exits
v4=[x for x in q4 if x[5]=='VAL'];print('\nround 4 VAL rows whose avg/win include exits after 2020-12-31 whenever a position was open at year end:',len(v4),'of',len(q4))
cnt=[(x[0],x[2],x[3],x[6]['ntr']) for x in v4 if x[0]=='S01' and not x[4]];print(' S01 VAL trade counts (count only):',cnt)
# what the accounting fix changed
for i in(1,2):
    o=json.load(open(W+f'data/research/agents/B3_stats/old_round{i}.json',encoding='utf-8'));c=collections.Counter()
    for a,b in zip(o,port[i-1]):
        assert a[:7]==b[:7]
        for k in b[7]:
            if abs(a[7][k]-b[7][k])>1e-9:c[k]+=1
    print(f'round {i}: fields changed by the 2026-12-28 fix',dict(c),'of',len(o))
