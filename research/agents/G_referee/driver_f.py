"""Runs the parts of program F that its command line does not write: eligible events and thresholds.

    python driver_f.py FOLDER OUT

Calls F's `load`, `build_events` and `thresholds` as they are. Everything else of F is taken from the files of
its own command line.
"""

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "F_replica"))

from replica.adapter import load  # noqa: E402
from replica.config import (  # noqa: E402
    MAIN,
    NEIGHBOURS,
    PERIODS,  # noqa: E402
)
from replica.events import above, build_events, signals, thresholds  # noqa: E402


def main(folder: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    p = PERIODS["discovery"]
    x = load(folder, 2004, p.last_exit)
    m = x.market
    events, funnel = build_events(x.filings, x.eps, m)
    table = events[["accession", "cik", "ear", "dv60", "quarter", "kind", "up"]].assign(
        sid=m.sids[events.sid], b_date=m.sess.day[events.b], R_date=m.sess.day[events.R]
    )
    for s in (MAIN, next(n for n in NEIGHBOURS if n.name.startswith("N3"))):
        cuts = thresholds(events, s.quantile)
        big = above(events, s, cuts)
        good = signals(big[big.kind != "not_read"], "up")
        table[f"threshold_{s.name[:4]}"] = [cuts.get(int(q), np.nan) for q in events.quarter]
        table[f"above_{s.name[:4]}"] = events.accession.isin(big.accession)
        table[f"signal_{s.name[:4]}"] = events.accession.isin(good.accession)
    table.to_parquet(out / "events.parquet", index=False)
    (out / "funnel.json").write_text(json.dumps(funnel), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
