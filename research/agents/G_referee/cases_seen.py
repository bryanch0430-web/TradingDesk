"""How often every labelled case was really tested in the kept runs: python cases_seen.py"""

import pandas as pd
from referee import RUNS, _excused


def main() -> None:
    parts = []
    for path in sorted(RUNS.glob("*/cases.csv")):
        want = pd.read_csv(path)
        status = pd.read_parquet(path.parent / "e/events_main.parquet").set_index("accession").status
        want["status"] = want.accession.map(status)
        idle = [
            w != "no trade" and s != "traded" and _excused(c, s)
            for w, c, s in zip(want.want, want.case, want.status, strict=True)
        ]
        parts.append(want.assign(tested=[not i for i in idle]))
    table = pd.concat(parts, ignore_index=True)
    out = table.groupby(["case", "want"]).tested.agg(["sum", "size"]).rename(columns={"sum": "tested"})
    print(out.sort_values("tested").to_string())
    print("cases never tested:", int((out.tested == 0).sum()), "of", len(out))


if __name__ == "__main__":
    main()
