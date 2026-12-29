"""Every change of letters inside one line, and every link and cut of series_changes.csv, against prices, volume and gap in sessions."""
import pandas as pd

import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
c.execute(f"""create table j as select sid1 sid, sid0, psid0, psym, symbol, d, si - psi g, pc1, pc1 * padj1 / adj1 pc, open_ok1 o, v5, close_ok1 cl, adj1 / padj1 f, mdv, dv0 dv,
  nc1a / adj1 nc from {P} where psym is not null and (psym <> symbol or psid0 <> sid0)""")
print('changes of letters or of the old number inside a line:', c.execute('select count(*), count(*) filter (mdv >= 1e6), count(*) filter (psid0 <> sid0) from j').fetchone())
s = pd.read_csv(t2.NEW / 'series_changes.csv')
k = s[s.action != 'removed'].copy()
c.execute('select 1').fetchall()  # closes the open result before register
c.register('k', k.assign(d=pd.to_datetime(k.rows_from)))
x = c.execute("""select k.action, k.symbol, k.d::date d, k.old_sid, k.new_sid, k.share_factor sf, k.value_day v, j.psym, j.g, j.pc1, j.pc, j.o, j.cl, round(j.f, 4) f, j.mdv / 1e6 m, round(ln(j.cl / j.pc), 3) step, left(k.why, 70) why
  from k left join j on j.sid = k.new_sid and j.d = k.d order by k.action, k.d""").df()
t2.show(x, n=200, w=70)
print('\nletters change with a price step above 15% close to close, or a pause of more than 5 sessions; lines of 1M+')
t2.show(c.execute("""select sid, psym, symbol, d::date d, g, pc1, pc, o, cl, nc, f, mdv / 1e6 m, dv / mdv rv from j where mdv >= 1e6 and pc1 >= 1 and (abs(ln(cl / pc)) > .15 or g > 5) order by d""").df(), n=150)
