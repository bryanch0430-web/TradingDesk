"""Short view of the filings for which the parser returned nothing: size, headline and earnings lines."""

import re

import pandas as pd
from compare_xbrl import joined
from look import lines_of

ROW = re.compile(
    r"(per (common |diluted |basic |ordinary )*(share|unit)|\beps\b|diluted|net (income|loss|earnings|\())",
    re.I,
)
NUM = re.compile(r"\(?\$?\s*\(?\d*\.\d\d(?!\d)")

if __name__ == "__main__":
    lab = set(pd.read_csv("labels120.csv").accession)
    d = joined()
    d = d[d.method.isna() & ~d.accession.isin(lab)].sort_values("y")
    for r in d.itertuples():
        ln = lines_of(r.accession)
        ex = [i for i, x in enumerate(ln) if x.startswith("##### EX")]
        s = ex[0] if ex else 0
        rows = [
            x
            for x in ln[s:]
            if ROW.search(x)
            and len(NUM.findall(x)) >= 2
            and not re.search("dividend|book value", x[:60], re.I)
        ]
        title = next(
            (
                x
                for x in ln[s + 1 :]
                if re.search(r"announce|report|result|quarter|earnings|sales", x, re.I) and len(x) > 25
            ),
            "",
        )
        ref = "" if r.kind is None or r.r != r.r else f" ref {r.r} {r.r0}"
        print(f"{r.y} {r.ticker} {r.accession} lines {len(ln) - s}{ref} | {title[:110]}")
        for x in rows[:2]:
            m = ROW.search(x)
            print("     ", x[max(0, m.start() - 60) : m.start() + 130])
