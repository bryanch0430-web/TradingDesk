"""Independent recomputation of agent K's fee tables (own code, floats in cents avoided by Fraction). usage: v1_fees.py K_cost_table.csv"""
import csv,sys
from fractions import Fraction as F
B=F(1280)
def fee(plan,side,n,p,ven,lo=F(35,100)):
    v=n*p; c=min(max((F(5,1000) if plan=='fixed' else F(35,10000))*n, F(1) if plan=='fixed' else lo), v/100)
    x=c+F(3,10**6)*n
    if side=='S': x+=F(206,10**7)*v+min(F(195,10**6)*n,F(979,100))
    if plan=='tiered': x+=F(ven)*n+min(F(2,10**4)*n,v/200)+c*(F(175,10**6)+F(56,10**5))
    return x
V={'nasdaq_auction':('0.0015','0.0016'),'nyse_auction':('0.0010','0.0010'),'arca_auction':('0.0015','0.0012'),'amex_auction':('0.0005','0.0005'),'remove':('0.0030','0.0030'),'included':('0','0')}
S={'large':('2.47','1.32','1.50'),'mid':('10.25','4.89','5.33'),'small':('26.91','10.03','10.07'),'micro':('53.61','23.60','17.82')}  # SEC Table 9, exchange column, re-read from Federal Register 2022-27617
def hs(z,p,ses):return max(F(S[z][0 if p<30 else 1 if p<100 else 2])*(2 if ses=='open' else 1),F(1,200)/p*10**4)
bad=0;tot=0
for r in csv.DictReader(open(sys.argv[1])):
    p=F(r['price']);n=B//p;v=n*p;ven=V[r['venue']]
    b=fee(r['plan'],'B',n,p,ven[0]);s=fee(r['plan'],'S',n,p,ven[0 if r['exit']=='open' else 1]);tot+=1
    k=F(r['mult'])*(hs(r['size'],p,'open')+hs(r['size'],p,r['exit']))/10**4*v
    if abs(b-F(r['fee_buy']))>F(1,10000) or abs(s-F(r['fee_sell']))>F(1,10000) or abs(100*(b+s+k)/v-F(r['rt_pct']))>F(1,1000):bad+=1
print('rows',tot,'mismatches',bad)
for p in (5,10,25,50,100,400):
    n=B//p;v=n*p;f=sum(fee('fixed',x,n,F(p),'0') for x in'BS');t=sum(fee('tiered',x,n,F(p),'0.0015') for x in'BS');o=sum(fee('tiered',x,n,F(p),'0.0015',F(7,10)) for x in 'BS')
    print(p,n,f'fixed {float(f):.2f} {float(f/v*10**4):.1f}bp  tiered {float(t):.2f} {float(t/v*10**4):.1f}bp  tiered(0.70 min) {float(o):.2f}')
for venue,rate in(('nasdaq','0.0015'),('nyse','0.0010')):
    prev=None
    for c in range(100,3000,5):
        p=F(c,100);n=B//p;d=sum(fee('fixed',x,n,p,'0')-fee('tiered',x,n,p,rate) for x in'BS')
        if d>0:print(venue,'Tiered first cheaper at',float(p));break
