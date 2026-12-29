"""How many replaced openings had an average of 09:35-10:00 or of the first five minutes that agrees with the first trade?
The rule text says such a price is not a misprint. By volume line and by the source of the new price."""
import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
c.execute(f"""create table t as select symbol, sid1 sid, d, o, m0, v5, q5, r30, v30, open_ok0 a, open_ok1 b, close_ok1 cl, pc1 * padj1 / adj1 pc, mdv, lc,
  case when open_ok1 = close_ok1 then 'close of the day' when abs(open_ok1 / r30 - 1) < 1e-6 then 'average 09:35-10:00' else 'rest of the day' end src
  from {P} where m0 < 600 and open_ok1 <> o and pc1 is not null and flags1 & 4 > 0""")
print(c.execute("""select case when mdv >= 1e7 and pc >= 5 then '10M' when mdv >= 1e6 and pc >= 5 then '1M' else 'rest' end line, src, count(*) n,
  count(*) filter (abs(ln(o / r30)) < .07) half_hour_agrees, count(*) filter (abs(ln(o / v5)) < .05 and v5 * q5 >= 2e4) five_min_agrees,
  count(*) filter (abs(ln(o / r30)) < .07 and abs(ln(o / v5)) < .07 and v5 * q5 >= 2e4) both_agree
  from t group by all order by 1, 2""").df().to_string())
x = c.execute("""select symbol, d, pc, o, v5, v5 * q5 / 1e3 k5, r30, cl, a, b, src, ln(o / pc) gap, ln(b / o) err from t where pc >= 5 and mdv >= 1e6
  and (abs(ln(o / r30)) < .07 or r30 is null and lc is not null and abs(ln(o / v5)) < .05) and (v5 is null or abs(ln(o / v5)) < .1) order by abs(err) desc""").df()
print(len(x), 'in lines of 1M+ where the half hour agrees with the first trade')
print(x.head(70).round(3).to_string())
print('error toward the last close:', (x.gap * x.err < 0).sum(), 'away:', (x.gap * x.err > 0).sum())
x.to_csv(t2.OUT / 'agree_but_replaced.csv', index=False)
