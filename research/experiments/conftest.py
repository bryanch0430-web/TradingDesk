"""Tests of rounds 1-4 need price files that reach into 2021+ and are not in this worktree: skip if absent."""
import pathlib

HAVE = (pathlib.Path(__file__).resolve().parents[2] / 'data/research/raw/SPY.json').exists()
collect_ignore = [] if HAVE else ['test_engine.py', 'test_stocks.py']
