"""Hand-confirmed identity errors (evidence in REPORT.md). wrong = price file belongs to another company; harmful = that other company was not an index member then."""
import json
from common import *
wrong={'CB|1996-01-02':('2000-01-01','2016-01-15','ACE Ltd'),'JCI|1996-01-02':('2000-01-01','2016-09-06','Tyco International'),'DD|1996-01-02':('2000-01-01','2017-09-01','Dow Chemical'),'IR|2010-11-17':('2010-11-17','2020-03-03','Gardner Denver'),'PLD|2003-07-17':('2003-07-17','2011-06-03','AMB Property'),'T|1996-01-02':('2000-01-01','2005-11-21','SBC Communications'),'USB|1997-08-04':('2000-01-01','2001-02-26','Firstar'),'JPM|1996-01-02':('2000-01-01','2001-01-02','Chase Manhattan'),'WM|1998-12-09':('2000-01-01','2008-09-30','Waste Management'),'TT|2007-11-28':('2007-11-28','2008-06-06','Ingersoll-Rand plc'),'MNST|2003-05-01':('2003-05-01','2008-11-10','Hansen Natural'),'CNC|1997-01-15':('2000-01-01','2002-07-25','Centene'),'BGEN|2000-01-31':('2000-01-31','2003-11-13','IDEC Pharmaceuticals')}
harm={'CB':[('2000-01-01','2002-01-30'),('2008-07-18','2010-07-15')],'JCI':[('2009-03-17','2010-08-27')],'PLD':[('2003-07-17','2011-06-03')],'MNST':[('2003-05-01','2008-11-10')],'IR':[('2010-11-17','2020-03-03')],'CNC':[('2000-01-01','2002-07-25')],'BIIB':[('2000-01-31','2003-11-13')]}
json.dump(dict(wrong=wrong,harm=harm),open(OUT/'ident.json','w'),indent=0)
if __name__=='__main__':
    Z=np.load(OUT/'panel.npz'); S=[str(x) for x in Z['S']]; M=Z['M']; import replica as R
    print('year  wrong-company member rows/day   of which not index members   ')
    w=np.zeros(T); h=np.zeros(T); L={f"{l['ticker']}|{l['start']}":l for l in json.load(open(OUT/'rows.json'))}
    for k,(a,b,c) in wrong.items():
        m=(D>=a)&(D<b); f=R.px(L[k]['best']); has=np.array([i in f for i in range(T)]); w+=m&has; print('  ',k,L[k]['company'],'<-',c,'file',L[k]['best'],int((m&has).sum()),'days')
    for s,v in harm.items():
        for a,b in v: h+=(D>=a)&(D<b)&M[:,S.index(s)]
    for y in range(2000,2021): print(y,f'{w[YR==y].mean():.1f}  {h[YR==y].mean():.1f}  share of panel {100*h[YR==y].sum()/M[YR==y].sum():.2f}%')
    C=Z['A'][...,3]
    j=S.index('MNST'); a,b=np.searchsorted(D,'2003-05-01'),np.searchsorted(D,'2008-11-10'); print('MNST file (Hansen) over the Monster Worldwide span: x%.1f'%(C[b-1,j]/C[a,j]))
