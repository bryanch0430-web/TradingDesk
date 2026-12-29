"""Makes folders, runs both programs on each, compares everything field by field.

    python referee.py run NAME [maker options]       make, run, compare one folder, which is deleted after
    python referee.py compare NAME                   compare again from the kept results
    python referee.py table                          one line for each compared folder

Results of every folder: data/research/agents/G_referee/runs/NAME/. Neither program is changed or imported:
each runs in a process of its own.
"""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
WORK = ROOT / "data/research/agents/G_referee"
RUNS = WORK / "runs"
F_NAMES = {
    "main": "main",
    "N1": "N1_hold10",
    "N2": "N2_hold40",
    "N3": "N3_top_fifth",
    "N4": "N4_close_to_close",
    "cost_1.5x": "cost_1.5x",
    "cost_2x": "cost_2x",
    "tiered": "tiered",
    "delay1": "delay1",
}
SAME = ("sid", "cik", "b_date", "R_date", "entry_date", "exit_date", "kind", "shares")
NUMBERS = (
    "ear",
    "threshold",
    "dv60",
    "entry_price",
    "exit_received",
    "delist_loss",
    "shares_out",
    "invested",
)
MONEY = ("gross", "fee_in", "fee_out", "spread_in", "spread_out", "cost", "net")
DAILY = ("pnl", "y", "E", "X_spy", "X_ew", "rf", "positions")
# a labelled event that should be a trade and is none in either program, for another reason
OTHER_REASON = ("no_free_slot", "ear_not_above_threshold", "no_threshold", "no_whole_share", "price_below_5")


def call(name: str, args: list[str], out: Path, cwd: Path) -> tuple[int, float]:
    began = time.perf_counter()
    with (out / f"{name}.log").open("w", encoding="utf-8") as log:
        env = os.environ | {"PYTHONUTF8": "1"}
        code = subprocess.run([sys.executable, *args], stdout=log, stderr=log, cwd=cwd, env=env).returncode
    return code, round(time.perf_counter() - began, 1)


def run_programs(folder: Path, out: Path) -> dict:
    """Both command lines and both drivers. Exit codes and seconds."""
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    parent = Path(os.environ.get("PEAD_PARENT", ROOT / "research/experiments"))  # another copy of program E
    e, f = parent / "pead/run.py", HERE.parent / "F_replica"
    jobs = {
        "e_cli": (
            [str(e), "discovery", "--neighbours", "--data", str(folder), "--out", str(out / "e_cli")],
            ROOT,
        ),
        "e_driver": ([str(HERE / "driver_e.py"), str(folder), str(out / "e")], ROOT),
        "f_cli": (["-m", "replica.run", "--input", str(folder), "--out", str(out / "f")], f),
        "f_driver": ([str(HERE / "driver_f.py"), str(folder), str(out / "f_events")], ROOT),
    }
    return {name: call(name, args, out, cwd) for name, (args, cwd) in jobs.items()}


def day(x) -> pd.Series:
    return pd.to_datetime(x).dt.strftime("%Y-%m-%d")


def load_trades(out: Path, name: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    e = pd.read_parquet(out / "e" / f"trades_{name}.parquet")
    f = pd.read_csv(out / "f" / f"trades_{F_NAMES[name]}.csv")
    f = f.rename(columns={"exit_kind": "kind"}).assign(exit_received=f.exit_price * (1 - f.delist_loss))
    for t in (e, f):
        for c in ("b_date", "R_date", "entry_date", "exit_date"):
            t[c] = day(t[c])
    return e.set_index("accession"), f.set_index("accession")


def load_daily(out: Path, name: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    e = pd.read_parquet(out / "e" / f"daily_{name}.parquet")
    f = pd.read_csv(out / "f" / f"daily_{F_NAMES[name]}.csv")
    return tuple(t.assign(date=day(t.date)).set_index("date") for t in (e, f))


def figures_f(s: dict) -> dict:
    out = {
        "trades": s["trades"],
        "net_usd": s["net_usd"],
        "gross_usd": s["gross_usd"],
        "cost_usd": s["cost_usd"],
        "sharpe": s["sharpe"],
        "profit_factor": s["profit_factor"],
        "drawdown": s["drawdown"],
        "invested_mean": s["invested_mean"],
        "net_pct_1280": s["net_pct_of_position_size_per_trade"],
        "net_pct_paid": s["net_pct_per_trade"]["mean"],
        "se_pct_paid": s["net_pct_per_trade"]["se"],
    }
    for x in ("spy", "ew"):
        a = s[f"alpha_{x}"]
        out |= {f"alpha_day_{x}": a["alpha_day"], f"beta_{x}": a["beta"]}
        out |= {f"t{lag}_{x}": a[f"t_lag{lag}"] for lag in (10, 21, 63)}
        if "bootstrap_95" in s:
            for side, v in zip(("low", "high"), s["bootstrap_95"][f"alpha_year_pct_{x}"], strict=True):
                out[f"boot_alpha_year_pct_{x}_{side}"] = v
    if "bootstrap_95" in s:
        for side, v in zip(
            ("low", "high"), s["bootstrap_95"]["net_pct_of_position_size_per_trade"], strict=True
        ):
            out[f"boot_net_pct_1280_{side}"] = v
    return out


def unlike(a: pd.Series, b: pd.Series, tol: float = 1e-9) -> np.ndarray:
    x, y = a.to_numpy(float), b.to_numpy(float)
    return ~((np.abs(x - y) <= tol * np.maximum(1, np.abs(x))) | (np.isnan(x) & np.isnan(y)))


def compare_events(out: Path, rows: list) -> dict:
    """Eligible events, thresholds and signals of the main rule and of N3."""
    f = pd.read_parquet(out / "f_events/events.parquet").set_index("accession")
    res = {}
    for name, tag in (("main", "main"), ("N3", "N3_t")):
        e = pd.read_parquet(out / "e" / f"events_{name}.parquet").set_index("accession")
        pool = e[e.in_pool]
        for k in pool.index.symmetric_difference(f.index):
            rows.append((name, "eligible event", k, e.status.get(k), "E" if k in pool.index else "F", None))
        both = pool.index.intersection(f.index)
        for c in ("sid", "cik", "quarter"):
            for k in both[pool[c][both].astype("int64").to_numpy() != f[c][both].astype("int64").to_numpy()]:
                rows.append((name, f"event {c}", k, pool[c][k], f[c][k], None))
        for c in ("b_date", "R_date"):
            for k in both[(day(pool[c][both]) != day(f[c][both])).to_numpy()]:
                rows.append((name, f"event {c}", k, str(pool[c][k])[:10], str(f[c][k])[:10], None))
        for c, g in (("ear", "ear"), ("dv60", "dv60"), ("threshold", f"threshold_{tag}")):
            for k in both[unlike(pool[c][both], f[g][both], 1e-12)]:
                rows.append((name, f"event {c}", k, pool[c][k], f[g][k], f[g][k] - pool[c][k]))
        # signals: E drops events before the period at an earlier step than F, so only b in the period counts
        inside = f.b_date >= pd.Timestamp("2005-01-03")
        ours = set(f.index[f[f"signal_{tag}"] & inside])
        gone = ("signal", "traded", "planned_exit_after_the_period", "no_price_at_entry", "no_whole_share")
        theirs = set(e.index[e.status.isin((*gone, "company_already_held", "no_free_slot"))])
        for k in ours ^ theirs:
            rows.append((name, "signal", k, e.status.get(k), "E" if k in theirs else "F", None))
        res[name] = {
            "eligible_e": len(pool),
            "eligible_f": len(f),
            "max_ear": float(np.nanmax(np.abs(pool.ear[both] - f.ear[both]))),
            "max_threshold": float(np.nanmax(np.abs(pool.threshold[both] - f[f"threshold_{tag}"][both]))),
            "quarters_without_threshold": int(pool.threshold.isna().groupby(pool.quarter).max().sum()),
            "signals_e": len(theirs),
            "signals_f": len(ours),
        }
    return res


def compare_setting(out: Path, name: str, fe: dict, ff: dict | None, rows: list) -> dict:
    res: dict = {}
    if ff is not None and name in F_NAMES:
        e, f = load_trades(out, name)
        for k in e.index.symmetric_difference(f.index):
            side = "E" if k in e.index else "F"
            rows.append((name, "trade", k, None, side, (e if side == "E" else f).net[k]))
        both = e.index.intersection(f.index)
        a, b = e.loc[both], f.loc[both]
        same = np.ones(len(both), bool)
        for c in SAME:
            bad = (a[c] != b[c]).to_numpy()
            same &= ~bad
            rows += [(name, f"trade {c}", k, a[c][k], b[c][k], None) for k in both[bad]]
        for c in (*NUMBERS, *MONEY):
            bad = unlike(a[c], b[c], 1e-8 if c in MONEY else 1e-12)
            if c in ("entry_price", "exit_received", "delist_loss"):
                same &= ~bad
            rows += [(name, f"trade {c}", k, a[c][k], b[c][k], b[c][k] - a[c][k]) for k in both[bad]]
        union = len(e) + len(f) - len(both)
        res["identical_pct"] = 100 * same.sum() / union
        res["max_net"] = float(np.abs(a.net - b.net).max())
        res["max_cost"] = float(np.abs(a.cost - b.cost).max())
        de, df = load_daily(out, name)
        for k in de.index.symmetric_difference(df.index):
            rows.append((name, "day", k, None, "E" if k in de.index else "F", None))
        days = de.index.intersection(df.index)
        for c in DAILY:
            gap = np.abs(de[c][days] - df[c][days])
            res[f"max_{c}"] = float(gap.max())
            bad = unlike(de[c][days], df[c][days], 1e-8 if c == "pnl" else 1e-11)
            rows += [(name, f"day {c}", k, de[c][k], df[c][k], df[c][k] - de[c][k]) for k in days[bad]]
    if ff is not None:
        res["gaps"] = {}
        for k, v in ff.items():
            u = fe.get(k)
            u, v = (np.nan if x is None else float(x) for x in (u, v))
            res["gaps"][k] = v - u
            ok = (np.isnan(u) and not np.isfinite(v)) or abs(v - u) <= 1e-7 * max(1, abs(u))
            if not ok:
                rows.append((name, f"figure {k}", "", u, v, v - u))
        res |= {
            "net_e": fe["net_usd"],
            "net_f": ff["net_usd"],
            "trades_e": fe["trades"],
            "trades_f": ff["trades"],
        }
        t = [abs(res["gaps"][f"t21_{x}"]) for x in ("spy", "ew")]
        res["limits"] = {
            "identical >= 99%": res.get("identical_pct", 100.0) >= 99,
            "net per trade <= 0.02 points": abs(res["gaps"]["net_pct_paid"]) <= 0.02
            and abs(res["gaps"]["net_pct_1280"]) <= 0.02,
            "t <= 0.10": max(t) <= 0.10,
            "profit within 1%": abs(ff["net_usd"] - fe["net_usd"]) <= 0.01 * abs(fe["net_usd"]),
        }
    return res


def _excused(case: str, status: str) -> bool:
    return status in OTHER_REASON and not (case.startswith("close(b)") and status == "price_below_5")


def compare_cases(out: Path, rows: list) -> dict:
    """Labelled events: does each program do what the text demands?"""
    want = pd.read_csv(out / "cases.csv").set_index("accession")
    e, f = load_trades(out, "main")
    status = pd.read_parquet(out / "e/events_main.parquet").set_index("accession").status
    last = "2014-12-31"
    count = {"checked": 0, "not a trade for another reason": 0}
    for k, c in want.iterrows():
        have = [t.loc[k] if k in t.index else None for t in (e, f)]
        if c.want == "no trade":
            good = [h is None for h in have]
        elif all(h is None for h in have) and _excused(c.case, status.get(k)):
            count["not a trade for another reason"] += 1
            continue
        elif c.want == "period end":
            good = [h is not None and h.kind == "period_end" and h.exit_date == last for h in have]
        else:
            good = [
                h is not None and h.exit_date == str(c.exit)[:10] and abs(h.delist_loss - c.loss) < 1e-12
                for h in have
            ]
        count["checked"] += 1
        for who, ok, h in zip("EF", good, have, strict=True):
            if not ok:
                got = "no trade" if h is None else f"{h.exit_date} {h.kind} {h.delist_loss:.2f}"
                rows.append(
                    ("case", c.case, k, f"{who}: {got}", f"text: {c.want} {c.exit} {c.loss}", status.get(k))
                )
    return count


def compare(out: Path) -> dict:
    rows: list[tuple] = []
    fe = json.loads((out / "e/figures.json").read_text(encoding="utf-8"))
    s = json.loads((out / "f/summary.json").read_text(encoding="utf-8"))
    cli = json.loads((out / "e_cli/summary.json").read_text(encoding="utf-8"))
    res = {"events": compare_events(out, rows), "settings": {}}
    theirs = {"main": s["main"], "delay1": s["tests"]["1 entry one session later"]}
    theirs |= {k: s["neighbours"][F_NAMES[k]] for k in ("N1", "N2", "N3", "N4")}
    theirs |= {k: s["tests"]["2 costs"][k] for k in ("cost_1.5x", "cost_2x", "tiered")}
    soft = s["tests"].get("delisted without a known reason: no loss")
    for name, one in theirs.items():
        res["settings"][name] = compare_setting(out, name, fe[name], figures_f(one), rows)
    if soft:
        res["settings"]["no_unknown_loss"] = compare_setting(
            out, "no_unknown_loss", fe["no_unknown_loss"], figures_f(soft), rows
        )
    if fe["basket"][-len(s["basket size"]) :] != s["basket size"]:
        rows.append(("EW", "basket size", "", str(fe["basket"]), str(s["basket size"]), None))
    for n, one in s["small accounts"].items():
        a, b = fe["small"][n], one["highest EAR first"]
        for x, y in (("trades", "trades"), ("net_profit_usd", "net_usd"), ("drawdown", "drawdown")):
            if abs(a[x] - b[y]) > 1e-7 * max(1, abs(a[x])):
                rows.append((f"{n} slots", x, "", a[x], b[y], b[y] - a[x]))
    # the driver of E must give what E's own command line gives
    own = [cli["main"]["net_profit_usd"], *(cli["main"]["alpha"][x]["t_lag21"] for x in ("spy", "ew"))]
    mine = [fe["main"][k] for k in ("net_usd", "t21_spy", "t21_ew")]
    if np.abs(np.subtract(own, mine)).max() > 1e-9:
        rows.append(("driver", "E driver against E command line", "", str(own), str(mine), None))
    gate_e, gate_f = cli["gates"]["verdict"] == "PASS", s["gate"]["PASS"]
    if gate_e != gate_f:
        rows.append(("gate", "verdict", "", gate_e, gate_f, None))
    if (out / "cases.csv").exists():
        res["cases"] = compare_cases(out, rows)
    res["gate"] = gate_e
    res["exit_kinds"] = s["main"]["exit_kinds"]
    res["skipped_f"] = s["main"]["skipped"]
    res["no_free_slot_e"] = {k: v["status"].get("no_free_slot", 0) for k, v in fe.items() if "status" in v}
    res["already_held_e"] = {
        k: v["status"].get("company_already_held", 0) for k, v in fe.items() if "status" in v
    }
    diff = pd.DataFrame(rows, columns=["where", "field", "key", "E", "F", "size"])
    diff.astype(str).to_csv(out / "differences.csv", index=False)
    res["differences"] = len(diff)
    res["by_field"] = {f"{w} | {f}": int(n) for (w, f), n in diff.groupby(["where", "field"]).size().items()}
    (out / "result.json").write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    return res


def show(name: str, res: dict) -> None:
    ev = res["events"]["main"]
    print(
        f"{name}: eligible {ev['eligible_e']}/{ev['eligible_f']}, signals {ev['signals_e']}/{ev['signals_f']}"
    )
    for s, r in res["settings"].items():
        g = r["gaps"]
        bad = [k for k, ok in r["limits"].items() if not ok]
        print(
            f"  {s:16} trades {r['trades_e']}/{r['trades_f']} "
            f"identical {r.get('identical_pct', float('nan')):.2f}% "
            f"net {r['net_e']:.2f}/{r['net_f']:.2f} dt21 {g['t21_spy']:.1e} {g['t21_ew']:.1e} "
            f"{'LIMIT BROKEN: ' + ', '.join(bad) if bad else 'ok'}"
        )
    print("  ", res.get("cases"), "differences:", res["differences"], res["by_field"])


def main() -> None:
    word, *rest = sys.argv[1:]
    if word == "run":
        name, *options = rest
        folder = WORK / "folders" / name
        shutil.rmtree(folder, ignore_errors=True)
        subprocess.run([sys.executable, str(HERE / "make_folder.py"), str(folder), *options], check=True)
        codes = run_programs(folder, RUNS / name)
        cases = folder.with_name(name + "_cases.csv")
        shutil.move(cases, RUNS / name / "cases.csv")
        (RUNS / name / "codes.json").write_text(
            json.dumps({"options": options, "codes": codes}), encoding="utf-8"
        )
        if any(code for code, _ in codes.values()):
            print(name, "A PROGRAM STOPPED", codes)
            sys.exit(1)
        show(name, compare(RUNS / name))
        shutil.rmtree(folder)
    elif word == "compare":
        for name in rest:
            show(name, compare(RUNS / name))
    else:
        for path in sorted(RUNS.glob("*/result.json")):
            show(path.parent.name, json.loads(path.read_text(encoding="utf-8")))


if __name__ == "__main__":
    main()
