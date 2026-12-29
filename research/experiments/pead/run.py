"""Command line of the PEAD study.

    python run.py discovery  --data <folder> --out <folder>
    python run.py validation --data <folder> --out <folder> --unlock <file of the lead>
    python run.py neighbours --period discovery --data <folder> --out <folder>
    python run.py checks     --period discovery --data <folder> --out <folder>
    python run.py report     --out <folder>

The first two write trades.parquet, daily.parquet, filings.parquet (one row per filing with its status) and
summary.json. `neighbours` (section 6) writes neighbours.json, `checks` (section 9 and the small accounts)
checks.json. Each of them also writes report.md from all parts that lie in the folder.
The holdout cannot be opened. NEVER start this on real data before the freeze: the lead starts the first run.
"""

import argparse
import hashlib
import json
import math
import os
import sys
import time
from pathlib import Path

for _name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_name, "4")
HERE = Path(__file__).resolve().parent
sys.path[0:0] = [str(HERE.parent)]

import numpy as np  # noqa: E402
import pyarrow  # noqa: E402

from pead import adapter  # noqa: E402
from pead.checks import DRAWS, Extras, all_checks  # noqa: E402
from pead.guard import LockedError, open_period  # noqa: E402
from pead.loaders import (  # noqa: E402
    Inputs,
    check_sums,
    files_read,
    load,
    load_dividends,
    load_factors,
    load_sic,
)
from pead.market import DataError  # noqa: E402
from pead.report import FILES, write_report  # noqa: E402
from pead.settings import Settings  # noqa: E402
from pead.study import describe, gates, neighbour_figures, run, without_unknown_loss  # noqa: E402

PERIODS = ("discovery", "validation", "holdout")


def sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def plain(value: object) -> object:
    """JSON has no NaN and no infinity: they become null."""
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [plain(v) for v in value]
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float):
        return float(value) if math.isfinite(value) else None
    return value


def frozen(args: argparse.Namespace, name: str, checks: bool = False) -> tuple[Inputs, dict[str, object]]:
    """The inputs of a period, and the stamp that says which period, program and input results belong to.

    The checksums come first: nothing is computed from a file that is not the frozen one.
    """
    period = open_period(name, args.unlock)
    missing = [path.name for path in files_read(args.data, period, checks) if not path.exists()]
    if missing:
        raise DataError(f"files missing in {args.data}: {', '.join(missing)}")
    sums = {path: sha256(path) for path in files_read(args.data, period, checks)}
    check_sums(args.data, sums)
    stamp = {
        "period": {k: str(getattr(period, k)) for k in ("name", "first_base", "limit")},
        "program": {p.name: sha256(p) for p in sorted(HERE.glob("*.py"))},
        "input": {str(path): one for path, one in sums.items()},
    }
    return load(args.data, name, args.unlock), stamp


def write(out: Path, name: str, content: dict[str, object]) -> dict[str, object]:
    """One file of results, and the report of all of them."""
    content = plain(content)
    out.mkdir(parents=True, exist_ok=True)
    text = json.dumps(content, indent=2, allow_nan=False, sort_keys=False)
    (out / FILES[name]).write_text(text + "\n", encoding="utf-8")
    write_report(out)
    return content


def run_main(inputs: Inputs, stamp: dict[str, object], out: Path, with_neighbours: bool) -> dict[str, object]:
    """The main rule and its gates."""
    result = run(inputs, Settings())
    main = describe(result)
    others = neighbour_figures(inputs, result) if with_neighbours else {}
    out.mkdir(parents=True, exist_ok=True)
    result.trades.to_parquet(out / "trades.parquet", index=False)
    result.daily.to_parquet(out / "daily.parquet", index=False)
    result.signals.to_parquet(out / "filings.parquet", index=False)
    content = {
        "gates": gates(inputs.period.name, main, others),
        "main": main,
        "facts": result.facts,
        "without_loss_for_unknown_endings": without_unknown_loss(inputs, result),
        "neighbours": others,
        "words": {
            name: inputs.events[name].fillna("").replace("", "(empty)").value_counts().to_dict()
            for name in ("form", "category", "exchange_word", "dropped")
        },
    }
    return write(out, "summary", content | stamp)


def run_neighbours(inputs: Inputs, stamp: dict[str, object], out: Path) -> dict[str, object]:
    """Section 6 as a file of its own."""
    figures = neighbour_figures(inputs, run(inputs, Settings()))
    return write(out, "neighbours", {"neighbours": figures} | stamp)


def run_checks(
    inputs: Inputs, stamp: dict[str, object], out: Path, data: Path, draws: int
) -> dict[str, object]:
    """Section 9 and the small accounts."""
    tables = Extras(
        load_factors(data / adapter.FACTORS_FILE, inputs.period),
        load_sic(data / adapter.COMPANIES_FILE),
        load_dividends(data / adapter.SPY_FILE, inputs.period),
    )
    figures = all_checks(inputs, run(inputs, Settings()), tables, draws)
    return write(out, "checks", {"checks": figures} | stamp)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("command", choices=(*PERIODS, "neighbours", "checks", "report"))
    parser.add_argument("--period", choices=PERIODS, help="needed for neighbours and checks")
    parser.add_argument("--data", type=Path, help="frozen data folder; needed for all but the report")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--unlock", type=Path, help="needed for validation")
    parser.add_argument("--draws", type=int, default=DRAWS, help="random draws of the checks")
    parser.add_argument("--neighbours", action="store_true", help="also N1 to N4; validation always does")
    args = parser.parse_args(argv)
    if args.command == "report":
        print(write_report(args.out))
        return 0
    if args.data is None:
        parser.error("--data is needed")
    if (args.command in PERIODS) == (args.period is not None):
        parser.error("--period goes with neighbours and checks, and only with them")
    pyarrow.set_cpu_count(4)
    began = time.perf_counter()
    try:
        print(json.dumps(_start(args), indent=2))
    except LockedError as no:
        print(f"REFUSED: {no}", file=sys.stderr)
        return 2
    except DataError as bad:
        print(f"STOPPED, the input is not as described: {bad}", file=sys.stderr)
        return 3
    print(f"{time.perf_counter() - began:.0f} s, {args.out}")
    return 0


def _start(args: argparse.Namespace) -> dict[str, object]:
    """Runs the command. Returns the few figures for the screen."""
    if args.command in PERIODS:
        inputs, stamp = frozen(args, args.command)
        summary = run_main(inputs, stamp, args.out, args.neighbours or args.command == "validation")
        return summary["gates"] | {"trades": summary["main"]["trades"]}
    if args.command == "neighbours":
        inputs, stamp = frozen(args, args.period)
        done = run_neighbours(inputs, stamp, args.out)["neighbours"]
        return {name: {k: n[k] for k in ("trades", "net_profit_usd")} for name, n in done.items()}
    inputs, stamp = frozen(args, args.period, checks=True)
    done = run_checks(inputs, stamp, args.out, args.data, args.draws)["checks"]
    return {"trades": done["main"]["trades"], "checks": [k for k in done if k != "main"]}


if __name__ == "__main__":
    sys.exit(main())
