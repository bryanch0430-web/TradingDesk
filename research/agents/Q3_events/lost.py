"""Liquid events that P3 threw away for want of a symbol, by the filer's ticker of the day in the raw bars."""

from common import COMPANIES, DATA, EVENTS, OUT, connect


def main() -> None:
    con = connect()
    hf = (DATA / "hf").as_posix()
    con.execute(f"""create table e as select event_id, cik, year, zip_ticker, replace(zip_ticker, '-',
    '.') t,
        base_date::date b, drop_reason, category, exchange, ticker_confidence, symbol
        from '{EVENTS}' where not keep and zip_ticker is not null and
        (starts_with(drop_reason, '2_') or starts_with(drop_reason, '5_'))""")
    con.execute(f"""create table px as select ticker, d, dv from read_parquet('{hf}/d_*.parquet')
        where dv >= 1e7 and lc is not null and ticker in (select t from e union select replace(t, '.',
        '') from e)""")
    con.execute(f"""create table l as select e.*, max(px.dv) dv, c.name from e
        join px on px.d = e.b and px.ticker in (e.t, replace(e.t, '.', ''))
        left join (select distinct on (cik) cik, name from '{COMPANIES}') c on c.cik = e.cik group by
        all""")
    print(
        con.execute("""select drop_reason, count(*) n, count(distinct cik) companies from l group by 1
        order by 2 desc
        """)
        .df()
        .to_string(index=False)
    )
    print(
        con.execute("""select name, cik, t, drop_reason, any_value(category) cat, count(*) n, min(year)
        y0, max(year) y1,
        median(dv) dv, any_value(ticker_confidence) conf from l group by all order by n desc limit 100
        """)
        .df()
        .to_string(index=False)
    )
    con.execute(f"copy l to '{(OUT / 'lost.parquet').as_posix()}' (format parquet)")


if __name__ == "__main__":
    main()
