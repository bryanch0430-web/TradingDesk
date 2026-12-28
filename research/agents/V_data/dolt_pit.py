"""Point-in-time test with my own random symbols and quarters: eps_history.estimate vs the dated consensus snapshot taken 1-6 days BEFORE the 8-K. One request at a time."""
import sys, random, pandas as pd
sys.path.insert(0,sys.argv[2]); from dolt import q
O=sys.argv[1]; Z=pd.read_parquet(O+'/events_joined.parquet',columns=['zt','d','dead']); Z=Z[Z.zt!='']; random.seed(11); L=[]
for snap,pe in(('2019-04-28','2019-03-31'),('2019-07-28','2019-06-30'),('2019-10-27','2019-09-30'),('2020-04-26','2020-03-31')):
    s=pd.Timestamp(snap); z=Z[(Z.d>s)&(Z.d<=s+pd.Timedelta(days=5))].drop_duplicates('zt'); pick=sorted(random.sample(sorted(z.zt),min(45,len(z)))); lst="','".join(pick)
    a,st,m=q(f"select act_symbol,consensus,count from eps_estimate where `date`='{snap}' and period='Current Quarter' and act_symbol in ('{lst}')"); b,st2,m2=q(f"select act_symbol,reported,estimate from eps_history where period_end_date='{pe}' and act_symbol in ('{lst}')")
    print(snap,st,m[:60],len(a or []),st2,m2[:60],len(b or []),flush=True)
    if a and b: x=pd.DataFrame(a).merge(pd.DataFrame(b),on='act_symbol'); x['snap']=snap; L.append(x)
D=pd.concat(L)
for c in('consensus','estimate','reported'): D[c]=pd.to_numeric(D[c],errors='coerce')
D=D.dropna(subset=['consensus','estimate']); D['e']=(D.consensus-D.estimate).abs(); print('pairs',len(D)); print(D.groupby('snap').e.agg(n='size',same=lambda e:(e<.005).mean(),within2c=lambda e:(e<.025).mean(),worst='max').round(3).to_string())
print('ALL equal %.1f%%, within 0.02 %.1f%%; stored estimate equals the REPORTED value %.1f%% (would hint at rewriting)'%(100*(D.e<.005).mean(),100*(D.e<.025).mean(),100*((D.estimate-D.reported).abs()<.005).mean()))
n=D[D.e>=.005]; print('when it differs, stored estimate moved toward the reported value in',int(((n.estimate-n.reported).abs()<(n.consensus-n.reported).abs()).sum()),'of',len(n)); print(D[D.e>.05].head(12).to_string())
