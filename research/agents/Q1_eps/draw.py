"""Draw the reading sample: 7 filings per year 2004-2020 (119) plus one more, fixed seed."""

import pathlib

import pandas as pd

W = pathlib.Path(__file__).resolve().parents[3]
SEED = 20261228


def draw(test: pd.DataFrame, seed: int = SEED) -> pd.DataFrame:
    s = test.sort_values("accession").sample(frac=1, random_state=seed)
    first = s.groupby("y").head(7)
    extra = s[~s.accession.isin(first.accession)].head(1)
    return pd.concat([first, extra]).sort_values(["y", "accession"]).reset_index(drop=True)


if __name__ == "__main__":
    d = draw(pd.read_csv(W / "data/research/press_test.csv", dtype={"accession": str}))
    d.to_csv(pathlib.Path(__file__).with_name("sample120.csv"), index=False)
    print(len(d), d.groupby("y").size().to_dict())
