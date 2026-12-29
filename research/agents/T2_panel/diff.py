"""Old table against new table, cell by cell, and against changes.parquet. Also writes one merged file per year
(old, new and raw columns side by side) for the other checks."""
import t2

c = t2.con()
CH = f"read_parquet('{(t2.NEW / 'changes.parquet').as_posix()}')"
COLS = ['sid', 'open_ok', 'close_ok', 'hi', 'lo', 'vol', 'dv', 'n', 'adj', 'flags']
tot = {}
print('schema same:', c.execute(f"describe select * from {t2.bars(t2.OLD, 2010)}").fetchall()
      == c.execute(f"describe select * from {t2.bars(t2.NEW, 2010)}").fetchall())
for y in t2.YEARS:
    o, n, r = t2.bars(t2.OLD, y), t2.bars(t2.NEW, y), t2.raw(y)
    f = (t2.OUT / f'm_{y}.parquet').as_posix()
    c.execute(f"""create or replace temp table m as select coalesce(o.symbol, n.symbol) symbol, coalesce(o.d, n.d) d,
      o.sid is not null in_old, n.sid is not null in_new,
      {', '.join(f'o.{k} {k}0, n.{k} {k}1' for k in COLS)}
      from {o} o full join {n} n on o.symbol = n.symbol and o.d = n.d""")
    q = f"""select count(*), sum(in_old::int), sum(in_new::int), count(distinct (symbol, d)),
      (select count(*) from {o}), (select count(*) from {n}),
      (select count(distinct (sid, d)) from {n}) from m"""
    a = c.execute(q).fetchone()
    res = {}
    for k in COLS:
        res[k] = c.execute(f"select count(*) from m where in_old and in_new and {k}0 is distinct from {k}1").fetchone()[0]
    u = ' union all '.join(f"""select symbol, d, sid0, sid1, '{k}' k, {k}0::double a, {k}1::double b from m
        where in_old and in_new and {k}0 is distinct from {k}1""" for k in COLS)
    c.execute(f'create or replace temp table diffs as {u}')
    c.execute(f"""create or replace temp table ch as select * from {CH} where d between '{y}-01-01' and '{y}-12-31'""")
    z = c.execute("""select count(*), count(*) filter (x.symbol is null), count(*) filter (h.symbol is null),
      count(*) filter (x.symbol is not null and h.symbol is not null and (
        (x.a is distinct from h.old and not (x.a is null and (h.old is null or isnan(h.old)))) or
        (x.b is distinct from h.new and not (x.b is null and (h.new is null or isnan(h.new)))))),
      count(*) filter (h.sid = x.sid0), count(*) filter (h.sid = x.sid1)
      from diffs x full join ch h on x.symbol = h.symbol and x.d = h.d and x.k = h."column" """).fetchone()
    dup = c.execute("""select count(*) - count(distinct (symbol, d, "column")) from ch""").fetchone()[0]
    print(y, 'rows,old,new,distinct', a, 'changed', res, '| listed+found', z[0], 'only in changes', z[1],
          'only in tables', z[2], 'value differs', z[3], 'sid=old', z[4], 'sid=new', z[5], 'dup', dup, flush=True)
    for k, v in res.items():
        tot[k] = tot.get(k, 0) + v
    lost = c.execute("select count(*) from m where in_old and not in_new").fetchone()[0]
    ok = c.execute(f"""select count(*) from m join read_parquet('{(t2.NEW / 'excluded.parquet').as_posix()}') e
       on e.symbol = m.symbol and e.d = m.d where in_old and not in_new""").fetchone()[0]
    print('   lost rows', lost, 'of these in excluded', ok, 'new rows without old',
          c.execute('select count(*) from m where not in_old').fetchone()[0], flush=True)
    c.execute(f"""copy (select m.*, r.o, r.m0, r.v5, r.q5, r.v30, r.q30, r.lc, r.m1, r.c16, r.q16, r.ticker is not null in_raw
      from m left join {r} r on r.ticker = m.symbol and r.d = m.d order by sid1, d)
      to '{f}' (format parquet, compression zstd)""")
print('TOTAL', tot, sum(tot.values()))
