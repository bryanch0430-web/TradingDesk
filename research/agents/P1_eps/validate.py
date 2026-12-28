"""Run the parser over a list of filings and compare it with the XBRL reference of truth.py.

usage: python validate.py <list.csv> <press_dir> <truth.parquet> <out_dir> [all|tune|held]
The tune half was used while writing the parser, the held half only for the final score.
"""

import hashlib
import pathlib
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
from eps_parser import change_sign, parse


def half(acc: str) -> str:
    return "held" if int(hashlib.sha1(acc.encode()).hexdigest(), 16) % 2 else "tune"


def one(f: str) -> dict:
    t = time.perf_counter()
    try:
        r = parse(f)
    except Exception:  # noqa: BLE001  a crash is a result to report, not a reason to stop
        r = {"method": None, "reason": "CRASH " + traceback.format_exc()[-300:]}
    return r | {"accession": pathlib.Path(f).stem, "sec": time.perf_counter() - t, "decided": change_sign(r)}


def run(lst: str, press: str, which: str = "all") -> pd.DataFrame:
    d = pd.read_csv(lst, dtype=str)
    d["half"] = d.accession.map(half)
    if which != "all":
        d = d[d.half == which]
    d = d[[(pathlib.Path(press) / f"{a}.gz").exists() for a in d.accession]]
    with ProcessPoolExecutor(4) as ex:
        r = pd.DataFrame(list(ex.map(one, [f"{press}/{a}.gz" for a in d.accession], chunksize=8)))
    return d.merge(r, on="accession")


def judge(d: pd.DataFrame) -> pd.DataFrame:
    """Add reference values and verdicts. Sign of change: -1, 0, 1; `ok3` is the strict three-valued match,
    `ok` leaves out pairs where either side is a tie."""
    d = d.copy()
    kind = d.method.str.extract(r":(\w+)")[0]
    first = {"basic": "epsb", "diluted": "epsd", "both": "epsbd", "plain": "epsd"}
    for s in ("cur", "prv"):
        v = pd.Series(np.nan, index=d.index)
        for t in ("epsd", "epsbd", "epsb"):
            v = v.where(v.notna(), d[f"{t}_{s}"])
        for k, t in first.items():
            m = (kind == k) & d[f"{t}_{s}"].notna()
            v = v.where(~m, d[f"{t}_{s}"])
        d["t_" + s] = v
    ni = pd.Series(np.nan, index=d.index)
    q4 = pd.Series(np.nan, index=d.index)
    for t in ("ni", "pl", "nic"):
        ni = ni.where(ni.notna(), d[f"{t}_cur"] - d[f"{t}_prv"])
        q4 = q4.where(q4.notna(), d[f"{t}_cur4"] - d[f"{t}_prv4"])
    ref_e = np.sign((d.t_cur - d.t_prv).round(4))
    d["ref"] = np.where(ref_e.notna(), "eps", np.where(ni.notna(), "ni", np.where(q4.notna(), "q4", "")))
    d["ref_sign"] = ref_e.where(ref_e.notna(), np.sign(ni).where(ni.notna(), np.sign(q4)))
    e = np.sign((d.eps - d.eps_year_ago).astype(float).round(4))
    n = np.sign((d.net_income - d.net_income_year_ago).astype(float).round(4))
    d["sign"] = e.where(d.eps.notna(), n)
    d["parsed"] = d.method.notna()
    has = d.parsed & (d.ref != "")
    d["ok3"] = (d.sign == d.ref_sign).where(has)
    d["ok"] = d.ok3.where(has & (d.sign != 0) & (d.ref_sign != 0))
    both = d.eps.notna() & (d.ref == "eps")
    d["exact"] = (((d.eps - d.t_cur).abs() < 0.0051) & ((d.eps_year_ago - d.t_prv).abs() < 0.0051)).where(
        both
    )
    return d


def table(d: pd.DataFrame, by: str) -> pd.DataFrame:
    g = d.groupby(by)
    return pd.DataFrame(
        {
            "n": g.size(),
            "parsed": g.parsed.mean().round(3),
            "with_ref": (d.ref != "").groupby(d[by]).sum(),
            "n_exact": g.exact.count(),
            "exact": g.exact.apply(lambda s: s.dropna().astype(float).mean()),
            "n_sign": g.ok.count(),
            "sign": g.ok.apply(lambda s: s.dropna().astype(float).mean()),
            "sign3": g.ok3.apply(lambda s: s.dropna().astype(float).mean()),
        }
    ).round(3)


def main(lst: str, press: str, truth: str, out: str, which: str = "all") -> None:
    r = judge(
        run(lst, press, which).merge(pd.read_parquet(truth).drop(columns="cik"), on="accession", how="left")
    )
    r.to_parquet(pathlib.Path(out) / f"result_{which}.parquet")
    print(table(r, "y").to_string())
    print(table(r.assign(all="all"), "all").to_string())
    print(table(r.assign(method=r.method.fillna("none")), "method").to_string())
    print(table(r, "ref").to_string())
    bins = pd.cut(
        r.confidence.astype(float), [0, 0.45, 0.65, 0.85, 1], labels=["<.5", ".5-.6", ".7-.8", ">=.9"]
    )
    print(table(r.assign(conf=bins.astype(str))[r.parsed], "conf").to_string())
    both = r[r.eps.notna() & r.net_income.notna()]
    n = np.sign((both.net_income - both.net_income_year_ago).astype(float))
    print("EPS and net income read", len(both), "EPS level", (both.sign == 0).sum(), end=" ")
    print("opposite signs", ((both.sign * n) < 0).sum())
    ref = pd.Series(np.nan, index=both.index)
    for t in ("ni", "pl", "nic"):
        for a, b in ((f"{t}_cur", f"{t}_prv"), (f"{t}_cur4", f"{t}_prv4")):
            ref = ref.where(ref.notna(), np.sign(both[a] - both[b]))
    m = both.sign.eq(0) & both.decided.ne(0)
    print(
        "level EPS decided by net income",
        m.sum(),
        "with a net income reference",
        (m & ref.notna()).sum(),
        end=" ",
    )
    print("right", (both.decided == ref)[m & ref.notna()].sum())
    print("seconds per filing", r.sec.mean().round(3), "max", r.sec.max().round(2))
    print(r[~r.parsed].reason.str.slice(0, 60).value_counts().to_string())


if __name__ == "__main__":
    main(*sys.argv[1:])
