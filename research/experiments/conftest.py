"""The round 1-4 tests need price files that are not in this worktree (they reach into 2021+). Skip them when the files are absent."""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
collect_ignore = [] if (ROOT / 'data/research/raw/SPY.json').exists() else ['test_engine.py', 'test_stocks.py']
