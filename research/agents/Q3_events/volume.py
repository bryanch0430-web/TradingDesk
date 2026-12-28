"""Own 60-session dollar volume up to the base day, the plan's median rule, and the choice among share
classes.

Only bars up to and including the base day are read.
"""

from common import DATA, EVENTS, OUT, connect, session_table


def main() -> None:
    con = connect()
    d = DATA.as_posix()
    ses = session_table()
    ses = ses[(ses["day"] >= "2004-01-01") & (ses["day"] < "2021-01-01")].reset_index(drop=True)
    ses["k"] = ses.index
    con.register("s0", ses[["k", "day"]])
    con.execute("create table ses as select k::int k, day::date as day from s0")
    con.execute(f"create table f as select * from '{d}/agents/P2_series/symbol_chain_final.parquet'")
    con.execute(
        f"""create table pc as select distinct sid, cik::bigint cik, category
            from '{d}/panel/symbol_chain.parquet' where cik is not null"""
    )
    con.execute(
        "create table px as "
        + " union all ".join(
            f"""select b.sid, s.k, b.dv, b.close_ok c, b.symbol
            from '{d}/panel/bars_{y}.parquet' b join ses s on s.day = b.d"""
            for y in range(2004, 2021)
        )
    )
    con.execute(f"""create table e as select e.event_id, e.cik::bigint cik, e.year, e.symbol,
    e.stock_set, e.partnership, e.dv60, e.n60,
        f.sid, s.k from '{EVENTS}' e join f on f.sid0 = e.sid and f.symbol = e.symbol and e.base_date
        between f.first_d and f.last_d
        join ses s on s.day = e.base_date::date where e.keep""")
    con.execute("create table w as select event_id, sid, 1 own from e")
    con.execute("""insert into w select e.event_id, pc.sid, 0 from e join pc on pc.cik = e.cik and pc.sid
    <> e.sid
                   and pc.category like 'Domestic Common%'""")
    con.execute("""create table v as select w.event_id, w.sid, any_value(w.own) own, any_value(px.symbol)
    sym, sum(coalesce(px.dv, 0)) / 60 mean_dv,
        list_sort(list(coalesce(px.dv, 0))) dvs, count(*) filter (px.dv > 0) traded, max(px.c) filter
        (px.k = e.k) c
        from w join e using (event_id) join px on px.sid = w.sid and px.k between e.k - 59 and e.k group
        by 1, 2""")
    con.execute("""create table m as select * exclude (dvs), (coalesce(list_extract(dvs, 30 - (60 -
    len(dvs))), 0)
        + coalesce(list_extract(dvs, 31 - (60 - len(dvs))), 0)) / 2 med from v""")
    con.execute(
        """create table j as select e.*, m.mean_dv, m.med, m.traded, m.c
        from e left join m on m.event_id = e.event_id and m.own = 1"""
    )
    print(
        con.execute("""select count(*) n, count(mean_dv) found, count(*) filter (abs(mean_dv / dv60 - 1)
        <= 0.001) mean_same,
        count(*) filter (abs(mean_dv / dv60 - 1) <= 0.05) mean_5pc, count(*) filter (abs(traded - n60) <=
        0) n_same,
        count(*) filter (abs(traded - n60) <= 1) n_1 from j where k >= 59""")
        .df()
        .to_string(index=False)
    )
    print(
        con.execute("""select year, count(*) kept, count(*) filter (med >= 1e7 and traded >= 55) med10,
        count(*) filter (med >= 1e7
        and traded >= 55 and c >= 5) eligible, count(*) filter (med >= 1e7 and traded >= 55 and c >= 5
        and not partnership) no_lp,
        count(*) filter (dv60 >= 1e7 and n60 >= 55) mean10 from j where stock_set = 'main' group by
        rollup(year) order by 1""")
        .df()
        .to_string(index=False)
    )
    print(
        con.execute("""with o as (select event_id, max(mean_dv) best, arg_max(sym, mean_dv) sym from m
        where own = 0 and traded >= 30 group by 1)
        select j.cik, j.symbol, o.sym other, count(*) n, min(year) y0, max(year) y1, median(j.mean_dv)
        mine, median(o.best) others
        from j join o using (event_id) where o.best > j.mean_dv * 1.02 group by all order by others desc
        limit 60""")
        .df()
        .to_string(index=False)
    )
    con.execute(f"copy j to '{(OUT / 'volume.parquet').as_posix()}' (format parquet)")


if __name__ == "__main__":
    main()
