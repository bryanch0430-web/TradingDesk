"""The E01 screen needed Discovery t>=2, but that t is badly calibrated. Did it drop anything that kept paying in Validation? Reads e01.json only (ETFs)."""
import json
q=json.load(open('C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead/research/results/e01.json',encoding='utf-8'));d={tuple(o[:4]):o for o in q};c={'LEV':.27,'NEW':.24};K=[k for k in d if k[1]=='DISC' and k[2] not in('BULL','BEAR')]
a=[k for k in K if d[k][5]>c[k[0]] and d[k][6]>c[k[0]]];print('Discovery cells',len(K),'| raw and excess both above cost, any t:',len(a));s=0
for k in a:
    v=d.get((k[0],'VAL')+k[2:]);keep=v and v[5]>c[k[0]] and v[6]>c[k[0]];s+=bool(keep)
    if keep:print('  still above cost in Validation:',k[0],k[2],k[3],'disc ex %.2f t %.1f n %d | val ex %.2f t %.1f n %d'%(d[k][6],d[k][7],d[k][4],v[6],v[7],v[4]))
print('kept',s,'of',len(a),'| of these with Discovery t in [1,2):',sum(1 for k in a if 1<=d[k][7]<2 and (v:=d.get((k[0],'VAL')+k[2:])) and v[5]>c[k[0]] and v[6]>c[k[0]]))
