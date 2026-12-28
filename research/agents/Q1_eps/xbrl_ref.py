"""SEC XBRL reference for the quarter an earnings 8-K reports; written without the builder's truth.py.

Quarter E = latest period end (quarter or fiscal year) 5 to 120 days before the 8-K. For a plain quarter both
values come from the first 10-Q/10-K that reports E. A fourth quarter is the fiscal year minus nine months,
year values from the 10-K, nine-month values from the 10-Q of the third quarter, same tag throughout.
"""

import pathlib

import duckdb
import numpy as np
import pandas as pd

W = pathlib.Path(__file__).resolve().parents[3]
EPS = ["epsd", "epsbd", "epsb"]
NI = ["nic", "ni", "pl"]


def load_facts(ciks: list[int]) -> pd.DataFrame:
    con = duckdb.connect()
    con.execute("set threads=4; set memory_limit='3GB'")
    con.register("c", pd.DataFrame({"cik": ciks}))
    f = con.execute(
        f"select f.* from '{(W / 'data/research/sec/facts.parquet').as_posix()}' f join c using (cik) "
        "where form like '10-%' and tag in ('epsd','epsbd','epsb','nic','ni','pl')"
    ).df()
    for c in ("start", "end", "filed"):
        f[c] = pd.to_datetime(f[c])
    f["days"] = (f["end"] - f["start"]).dt.days + 1
    f["span"] = np.select(
        [f.days.between(75, 125), f.days.between(245, 295), f.days.between(345, 380)], ["q", "9m", "fy"], ""
    )
    return f[f.span != ""]


def first(g: pd.DataFrame, end: pd.Timestamp, span: str, after: pd.Timestamp) -> str | None:
    """Accession of the first filing on or after `after` that reports the period."""
    x = g[(g["end"] == end) & (g.span == span) & (g.filed >= after)]
    return None if x.empty else x.sort_values(["filed", "accn"]).accn.iloc[0]


def value(g: pd.DataFrame, accn: str | None, tag: str, end: pd.Timestamp, span: str, slack: int = 0) -> float:
    x = g[(g.accn == accn) & (g.tag == tag) & (g.span == span) & ((g["end"] - end).dt.days.abs() <= slack)]
    return float(x.val.iloc[-1]) if len(x) else np.nan


def year_before(end: pd.Timestamp) -> pd.Timestamp:
    return end - pd.Timedelta(days=365)


def reference(g: pd.DataFrame, day: pd.Timestamp) -> dict:
    """Values for one 8-K filed on `day` from the facts `g` of that company."""
    out: dict = {"kind": None}
    e = g[(g.span.isin(["q", "fy"])) & (g["end"] <= day - pd.Timedelta(days=5))]
    if e.empty or (day - e["end"].max()).days > 120:
        return out
    end = e["end"].max()
    span = "q" if (e[e["end"] == end].span == "q").any() else "fy"
    lag = day - pd.Timedelta(days=5)
    acc = first(g, end, span, lag)
    if acc is None:
        return out
    ago = year_before(end)
    out |= {"end": end, "accn": acc}
    if span == "q":
        for tag in EPS:
            a, b = value(g, acc, tag, end, "q"), value(g, acc, tag, ago, "q", 12)
            if a == a and b == b:
                out |= {"kind": "q", "eps_tag": tag, "r": a, "r0": b}
                break
        for tag in NI:
            a, b = value(g, acc, tag, end, "q"), value(g, acc, tag, ago, "q", 12)
            if a == a and b == b:
                out |= {"kind": out["kind"] or "q_ni", "n": a, "n0": b}
                break
        return out
    n = g[(g.span == "9m") & (g["end"] < end) & (g["end"] >= end - pd.Timedelta(days=130))]
    if n.empty:
        return out
    e3 = n["end"].max()
    acc3 = first(g, e3, "9m", e3)
    for tags, x, y in ((EPS, "r", "r0"), (NI, "n", "n0")):
        for tag in tags:
            v = [
                value(g, acc, tag, end, "fy"),
                value(g, acc3, tag, e3, "9m"),
                value(g, acc, tag, ago, "fy", 12),
                value(g, acc3, tag, year_before(e3), "9m", 12),
            ]
            if all(i == i for i in v):
                out |= {"kind": "q4", x: round(v[0] - v[1], 4), y: round(v[2] - v[3], 4)}
                break
    return out


def build(events: pd.DataFrame) -> pd.DataFrame:
    f = load_facts(sorted(set(events.cik)))
    groups = dict(tuple(f.groupby("cik")))
    rows = []
    for r in events.itertuples():
        g = groups.get(r.cik)
        rows.append(
            {"accession": r.accession} | (reference(g, pd.Timestamp(r.filingDate)) if g is not None else {})
        )
    return pd.DataFrame(rows)


if __name__ == "__main__":
    ev = pd.read_csv(W / "data/research/press_test.csv", dtype={"accession": str})
    t = build(ev)
    t.to_parquet(W / "data/research/agents/Q1_eps/xbrl_ref.parquet")
    print(t.kind.value_counts(dropna=False).to_dict())
