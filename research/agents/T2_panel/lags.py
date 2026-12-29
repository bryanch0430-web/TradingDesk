"""One file per bucket of securities with the days before and after beside each row (new sid). Bucket = sid % 8."""
import t2

c = t2.con()
files = [(t2.OUT / f'm_{y}.parquet').as_posix() for y in t2.YEARS]
SI = f"read_parquet('{(t2.NEW / 'sessions.parquet').as_posix()}')"
for b in range(8):
    f = (t2.OUT / f'px_{b}.parquet').as_posix()
    c.execute(f"""copy (
      with a as (select m.*, s.si, case when q30 > q5 then (v30 * q30 - v5 * q5) / (q30 - q5)
             when q30 > 0 and coalesce(q5, 0) = 0 then v30 end r30
          from read_parquet({files}) m join {SI} s on s.d = m.d where sid1 is not null and sid1 % 8 = {b})
      select a.* exclude (in_old, in_new, in_raw, hi1, lo1, vol1, dv1, n1),
        lag(close_ok1) over w pc1, lag(adj1) over w padj1, lag(close_ok1 * adj1, 2) over w pc2a,
        lag(si) over w psi, lead(open_ok1 * adj1) over w no1a, lead(close_ok1 * adj1) over w nc1a, lead(si) over w nsi,
        lag(sid0) over w psid0, lag(close_ok0) over w pc0, lag(adj0) over w padj0, lag(symbol) over w psym,
        median(dv0) over (partition by sid1 order by d rows between 20 preceding and 1 preceding) mdv,
        count(*) over (partition by sid1 order by d rows between 20 preceding and 1 preceding) npre
      from a window w as (partition by sid1 order by d) order by sid1, d) to '{f}' (format parquet, compression zstd)""")
    print(b, c.execute(f"select count(*), count(r30), count(mdv) from '{f}'").fetchone(), flush=True)
