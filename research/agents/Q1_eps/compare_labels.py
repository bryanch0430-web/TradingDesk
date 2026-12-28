"""Compare the parser's output with labels120.csv."""

import pathlib

import numpy as np
import pandas as pd

HERE = pathlib.Path(__file__).parent
W = HERE.parents[2]


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (float("nan"), float("nan"))
    p, d = k / n, 1 + z * z / n
    m = (p + z * z / (2 * n)) / d
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (round(float(m - h), 4), round(float(m + h), 4))


def load() -> pd.DataFrame:
    """Labels as first written, joined with the parser's output."""
    d = pd.read_csv(HERE / "labels120.csv", dtype={"accession": str})
    d = d.rename(columns={"eps": "h", "eps_year_ago": "h0"})
    p = pd.read_parquet(W / "data/research/agents/Q1_eps/parsed_test.parquet")
    return d.merge(p.drop(columns=["y", "ticker", "filingDate"]), on="accession")


def correct(d: pd.DataFrame, fixes: pd.DataFrame) -> pd.DataFrame:
    """The labels after the reader errors listed in corrections.csv."""
    d = d.set_index("k").copy()
    for r in fixes.itertuples():
        d.loc[r.k, ["h", "h0"]] = [r.eps, r.eps_year_ago]
    return d.reset_index()


def score(d: pd.DataFrame) -> pd.DataFrame:
    d = d.copy()
    d["pair"] = d.h.notna() & d.h0.notna()
    d["got"] = d.eps.notna() & d.eps_year_ago.notna()
    d["exact"] = (d.h - d.eps).abs().lt(0.0051) & (d.h0 - d.eps_year_ago).abs().lt(0.0051)
    d["s"] = np.sign((d.h - d.h0).round(4))
    d["sp"] = np.sign((d.eps - d.eps_year_ago).astype(float).round(4))
    return d


def report(name: str, d: pd.DataFrame) -> None:
    g = d[d.pair & d.got]
    t = g[(g.s != 0) & (g.sp != 0)]
    print(f"{name}: filings {len(d)}, pairs read by eye {d.pair.sum()}, returned {len(g)}")
    for what, ok in (
        ("exact", g.exact),
        ("sign, ties out", t.s == t.sp),
        ("sign, ties counted", g.s == g.sp),
    ):
        print(f"   {what:20s} {int(ok.sum())} of {len(ok)} {wilson(int(ok.sum()), len(ok))}")
    none = d[~d.pair]
    print("   something returned where no pair was read:", int(none.method.notna().sum()), "of", len(none))


def main() -> None:
    raw = load()
    d = score(correct(raw, pd.read_csv(HERE / "corrections.csv")))
    report("labels as written", score(raw))
    report("one reader error corrected", d)
    report("corrected, filed 2004-2009", d[d.y <= 2009])
    report("corrected, filed 2010-2020", d[d.y >= 2010])
    report("corrected, confidence of 0.9 or more", d[d.confidence >= 0.9])
    pd.set_option("display.width", 250)
    c = [
        "k",
        "ticker",
        "y",
        "h",
        "h0",
        "eps",
        "eps_year_ago",
        "net_income",
        "net_income_year_ago",
        "method",
        "confidence",
    ]
    print(d.loc[(d.pair & ~(d.got & d.exact)) | (~d.pair & d.method.notna()), c].to_string())


if __name__ == "__main__":
    main()
