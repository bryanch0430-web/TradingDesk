"""Does every changed cell follow from the raw row and the rule written beside it? And what was left without a price?"""
import t2

c = t2.con(threads=2, mem='1.5GB')
files = [(t2.OUT / f'm_{y}.parquet').as_posix() for y in t2.YEARS]
c.execute(f"create view m as select *, year(d) y from read_parquet({files}) where in_new")
c.execute(f"create view ch as select * from read_parquet('{(t2.NEW / 'changes.parquet').as_posix()}')")
print('changed ROWS by kind and year')
t2.show(c.execute("""pivot (select year(d) y, "column" || ': ' || rule k, count(*) n from ch group by all)
   on y using sum(n) group by k order by k""").df(), w=75)
print('\nopen_ok, new value against the raw row')
c.execute("""create or replace temp table oo as select m.*, ch.rule from m join ch on ch.symbol = m.symbol and ch.d = m.d
   and ch."column" = 'open_ok'""")
t2.show(c.execute("""select rule, count(*) n, sum((open_ok0 is null)::int) was_null, sum((open_ok1 is null)::int) now_null,
  sum((open_ok1 = o)::int) is_first_print, sum((m0 < 600)::int) before10, sum((m0 >= 600)::int) after10, sum((m0 is null)::int) no_m0,
  sum((abs(open_ok1 / v5 - 1) < 1e-9)::int) is_v5, sum((abs(open_ok1 / v30 - 1) < 1e-9)::int) is_v30,
  sum((abs(open_ok1 / ((v30 * q30 - v5 * q5) / nullif(q30 - q5, 0)) - 1) < 1e-6)::int) is_rest30,
  sum((abs(open_ok1 / ((dv0 - v5 * q5) / nullif(vol0 - q5, 0)) - 1) < 1e-6)::int) is_rest_day5,
  sum((abs(open_ok1 / ((dv0 - v30 * q30) / nullif(vol0 - q30, 0)) - 1) < 1e-6)::int) is_rest_day30,
  sum((open_ok1 = close_ok1)::int) is_close, sum((open_ok1 = lc)::int) is_lc from oo group by all order by n desc""").df(), w=75)
print('\nall rows: state of open_ok1')
t2.show(c.execute("""select case when m0 is null then 'no regular trade' when m0 < 575 then 'first trade 09:30-09:34'
   when m0 < 600 then '09:35-09:59' else '10:00 or later' end first_trade,
   count(*) n, sum((open_ok1 is null)::int) null_new, sum((open_ok0 is null)::int) null_old,
   sum((open_ok1 is not null and open_ok1 = o)::int) first_print_new, sum((open_ok0 is not null and open_ok0 = o)::int) first_print_old,
   sum((open_ok1 <> o)::int) other_new, sum((open_ok0 <> o)::int) other_old from m group by all order by 1""").df())
print('\nnull now although a trade came before 10:00')
t2.show(c.execute("""select symbol, d, open_ok0, o, m0, v5, q5, v30, q30, lc, c16, vol0, close_ok1 from m
   where m0 < 600 and open_ok1 is null""").df())
print('\nchanged only because of a rule, but new value is neither first print nor listed')
print(c.execute("""select count(*) from m where open_ok1 <> o and open_ok1 = open_ok0""").fetchone())
t2.show(c.execute("""select symbol, d, open_ok0, open_ok1, o, m0, v5, q5, v30, q30, lc, vol0, close_ok1 from m
   where open_ok1 <> o and open_ok1 = open_ok0 limit 30""").df())
print('\nflag bits, rows by change')
for b in range(22):
    v = 1 << b
    r = c.execute(f"""select sum((flags0 & {v} > 0)::int), sum((flags1 & {v} > 0)::int),
      sum((flags0 & {v} > 0 and flags1 & {v} = 0)::int), sum((flags0 & {v} = 0 and flags1 & {v} > 0)::int) from m""").fetchone()
    print(b, v, 'old', r[0], 'new', r[1], 'taken off', r[2], 'put on', r[3], flush=True)
