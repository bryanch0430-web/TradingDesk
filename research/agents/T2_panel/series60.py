"""60 random lines of liquid common stocks: every letter and name they carried, and the largest gap at a change of letters."""
import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
H = f"read_parquet('{(t2.NEW / 'symbol_chain.parquet').as_posix()}')"
K = f"read_parquet('{(t2.NEW / 'cik_periods.parquet').as_posix()}')"
c.execute(f"""create table q as select sid1 sid, count(*) n from {P} where pc1 >= 5 and mdv >= 1e6 and sid1 in (select sid from {H} where category like '%Common%') group by 1 having n > 250""")
c.execute("create table r as select sid from q order by hash(sid::varchar || 'T2-sixty') limit 60")
h = c.execute(f"""select h.sid, string_agg(h.symbol || ' ' || coalesce(h.name, '?') || ' ' || h.first_d::date || '/' || h.last_d::date, ' | ' order by h.first_d) chain,
  (select string_agg(cik::bigint || ' from ' || from_d::date, ', ' order by from_d) from {K} k where k.sid = h.sid) ciks,
  (select round(max(abs(ln(open_ok1 * adj1 / (pc1 * padj1)))), 2) from {P} p where p.sid1 = h.sid and p.symbol <> p.psym) jump
  from {H} h join r using (sid) group by 1 order by 1""").fetchall()
print(c.execute('select count(*) from q').fetchone(), 'lines to draw from')
for x in h:
    print(*x, sep=' ; ')
