"""Does the comparison notice a wrong result? One planted change at a time in the kept results of one folder.

python test_referee.py NAME      (NAME = a folder already run and compared, e.g. s01)
"""

import json
import shutil
import sys

import pandas as pd
import referee


def change_csv(name, edit):
    def go(out):
        path = out / "f" / name
        table = pd.read_csv(path)
        edit(table)
        table.to_csv(path, index=False)

    return go


def put(column, row, add):
    def edit(t):
        t[column] = t[column].astype(float)
        t.loc[row, column] += add

    return edit


def put_day(t):
    t.loc[7, "exit_date"] = t.loc[8, "exit_date"] if t.exit_date[7] != t.exit_date[8] else "2012-01-03"


def drop(t):
    t.drop(index=5, inplace=True)


def summary(out):
    path = out / "f/summary.json"
    s = json.loads(path.read_text(encoding="utf-8"))
    s["main"]["bootstrap_95"]["alpha_year_pct_ew"][0] += 1e-4
    s["neighbours"]["N2_hold40"]["alpha_spy"]["t_lag63"] += 1e-5
    path.write_text(json.dumps(s), encoding="utf-8")


def event(out):
    path = out / "f_events/events.parquet"
    t = pd.read_parquet(path)
    t.loc[100, "ear"] += 1e-9
    t.drop(index=200).to_parquet(path, index=False)


PLANTED = {
    "entry price of one trade, 0.0001 USD": (
        change_csv("trades_main.csv", put("entry_price", 3, 1e-4)),
        "main | trade entry_price",
    ),
    "one share more in N3": (change_csv("trades_N3_top_fifth.csv", put("shares", 9, 1)), "N3 | trade shares"),
    "loss of one trade": (
        change_csv("trades_main.csv", put("delist_loss", 4, 0.05)),
        "main | trade delist_loss",
    ),
    "cost of one trade at 2x, 1e-6 USD": (
        change_csv("trades_cost_2x.csv", put("cost", 2, 1e-6)),
        "cost_2x | trade cost",
    ),
    "one exit day": (change_csv("trades_main.csv", put_day), "main | trade exit_date"),
    "one trade missing in the Tiered plan": (change_csv("trades_tiered.csv", drop), "tiered | trade"),
    "basket return of one day, 1e-9": (
        change_csv("daily_main.csv", put("X_ew", 50, 1e-9)),
        "main | day X_ew",
    ),
    "interest of one day, 1e-9": (
        change_csv("daily_N4_close_to_close.csv", put("rf", 50, 1e-9)),
        "N4 | day rf",
    ),
    "bootstrap limit and a t value of N2": (summary, "main | figure boot_alpha_year_pct_ew_low"),
    "one eligible event missing, one other EAR": (event, "main | eligible event"),
}


def main(name: str) -> None:
    source, scratch = referee.RUNS / name, referee.WORK / "planted"
    before = referee.compare(source)["by_field"]
    missed = 0
    for what, (plant, field) in PLANTED.items():
        shutil.rmtree(scratch, ignore_errors=True)
        shutil.copytree(source, scratch)
        plant(scratch)
        after = referee.compare(scratch)["by_field"]
        new = {k: v for k, v in after.items() if v != before.get(k)}
        missed += field not in new
        print("found " if field in new else "MISSED", what, new)
    shutil.rmtree(scratch, ignore_errors=True)
    print(len(PLANTED), "planted,", missed, "missed")


if __name__ == "__main__":
    main(sys.argv[1])
