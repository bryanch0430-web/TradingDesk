"""Corrected spin-off returns, successor notes in the change log, files that belong to nobody in the panel, Goodyear note."""
import json
from common import *
import replica as R
Z=np.load(OUT/'panel.npz'); S=[str(x) for x in Z['S']]; A=Z['A']; C=A[...,3]; DV=np.nan_to_num(A[...,5])
print('--- same-day split factor and distribution: corrected return')
for s,d,f,k in (('JCI','2007-07-02',.25,'rescale'),('EXPE','2011-12-21',.5,'rescale'),('RIG','2007-11-27',.6996,'rescale'),('VTR','2015-08-18',.8757,'invert')):
    j=S.index(s); i=IX[d]; p=C[i,j]/C[i-1,j]-1; q=DV[i,j]/C[i-1,j]
    print(s,d,'price r %.3f div/pc %.3f'%(p,q),'corrected %.3f'%(p+q/f if k=='rescale' else (1+p)/f**2-1),'(dividend / split factor)' if k=='rescale' else '(factor inverted)')
print('--- change-log notes on who survived')
key={('MNST','2008-11-10'),('PLD','2003-07-17'),('BGEN','2003-11-13'),('ACE','2016-01-15'),('TYC','2016-09-06'),('IR','2009-07-01'),('CNC','2002-07-25'),('DOW','2017-09-01'),('DD','2017-09-01'),('T','2005-11-21'),('SBC','2005-12-01'),('WM','2008-09-30'),('WMI','2009-08-05'),('FSR','2001-02-27'),('USB','2001-02-26'),('CMB','2001-01-02'),('TT','2008-06-06'),('ASD','2007-11-28'),('PX','2018-10-31'),('LIN','2018-11-06'),('GT','2019-02-27'),('ATH','2004-12-01'),('MNST','2012-06-29'),('WEN','2008-09-30'),('GDI','2020-03-03'),('TT','2020-03-03')}
for c in CH:
    if (c['ticker'],c['date']) in key: print(c['date'],c['action'],c['ticker'],'|',c['reason'],'|',c['related'],'|',c['note'][:330])
used={l['best'] for l in json.load(open(OUT/'rows.json')) if l['used']}; _z=np.load(OUT/'fixM.npz'); fx={str(x) for x,m in zip(_z['S'],_z['M'].any(0)) if m}
print('--- downloaded files that serve no member span'); 
for p in sorted(RAW.glob('*.json')):
    if p.stem in used or p.stem in fx: continue
    k=R.px(p.stem); print(p.stem,'bars',DAYS[min(k)],DAYS[max(k)],'member rows',[(x[1],x[2],x[3]) for x in ROWS if x[0]==p.stem],'in REUSED' if p.stem in R.REUSED else '')
print('--- zero-volume sessions in the ARNC/HWM file 2016-11-01 to 2016-12-31:',sum(R.px('HWM')[i][4]==0 for i in R.px('HWM') if '2016-11'<=D[i]<'2017'),'of',sum('2016-11'<=D[i]<'2017' for i in R.px('HWM')))
_m=Z['M'].copy(); V=A[...,4]; print('ew effect of all non-member series 2004-2009 see ew.txt qtr_gross_dirty minus qtr_gross')
