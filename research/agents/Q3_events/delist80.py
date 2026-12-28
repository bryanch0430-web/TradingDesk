"""80 seeded series ends, laid out blind (no P3 reason) from submissions.zip for reading by eye."""

import json
import zipfile

import numpy as np
import pandas as pd

from common import DATA, OUT, P3

SEED = 20261229
PLAN = {
    "acquisition": 20,
    "acquisition_docs": 13,
    "bankruptcy": 13,
    "delisting_notice": 15,
    "form_25_15": 4,
    "unknown": 6,
    "not really ended": 9,
}
TELLING = (
    "25",
    "25-NSE",
    "15-12B",
    "15-12G",
    "15-15D",
    "425",
    "DEFM14A",
    "PREM14A",
    "SC TO-T",
    "SC TO-I",
    "SC 13E3",
    "SC 14D9",
    "DEFM14C",
    "NT 10-K",
    "NT 10-Q",
    "10-Q",
    "10-K",
    "S-4",
    "DEFA14A",
    "15-12B/A",
    "25/A",
)


def sample() -> pd.DataFrame:
    d = pd.read_parquet(P3 / "delist.parquet")
    d = d[d["category"].str.startswith("Domestic Common Stock", na=False) & d["cik"].notna()]
    d["stratum"] = np.where(d["end_type"] == "ended", d["reason"], "not really ended")
    print("population:", d["stratum"].value_counts().to_dict())
    rng, parts = np.random.default_rng(SEED), []
    for name, size in PLAN.items():
        rows = d[(d["stratum"] == name) & ((d["n_events"] > 0) | (name == "unknown"))]
        parts.append(rows.iloc[np.sort(rng.choice(len(rows), size, replace=False))])
    out = pd.concat(parts)
    return out.iloc[rng.permutation(len(out))].reset_index(drop=True)


def filings(z: zipfile.ZipFile, cik: int) -> tuple[str, list[str], pd.DataFrame]:
    """All filings to 2020-12-31, the overflow files included."""
    main = json.loads(z.read(f"CIK{cik:010d}.json"))
    blocks = [main["filings"]["recent"]]
    blocks += [json.loads(z.read(f["name"])) for f in main["filings"]["files"]]
    keep = ("form", "filingDate", "reportDate", "items")
    t = pd.concat([pd.DataFrame({k: b[k] for k in keep}) for b in blocks], ignore_index=True)
    names = [main["name"], *[f["name"] for f in main.get("formerNames", [])]]
    return " | ".join(names), main.get("tickers", []), t[t["filingDate"] <= "2020-12-31"]


def lines(t: pd.DataFrame, last: pd.Timestamp) -> list[str]:
    day = (pd.to_datetime(t["filingDate"]) - last).dt.days
    t = t.assign(day=day).sort_values("day", kind="stable")
    near = t[t["day"].between(-330, 200)]
    event = near[near["form"].isin(("8-K", "8-K/A")) & near["day"].between(-150, 120)]
    paper = near[near["form"].isin(TELLING)]
    out = ["  8-K: " + "; ".join(f"{d:+d}[{i}]" for d, i in zip(event["day"], event["items"], strict=True))]
    out.append(
        "  forms: " + "; ".join(f"{d:+d} {f}" for d, f in zip(paper["day"], paper["form"], strict=True))
    )
    after = t[t["day"] > 200]
    out.append(f"  after +200 days: {len(after)} filings, {after['form'].value_counts().head(5).to_dict()}")
    return out


def main() -> None:
    s = sample()
    s.to_parquet(OUT / "delist80_key.parquet", index=False)
    with (
        zipfile.ZipFile(DATA / "sec/submissions.zip") as z,
        open(OUT / "delist80.txt", "w", encoding="utf-8") as f,
    ):
        for i, row in s.iterrows():
            name, _, t = filings(z, int(row["cik"]))
            filer = f"filer {int(row['cik'])}: {name}"
            head = f"#{i} {row['symbol']} | master: {row['name']} | {filer} | {row['exchange']}"
            f.write(
                "\n".join(
                    [
                        head,
                        f"  first {row['first_day'].date()} last {row['last_day'].date()}",
                        *lines(t, row["last_day"]),
                    ]
                )
                + "\n"
            )


if __name__ == "__main__":
    main()
