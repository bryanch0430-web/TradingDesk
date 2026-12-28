from v14_e01 import *
def two(s):
    b=e.load(s);d=[x for x in sorted(b) if '2019-06-01'<=x<='2020-12-31'];q=g.Decimal('0.0001');b2=e.load(s);d=[x for x in sorted(b2) if '2019-01-01'<=x<='2020-12-31'];B=[g.Bar(g.dt.date.fromisoformat(x),*[g.Decimal(v).quantize(q) for v in b2[x][:4]],g.Decimal(int(b2[x][4]))) for x in d];n=[0,0,0]
    for i in range(len(B)-20,len(B)):
        r=g.K['analyze'](B[max(0,i-205):i+1]);bs={z['bias'] for z in (r['alerts'] if r else [])};n[0]+='BULL' in bs;n[1]+='BEAR' in bs;n[2]+=bool(bs&{'BULL','BEAR'})
    return n
if __name__=='__main__':
    for lab,G in(('leveraged',g.LEV),('country/sector',g.NEW)):
        x=np.array([two(s) for s in G]).sum(0);print(lab,'last 20 sessions of 2020: BULL',x[0],'+ BEAR',x[1],'=',x[0]+x[1],'| distinct fund-days',x[2])
