"""Odd first prints used as the opening (table of 1.3); late first trades in the 'half hour agrees' count; banned symbols; row order of two rebuilt files."""
import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
for m in (1e6, 1e7):
    for far, near in ((.05, .02), (.07, .03), (.10, .03)):
        a, b = (f"count(*) filter (abs(ln({x} / pc)) > {far} and abs(ln({x} / r30)) > {far} and abs(ln(v5 / pc)) < {near} and abs(ln(r30 / pc)) < {near})" for x in ('a', 'b'))
        r = c.execute(f"select {a}, {b}, count(*) from (select pc1 * padj1 / adj1 pc, v5, r30, open_ok0 a, open_ok1 b from {P} where pc1 >= 5 and mdv >= {m})").fetchone()
        print(f'line {m:.0e}, print more than {far:.0%} off, the rest within {near:.0%} of the last close: old, new, stock-days', r)
c.execute(f"""create table t as select symbol, d, o, m0, v5, q5, r30, q30, open_ok1 b, close_ok1 cl, pc1 * padj1 / adj1 pc, mdv from {P}
  where m0 < 600 and open_ok1 <> o and pc1 is not null and flags1 & 4 > 0 and abs(open_ok1 / r30 - 1) >= 1e-6 or (m0 < 600 and open_ok1 <> o and pc1 is not null and flags1 & 4 > 0 and r30 is null)""")
print(c.execute("""select case when mdv >= 1e7 and pc >= 5 then '10M' when mdv >= 1e6 and pc >= 5 then '1M' else 'rest' end line, count(*) n, count(*) filter (abs(ln(o / r30)) < .07) agrees,
  count(*) filter (abs(ln(o / r30)) < .07 and m0 < 575) agrees_first_trade_before_0935, count(*) filter (abs(ln(o / r30)) < .07 and m0 >= 575) first_trade_later,
  count(*) filter (abs(ln(o / v5)) < .15 and v5 * q5 >= 1e5 and m0 < 575) five_min_confirm_100k from t group by 1 order by 1""").df().to_string())
print(c.execute("""select symbol, d::date::varchar d, m0, pc, o, v5, v5 * q5 / 1e3 k5, r30, r30 * q30 / 1e3 k30, b, cl, mdv / 1e6 m from t where mdv >= 1e6 and pc >= 5 and abs(ln(o / r30)) < .07 order by m0 < 575 desc, d""").df().round(3).to_string())
n = [c.execute(f"select count(*) from {P} where symbol in {tuple(t2.BAN)}").fetchone()[0], c.execute(f"select count(*) from read_parquet('{(t2.OUT / 'yahoo.parquet').as_posix()}') where symbol in {tuple(t2.BAN)}").fetchone()[0],
     c.execute(f"select count(*) from read_csv('{(t2.OUT / 'repairs.csv').as_posix()}') where symbol in {tuple(t2.BAN)}").fetchone()[0]]
print('rows with a banned symbol in px, yahoo, repairs:', n, '| newest day in px:', c.execute(f'select max(d) from {P}').fetchone()[0])
for f in ('changes', 'excluded'):
    x, y = (f"read_parquet('{(p / (f + '.parquet')).as_posix()}', file_row_number = true)" for p in (t2.NEW, t2.OUT / 'rebuild/panel2'))
    col = [k[0] for k in c.execute(f'describe select * exclude (file_row_number) from {x}').fetchall()]
    same = ' and '.join(f'x."{k}" is not distinct from y."{k}"' for k in col)
    print(f, 'rows at another place in the rebuilt file:', c.execute(f'select count(*) filter (not ({same})), count(*) from {x} x join {y} y using (file_row_number)').fetchone())
