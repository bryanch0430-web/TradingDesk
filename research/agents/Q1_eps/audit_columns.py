"""Second look at pairs without a plain-quarter XBRL value; the reader judges the output.

Shows rows under a heading that names a change, an adjusted or a partial-period column, and pairs that stand
in running text or in typewriter tables.
"""

import re

import pandas as pd
from audit_rows import forms, show
from compare_xbrl import joined
from look import lines_of

COLUMN = re.compile(
    r"over\s*/?\s*\(?under|\bchange|variance|increase|better|\bdiffer|versus|pro ?forma|adjusted|as reported|"
    r"combined|predecessor|successor|excluding",
    re.I,
)
NOT_COLUMN = re.compile(
    r"income taxes|cumulative effect|(income|earnings|loss) before|other (income|exp)|increase in", re.I
)


def number(v: float) -> str:
    return r"(?<![\d.])(" + "|".join(re.escape(f) for f in forms(v)) + r")(?!\d)"


def is_heading(x: str) -> bool:
    amounts = re.search(r"\d[\d,]{3,}", re.sub(r"(19|20)\d\d", "", x))
    return bool(COLUMN.search(x)) and not NOT_COLUMN.search(x) and not amounts and len(x) < 160


def heading_view(ln: list[str], a: float, b: float) -> list[str]:
    hit = [
        i
        for i, x in enumerate(ln)
        if "|" in x and len(x) < 400 and all(re.search(number(v), x) for v in (a, b))
    ]
    if not hit:
        return []
    heads = [x[:90] for x in ln[max(0, hit[0] - 45) : hit[0]] if is_heading(x)]
    return ["   H " + " // ".join(heads[-3:]), "   R " + ln[hit[0]][:130]] if heads else []


def text_view(ln: list[str], a: float, b: float) -> list[str]:
    t = re.sub(r"\s+", " ", " ".join(ln))
    m = re.search(number(a) + r".{0,200}?" + number(b), t)
    return ["   T " + t[max(0, m.start() - 230) : m.end() + 60]] if m else ["   not found"]


def main() -> None:
    lab = set(pd.read_csv("labels120.csv").accession)
    d = joined()
    d = d[d.has & (d.kind != "q") & ~d.accession.isin(lab)].sort_values(["y", "accession"])
    for r in d.itertuples():
        ln = lines_of(r.accession)
        no_row = show(r.accession, r.eps, r.eps_year_ago)[0].startswith("   no row")
        out = text_view(ln, r.eps, r.eps_year_ago) if no_row else heading_view(ln, r.eps, r.eps_year_ago)
        if out:
            print(r.y, r.ticker, r.accession, r.eps, r.eps_year_ago, r.confidence, *out, sep=" | ")


if __name__ == "__main__":
    main()
