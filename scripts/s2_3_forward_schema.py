"""Step 2.3: create the EMPTY forward announcement-day flow table (Appendix A
announcement_day_flow_table fields) and the confirmation-window lock file (PENDING).
No market data read. No daemon or scheduler is configured (that is stage 3)."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from s3 import audit, events, paths  # noqa: E402


def main() -> None:
    with audit.run(
        __file__, purpose="2.3 create empty forward flow table + lock file", date_range=None, symbols=[]
    ) as rec:
        db = paths.FORWARD / "forward_events_and_decisions.sqlite"
        events.create_forward_db(db)
        con = sqlite3.connect(db)
        n = con.execute("select count(*) from announcement_day_flow").fetchone()[0]
        cols = [r[1] for r in con.execute("pragma table_info(announcement_day_flow)")]
        con.close()
        lock = paths.FORWARD / "confirmation_window_lock.json"
        if lock.exists():
            raise FileExistsError(lock)
        lock.write_text(
            json.dumps(
                {
                    "status": "PENDING_PREREQUISITES",
                    "confirmation_start": None,
                    "confirmation_end": None,
                    "prerequisites": {
                        "B_final_review_sealed": False,
                        "calibration_report_sealed (C2, C4, C5, official_price_source, outer)": False,
                        "paper_20_consecutive_days_no_unresolved_anomaly": False,
                        "at_least_one_CPI_and_one_NFP_day_full_run": False,
                    },
                    "rule": "first trading day of the next calendar month after all four; 36 full months; "
                    "no start by 2027-06-30 -> progress report to user, no relaxation",
                    "created_utc": audit.utc_now_iso(),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        rec.add_output(db)
        rec.add_output(lock)
        rec.result("rows", n)
        rec.result("columns", cols)
        print(f"forward db created: {len(cols)} columns, {n} rows; lock = PENDING_PREREQUISITES")


if __name__ == "__main__":
    main()
