"""Step 0: three stretches of the minute set spell symbols in another way. Corrected copies of the four files.

  2017-10-19 to 2017-11-03  dots lost, and put back after the fifth letter: HEI.A -> HEIA, ABR.PRA -> ABRPR.A.
      A name seen only in the stretch gets the one dotted name around it that has the same letters.
  2020-04-29 and 2020-04-30  Nasdaq symbols of five letters stand twice, CMCS.A and CMCSA, with equal rows.
      The second one gets the prefix 'DUP:' and is excluded with that reason.
  from 2020-12-15           CMCSA for CMCS.A and JPMpC for JPM.PRC, written back. On 2020-12-18 and from
      2020-12-28 the set also holds about 6,500 over-the-counter stocks a day that it never held before: a
      symbol that did not trade from 2020-10-01 to 2020-12-14 and first shows up on one of those five days
      gets the prefix 'OTC:' and is excluded. New listings of those days are lost with them.
No row is dropped and no number is changed here. usage: python spelling.py
"""

import pandas as pd
from common import FIXED, HF, connect

RENAME = """case when d >= date '2020-12-15' and regexp_matches(ticker, '^[A-Z]{5}$')
    then ticker[1:4] || '.' || ticker[5]
  when d >= date '2020-12-15' and regexp_matches(ticker, '^[A-Z]+p[A-Z]?$')
    then regexp_replace(ticker, 'p([A-Z]?)$', '.PR\\1') else ticker end"""
SQL = """
create table f as select h.* replace ({rename} as ticker), ticker spelled from read_parquet('{dec}') h;
create table seen as select distinct ticker from read_parquet({before}) union
  select distinct ticker from f where d < date '2020-12-15';
create table late as select ticker from f group by 1 having ticker not in (select ticker from seen)
  and (min(d) = date '2020-12-18' or min(d) >= date '2020-12-28');
"""


def src(m: str) -> str:
    return (HF / f'd_{m}.parquet').as_posix()


def undotted(inside: set[str], around: set[str]) -> dict[str, str]:
    """Name used only inside the stretch -> the one dotted name around it with the same letters."""
    k: dict[str, list[str]] = {}
    for t in sorted(around - inside):
        if '.' in t:
            k.setdefault(t.replace('.', ''), []).append(t)
    new = {t: k.get(t.replace('.', ''), []) for t in inside - around}
    return {t: v[0] for t, v in new.items() if len(v) == 1}


def write(c, m: str, query: str) -> None:
    out = FIXED[f'd_{m}'].as_posix()
    c.execute(f"copy ({query} order by ticker, d) to '{out}'")
    n0 = c.execute(f"select count(*) from '{src(m)}'").fetchone()[0]
    n, u, z = c.execute(f"select count(*), count(distinct (ticker, d)), max(d) from '{out}'").fetchone()
    assert n == n0 == u and str(z)[:7] == m, (m, n0, n, u, z)
    q = f"""select count(*) from '{out}' f anti join '{src(m)}' h using (ticker, d)"""
    k, x = (c.execute(q + e).fetchone()[0] for e in ('', " where regexp_matches(ticker, '^(OTC|DUP):')"))
    print(m, 'rows', n, 'respelled', k - x, 'marked for exclusion', x)


def october_2017(c) -> None:
    a, z = "date '2017-10-19'", "date '2017-11-03'"
    q = f"select distinct ticker, d between {a} and {z} w from read_parquet(?)"
    x = c.execute(q, [[src(m) for m in ('2017-08', '2017-09', '2017-10', '2017-11', '2017-12')]]).df()
    ren = undotted(set(x.ticker[x.w]), set(x.ticker[~x.w]))
    c.register('ren', pd.DataFrame({'t0': list(ren), 't1': list(ren.values())}))
    for m in ('2017-10', '2017-11'):
        write(
            c,
            m,
            f"""select h.* replace (case when d between {a} and {z} then coalesce(t1, ticker)
            else ticker end as ticker) from '{src(m)}' h left join ren on t0 = ticker""",
        )


def april_2020(c) -> None:
    write(
        c,
        '2020-04',
        f"""select h.* replace (case when exists (select 1 from '{src('2020-04')}' g where g.d = h.d
          and g.ticker = h.ticker[1:4] || '.' || h.ticker[5] and g.lo is not distinct from h.lo
          and g.hi is not distinct from h.hi)
          then 'DUP:' || ticker else ticker end as ticker) from '{src('2020-04')}' h""",
    )


def december_2020(c) -> None:
    before = [src('2020-10'), src('2020-11')]
    for q in SQL.format(rename=RENAME, dec=src('2020-12'), before=before).split(';'):
        if q.strip():
            c.execute(q)
    write(
        c,
        '2020-12',
        """select f.* exclude (spelled) replace (case when l.ticker is null then f.ticker
        else 'OTC:' || f.ticker end as ticker) from f left join late l using (ticker)""",
    )


def main() -> None:
    c = connect()
    october_2017(c), april_2020(c), december_2020(c)


if __name__ == '__main__':
    main()
