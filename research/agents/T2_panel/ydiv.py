"""Yahoo's splits and large dividends of surviving names against splits.parquet: missed or wrong splits, special dividends left as falls.
Yahoo gives dividends in today's shares: the scale is our close over Yahoo's close of the same day."""
import t2

c = t2.con()
P2 = t2.P2.as_posix()
c.execute(f"create table y as select y, symbol, d::date d, pc, ca, cb, yc, mdv from '{(t2.OUT / 'yahoo.parquet').as_posix()}'")
c.execute(f"create table sp as select sid, symbol, d::date d, factor, action from '{(t2.NEW / 'splits.parquet').as_posix()}'")
c.execute(f"create table yd as select y, ex::date ex, amount from '{P2}/yahoo_dividends.parquet' where ex < date '2021-01-01'")
c.execute(f"create table ys as select y, ex::date ex, factor, src from '{P2}/yahoo_splits.parquet' where ex < date '2021-01-01'")
print('dividends', c.execute('select count(*), count(distinct y) from yd').fetchone(), 'splits', c.execute('select count(*), count(distinct y) from ys').fetchone())
r = c.execute("""select y.symbol, y.d, y.pc, cb, amount * cb / yc raw, amount * cb / yc / pc part, mdv / 1e6 m, s.factor, s.action from yd join y on y.y = yd.y and y.d = ex
  left join sp s on s.symbol = y.symbol and s.d = y.d where pc >= 5 and mdv >= 1e6 and amount * cb / yc / pc > .04 order by part desc""").df()
print('dividends above 4% of the last close, >= 5 dollars, >= 1M:', len(r), 'with a value day:', r.action.eq('value').sum())
print(r[r.action.ne('value')].to_string())
r = c.execute("""select ys.y, ys.ex, ys.factor yf, y.symbol, y.d, y.pc, y.cb, round(y.cb / y.pc, 3) step, y.mdv / 1e6 m, s.d sd, s.factor sf, s.action from ys
  join y on y.y = ys.y and y.d = ys.ex
  left join sp s on s.symbol[1:3] = y.symbol[1:3] and abs(datediff('day', s.d, y.d)) <= 3 and (abs(s.factor / ys.factor - 1) < .3 or s.d = y.d) order by ys.ex""").df()
print('Yahoo splits on days we have:', len(r), ' matched within 1%:', (abs(r.sf / r.yf - 1) < .01).sum())
print(r[~(abs(r.sf / r.yf - 1) < .01)].to_string())
r = c.execute("""select s.* from sp s where action = 'share_split' and symbol in (select symbol from y) and exists (select 1 from y where y.symbol = s.symbol and y.d = s.d)
  and not exists (select 1 from ys join y on y.y = ys.y where y.symbol = s.symbol and abs(datediff('day', ys.ex, s.d)) <= 5) order by d""").df()
print('our share splits Yahoo does not know:', len(r))
print(r.to_string())
