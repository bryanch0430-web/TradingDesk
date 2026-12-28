"""Score the parser on the whole test sample against xbrl_ref.parquet."""

import pathlib

import numpy as np
import pandas as pd
from compare_labels import wilson

W = pathlib.Path(__file__).resolve().parents[3]
D = W / "data/research/agents/Q1_eps"


def joined() -> pd.DataFrame:
    d = pd.read_parquet(D / "parsed_test.parquet").merge(
        pd.read_parquet(D / "xbrl_ref.parquet"), on="accession"
    )
    d["has"] = d.eps.notna() & d.eps_year_ago.notna()
    d["exact"] = (d.eps - d.r).abs().lt(0.0051) & (d.eps_year_ago - d.r0).abs().lt(0.0051)
    d["sp"] = np.sign((d.eps - d.eps_year_ago).astype(float).round(4))
    d["sr"] = np.sign((d.r - d.r0).round(4))
    d["sn"] = np.sign((d.n - d.n0).round(4))
    d["scale"] = d.r / d.eps.where(d.eps != 0)
    return d


def line(name: str, ok: pd.Series) -> None:
    k, n = int(ok.sum()), len(ok)
    print(f"{name:52s} {k:4d} of {n:4d}  {k / n if n else float('nan'):.3f}  {wilson(k, n)}")


def main() -> None:
    d = joined()
    print("filings", len(d), "with a result", d.method.notna().sum(), "with an EPS pair", d.has.sum())
    q = d[d.has & (d.kind == "q")]
    line("EPS pair exact, plain quarters", q.exact)
    t = q[(q.sp != 0) & (q.sr != 0)]
    line("sign, plain quarters, ties out", t.sp == t.sr)
    line("sign, plain quarters, ties counted", q.sp == q.sr)
    f = d[d.has & (d.kind == "q4")]
    fe = f[f.r.notna() & ((f.r - f.r0).abs() > 0.02) & (f.sp != 0)]
    line("sign, fourth quarter, derived EPS (change > 0.02)", fe.sp == fe.sr)
    line(
        "within 0.03, fourth quarter, derived EPS",
        ((f.eps - f.r).abs() < 0.03) & ((f.eps_year_ago - f.r0).abs() < 0.03),
    )
    fn = f[f.n.notna() & (f.sp != 0) & (f.sn != 0)]
    line("sign, fourth quarter, derived net income", fn.sp == fn.sn)
    o = d[(d.method == "net_income:table") & d.n.notna()]
    line("sign, method net_income:table", np.sign(o.net_income - o.net_income_year_ago) == o.sn)
    both = pd.concat([t.assign(ok=t.sp == t.sr), fe.assign(ok=fe.sp == fe.sr)])
    line("sign, all with EPS reference", both.ok)
    for c, lab in (("method", "method"), ("confidence", "confidence")):
        print(both.groupby(c).ok.agg(["sum", "count"]).to_string(), "\n", lab)
    pd.set_option("display.width", 260)
    c = [
        "ticker",
        "accession",
        "filingDate",
        "kind",
        "end",
        "eps",
        "eps_year_ago",
        "r",
        "r0",
        "n",
        "n0",
        "method",
        "confidence",
        "period_end",
    ]
    print("\nplain quarters not exact\n", q.loc[~q.exact, c].to_string())
    print(
        "\nQ4 far from the derived EPS\n",
        f.loc[((f.eps - f.r).abs() >= 0.03) | ((f.eps_year_ago - f.r0).abs() >= 0.03), c].to_string(),
    )
    print(
        "\nnet income only\n",
        d.loc[
            d.method == "net_income:table",
            [
                "ticker",
                "accession",
                "filingDate",
                "kind",
                "net_income",
                "net_income_year_ago",
                "n",
                "n0",
                "r",
                "r0",
                "confidence",
            ],
        ].to_string(),
    )


if __name__ == "__main__":
    main()
