"""Third proof of the symbol: file names of the filer's own reports, such as wday-20200430.htm (2019 on)."""

from common import EVENTS, FILINGS, OUT, connect


def main() -> None:
    con = connect()
    con.execute(f"""create table doc as
        select cik, filingDate::date d, lower(regexp_extract(primaryDocument,
        '^([a-zA-Z]{{1,6}})[-_]?(19|20)[0-9]{{6}}', 1)) t
        from '{FILINGS}' where filingDate >= '2009-01-01'""")
    con.execute(
        "delete from doc where t = '' or t in ('form', 'q', 'k', 'd', 'ex', 'x', 'fy', 'doc', 'body', 'a')"
    )
    con.execute(f"""create table j as
        select e.event_id, any_value(e.cik) cik, any_value(e.symbol) symbol, any_value(e.year) y,
        any_value(e.dv60) dv,
               any_value(e.zip_ticker) zt, count(*) n,
               bool_or(d.t = lower(regexp_replace(e.symbol, '[^A-Za-z]', '', 'g'))
                       or d.t = lower(split_part(e.symbol, '.', 1))) ok, string_agg(distinct d.t, ',') seen
        from '{EVENTS}' e join doc d on d.cik = e.cik and abs(date_diff('day', d.d, e.base_date::date))
        <= 200
        where e.keep group by e.event_id""")
    print(
        con.execute("""select y, count(*) events_with_a_name, count(*) filter (ok) same,
        count(*) filter (not ok and dv >= 1e7) other_and_liquid from j group by 1 order by 1""")
        .df()
        .to_string(index=False)
    )
    con.execute(f"copy j to '{(OUT / 'doc_names.parquet').as_posix()}' (format parquet)")
    print(
        con.execute("""select cik, symbol, seen, count(*) n, min(y) y0, max(y) y1, median(dv) dv from j
        where not ok and y >= 2019 group by all order by dv desc limit 90""")
        .df()
        .to_string(index=False)
    )


if __name__ == "__main__":
    main()
