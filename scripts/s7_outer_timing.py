"""Item 7 prep: small-scale timing trial of the outer-calibration framework (synthetic data only).

NOT a calibration run: the generator is TIMING_ONLY with placeholder parameters; no acceptance
criterion is evaluated. Purpose: estimate wall time for 5 scenarios x 10,000 outer x 9,999 inner.
Uses no market data.
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from s3 import audit, paths  # noqa: E402
from s3 import outer_calibration as oc


def main() -> None:
    n_outer = int(sys.argv[1]) if len(sys.argv) > 1 else 50
    with audit.run(
        __file__,
        purpose="outer calibration timing trial (synthetic, TIMING_ONLY)",
        date_range=None,
        symbols=[],
        notes="synthetic data; no market data read",
    ) as rec:
        gen = oc.timing_only_poisson_normal(lam=0.85, sd=0.012)  # placeholders, timing only
        rep = oc.run_outer(gen, "TIMING_ONLY", n_outer=n_outer)
        per_rep = rep.seconds / n_outer
        est_total_h = per_rep * oc.OUTER_REPS * 5 / 3600
        out = paths.REPORTS / "outer_calibration_timing_trial.json"
        payload = {
            "label": "TIMING_ONLY - not a calibration result",
            "n_outer": n_outer,
            "seconds": rep.seconds,
            "seconds_per_outer_rep": per_rep,
            "estimated_hours_5x10000": est_total_h,
            "report": asdict(rep),
        }
        out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        rec.add_output(out)
        rec.result("seconds_per_outer_rep", per_rep)
        rec.result("estimated_hours_5x10000", est_total_h)
        print(
            f"{n_outer} outer reps in {rep.seconds:.1f}s -> {per_rep * 1000:.0f} ms/rep; "
            f"estimated 5x10,000: {est_total_h:.2f} h (single process)"
        )


if __name__ == "__main__":
    main()
