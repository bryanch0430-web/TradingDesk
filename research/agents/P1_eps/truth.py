"""Reference values for the EPS parser, from SEC XBRL facts (10-Q and 10-K, filed up to 2020-12-31).

One row per 8-K of a list: the quarter that ended last before the 8-K (at most 100 days earlier), with the
value of the quarter and of the same quarter a year earlier taken from ONE accession, the first 10-Q/10-K that
reports the quarter as its own. No reference if that quarter ended fewer than 5 days before the 8-K: a
late filer is then reporting the quarter before. Fourth quarters often have no tagged value; there the annual
figure minus the nine-month figure of the third-quarter 10-Q is used, good for the sign of the net income
change only.

usage: python truth.py <list.csv> <out.parquet>
"""

import sys

import duckdb
import pandas as pd

FACTS = "C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead/data/research/sec/facts.parquet"

SQL = """
with ev as (
  select cik::bigint cik, accession, filingDate::date fd from read_csv('{lst}', all_varchar=true)),
f as (
  select cik, tag, start::date s, "end"::date e, "end"::date - start::date + 1 dur, val, accn,
         filed::date filed, form
  from '{facts}' where form in ('10-Q','10-K','10-QT','10-KT','10-Q/A','10-K/A')
   and tag in ('epsd','epsb','epsbd','ni','pl','nic') and cik in (select cik from ev)
   and filed < '2021-01-01'),
own as (  -- quarter end that an accession reports as its own: the last period end of a flow item
  select cik, accn, min(filed) filed, any_value(form) form, max(e) e from f
  where dur between 75 and 380 group by 1,2),
pick as (
  select ev.*, own.accn, own.e, own.filed, own.form,
         row_number() over (partition by ev.accession order by own.e desc, own.filed, own.accn) k
  from ev join own on own.cik = ev.cik and own.e < ev.fd and own.e >= ev.fd - 100),
p as (select * from pick where k = 1 and e <= fd - 5),
cur as (
  select p.accession, f.tag, first(f.val order by f.dur) v from p join f on f.accn = p.accn and f.cik = p.cik
   and f.e = p.e and f.dur between 75 and 120 group by 1,2),
prv as (
  select p.accession, f.tag, first(f.val order by abs(f.e - p.e + 365)) v
  from p join f on f.accn = p.accn and f.cik = p.cik
   and f.e between p.e - 380 and p.e - 350 and f.dur between 75 and 120 group by 1,2),
ann as (
  select p.accession, f.tag, first(f.val) v, first(f.s) s from p join f on f.accn = p.accn and f.cik = p.cik
   and f.e = p.e and f.dur between 350 and 380 group by 1,2),
annp as (
  select p.accession, f.tag, first(f.val) v from p join f on f.accn = p.accn and f.cik = p.cik
   and f.e between p.e - 380 and p.e - 350 and f.dur between 350 and 380 group by 1,2),
nm as (  -- nine months of this year, last filing before the 10-K
  select p.accession, f.tag, arg_max(f.val, f.filed) v, arg_max(f.accn, f.filed) accn, arg_max(f.e, f.filed) e
  from p join ann a on a.accession = p.accession join f on f.cik = p.cik and f.tag = a.tag
   and abs(f.s - a.s) <= 3 and f.dur between 240 and 300 and f.filed <= p.filed group by 1,2),
nmp as (
  select nm.accession, nm.tag, first(f.val) v from nm join f on f.accn = nm.accn and f.tag = nm.tag
   and f.e between nm.e - 380 and nm.e - 350 and f.dur between 240 and 300 group by 1,2)
select p.accession, p.cik, p.fd, p.e q_end, p.form, p.accn t_accn, p.filed t_filed, t.tag,
       cur.v cur, prv.v prv, ann.v - nm.v cur4, annp.v - nmp.v prv4
from p cross join (values ('epsd'),('epsb'),('epsbd'),('ni'),('pl'),('nic')) t(tag)
left join cur on cur.accession = p.accession and cur.tag = t.tag
left join prv on prv.accession = p.accession and prv.tag = t.tag
left join ann on ann.accession = p.accession and ann.tag = t.tag
left join annp on annp.accession = p.accession and annp.tag = t.tag
left join nm on nm.accession = p.accession and nm.tag = t.tag
left join nmp on nmp.accession = p.accession and nmp.tag = t.tag
"""


def build(lst: str) -> pd.DataFrame:
    c = duckdb.connect()
    c.execute("set threads=4; set memory_limit='4GB'")
    d = c.sql(SQL.format(lst=lst, facts=FACTS)).df()
    w = d.pivot(index="accession", columns="tag", values=["cur", "prv", "cur4", "prv4"])
    w.columns = [f"{t}_{a}" for a, t in w.columns]
    base = d.drop_duplicates("accession").set_index("accession")[
        ["cik", "fd", "q_end", "form", "t_accn", "t_filed"]
    ]
    return base.join(w).reset_index().sort_values("accession", ignore_index=True)


if __name__ == "__main__":
    out = build(sys.argv[1])
    out.to_parquet(sys.argv[2])
    both = out.epsd_cur.notna() & out.epsd_prv.notna()
    y = pd.to_datetime(out.fd).dt.year
    print(
        pd.DataFrame(
            {
                "found": out.groupby(y).size(),
                "epsd both": both.groupby(y).sum(),
                "q4 ni": (out.ni_cur4.notna() & out.ni_prv4.notna() & ~both).groupby(y).sum(),
            }
        )
    )
