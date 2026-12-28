"""Days on which many symbols have no bar although they trade the sessions around it (existence only)."""

from common import DATA, EVENTS, OUT, connect, session_table


def main() -> None:
    con = connect()
    ses = session_table()
    ses = ses[(ses["day"] >= "2004-01-01") & (ses["day"] < "2021-01-01")].reset_index(drop=True)
    ses["k"] = ses.index
    con.register("ses", ses[["k", "day"]])
    hf = (DATA / "hf").as_posix()
    # traded on at least 9 of the 10 sessions around k (5 before, 5 after), not on k itself
    con.execute(f"""create table t as select ticker, s.k::int k from read_parquet('{hf}/d_*.parquet') p
        join ses s on s.day = p.d where p.lc is not null""")
    con.execute("""create table g as select ticker, k, lead(k) over (partition by ticker order by k) nk,
        count(*) over (partition by ticker order by k rows between 4 preceding and current row) c5,
        k - lag(k, 4) over (partition by ticker order by k) span,
        lead(k, 5) over (partition by ticker order by k) - lead(k) over (partition by ticker order by k)
        span2 from t""")
    con.execute("""create table hole as select ticker, unnest(generate_series(k + 1, nk - 1)) k, nk - k -
    1 len from g
        where nk - k between 2 and 12 and span <= 5 and span2 <= 5""")
    top = con.execute("""select s.day, count(*) n, min(ticker) a, max(ticker) z,
        count(*) filter (left(ticker, 1) in ('D','E')) de from hole join ses s using (k) group by 1 order
        by 2 desc limit 25""").df()
    print(top.to_string(index=False))
    con.execute(f"""create table lost as select e.event_id, e.symbol, e.drop_reason, e.r_date::date r,
    e.entry_date::date en,
        e.base_date::date b, e.dv60 from '{EVENTS}' e where drop_reason in ('5_no_bar_at_base',
        '5_no_bar_at_reaction', '5_no_bar_at_entry')""")
    print(
        con.execute("""select case drop_reason when '5_no_bar_at_base' then b when '5_no_bar_at_reaction'
        then r else en end d,
        count(*) n, count(*) filter (dv60 >= 1e7) liquid from lost group by 1 order by 3 desc limit 12""")
        .df()
        .to_string(index=False)
    )
    top.to_csv(OUT / "holes.csv", index=False)


if __name__ == "__main__":
    main()
