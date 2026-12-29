"""cik_periods against the filers: names with their dates, and 10-Q and 10-K filing dates (no 8-K is read). usage: big | rnd | orphan | gaps"""
import json
import sys

import t2

c = t2.con()
SEC = (t2.W / 'data/research/sec').as_posix()
c.execute(f"create table k as select sid, cik, from_d::date a, to_d::date z, evidence e from read_parquet('{(t2.NEW / 'cik_periods.parquet').as_posix()}')")
c.execute(f"create table co as select cik, name, formerNames f from read_parquet('{SEC}/companies.parquet')")
c.execute(f"create table fi as select cik, form, filingDate::date fd, reportDate rd from read_parquet('{SEC}/filings.parquet') where form in ('10-Q', '10-K', '10-K405', '10-Q/A', '10-K/A') and filingDate < '2021-01-01'")
c.execute(f"""create table h as select symbol, sid, first_d::date a, last_d::date z, category cat from read_parquet('{(t2.NEW / 'symbol_chain.parquet').as_posix()}')""")
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
c.execute(f"create table l as select sid1 sid, sum(dv0) dv, count(*) n, median(dv0) mdv, min(d)::date a, max(d)::date z from {P} group by 1")
STOCK = "sid in (select sid from h where cat like '%Common Stock%' or cat like '%ADR%')"


def names(f, a, z):
    """Names the filer carried between two dates: former names with their ranges, else today's."""
    r = []
    for x in json.loads(f or '[]'):
        if (x.get('from') or '')[:10] <= z and (x.get('to') or '9999')[:10] >= a:
            r.append(f"{x['name']} [{(x.get('from') or '')[:7]}..{(x.get('to') or '')[:7]}]")
    return '; '.join(r)


def show(ids):
    for s in ids:
        sy = c.execute('select symbol, a, z from h where sid = ? order by a', [s]).fetchall()
        print(f"\n{s}", ' '.join(f'{x[0]}({x[1]:%y%m}-{x[2]:%y%m})' for x in sy))
        for cik, a, z, e, nm, f in c.execute("select k.cik, a, z, e, name, f from k left join co using (cik) where sid = ? order by a", [s]).fetchall():
            q = c.execute("select count(*), min(fd), max(fd) from fi where cik = ? and fd between ? and ?", [cik, a, z]).fetchone()
            print(f"   {cik} {a:%Y-%m}..{z:%Y-%m} {nm} | {names(f, str(a), str(z))[:110]} | 10-Q/K {q[0]} of {round((z - a).days / 91)} | {e[:40]}")


if sys.argv[1] == 'big':
    show([x[0] for x in c.execute(f"select sid from l where {STOCK} order by dv desc limit 100").fetchall()])
elif sys.argv[1] == 'rnd':
    show([x[0] for x in c.execute(f"""select sid from l where {STOCK} and mdv >= 1e6 and n > 250 and sid not in (select sid from l where {STOCK} order by dv desc limit 100)
      order by hash(sid::varchar || 'T2-cik') limit 100""").fetchall()])
elif sys.argv[1] == 'orphan':
    r = c.execute("""with x as (select cik, sid, a from k where cik is not null qualify row_number() over (partition by cik order by a) = 1)
      select x.sid, x.cik, x.a, co.name, q.n, q.f1, q.l1, p.cik before_cik, p.a pa, p.z pz, cb.name before_name, l.mdv / 1e6 m,
        (select count(*) from fi where cik = p.cik and fd between q.f1 and x.a) before_filed, (select string_agg(symbol, ' ' order by a) from h where h.sid = x.sid) syms
      from x join l on l.sid = x.sid join lateral (select count(*) n, min(fd) f1, max(fd) l1 from fi where fi.cik = x.cik and fd < x.a - 30) q on true
      join k p on p.sid = x.sid and p.z < x.a and p.z > x.a - 40 left join co on co.cik = x.cik left join co cb on cb.cik = p.cik
      where q.n >= 1 and l.mdv >= 3e5 order by l.mdv desc""").df()
    print(len(r), 'lines whose later number filed 10-Q or 10-K more than 30 days before it is used')
    print(r.to_string())
else:
    r = c.execute("""select k.sid, k.cik, k.a, k.z, co.name, l.mdv / 1e6 m, (select count(*) from fi where cik = k.cik and fd between k.a and k.z) n, round(datediff('day', k.a, k.z) / 91) want, left(k.e, 50) e,
      (select string_agg(symbol, ' ' order by a) from h where h.sid = k.sid) syms from k join l using (sid) left join co using (cik)
      where k.cik is not null and datediff('day', k.a, k.z) > 300 and l.mdv >= 5e6 and k.sid in (select sid from h where cat like 'Domestic Common Stock%') order by l.mdv desc""").df()
    r = r[r.n < 0.6 * r.want]
    print(len(r), 'domestic common stocks of 5M+ whose number filed less than 60% of the expected reports')
    print(r.head(120).to_string())
