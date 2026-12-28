#!/usr/bin/env bash
# Tests, full build and every check, one process at a time (about 9 minutes). Logs go to data/research/agents/P2_series/logs.
cd "$(dirname "$0")" || exit 1
P=../../../.venv/Scripts/python.exe; O=../../../data/research/agents/P2_series; mkdir -p $O/logs
unset P2_MIN P2_MAX P2_SUB; export PYTHONWARNINGS=ignore
$P -m pytest -q -o addopts="" -p no:cacheprovider test_series.py > $O/logs/tests.txt 2>&1; $P series.py build > $O/logs/build.txt 2>&1 || exit 1
$P spikes.py > $O/logs/spikes.txt 2>&1
$P vsyahoo.py map > $O/logs/yahoo_map.txt 2>&1
$P vsyahoo.py splits > $O/logs/yahoo_splits.txt 2>&1
$P vsfacts.py > $O/logs/sec_facts.txt 2>&1
for v in prices spy sample coverage events spinoffs evidence eventcover; do $P validate.py $v > $O/logs/$v.txt 2>&1; done
$P check_panel.py > $O/logs/check_panel.txt 2>&1
echo done
