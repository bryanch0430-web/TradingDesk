"""List every sign or EPS difference from the reference, with a 95% Wilson interval for the sign score.

usage: python misses.py <result.parquet>
"""

import sys

import pandas as pd


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    p, d = k / n, 1 + z * z / n
    m, w = (p + z * z / (2 * n)) / d, z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / d
    return round(m - w, 3), round(m + w, 3)


def main(path: str) -> None:
    r = pd.read_parquet(path)
    ok, ex = r.ok.dropna().astype(bool), r.exact.dropna().astype(bool)
    print("sign", ok.sum(), "of", len(ok), wilson(ok.sum(), len(ok)))
    print("exact EPS pair", ex.sum(), "of", len(ex), wilson(ex.sum(), len(ex)))
    c = ["accession", "ticker", "method", "eps", "eps_year_ago", "t_cur", "t_prv", "net_income"]
    c += ["net_income_year_ago", "ref", "ref_sign", "sign"]
    m = (r.ok3 == False) | (r.exact == False)  # noqa: E712  missing values must stay out
    pd.set_option("display.width", 240)
    print(r.loc[m, c].to_string(index=False))


if __name__ == "__main__":
    main(*sys.argv[1:])
