"""P3's list of series ends against the panel: last bar, security number, and ends that P3 does not list."""

from common import DATA, OUT, P3, connect


def main() -> None:
    con = connect()
    d = DATA.as_posix()
    con.execute(
        "create table bars as "
        + " union all ".join(
            f"select sid, symbol, d, close_ok is not null c from '{d}/panel/bars_{y}.parquet'"
            for y in range(2004, 2021)
        )
    )
    con.execute(
        """create table l as select sid, arg_max(symbol, d) symbol, max(d) last_bar
        from bars where c group by 1"""
    )
    con.execute(f"create table f as select * from '{d}/agents/P2_series/symbol_chain_final.parquet'")
    con.execute(f"""create table m as select p.series_id, p.symbol, p.last_day::date last_day, p.reason,
    p.end_type, p.sid old,
        p.n_events, p.category, f.sid from '{(P3 / "delist.parquet").as_posix()}' p left join f on f.sid0
        = p.sid
        and f.symbol = p.symbol and p.last_day between f.first_d and f.last_d where p.category like
        'Domestic Common%'""")
    print(
        con.execute("""select count(*) ends, count(m.sid) mapped, count(*) filter (m.sid <> old)
        other_number,
        count(l.sid) in_panel, count(*) filter (l.last_bar = last_day) same_last_day,
        count(*) filter (l.last_bar > last_day) panel_goes_on, count(*) filter (l.last_bar < last_day)
        panel_ends_before
        from m left join l using (sid)""")
        .df()
        .to_string(index=False)
    )
    print(
        con.execute("""select end_type, count(*) n, count(*) filter (l.last_bar > last_day) panel_goes_on
        from m left join l using (sid) group by 1 order by 2 desc""")
        .df()
        .to_string(index=False)
    )
    con.execute("""create table miss as select l.*, f.name, f.category, f.exchange from l join
        (select distinct on (sid) sid, name, category, exchange from f order by sid, last_d desc) f using
        (sid)
        left join m on m.sid = l.sid and m.last_day = l.last_bar
        where last_bar < '2020-12-15' and m.sid is null and f.category like 'Domestic Common%'""")
    print(
        "common series that end in the panel without a row in P3's list:",
        con.execute("select count(*) from miss").fetchone()[0],
    )
    print(
        con.execute("select year(last_bar) y, count(*) n from miss group by 1 order by 1").df().T.to_string()
    )
    print(con.execute("select * from miss order by last_bar limit 40").df().to_string())
    con.execute(f"copy miss to '{(OUT / 'ends_missing.parquet').as_posix()}' (format parquet)")


if __name__ == "__main__":
    main()
