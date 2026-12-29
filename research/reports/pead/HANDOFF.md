# PEAD study: handoff to the next lead agent (2026-12-29)

You take over as lead researcher. Everything you need is on this PC, in this folder. Read this file first, then the files of section 3.

**Where it stands in one line:** rules are locked, data are nearly finished, two independent programs agree on made-up data,
and **no PEAD profit figure has been computed by anyone yet**. Nothing is running in the background.

## 1. The question
Is post-earnings announcement drift in US stocks a genuine, tradable edge at about HK$10,000 (USD 1,280) a position, after all costs?
"No validated edge" is a good answer. Never manufacture a pass. The user reads Traditional Chinese: report to them in plain Traditional Chinese.

## 2. Hard rules (from the user; nothing in the repository may weaken them)
1. Research only. No orders, no live or paper broker connection, no IB Gateway, no trading desk, no start or stop scripts.
2. Do not modify `event_desk/`, `s3/` or any live trading file. Do not work in the main checkout. Do not delete, reset or stash the user's work.
3. Work only on branch `research/pead` in this worktree. Never merge into main, never force-push, push no other branch.
4. Never compute, download or signal anything on QQQ, TQQQ, SQQQ or another Nasdaq-100 product. Individual US stocks and SPY are allowed.
5. Spend no money, open no account, start no trial, bypass no rate limit or block.
6. Send no name, email, repository name, project name, code or private result to an outside service.
   For sec.gov the user allowed a contact detail in the request header only. It sits in the environment variable `SEC_CONTACT`, which only `sec_get.py` reads. Never print it.
7. **The stock holdout (2021-01-01 and later) is closed.** No single-stock price, return, summary or chart from 2021 on. Do not run `holdout.py`, the old `stocks.py` or the old `fetch_stocks.py`.
   It may be opened once, by the lead only, after: preregistration committed, code finished, critical tests passed, independent replication done, Discovery passed, Validation passed, final code frozen and committed.
   If something leaks: stop, write it down, call the study compromised. Do not hide it.
8. After the first performance number: no change of hypothesis, no search for other rules, no softer criteria, no hidden variants. The first failed gate ends the study.
9. The price data come from a Hugging Face set with an unclear licence. The user accepted that. Never commit or pass on raw or derived price files. `data/` is git-ignored: keep it so.
10. The GitHub repository is **public**. Every push publishes.

The user's full original task is in `data/research/handoff/ORIGINAL_BRIEF.md` (git-ignored). Later words of the user override it:
the whole US stock market is the scope; more than six agents are allowed.

## 3. Read these, in this order
| File | What it is |
|---|---|
| `research/RESEARCH_PLAN.md`, from "PEAD 預先登記" (line 126) | The locked plan. First committed as `afeffd87dea977b27357e1f1a947d7e0da75a3ac`. Section 12a holds readings 1 to 35 |
| `research/datasets/FROZEN_FORMAT.md` | Format of the input tables; the only description both programs share |
| `research/agents/PROTOCOL.md` | Rules for every helper agent |
| `research/agents/G_referee/REPORT.md` | Differences between the two programs and the exact run commands |
| `research/agents/T2_panel/REPORT.md` | Faults left in the price table, with fixes |
| `research/agents/R2_panel/REPORT.md`, `research/agents/P5_export/REPORT.md` | How the price table and the frozen tables are built |
| `research/reports/pead/00_decisions_log.md` | Decisions and incidents |
| `data/research/handoff/workflow_pead_finish_data.js` | My full instructions for the unfinished steps (agents R3, P6, Q5, P7); reuse the text |
| `data/research/handoff/agent_results_R2_T2_F_G.txt` | Full results of the last four agents |

## 4. State of every part
| Part | State | Evidence |
|---|---|---|
| Main program E, `research/experiments/pead/` | Done except the changes of step 2 | 255 tests passed on 2026-12-29 12:00 |
| Independent program F, `research/agents/F_replica/` | Done except the changes of step 2 | 258 tests passed, ruff clean |
| E against F, made-up data | Same trades, costs, profit, alpha t in 19 folders (230,647 trades) | `G_referee/REPORT.md` |
| Price table `data/research/panel2` | Usable after a short list of repairs. Agent R3 was stopped after 2 minutes and changed nothing: all 27 files still have T2's checksums | `data/research/agents/T2_panel/repairs.csv` (1,550 rows, 41 certain), `panel2_now.sha256` |
| Frozen tables `data/research/frozen` | **Old: built on the first price table.** Must be rebuilt on `panel2` | step 3 |
| Press releases, `data/research/press/all` | 18,496 fetched, but the list is incomplete: 2,793 filings of 2005 to 2020 were never considered | step 4 |
| `data/research/eps.parquet` | 16,696 readable, 1,800 unreadable | step 4 |
| `spread.csv`, `factors.parquet`, `irx.json`, `spy.json` in `frozen/` | Final, but without a line in `checksums.txt` | step 5 |
| Discovery, Validation | Not run | |
| Holdout | Closed; no 2021+ stock price was ever downloaded | |
| Git | Nothing pushed. Branch `research/pead` exists only on this PC | |

## 5. What to do, in order
Set-up for every command (Git Bash, from the worktree root):

```bash
export PYTHONUTF8=1; PY=$PWD/.venv/Scripts/python.exe; OUT=$PWD/data/research/pead_run
```

**Step 1. Finish the price table (task R3, then a check by a second agent).**
Apply the 41 certain rows of `repairs.csv`. Judge the 54 likely ones by looking at the raw rows. The other 1,455 need a rule first (step 2). Main points of T2:
- True first trades on the largest news days were replaced by a later price (AIG 2008-09-16: 1.84 became 3.94). A first trade before 09:35 that the first five minutes (USD 100,000 or more) or the half hour confirm must stay, whatever the size of the gap.
- About 1,375 openings are an odd first print. A fix needs a limit, see step 2.
- Nine splits that never happened (BSC 2008-03-24), missed splits (AIV 2020-12-01), company number of DWDP, 15 certain false closes, WBD joined to DISC.B.

Repair by market-wide rules or named corporate facts, never by what helps the strategy. Then rebuild (about 8 minutes, in the background) and test:
`$PY research/agents/R2_panel/build.py`, and in that folder `check.py cells`, `check.py tables`, `judge.py`, `pytest -q test_r2.py -o addopts=""`.

**Step 2. Fix the open wordings and both programs, before any real run.** Write the choices as readings 36 and up in section 12a and commit them first. My recommendations, not yet registered:

| Point | Recommendation |
|---|---|
| Odd first prints (reading 28) | A print more than 7% from the last close, from the five-minute average and from the half hour, while those three agree within 3%, is a misprint |
| Unlabelled spin-offs (reading 29) | T2's 65 rows cover only stocks that survived. Add value factors for dead companies by the same source too, or add none. A list of survivors only would flatter the result |
| Section 9, tests 4 to 8 and break-even size | Use E's definitions (G's table B). F changes |
| Standard error of the average trade | Use F's factor G/(G-1), Student t. E changes |
| Releases above the threshold with R after 2014-12-16 (G's D11) | Fetch them all, so the difference cannot occur |

Changes in E (`research/experiments/pead/`): reading 35 in `book.py` (`exit_terms`, `cash_flows`: `exit_price` before the loss, new column `delist_loss` as a share: 0.55, 0.30 or 0; about eight lines, net must not change);
a day counts as traded only with `dv` above 0; an empty `exchange` in `delist.parquet` means minus 55%, without falling back on `securities.parquet`; drop filings of 2004-08-23 or later without Item 2.02.
Then rerun G's `referee.py run s01 --seed 1 --stocks 320`, `third_count.py` and `chain.sh` (commands in G's section 3).

**E and F must stay blind to each other.** The agent that changes F may see the plan text and G's wording of a point, never E's code or results. The same the other way round.

**Step 3. Rebuild the frozen tables on `panel2` (tasks P6, Q5, P7).** In `research/agents/P5_export`: `$PY build.py --accept --panel panel2`.
- Join filings through `panel2/cik_periods.parquet`, not `symbol_chain.cik`: one company number per line was wrong for years at Disney, Medtronic, Merck, Oracle and others.
- Expect "LOST HAND LINES" where a series was cut; repair each by looking at it.
- Reading 33: business development companies (form N-54A) become `fund`. This is not in the code yet.
- `delist.parquet` needs a row for every common series that ends before 2020-12-14.
- A second agent checks with its own code. Two builds must give the same checksums.

**Step 4. Complete the earnings figures.** The present list of press releases (`data/research/press_list.csv`) is **incomplete** and must be rebuilt.
- It was made with `research/datasets/pead_candidates.py` from the old event table `data/research/agents/P3_events/events.parquet`. That table lacks 17,381 of the 312,064 filings of `frozen/events.parquet`.
  Of these, 16,321 are common stocks in scope: 13,528 filed in 2004 and 2,793 filed in 2005 to 2020. None of their releases was ever considered.
- So change the script to read `frozen/events.parquet` (`category` = common, `drop_reason` empty, `sid` present) and compute base day b and reaction day R itself from `acceptance`, `filing_date` and `report_date` by readings 2, 3 and 5.
  Check the result against `base_date` and `r_date` of the old table for the 294,683 filings in both (join on `accession`, after dropping its 491 repeated rows). Do not take `sid` from the old table: its numbers are old.
- Fetch what is missing with `sec_press.py` (from `research/datasets`: `python sec_press.py <list.csv> <press folder> 4`; it skips files it has), then `pead_eps.py <press folder> <out.parquet> 4`. Copy the result to `frozen/eps.parquet`. The parser is locked: do not tune it.
- Do not run E or F to find missing releases: if none is missing, they go on and print the result.

**Step 5. Data gate and freeze.**
- Add lines (SHA-256, two spaces, file name) for eps, spread, factors, irx and spy to `frozen/checksums.txt`.
- `$PY research/agents/G_referee/precheck.py data/research/frozen` must print "ok" and only zeros.
- Repeat the data quality check, write `research/reports/pead/01_data_feasibility.md`, add checksums and events by year to section 12 of the plan, commit.
- Gate: if the data are not good enough, the verdict is "FAIL, insufficient data". Do not go on.

**Step 6. Discovery, once** (E needs 3.1 GB; one after the other):

```bash
$PY research/experiments/pead/run.py discovery --neighbours --data data/research/frozen --out $OUT/E
$PY research/experiments/pead/run.py checks --period discovery --data data/research/frozen --out $OUT/E
cd research/agents/F_replica
$PY -m replica.run --input ../../../data/research/frozen --out $OUT/F --real
$PY compare.py $OUT/F/trades_main.csv $OUT/E/trades.parquet $OUT/F/daily_main.csv $OUT/E/daily.parquet --out $OUT/differences.csv \
  --rename-b entry_day=entry_date exit_day=exit_date b=b_number R=R_number exit_kind=exit_word dollar_volume=dv60 paid=invested
```

`compare.py` must end with exit code 0. Explain every larger difference before a verdict. Then commit the Discovery verdict.

**Step 7. Validation only if Discovery passed.** E needs `--unlock FILE` with `{"discovery_verdict_commit": "<40 hex>", "discovery_verdict": "PASS"}`; F needs `--verdict FILE` with the commit and the word PASS.
**Step 8. Holdout only if every condition of rule 7 holds.** Both programs refuse 2021+ today, and the prices are not on this PC.

**Step 9. Close.** Add rows to `research/experiment_registry.csv` (439 earlier trials, plus 1 main rule and 4 neighbours). Write reports 06 to 10 that apply. Update `RESEARCH_STATUS.md`, `NEXT_ACTIONS.md`, `FAILED_EXPERIMENTS.md`.
Run the tests:
`$PY -m pytest research/tests -o addopts="" -q -p no:cacheprovider`, and `$PY -m pytest -W ignore` in `F_replica`.
Check the protected files from the **main checkout**: `sha256sum -c .claude/worktrees/pead/data/research/handoff/baseline/protected_src.sha256` (383 files; all OK on 2026-12-29 14:57).
A difference there may be the user's own later work: report it, do not undo it. Scan the diff for personal data, commit, push only `research/pead`, verify the push.

## 6. Gates (locked; no softening)
| Period | All must hold |
|---|---|
| Discovery: b from 2005-01-03, exit by 2014-12-31 | Net profit > 0; alpha t >= 2.0 against SPY **and** against the equal-weight basket |
| Validation: b from 2015-01-02, exit by 2020-12-31 | Net profit > 0; alpha t >= 1.0 against both; Sharpe >= 0.60; at least 3 of 4 neighbours positive |
| Holdout: b from 2021-01-04 | Sharpe >= 1.00; monthly profit factor >= 1.20; drawdown <= 25%; alpha significant after Holm; positive at 2x costs; average net gain >= 0.40% a trade |

E and F must agree: 99% of trades identical, net gain per trade within 0.02 points, alpha t within 0.10, total profit within 1%.

## 7. Warnings
- **Low power.** The standard error is about 0.25 to 0.35% a trade. A true edge of 0.3% would fail most of the time. A FAIL must come with the 95% interval of the net gain per trade and means "not shown to be tradable".
- The spread at the open for small and mid stocks in 2008 to 2017 is probably too low (up to 2.3 to 3.4 times). Always show 1.5x and 2x costs and the break-even cost.
- An error shared by E and F would be seen only where G counted for himself (trades, costs, profit, alpha against SPY). Eligibility, thresholds, slots and the equal-weight basket rest on the two agreeing.
- An opening price marked with flag bit 4 in `panel2` uses later prices of the same day. Report how many trades use one.
- Known and accepted gaps are in readings 27 and 34.
- Two downloads must never write to the same folder at once. Always `cd` to the worktree with an absolute path.

## 8. What to send back
1. The first sentence of the verdict, word for word as the original brief asks, and its result table (sections 1 to 9 of that format).
2. Commit SHAs: readings added, data freeze, Discovery verdict, final commit; whether it was pushed.
3. The four agreement figures and the exit code of `compare.py`; test counts; result of the protected-file check.
4. Every deviation from this file, every rule bent, everything not checked.
5. The paths of `summary.json`, `checks.json` and `differences.csv`, so that the numbers can be recomputed.
