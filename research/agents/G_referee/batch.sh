#!/bin/bash
# The 19 standard folders, one after the other. Run from research/agents/G_referee: bash batch.sh
export PYTHONUTF8=1
PY=../../../.venv/Scripts/python.exe
go() { $PY referee.py run "$@" || echo "STOPPED: $1"; }
go s01 --seed 1 --stocks 320
go s02 --seed 2 --stocks 400 --cents
go s03 --seed 3 --stocks 400 --float32
go s04 --seed 4 --stocks 500 --growth --drift 0.04
go s05 --seed 5 --stocks 300 --growth
go s06 --seed 6 --stocks 1500 --season --eps_up 0.9
go s07 --seed 7 --stocks 1500 --season --eps_up 0.9 --cents --growth
go s08 --seed 8 --stocks 2000 --season --eps_up 0.9 --float32 --drift 0.03
go s09 --seed 9 --stocks 600 --drift 0.05
go s10 --seed 10 --stocks 260 --copies 3
go s11 --seed 11 --stocks 450 --drift -0.03
go s12 --seed 12 --stocks 800 --copies 4
go s13 --seed 13 --stocks 350 --cents --growth --drift 0.06
go s14 --seed 14 --stocks 1000 --season
go s15 --seed 15 --stocks 400 --end 2014-12-31
go s16 --seed 16 --stocks 700 --float32 --copies 5 --drift 0.02
go s17 --seed 17 --stocks 1200 --season --cents --eps_up 0.9
go s18 --seed 18 --stocks 330 --eps_up 0.4
go s19 --seed 19 --stocks 350 --drift 0.03
