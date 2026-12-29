"""Runs program E unchanged on one folder and writes what its own command line does not write.

    python driver_e.py FOLDER OUT

Calls E's loader, `run`, `neighbours`, `describe` and `small_account` as they are. Written to OUT:
events.parquet (every filing with its status), trades_<setting>.parquet and daily_<setting>.parquet under
common column names, figures.json.
"""

import json
import os
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, os.environ.get("PEAD_PARENT", str(ROOT / "research/experiments")))

from pead.accounts import small_account  # noqa: E402
from pead.loaders import load  # noqa: E402
from pead.settings import Settings, neighbours  # noqa: E402
from pead.study import describe, run  # noqa: E402

SHORT = {
    "N1_hold10": "N1",
    "N2_hold40": "N2",
    "N3_top_fifth": "N3",
    "N4_close_to_close": "N4",
}


def tables(data, r):
    days, t = data.sessions.days, r.trades
    if t.empty:
        return None, None
    ended = ~t.exit_kind.isin(["planned", "late", "period_end"]).to_numpy()
    left = np.where(ended, r.market.end.left[t.sec.to_numpy()], 1.0)
    out = t[
        ["accession", "cik", "sid", "ear", "threshold", "shares", "entry_price", "gross", "cost", "net"]
    ].assign(
        b_date=days[t.b],
        R_date=days[t.R],
        entry_date=t.entry_day,
        exit_date=t.exit_day,
        kind=np.where(ended, "delisted", np.where(t.exit_kind == "period_end", "period_end", "sold")),
        dv60=t.dollar_volume,
        exit_received=t.received / t.exit_shares,  # after a loss, whatever `exit_price` means
        delist_loss=1 - left,
        shares_out=t.exit_shares,
        invested=t.paid,
        fee_in=t.entry_total - t.entry_spread,
        fee_out=t.exit_total - t.exit_spread,
        spread_in=t.entry_spread,
        spread_out=t.exit_spread,
    )
    d = r.daily
    day = d[["pnl", "y", "E", "X_spy", "X_ew", "rf", "positions"]].assign(date=d.d)
    return out, day


def figures(f: dict) -> dict:
    out = {
        "trades": f["trades"],
        "net_usd": f["net_profit_usd"],
        "gross_usd": f.get("gross_profit_usd"),
        "cost_usd": f.get("cost_usd"),
        "sharpe": f["sharpe"],
        "profit_factor": f.get("monthly_profit_factor"),
        "drawdown": f.get("drawdown"),
        "invested_mean": f.get("mean_part_invested"),
    }
    for x, a in f["alpha"].items():
        out |= {f"alpha_day_{x}": a["alpha_per_session"], f"beta_{x}": a["beta"]}
        out |= {f"t{lag}_{x}": a[f"t_lag{lag}"] for lag in (10, 21, 63)}
    if f["trades"]:
        size, paid = f["net_gain_per_trade_on_1280"], f["net_gain_per_trade_on_paid"]
        out |= {
            "net_pct_1280": 100 * size["mean"],
            "net_pct_paid": 100 * paid["mean"],
            "se_pct_paid": 100 * paid["se"],
        }
        boot = f["bootstrap_95"]
        if boot.get("alpha_per_year_spy"):
            for x in ("spy", "ew"):
                for side, v in zip(("low", "high"), boot[f"alpha_per_year_{x}"], strict=True):
                    out[f"boot_alpha_year_pct_{x}_{side}"] = 100 * v
            for side, v in zip(("low", "high"), boot["net_gain_per_trade_on_1280"], strict=True):
                out[f"boot_net_pct_1280_{side}"] = 100 * v
    return out


def main(folder: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    data = load(folder, "discovery")
    rule = Settings()
    settings = {"main": rule} | {SHORT[k]: v for k, v in neighbours(rule).items()}
    settings |= {
        "cost_1.5x": replace(rule, cost_mult=1.5),
        "cost_2x": replace(rule, cost_mult=2.0),
        "tiered": replace(rule, plan="tiered"),
        "delay1": replace(rule, delay=1),
        "no_unknown_loss": replace(rule, unknown_loss=False),
    }
    first, result = None, {}
    for name, setting in settings.items():
        r = run(data, setting, first)
        first = first or r
        trades, daily = tables(data, r)
        if trades is not None:
            trades.to_parquet(out / f"trades_{name}.parquet", index=False)
            daily.to_parquet(out / f"daily_{name}.parquet", index=False)
        result[name] = figures(describe(r, draws=10_000 if name == "main" else 0))
        s = r.signals
        days = data.sessions.days
        table = s[["accession", "cik", "sid", "ear", "threshold", "quarter", "in_pool", "status"]].assign(
            dv60=s.dollar_volume, b_date=days[np.maximum(s.b, 0)], R_date=days[np.minimum(s.R, len(days) - 1)]
        )
        if name in ("main", "N3"):
            table.to_parquet(out / f"events_{name}.parquet", index=False)
        result[name]["status"] = s.status.value_counts().to_dict()
    result["small"] = {
        str(n): small_account(data, first, n, draws=1).get("highest_ear_first") for n in (10, 2)
    }
    result["basket"] = list(first.facts["basket_size"].values())
    result["series"] = first.facts["series"]
    (out / "figures.json").write_text(json.dumps(result, default=lambda v: v.item()), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
