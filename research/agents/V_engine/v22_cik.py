"""MRK, XOM and similar: member days after 2004-09 whose earnings filings sit under another CIK than the one the ticker points to today."""
from env import *
d=e.D;f=lambda a,b:int(((d>=a)&(d<b)).sum())
print('MRK (Schering-Plough filings under the present CIK) 2004-09-01 to 2009-11-04:',f('2004-09-01','2009-11-04'),'sessions; from 2000:',f('2000-01-01','2009-11-04'))
