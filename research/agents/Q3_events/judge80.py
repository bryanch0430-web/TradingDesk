"""My reading of the 80 ends (written down from delist80.txt before the key was opened) against P3's reason.

T takeover paid out; B bankruptcy; N removal, notice or voluntary delisting, trading goes on over the
counter or
not at all; G no end (thin stock, rename, transfer); U cannot be told from the filings.
"""

import pandas as pd

from common import OUT, P3

READ = (
    "GTTBN GGGTN TNNTT TBGGB TTTNT UNNNT NTBNB TBNGT "  # ends 0 to 39
    "TGBBT GGTNT TNNBN NTTNB GTTTT TNGGB BTTTG TTBTN"  # ends 40 to 79
)
MINE = dict(enumerate(READ.replace(" ", "")))
FAMILY = {
    "acquisition": "T",
    "acquisition_docs": "T",
    "bankruptcy": "B",
    "delisting_notice": "N",
    "form_25_15": "N",
    "unknown": "U",
}


def main() -> None:
    k = pd.read_parquet(OUT / "delist80_key.parquet")
    k["mine"] = k.index.map(MINE)
    k["theirs"] = [
        FAMILY[r] if e == "ended" else "G" for r, e in zip(k["reason"], k["end_type"], strict=True)
    ]
    print(pd.crosstab(k["theirs"], k["mine"]))
    k["pay_mine"] = k["mine"].isin(["T", "G"])
    k["pay_theirs"] = k["payoff"] == 1.0
    print(
        "same class",
        int((k["mine"] == k["theirs"]).sum()),
        "same payoff class",
        int((k["pay_mine"] == k["pay_theirs"]).sum()),
    )
    cols = [
        "symbol",
        "name",
        "last_day",
        "reason",
        "end_type",
        "resumes_on",
        "payoff",
        "mine",
        "stratum",
        "n_events",
    ]
    print(k.loc[k["mine"] != k["theirs"], cols].to_string())
    d = pd.read_parquet(P3 / "delist.parquet")
    d = d[d["category"].str.startswith("Domestic Common Stock", na=False) & d["cik"].notna()]
    d["stratum"] = d["reason"].where(d["end_type"] == "ended", "not really ended")
    size = d["stratum"].value_counts()
    ok = (k["pay_mine"] == k["pay_theirs"]).groupby(k["stratum"]).agg(["mean", "size"])
    print(ok.assign(population=size))
    print(
        "payoff agreement weighted by the size of the groups:",
        round(float((ok["mean"] * size[ok.index]).sum() / size[ok.index].sum()), 4),
    )
    k[["series_id", *cols]].to_csv(OUT / "judge80.csv")


if __name__ == "__main__":
    main()
