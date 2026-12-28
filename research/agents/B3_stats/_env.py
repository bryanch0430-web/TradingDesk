"""Import the read-only engine on the development-only ETF files (last bar 2020-12-31). Nothing is written outside this folder."""
import os,sys
W='C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead'
os.environ['RESEARCH_RAW']=W+'/data/research/macro/raw';sys.dont_write_bytecode=True
sys.path.insert(0,W+'/research/experiments')
import engine as e
assert e.DAYS[-1]=='2020-12-31',e.DAYS[-1]
