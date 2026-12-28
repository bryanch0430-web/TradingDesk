"""For pairs without a plain-quarter XBRL value: the printed row that holds the pair and its header."""

import re
import sys

import pandas as pd
from compare_xbrl import joined
from look import lines_of

HEAD = re.compile(
    r"(three|six|nine|twelve|thirteen|fourteen|twenty|\d\d?)[ -]+(months?|weeks?)|quarters?|"
    r"ended|\b(19|20)\d\d\b|q[1-4]|year",
    re.I,
)


def forms(v: float) -> list[str]:
    s = f"{abs(v):.2f}"
    return list({s, s.lstrip("0") or "0", f"{abs(v):.3f}", f"{abs(v):.3f}".lstrip("0"), f"{abs(v):.1f}"})


def show(acc: str, a: float, b: float) -> list[str]:
    ln = lines_of(acc)
    pat = [re.compile(r"(?<![\d.])(" + "|".join(re.escape(f) for f in forms(v)) + r")(?!\d)") for v in (a, b)]
    if a == 0 or b == 0:
        pat = [p if v else re.compile(r"-|0?\.00") for p, v in zip(pat, (a, b), strict=True)]
    hit = [i for i, x in enumerate(ln) if all(p.search(x) for p in pat) and len(x) < 400]
    tab = [i for i in hit if "|" in ln[i] or "   " in ln[i]]
    if not tab:
        return [f"   no row; {len(hit)} other lines"] + ["   " + ln[i][:200] for i in hit[:1]]
    i = tab[0]
    back = [
        j
        for j in range(max(0, i - 75), i)
        if HEAD.search(ln[j])
        and len(ln[j]) < 200
        and len(re.findall(r"\d[\d,]{3,}", re.sub(r"(19|20)\d\d", "", ln[j]))) == 0
    ]
    lab = [ln[j][:60] for j in range(max(0, i - 3), i) if not re.search(r"\d", ln[j])]
    return [
        "   H " + " // ".join(ln[j][:80] for j in back[-2:]),
        "   R " + " / ".join(lab) + " >> " + ln[i][:130],
    ]


def main(a: int, b: int) -> None:
    lab = set(pd.read_csv("labels120.csv").accession)
    d = joined()
    d = (
        d[d.has & ~d.kind.isin(["q"]) & ~d.accession.isin(lab)]
        .sort_values(["y", "accession"])
        .reset_index(drop=True)
    )
    print(len(d))
    for r in d.iloc[a:b].itertuples():
        print(
            f"{r.Index} {r.ticker} {r.accession} {r.filingDate} -> {r.eps} {r.eps_year_ago} ({r.confidence})"
        )
        print("\n".join(show(r.accession, r.eps, r.eps_year_ago)))


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]))
