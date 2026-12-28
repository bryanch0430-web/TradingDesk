"""Does the symbol of a kept event belong to the filer? Names, company numbers and dates of the series."""

import json
import re

import pandas as pd

from common import COMPANIES, EVENTS, OUT, P3

NOISE = set(
    """inc corp co company corporation incorporated ltd limited llc lp plc holdings holding group the of and
trust bancorp bancshares financial international industries partners new de md nv sa ag tr class com
common stock
systems technologies technology energy resources services pharmaceuticals therapeutics bank capital
american national
first united global enterprises communications realty properties health healthcare medical oil gas
software""".split()
)


def words(name: str | None) -> set[str]:
    text = re.sub(r"/[A-Za-z]{2,3}/?", " ", str(name or "").lower().replace("&", " and "))
    return {
        w for w in re.sub(r"[^a-z0-9 ]", " ", text.replace("'", "").replace(".", "")).split() if len(w) > 1
    }


def squeezed(name: str | None) -> str:
    return "".join(sorted(words(name) - {"inc", "corp", "co", "the", "ltd", "plc", "company", "corporation"}))


def alike(a: str | None, b: str | None) -> float:
    """Share of the telling words of the shorter name found in the other; all words if none is left."""
    x, y = words(a), words(b)
    if squeezed(a) and squeezed(a) == squeezed(b):
        return 1.0
    x, y = (x - NOISE) or x, (y - NOISE) or y
    if not x or not y:
        return 0.0
    hit = sum(
        any(p == q or (len(p) > 3 and len(q) > 3 and (p.startswith(q) or q.startswith(p))) for q in y)
        for p in x
    )
    return min(1.0, hit / min(len(x), len(y)))


def filer_names(ciks: pd.Series) -> pd.Series:
    c = pd.read_parquet(COMPANIES, columns=["cik", "name", "formerNames"])
    c = c[c["cik"].isin(set(ciks))].drop_duplicates("cik")

    def all_names(row: pd.Series) -> list[str]:
        old = json.loads(row["formerNames"]) if row["formerNames"] else []
        return [row["name"], *[x["name"] if isinstance(x, dict) else str(x) for x in old]]

    return pd.Series([all_names(r) for _, r in c.iterrows()], index=c["cik"])


def pairs() -> pd.DataFrame:
    """One row per filer and series among kept events."""
    ev = pd.read_parquet(EVENTS)
    ev = ev[ev["keep"]]
    by_flags = [c for c in ev if c.startswith("by_")]
    g = (
        ev.groupby(["cik", "series_id"])
        .agg(
            symbol=("symbol", "first"),
            n=("cik", "size"),
            first=("base_date", "min"),
            last=("entry_date", "max"),
            dv60=("dv60", "median"),
            n60=("n60", "median"),
            rank=("map_rank", "min"),
            zips=("zip_ticker", lambda s: ",".join(sorted(set(s.dropna()))[:4])),
            **{f: (f, "mean") for f in by_flags},
        )
        .reset_index()
    )
    m = pd.read_parquet(P3 / "series_map.parquet")
    m = m.drop_duplicates("sid").rename(columns={"sid": "series_id", "name": "series_name"})
    keep = ["series_id", "series_name", "cik_master", "cik_zip", "first_d", "last_d", "category", "kind"]
    g = g.merge(m[keep], on="series_id", how="left")
    names = filer_names(g["cik"])
    g["filer"] = g["cik"].map(names)
    g["score"] = [
        max((alike(a, s) for a in (f if isinstance(f, list) else [])), default=0.0)
        for f, s in zip(g["filer"], g["series_name"], strict=True)
    ]
    return g


if __name__ == "__main__":
    t = pairs()
    t["filer"] = t["filer"].map(lambda f: " | ".join(f) if isinstance(f, list) else "")
    t.to_parquet(OUT / "name_pairs.parquet", index=False)
    print(len(t), "filer-series pairs,", int(t["n"].sum()), "kept events")
    print(
        "cik = master's cik:",
        int((t.cik == t.cik_master).sum()),
        "pairs",
        int(t.n[t.cik == t.cik_master].sum()),
        "ev",
    )
    print(
        "cik = cik_zip:",
        int((t.cik == t.cik_zip).sum()),
        "pairs",
        int(t.n[t.cik == t.cik_zip].sum()),
        "events",
    )
    low = t[t["score"] < 0.5]
    print("names do not match:", len(low), "pairs", int(low["n"].sum()), "events")
    print(
        pd.crosstab(
            low["cik"] == low["cik_master"], low["cik"] == low["cik_zip"], values=low["n"], aggfunc="sum"
        )
    )
