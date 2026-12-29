"""Openings and closes against Yahoo for stocks and funds that still exist. Yahoo is scaled with the median of
close / Yahoo close over 11 days, so no split list is needed."""
import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
# yahoo_map.csv of P2 is older than the panel (its numbers are wrong), so the pairs are found here: same letters today, or
# Q2's list of pairs, kept day by day only where the scaled closes agree within 25%.
c.execute(f"""create table y as with m as (select distinct y, sid from read_parquet('{(t2.W / 'data/research/agents/Q2_series/yahoo_panel.parquet').as_posix()}')),
  b as (select y, d::date d, open yo, close yc, high yh, low yl from read_parquet('{(t2.P2 / 'yahoo_bars.parquet').as_posix()}')
        where d < timestamp '2021-01-01' and close > 0 and open > 0 and y not in {tuple(t2.BAN)}),
  j as (select m.y, p.symbol, p.d, p.o, p.m0, p.v5, p.q5, p.r30, p.q30, p.hi0 hi, p.lo0 lo, p.lc, p.c16, p.open_ok0 a, p.open_ok1 b,
        p.close_ok0 ca, p.close_ok1 cb, p.pc1 * p.padj1 / p.adj1 pc, p.mdv, b.yo, b.yc, p.vol0 vol
        from m join {P} p on p.sid0 = m.sid join b on b.y = m.y and b.d = p.d)
  select *, median(cb / yc) over (partition by y order by d rows between 5 preceding and 5 following) k from j""")
c.execute("create table z as select *, yo * k yop, yc * k ycp, abs(ln(b / (yo * k))) eb, abs(ln(a / (yo * k))) ea, "
          "abs(ln(cb / (yc * k))) cbe, abs(ln(ca / (yc * k))) cae, yo * k / pc - 1 g from y")
print(c.execute("select count(*), count(distinct y), min(d), max(d) from z").fetchone())
print('\nopening against Yahoo by size and sign of the YAHOO gap, last close 5 dollars or more')
t2.show(c.execute("""select case when abs(g) < .02 then '0 to 2' when abs(g) < .05 then '2 to 5' when abs(g) < .1 then '5 to 10'
   when abs(g) < .2 then '10 to 20' else '20 and more' end gap_pct, case when g >= 0 then 'up' else 'down' end sign, count(*) n,
   sum((a is null)::int) null_old, sum((b is null)::int) null_new, sum((b is null and m0 < 600)::int) null_new_before10,
   round(100 * avg((ea > .01)::int), 3) old_off1, round(100 * avg((eb > .01)::int), 3) new_off1,
   sum((ea > .05)::int) old_off5, sum((eb > .05)::int) new_off5,
   round(avg(case when eb < .5 then ln(b / yop) * sign(g) end) * 1e4, 2) mean_signed_bps_new,
   round(avg(case when ea < .5 then ln(a / yop) * sign(g) end) * 1e4, 2) mean_signed_bps_old
   from z where pc >= 5 and g is not null group by 1, 2 order by min(abs(g)), 2""").df())
print('\nreplaced first prints (new opening is not the first trade), price 5 or more: who is nearer to Yahoo?')
t2.show(c.execute("""select case when abs(g) < .05 then 'gap below 5' when g > 0 then 'gap up 5+' else 'gap down 5+' end gap, count(*) n,
   sum((abs(ln(o / yop)) < .005)::int) yahoo_is_first_print, sum((eb < abs(ln(o / yop)))::int) new_nearer,
   sum((eb < .02)::int) new_within2 from z where b <> o and pc >= 5 group by 1""").df())
t2.show(c.execute("""select y, d, pc, o, v5, q5, r30, a old, b new, yop yahoo, cb, vol from z
   where b <> o and pc >= 5 and (abs(ln(o / yop)) < .005 or eb > .03) order by d""").df(), n=100)
print('\nclose against Yahoo')
t2.show(c.execute("""select year(d) y, count(*) n, round(100 * avg((cae > .01)::int), 4) old_off1, round(100 * avg((cbe > .01)::int), 4) new_off1,
   sum((cae > .05)::int) old_off5, sum((cbe > .05)::int) new_off5 from z group by 1 order by 1""").df())
print('changed closes that Yahoo has')
t2.show(c.execute("select y, d, pc, lc, c16, ca old, cb new, ycp yahoo from z where ca <> cb order by d").df())
print('closes more than 5% off')
t2.show(c.execute("select y, d, pc, lc, c16, hi, lo, cb new, ycp yahoo, vol from z where cbe > .05 and pc >= 5 order by cbe desc").df(), n=60)
print('openings more than 5% off on days with a Yahoo gap of 5% or more')
t2.show(c.execute("""select y, d, pc, o, m0, v5, q5, r30, a old, b new, yop yahoo, cb, vol from z where eb > .05 and pc >= 5 and abs(g) > .05
  order by eb desc""").df(), n=60)
c.execute(f"copy z to '{(t2.OUT / 'yahoo.parquet').as_posix()}' (format parquet)")
