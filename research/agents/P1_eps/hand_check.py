"""Compare the parser with EPS pairs read by eye (hand_labels.csv, 64 held-half releases of 2004-2009).

usage: python hand_check.py <press_dir>       parse the files now
       python hand_check.py <result.parquet>  use a stored run of validate.py, such as the first pass
"""

import sys

import numpy as np
import pandas as pd
from eps_parser import parse

FIELDS = ["eps", "eps_year_ago", "net_income", "net_income_year_ago", "method", "confidence", "reason"]


def main(source: str) -> None:
    d = pd.read_csv("hand_labels.csv", dtype={"accession": str})
    year = pd.read_csv("hand_sample.csv", dtype=str).set_index("accession").y
    if source.endswith(".parquet"):
        r = pd.read_parquet(source).set_index("accession").loc[d.accession, FIELDS].reset_index(drop=True)
    else:
        r = pd.DataFrame([parse(f"{source}/{a}.gz") for a in d.accession])
    d = pd.concat([d.rename(columns={"eps": "h", "eps_year_ago": "h0"}), r], axis=1)
    got, want = d.method.notna(), d.h.notna()
    e = d.eps.notna()
    d["exact"] = (d.h - d.eps).abs().lt(0.0051) & (d.h0 - d.eps_year_ago).abs().lt(0.0051)
    s = np.sign((d.eps - d.eps_year_ago).astype(float).round(4))
    s = s.where(e, np.sign((d.net_income - d.net_income_year_ago).astype(float)))
    h = np.sign((d.h - d.h0).round(4))
    d["sign_ok"] = s == h
    print("releases", len(d), "with an EPS pair by eye", want.sum(), "with a statement", d.statement.sum())
    st = want & (d.statement == 1)
    print("parsed among statements with a pair", (got & st).sum(), "of", st.sum())
    print("parsed among text-only pairs", (got & want & ~st).sum(), "of", (want & ~st).sum())
    print("something returned where the eye saw no pair", (got & ~want).sum(), "of", (~want).sum())
    print("exact EPS pair", d.exact[want & e].sum(), "of", (want & e).sum())
    tie = (h == 0) | (s == 0)
    print("sign right, ties left out", d.sign_ok[want & got & ~tie].sum(), "of", (want & got & ~tie).sum())
    g = pd.DataFrame(
        {
            "year": d.accession.map(year),
            "releases": 1,
            "pairs by eye": want,
            "parsed": got & want,
            "exact of": want & e,
            "exact": d.exact & want & e,
            "sign of": want & got & ~tie,
            "sign": d.sign_ok & want & got & ~tie,
        }
    )
    print(g.groupby("year").sum().astype(int).to_string())
    bad = (want & (~got | (e & ~d.exact) | (~e & ~d.sign_ok))) | (got & ~want)
    cols = [
        "accession",
        "h",
        "h0",
        "statement",
        "eps",
        "eps_year_ago",
        "net_income",
        "net_income_year_ago",
        "method",
    ]
    pd.set_option("display.width", 220)
    print(d.loc[bad, [*cols, "confidence", "reason"]].to_string(max_colwidth=70))


if __name__ == "__main__":
    main(*sys.argv[1:])
