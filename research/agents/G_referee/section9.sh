#!/bin/bash
# Section 9 on two more made-up folders: one with a profit, one where the 100 slots bind.  bash section9.sh
export PYTHONUTF8=1
PY=../../../.venv/Scripts/python.exe; D=../../../data/research/agents/G_referee
one() { name=$1; shift
  $PY -W ignore make_folder.py $D/folders/$name "$@" > /dev/null && bash chain.sh $D/folders/$name $D/chain/$name > $D/chain_$name.log 2>&1
  echo "##### $name"; $PY section9.py $D/folders/$name $D/chain/$name/F/summary.json; }
one profit --seed 9 --stocks 600 --drift 0.05
one slots --seed 8 --stocks 2000 --season --eps_up 0.6 --drift 0.03
echo finished
