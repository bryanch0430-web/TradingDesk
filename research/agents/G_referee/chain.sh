#!/bin/bash
# The chain of the lead on one MADE-UP folder, with time and memory: bash chain.sh FOLDER OUT [PEAD_FOLDER]
# PEAD_FOLDER: another copy of program E (default: research/experiments/pead). The commands for the real folder
# are in REPORT.md; this script refuses a folder without the file MADE_UP.
export PYTHONUTF8=1
ROOT=$(cygpath -m "$(cd "$(dirname "$0")/../../.." && pwd)")
PY=$ROOT/.venv/Scripts/python.exe; ME=$ROOT/research/agents/G_referee/measure.py
IN=$(cygpath -m "$(cd "$1" && pwd)"); mkdir -p "$2"; OUT=$(cygpath -m "$(cd "$2" && pwd)")
E=${3:+$(cygpath -m "$(cd "$3" && pwd)")}; E=${E:-$ROOT/research/experiments/pead}
[ -f "$IN/MADE_UP" ] || { echo "not a made-up folder"; exit 9; }
cd "$ROOT" || exit 9
echo "== E"; "$PY" "$ME" "$E/run.py" discovery --neighbours --data "$IN" --out "$OUT/E" > "$OUT/E.log" 2>&1; echo "exit $?"
tail -2 "$OUT/E.log"
cd "$ROOT/research/agents/F_replica" || exit 9
echo "== F"; "$PY" "$ME" -m replica.run --input "$IN" --out "$OUT/F" > "$OUT/F.log" 2>&1; echo "exit $?"
grep "MEASURED\|seconds" "$OUT/F.log"
echo "== compare"
"$PY" "$ME" compare.py "$OUT/F/trades_main.csv" "$OUT/E/trades.parquet" "$OUT/F/daily_main.csv" "$OUT/E/daily.parquet" \
  --out "$OUT/differences.csv" --show 10 \
  --rename-b entry_day=entry_date exit_day=exit_date dollar_volume=dv60 paid=invested b=b_number R=R_number exit_kind=exit_word
echo "exit $?"
echo "== E, section 9"
cd "$ROOT" || exit 9
"$PY" "$ME" "$E/run.py" checks --period discovery --data "$IN" --out "$OUT/E" > "$OUT/E_checks.log" 2>&1; echo "exit $?"
tail -2 "$OUT/E_checks.log"
