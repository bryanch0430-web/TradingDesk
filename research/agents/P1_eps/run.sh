W=C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead
cd $W/research/agents/P1_eps && $W/.venv/Scripts/python.exe validate.py $W/data/research/press_dev.csv $W/data/research/press/dev $W/data/research/agents/P1_eps/truth_dev.parquet $W/data/research/agents/P1_eps "$@"
