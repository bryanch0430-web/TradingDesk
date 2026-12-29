"""Worst gaps and coverage over all compared folders: python summary.py"""

import json
from collections import Counter

import pandas as pd
from referee import RUNS


def main() -> None:
    worst: dict[str, tuple[float, str]] = {}
    fields, kinds, held, slots = Counter(), Counter(), Counter(), Counter()
    cases, lines = Counter(), []
    trades = 0
    for path in sorted(RUNS.glob("*/result.json")):
        name, r = path.parent.name, json.loads(path.read_text(encoding="utf-8"))
        ev = r["events"]["main"]
        kinds.update(r["exit_kinds"])
        held.update(r["already_held_e"])
        slots.update(r["no_free_slot_e"])
        cases.update(r["cases"])
        fields.update(r["by_field"])
        broken = [(s, k) for s, v in r["settings"].items() for k, ok in v["limits"].items() if not ok]
        lines.append(
            (
                name,
                ev["eligible_e"],
                ev["eligible_f"],
                ev["quarters_without_threshold"],
                ev["signals_e"],
                ev["signals_f"],
            )
            + (r["settings"]["main"]["trades_e"], r["settings"]["main"]["trades_f"], len(broken))
        )
        for s, v in r["settings"].items():
            trades += v["trades_e"] if s != "no_unknown_loss" else 0  # F writes no trade table there
            for k, x in {**{k: x for k, x in v.items() if k.startswith("max_")}, **v["gaps"]}.items():
                if x == x and abs(x) > worst.get(k, (-1.0, ""))[0]:
                    worst[k] = (abs(x), f"{name} {s}")
        for s in ("main", "N3"):
            for k in ("max_ear", "max_threshold"):
                if r["events"][s][k] > worst.get(k, (-1.0, ""))[0]:
                    worst[k] = (r["events"][s][k], f"{name} {s}")
    head = [
        "folder",
        "eligible E",
        "F",
        "quarters no thr.",
        "signals E",
        "F",
        "trades E",
        "F",
        "limits broken",
    ]
    print(pd.DataFrame(lines, columns=head).to_string(index=False))
    print("\nall settings together:", trades, "trades of E compared one by one")
    print("differences by field:", dict(fields))
    print("exits of the main rule:", dict(kinds))
    print("signals without a free slot:", dict(slots))
    print("signals of a company already held:", dict(held))
    print("labelled events:", dict(cases))
    print("\nlargest absolute gap of every figure (USD, parts, t values, percent):")
    for k, (x, where) in sorted(worst.items()):
        print(f"  {k:32} {x:.2e}  {where}")


if __name__ == "__main__":
    main()
