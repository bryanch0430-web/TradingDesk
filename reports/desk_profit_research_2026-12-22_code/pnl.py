import sqlite3,json,collections
from decimal import Decimal as D
c=sqlite3.connect("file:data/desk/desk.db?mode=ro",uri=True); c.row_factory=sqlite3.Row
F=c.execute("select f.*,o.order_type from order_fills f join orders o using(order_ref) where f.superseded=0 order by f.fill_utc,f.rowid").fetchall()
pos={};trades=[]
comm=collections.defaultdict(lambda:[D(0),True])
for f in F:
    s=f['symbol'];q=int(D(str(f['filled_qty'])));p=D(str(f['fill_price']))
    t=pos.setdefault(s,dict(sym=s,q=0,buy=D(0),sell=D(0),bq=0,open=f['fill_utc'],orders=set(),comm=D(0),unk=set(),otype=None))
    t['orders'].add(f['order_ref'])
    if f['commission'] is None: t['unk'].add(f['order_ref'])
    else: t['comm']+=D(str(f['commission']))
    if f['action']=='BUY': t['q']+=q;t['bq']+=q;t['buy']+=q*p
    else: t['q']-=q;t['sell']+=q*p;t['otype']=f['order_type']
    if t['q']==0: t['close']=f['fill_utc'];trades.append(pos.pop(s))
S=c.execute("select symbol,entry_order_ref,quantity,fill_price,fill_utc from downtime_exits where status='APPLIED'").fetchall()
tot=D(0);net=D(0);simtot=D(0)
for t in trades:
    g=t['sell']-t['buy'];n=g-t['comm']-len(t['unk']);tot+=g;net+=n
    sim=[x for x in S if x['entry_order_ref'] in t['orders']]
    sg=(D(sim[0]['fill_price'])*int(float(sim[0]['quantity']))-t['buy']) if sim else g
    simtot+=sg
    print(t['sym'],t['open'][5:16],t['close'][5:16],'cost',round(t['buy']),'gross',round(g,2),f"{float(g/t['buy'])*100:.2f}%",'net',round(n,2),t['otype'],'simEOD',round(sg,2) if sim else '-')
print('n',len(trades),'gross',tot,'net',net,'ledger with sim EOD',simtot,'wins',sum(t['sell']>t['buy'] for t in trades))
print('avg notional',sum(t['buy'] for t in trades)/len(trades))
for s,t in pos.items(): print('OPEN',s,t['q'],t['buy'],t['open'])
v=c.execute("select taken_utc,values_json,positions_json from holdings_snapshots where connection_status='CONNECTED' order by id desc limit 1").fetchone(); print(v['taken_utc'],v['values_json'][:900],v['positions_json'][:900])
