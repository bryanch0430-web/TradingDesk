"""Do P3's kept events find their security in the panel of price bars? Dates and existence only.

First with P3's `sid` as it stands, then through symbol_chain_final (P3's sid is its `sid0`) by symbol
and date.
"""

import duckdb

from common import DATA, EVENTS, OUT, P3, connect

PANEL = (DATA / "panel").as_posix()
FINAL = (DATA / "agents/P2_series/symbol_chain_final.parquet").as_posix()


def load(con: duckdb.DuckDBPyConnection) -> None:
    used = (P3 / "symbol_chain_used.parquet").as_posix()
    con.execute(f"create view chain as select * from '{PANEL}/symbol_chain.parquet'")
    con.execute(f"create view used as select * from '{used}'")
    con.execute(f"create table f as select * from '{FINAL}'")
    con.execute(f"create table ev as select *, dv60 >= 1e7 and n60 >= 55 liquid from '{EVENTS}' where keep")
    years = [
        f"""select sid, d, symbol, close_ok is not null c, open_ok is not null o
            from '{PANEL}/bars_{year}.parquet'"""
        for year in range(2004, 2021)
    ]
    con.execute("create table bars as " + " union all ".join(years))


def joined(con: duckdb.DuckDBPyConnection, name: str, key: str) -> None:
    """Existence of a bar at base, R and entry when the security number is `key`."""
    con.execute(f"""create table {name} as
        with e as (select ev.*, f.sid new_sid from ev left join f on f.sid0 = ev.sid
                   and f.symbol = ev.symbol and ev.base_date between f.first_d and f.last_d)
        select e.event_id, e.stock_set, e.liquid, e.symbol, e.new_sid,
               e.new_sid is distinct from e.sid changed,
               e.new_sid is null unmapped, b.symbol found, b.c cb, r.c cr, x.o oe
        from e left join bars b on b.sid = {key} and b.d = e.base_date::date
        left join bars r on r.sid = {key} and r.d = e.r_date::date
        left join bars x on x.sid = {key} and x.d = e.entry_date::date""")
    print(f"--- joined by {key}")
    print(
        con.execute(f"""select stock_set, liquid, count(*) n, count(*) filter (unmapped) unmapped,
        count(*) filter (changed) number_differs, count(*) filter (found = symbol) right_symbol,
        count(*) filter (found <> symbol) other_company, count(*) filter (found is null) nothing,
        count(*) filter (cb) close_b, count(*) filter (cr) close_r, count(*) filter (oe) open_e
        from {name} group by all order by 1, 2""")
        .df()
        .to_string(index=False)
    )


def main() -> None:
    con = connect()
    load(con)
    print(
        con.execute("""select count(*) pieces, count(*) filter (c.sid is null) not_in_panel_chain,
        count(*) filter (c.sid <> u.sid) other_sid from used u left join chain c
        on c.symbol = u.symbol and c.first_d = u.first_d and c.last_d = u.last_d""")
        .df()
        .to_string(index=False)
    )
    joined(con, "raw", "e.sid")
    joined(con, "mapped", "e.new_sid")
    con.execute(f"copy mapped to '{(OUT / 'panel_hits.parquet').as_posix()}' (format parquet)")


if __name__ == "__main__":
    main()
