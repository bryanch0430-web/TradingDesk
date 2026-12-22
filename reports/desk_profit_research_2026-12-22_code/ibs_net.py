import sys;src=open(__file__.replace('ibs_net','ibs')).read().split("for nm,syms in")[0];exec(src)
allp=[]
for c in (15,30):
    allp=[]
    for seg in SEG:
        a,_=rets(seg,EQ,'sameday',.2);a=[(d,r-c/1e4) for d,r in a];allp+=a;print('round trip',c,'bps',seg,cl(a))
    print('  all periods',cl(allp))
a=[(d,r-.0015) for d,r in allp and [x for seg in SEG for x in rets(seg,['UPRO'],'sameday',.2)[0]]];print('UPRO only net 15',cl(a))
for s in EQ: print(s,[cl([(d,r-.0015) for d,r in rets(seg,[s],'sameday',.2)[0]]) for seg in SEG])
