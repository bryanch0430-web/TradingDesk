"""Openings that no other price of that day or of the day before supports, in the old and in the new table.
Distance = smallest log distance to: last close, average of the first five minutes, 09:35-10:00, the rest of the day, the close."""
import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
CH = f"read_parquet('{(t2.NEW / 'changes.parquet').as_posix()}')"
c.execute(f"""create table t as select symbol, d, o, m0, v5, q5, r30, q30, (dv0 - v30 * q30) / nullif(vol0 - q30, 0) rday, vol0 vol,
  close_ok1 cl, pc1 pcraw, pc1 * padj1 / adj1 pc, mdv, open_ok0 a, open_ok1 b, hi0 hi, lo0 lo from {P} where pc1 >= 5 and mdv >= 1e6""")


def far(x):
    return 'least(' + ', '.join(f'coalesce(abs(ln({x} / {k})), 9)' for k in ['pc', 'v5', 'r30', 'rday', 'cl']) + ')'


c.execute(f"create table u as select *, {far('a')} fa, {far('b')} fb from t")
c.execute(f"""create table w as select u.*, r.rule from u left join (select symbol, d, rule from {CH} where "column" = 'open_ok') r using (symbol, d)
  where (fa > .05 and fa < 9) or (fb > .05 and fb < 9)""")
for n, k in [('1M a day', 1e6), ('10M a day', 1e7)]:
    q = c.execute(f'select count(a), count(b) from u where mdv >= {k}').fetchone()
    for lim in (.05, .07, .1, .2):
        a, b = c.execute(f"""select sum((fa > {lim} and fa < 9)::int), sum((fb > {lim} and fb < 9)::int) from u where mdv >= {k}""").fetchone()
        print(f'{n}, more than {lim:.0%} from everything: old {a} ({a / q[0] * 1e5:.1f} per 100,000 openings), new {b} ({b / q[1] * 1e5:.1f})')
print('\nnew, more than 7%, by rule and line')
t2.show(c.execute("""select coalesce(rule, 'unchanged') rule, count(*) n, sum((mdv >= 1e7)::int) n10M, sum((b > pc)::int) above, max(fb) mx,
  sum((abs(ln(b / v5)) > .05 and abs(ln(v5 / pc)) < .03)::int) five_min_says_no_gap from w where fb > .07 and fb < 9 group by all order by 2 desc""").df(), w=75)
print('\nby year, 10M a day, more than 7%')
t2.show(c.execute("""select year(d) y, sum((fa > .07 and fa < 9)::int) old, sum((fb > .07 and fb < 9)::int) new from w where mdv >= 1e7 group by 1 order by 1""").df())
d = c.execute("select * from w where mdv >= 1e7 and fb > .1 and fb < 9 order by fb desc").df()
d.to_csv(t2.OUT / 'isolated_new_10M.csv', index=False)
print('\nworst new openings, 10M a day')
t2.show(d[['symbol', 'd', 'pc', 'o', 'm0', 'v5', 'q5', 'r30', 'q30', 'rday', 'cl', 'a', 'b', 'hi', 'lo', 'fb', 'rule']].head(90), n=100, w=32)
