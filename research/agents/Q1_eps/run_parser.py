"""Run the builder's parser on the whole reserved sample (4 processes); writes parsed_test.parquet."""

import pathlib
import sys
import time
from concurrent.futures import ProcessPoolExecutor

import pandas as pd

W = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(W / "research/agents/P1_eps"))
import eps_parser  # noqa: E402


def one(path: str) -> dict:
    t = time.perf_counter()
    try:
        r = eps_parser.parse(path)
        r["error"] = None
    except Exception as e:  # the checker must see every crash
        r = {"error": repr(e)}
    r["accession"] = pathlib.Path(path).stem
    r["change"] = eps_parser.change_sign(r) if r["error"] is None else None
    r["seconds"] = time.perf_counter() - t
    return r


def main() -> None:
    files = sorted(str(p) for p in (W / "data/research/press/test").glob("*.gz"))
    with ProcessPoolExecutor(4) as ex:
        d = pd.DataFrame(ex.map(one, files, chunksize=20))
    s = pd.read_csv(W / "data/research/press_test.csv", dtype={"accession": str})
    d = s.merge(d, on="accession", how="left", validate="1:1")
    d.to_parquet(W / "data/research/agents/Q1_eps/parsed_test.parquet")
    print(
        len(d),
        "errors",
        d.error.notna().sum(),
        "parsed",
        d.method.notna().sum(),
        d.seconds.describe().round(3).to_dict(),
    )
    print(d.method.value_counts(dropna=False).to_string())


if __name__ == "__main__":
    main()
