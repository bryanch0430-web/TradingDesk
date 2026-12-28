"""Coverage and accuracy by group: news direction, losses, banks, fourth quarters, splits, size, year."""

import pathlib

import numpy as np
import pandas as pd
from compare_labels import wilson
from compare_xbrl import joined
from xbrl_ref import load_facts, year_before

W = pathlib.Path(__file__).resolve().parents[3]


def original_year_ago(d: pd.DataFrame) -> pd.Series:
    """EPS of the year-ago quarter as first reported a year earlier (same tag), or NaN."""
    f = load_facts(sorted(set(d.cik)))
    f = f[f.span == "q"].sort_values(["filed", "accn"])
    by = {k: g for k, g in f.groupby(["cik", "tag"])}
    out = []
    for r in d.itertuples():
        g = by.get((r.cik, r.eps_tag)) if isinstance(r.eps_tag, str) else None
        if g is None or pd.isna(r.end):
            out.append(np.nan)
            continue
        ago = year_before(r.end)
        x = g[((g["end"] - ago).dt.days.abs() <= 12) & (g.filed < r.end - pd.Timedelta(days=100))]
        out.append(float(x.val.iloc[0]) if len(x) else np.nan)
    return pd.Series(out, index=d.index)


def share(k: int, n: int) -> str:
    if n == 0:
        return "   -"
    a, b = wilson(k, n)
    return f"{k:3d}/{n:<3d} {k / n:.3f} ({a:.3f}-{b:.3f})"


def table(d: pd.DataFrame, groups: dict[str, pd.Series]) -> None:
    print(f"{'group':34s} {'pair returned':28s} {'exact (plain quarters)':28s} sign, ties out")
    for name, m in groups.items():
        g = d[m]
        q = g[g.has & (g.kind == "q")]
        ok = (g.kind == "q") | ((g.r - g.r0).abs() > 0.02)
        s = g[g.has & ok & (g.sp != 0) & (g.sr != 0)]
        a, b = share(int(g.has.sum()), len(g)), share(int(q.exact.sum()), len(q))
        print(f"{name:34s} {a:28s} {b:28s} {share(int((s.sp == s.sr).sum()), len(s))}")


def main() -> None:
    d = joined()
    sic = pd.read_parquet(W / "data/research/sec/companies.parquet", columns=["cik", "sic"]).drop_duplicates(
        "cik"
    )
    sic["cik"] = sic.cik.astype(int)
    d = d.merge(sic, on="cik", how="left")
    d["sic"] = pd.to_numeric(d.sic, errors="coerce")
    e = d[d.r.notna() & d.r0.notna()].copy()
    e["orig"] = original_year_ago(e)
    ratio = (e.r0 / e.orig.where(e.orig.abs() >= 0.05)).where(e.r0.abs() >= 0.05)
    split = ratio.gt(0) & (ratio.gt(1.45) | ratio.lt(0.69))
    print("filings with an EPS reference", len(e))
    table(
        e,
        {
            "all": e.r.notna(),
            "better than a year ago": e.r > e.r0,
            "worse than a year ago": e.r < e.r0,
            "profit both quarters": (e.r > 0) & (e.r0 > 0),
            "loss now": e.r < 0,
            "loss now, profit a year ago": (e.r < 0) & (e.r0 > 0),
            "profit now, loss a year ago": (e.r > 0) & (e.r0 < 0),
            "loss both quarters": (e.r < 0) & (e.r0 < 0),
            "change of more than 1 dollar": (e.r - e.r0).abs() > 1,
            "fall of more than 1 dollar": e.r - e.r0 < -1,
            "fourth quarter (derived)": e.kind == "q4",
            "year-ago value restated >45%": split,
            "banks (SIC 6000-6199)": e.sic.between(6000, 6199),
            "insurers, REITs, other finance": e.sic.between(6200, 6799),
            "drug and biotech (SIC 2830-2836)": e.sic.between(2830, 2836),
            "net income below 5m in size": e.n.abs() < 5e6,
            "net income above 100m in size": e.n.abs() > 1e8,
        },
    )
    p = e[e.has]
    print("\nwhat a cut at confidence 0.9 keeps, by true news (filings with an EPS reference and a pair)")
    for name, m in (
        ("better", p.r > p.r0),
        ("worse", p.r < p.r0),
        ("loss now", p.r < 0),
        ("profit now", p.r > 0),
    ):
        print(f"{name:12s} {share(int((p[m].confidence >= 0.9).sum()), int(m.sum()))}")
    c = ["ticker", "accession", "end", "r", "r0", "orig", "eps", "eps_year_ago", "confidence"]
    print("\nyear-ago value restated by more than 45%\n", e.loc[split, c].to_string())
    print(
        "\nreturned a pair, by year\n", d.groupby("y").has.agg(["sum", "count", "mean"]).round(3).to_string()
    )
    print("\nreturned a pair, by SIC group, all years")
    for n, m in (("banks", d.sic.between(6000, 6199)), ("other finance", d.sic.between(6200, 6799))):
        print(n, share(int(d[m].has.sum()), int(m.sum())))


if __name__ == "__main__":
    pd.set_option("display.width", 220)
    main()
