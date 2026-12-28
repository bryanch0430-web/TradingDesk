"""Holdout lock: copy only the function seg() out of engine.py and run it on made-up dates, with the access log redirected into this folder's data area.
engine.py itself is not touched and the real log is not written."""
import ast,json,pathlib,datetime as dt,numpy as np
W='C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead';src=open(W+'/research/experiments/engine.py',encoding='utf-8').read()
f=[n for n in ast.parse(src).body if (isinstance(n,ast.FunctionDef) and n.name=='seg') or (isinstance(n,ast.Assign) and getattr(n.targets[0],'id','')=='SEG')]
log=pathlib.Path(W+'/data/research/agents/B3_stats/fake_access.jsonl');log.unlink(missing_ok=True);D=np.array(['2020-12-30','2020-12-31','2021-01-04','2021-01-05'])
def make(opt):
    ns=dict(np=np,json=json,dt=dt,D=D,T=len(D),HOLDLOG=log);exec(compile(ast.Module(f,[]),'seg','exec',optimize=opt),ns);return ns['seg']
s=make(0)
try:s('HOLD');print('normal python: opened without a name')
except AssertionError as x:print('normal python, no name: refused ->',x)
print('normal python, any text opens it, again and again:',[int(s('HOLD',unlock=u).sum()) for u in('x','x','anything')])
print('python -O, no name at all:',int(make(1)('HOLD').sum()),'holdout days returned')
net=np.array([1,2,3,4]);print('plain date mask on a result array, no call to seg:',net[D>='2021-01-01']);print('lines the fake log received:');print(log.read_text())
