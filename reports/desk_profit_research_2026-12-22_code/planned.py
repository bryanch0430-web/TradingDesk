# what the FILLED buys would have made if sold at the same day's last 5m RTH close (the plan), vs what happened
import sqlite3,json,datetime as dt
from zoneinfo import ZoneInfo
c=sqlite3.connect("file:data/desk/desk.db?mode=ro",uri=True)
P=lambda s: dt.datetime.fromisoformat(s.replace('Z','+00:00'))
tot=0
for ref,s,q,p,t in c.execute("select order_ref,symbol,filled_qty,avg_fill_price,first_fill_utc from orders where action='BUY' and status='FILLED' order by first_fill_utc"):
    day=t[:10]; x=c.execute("select bar_utc,close from mtf_bars where symbol=? and timeframe='5m' and bar_utc>=? and bar_utc<=? order by bar_utc desc,source desc limit 1",(s,day+'T14:30',day+'T20:55:59')).fetchone()
    g=q*(float(x[1])-float(p)); tot+=g; print(day,s,q,p,'->',x[1],x[0][11:16],round(g,2))
print('ALL filled BUYs sold at same-day close, gross',round(tot,2))
