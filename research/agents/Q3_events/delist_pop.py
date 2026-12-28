"""Whole-population tests of the reasons: does a company that was 'taken over' go on reporting quarters?"""

import pandas as pd

from common import EVENTS, FILINGS, OUT, P3, connect


def main() -> None:
    con = connect()
    d = pd.read_parquet(P3 / "delist.parquet")
    d = d[d["category"].str.startswith("Domestic Common Stock", na=False) & (d["end_type"] == "ended")]
    con.register("d", d)
    con.execute(f"""create table j as select d.series_id, any_value(d.symbol) symbol, any_value(d.name)
    as name,
        any_value(d.cik::bigint) cik, any_value(last_day::date) last_day, any_value(reason) reason,
        any_value(n_events) n_events,
        any_value(payoff) payoff, any_value(d_103) d_103, any_value(d_201) d_201, any_value(d_501) d_501,
        any_value(d_301) d_301,
        any_value(d_docs) d_docs, any_value(d_425) d_425, any_value(d_25) d_25, any_value(d_15) d_15,
        count(f.cik) as quarters, max(f.filingDate) last_report
        from d left join '{FILINGS}' f on f.cik = d.cik::bigint and f.form in ('10-Q', '10-K')
          and f.filingDate::date between last_day::date + 100 and last_day::date + 500 group by 1""")
    con.execute(f"""create table v as select series_id, max(dv60) dv, max(entry_date)::date last_event
    from '{EVENTS}' where keep
                    group by 1""")
    j = con.execute("select j.*, v.dv, v.last_event from j left join v using (series_id)").df()
    j["goes_on"] = j["quarters"] >= 2
    print(j.groupby("reason").agg(series=("goes_on", "size"), goes_on=("goes_on", "sum")))
    x = j[j["reason"].isin(["acquisition", "acquisition_docs"]) & j["goes_on"]]
    print(
        "paid in full, reports at least two more quarters:",
        len(x),
        "with events",
        int((x["n_events"] > 0).sum()),
        "ever USD 10m a day",
        int((x["dv"] >= 1e7).sum()),
    )
    cols = [
        "symbol",
        "name",
        "last_day",
        "reason",
        "quarters",
        "d_201",
        "d_501",
        "d_301",
        "d_docs",
        "d_25",
        "d_15",
        "dv",
    ]
    print(x[x["n_events"] > 0].sort_values("dv", ascending=False)[cols].head(60).to_string(index=False))
    y = j[
        j["reason"].isin(["delisting_notice", "form_25_15", "unknown"])
        & (j["quarters"] == 0)
        & (j["n_events"] > 0)
    ]
    print("cut, but no quarterly report at all afterwards:", y.groupby("reason").size().to_dict())
    print(y.sort_values("dv", ascending=False)[cols].head(45).to_string(index=False))
    j.to_parquet(OUT / "delist_pop.parquet", index=False)


if __name__ == "__main__":
    main()
