# G, neutral referee: do programs E and F compute the same study?

Made-up data only. `data/research/frozen` was never opened, `--real` was never given to F, neither program was changed.
All paths are from the worktree root. `G/` = `research/agents/G_referee/`, `W/` = `data/research/agents/G_referee/` (git-ignored).
Tested versions, still the files on disk at the end: E and F as of 2026-12-29 (hashes in the `summary.json` of every run).

## Verdict: USABLE WITH FIXES
1. **The study itself agrees, and with my own count.** 19 folders, 10 settings each: same eligible events, thresholds, signals, trades, costs, daily
   profit, E, X, alpha, t at lags 10/21/63, Sharpe, profit factor, drawdown and bootstrap limits. Largest gap of a t value 1.3e-13,
   of a total profit 3e-11 USD. No limit of section 11 was broken.
   My own count of the main rule from the raw files gives the same trades, costs, profit and alpha t against SPY.
2. **The chain of the lead does not run today.** `compare.py` stops with exit code 1 on the trade table of E, because E does not
   follow reading 35 (difference A1). A change of about eight lines in `book.py` cures it; shown on a scratch copy.
3. **Section 9 does not agree.** Tests 4 to 8 and the break-even size follow different definitions (B1 to B7). In one folder
   test 7 shows a loss in E and a gain in F. They decide nothing, but the lead must choose one reading before the first run.
4. **Eleven kinds of rows in the input make the two differ** (D1 to D11). `G/precheck.py` counts D1 to D10 in the frozen
   folder. It cannot see D11 (releases never fetched above the threshold); there E stops and names them.

## 1. What was compared
| Check | Command (in `G/`) | Result |
|---|---|---|
| 19 folders, different seeds, 260 to 2,000 stocks | `bash batch.sh`, `python summary.py` | eligible, signals, trades equal in all; 230,647 trades of E in nine settings compared one by one (the tenth, no loss for unknown ends, by its figures only: F writes no tables for it); "limits broken" 0 in every folder |
| Labelled events: expected outcome derived by me from the text, 47 kinds, each tested 33 times or more | `python cases_seen.py` | neither program wrong once. They check trade or no trade, exit day and size of the loss, not amounts |
| A third count, written by me from the plan and the raw files without code of E or F: EAR, volume, shares, exits, losses, fees, spread, daily profit, X against SPY | `python third_count.py`, `python third_count.py s04 s04` | 577 and 796 trades: no exit day differs, largest gap in net 2.3e-13 USD, alpha t against SPY equal to 8 decimals at lags 10, 21, 63. A planted SEC fee of 20.61 instead of 20.60 is seen |
| Would the comparison notice an error? | `python test_referee.py s01` | "10 planted, 0 missed" (from 1e-9 in a daily return to one share) |
| Ties: many equal announcement returns | `python probes.py grid_threshold grid_slots` | no difference; 39 events exactly at the threshold are not signals; on 14 entry days equal returns were split between bought and not bought, the same way in both |
| Real size: 21.2 million bars, 8,577 securities, 2004-2014 | `make_folder.py W/folders/big --seed 2026 --stocks 8000 --eps_up 0.55`, `chain.sh` | 6,068 of 6,068 trades identical (100 slots bind); N1 to N4 equal in number, profit and t (figures only). E was the repaired copy here |
| Largest single trades | | an early version of my maker had trades of +13,796%, which would hide small gaps; repaired and all folders run again |

The folders hold: splits and value factors in every place between b and exit, halts, missing opens and closes, ends for every reason on
b, R, e, x-1, x, renames, two classes, amendments, repeats, unknown times, the exact second of the close, late or missing report dates,
ties, few free slots, quarters under 200 events (39 of them in s10), prices around 5, 12.80 and 1,280 USD, volume at the limit,
unreadable releases, releases never fetched, stocks that stop without a row in `delist.parquet`. Both a passed and a failed gate occur.

## 2. Differences
"Text" is `research/RESEARCH_PLAN.md` or `FROZEN_FORMAT.md`. Every cause was proven by a run, except where "code only" is written, and except A4 and the
remarks on tests 3, 4 and 10 in B7, which I read in the code and saw in the output.

### A. Always there
| No. | What, smallest example | Text | Who changes |
|---|---|---|---|
| **A1, critical** | Trade 0001002959-09-459607 in s01, bankruptcy on NYSE: F writes `exit_price` 59.172 and `delist_loss` 0.30; E writes `exit_price` 41.4204 and no loss column. Net is the same (-391.2135). `compare.py`: "no column for ['delist_loss']", exit 1 | Reading 35: "`exit_price` is the last price before the loss; the loss is a separate column" | **E** (`book.py`, `exit_terms` and `cash_flows`) |
| A2, material | E's columns `b`, `R`, `e`, `x` are session numbers. Without `--rename-b`, `compare.py` reads them as dates in 1970: 0% of trades identical | Not in the text | nobody, if the command below is used; better E renames them |
| A3, minor | Standard error of the average trade: s01 0.6049 (E) and 0.6076 (F). F multiplies by G/(G-1) and uses Student t, E uses no correction and 1.96. E is 0.4% to 6.1% smaller (6.1% in s10 with 59 trades). F / E is exactly sqrt(G/(G-1)), G = entry months (s01 111, s08 66, s10 9) | "Per-trade averages with errors grouped by entry month": open. Reading 14, "No small-sample correction", speaks of Newey-West only | lead fixes one wording |
| A4, minor | Alpha limits by bootstrap are empty in E if one draw holds no position at all (only s10, 59 trades); F leaves such draws out | open | nobody |

### B. Section 9 (reported, decides nothing)
`python section9.py FOLDER F_SUMMARY` runs E as it is and E with one definition switched to that of F. The switched figure equals F in
every line, on four folders (`base`, `profit`, `slots`, real size); B7 test 9 too. Figures: trades, net USD, for folder `base` unless named.

| No. | E | F | Text | Who changes |
|---|---|---|---|---|
| **B1**, test 6, material | Jumps as long as any signal's b-to-R window (1, 2, 3 sessions); no filing from b-10 to R+10; no slots: **1,493 trades, +6,398** | One-day jumps; R-10 to R+10; 100 slots: **72 trades, +239** | "Equally large jumps **without** an earnings filing within 10 sessions": open | lead chooses |
| **B2**, test 7, material | Fake dates that touch a true event (b to exit) are thrown out: **836 trades, -1,728** | Kept: **924 trades, +1,354** | "Fake dates 30 sessions before the real ones": open. E's version keeps real announcements out of the placebo | lead chooses; I would take E's |
| B3, test 2, material | Break-even size from the trades of the main rule, average per USD of position | From all signals, also those without a free slot, average per dollar invested. Real-size folder: E none, F 495 USD | "break-even position size" of the rule | F |
| B4, test 5, minor | No slot limit. Real-size folder, earnings not up: 10,019 trades | 100 slots: 6,807 trades. Equal when slots do not bind | "Same EAR but earnings not up": open | lead chooses |
| B5, test 4, minor | Control stock may have a filing with R = e that came out after the open | Such a stock is left out, which was not known at the entry. Median pool 53 and 52 | "without an earnings filing in the 20 sessions before" | F |
| B6, test 8, minor | Own industry without the stock itself, at least 5 peers. t -5.746 | With the stock itself, 1 is enough. t -5.761 | "the stock's own industry (two-digit SIC group)": open | lead chooses |
| B7, minor | Test 9: the dividend also earns the day part of the ex-day, t -5.0119. Tests 3, 4, 10: averages per USD 1,280, other group borders; break-even multiple empty for a loser. Random draws are taken in another order | t -5.0114. Averages per dollar invested; a negative multiple | Reading 12 asks for both averages | nobody; do not compare these lines digit by digit |

### D. Only if the frozen folder holds such rows
Found with a copy of one folder and a single change (`python probes.py`).

| No. | Row | E | F | Text | Who changes |
|---|---|---|---|---|---|
| D1 | price but `dv` 0 or empty (7 of 60 days) | counts as traded: trade made | not traded: no trade | "traded in at least 55 of these 60": F | E |
| D2 | `delist.parquet` without exchange, `securities.parquet` says NYSE | minus 30% | minus 55% | "Empty `exchange` ... minus 55%": F | E |
| D3 | 8-K after 2004-08-23 with Item 12 only | event, `items` is never read | dropped | "Form 8-K with Item 2.02": F | E |
| D4 | `unreadable` with a table method and both figures | stops | goes on, no trade | outside the format | nobody |
| D5 | bar on a day without a session | stops | drops and counts it | outside the format | nobody |
| D6 | bars after `last_day` | ends at the last bar | ends at `last_day`, warns | "last session with a bar": contradiction in the data | repair the data |
| D7 | `open_ok` = 0 | stops | no opening price | outside the format (null is the word) | nobody |
| D8 | one accession number in two rows | stops | goes on | "One row per filing" | nobody |
| D9 | filing without a time on day D, another at 00:30 on D+1 | second one is the first news | the other way round | "after the close of the filing date": open; EDGAR takes no filings at that hour | nobody |
| D10 | `irx.json` starts after 2003-06-01 | runs (needs 2004-01-02) | stops: "^IRX starts after the first session" | the format gives no start | lead checks the file |
| **D11** | release never fetched, R after 2014-12-16, so no trade can close in the period | stops | runs | Reading 26: "An event above the threshold whose press release was never fetched stops the program": E. Format page: "if a program needs it": F | lead: fetch these releases too |

D11 also: a release needed only by N3 (top fifth) stops F always, E only with `--neighbours`. So give `--neighbours`.
Code only, not run: a banned symbol in the bars stops F, E leaves it out silently; words in lower case stop F; profit factor without a
losing month is empty in E and infinite in F.

## 3. Commands for the lead
From the worktree root, in Git Bash, one after the other (E needs 3.1 GB). First let E follow reading 35.

```bash
export PYTHONUTF8=1; PY=$PWD/.venv/Scripts/python.exe; OUT=$PWD/data/research/pead_run
$PY research/agents/G_referee/precheck.py data/research/frozen            # counts of rows only, no result; want "ok" and all 0

$PY research/experiments/pead/run.py discovery --neighbours --data data/research/frozen --out $OUT/E
cd research/agents/F_replica
$PY -m replica.run --input ../../../data/research/frozen --out $OUT/F --real
$PY compare.py $OUT/F/trades_main.csv $OUT/E/trades.parquet $OUT/F/daily_main.csv $OUT/E/daily.parquet \
  --out $OUT/differences.csv --rename-b entry_day=entry_date exit_day=exit_date b=b_number R=R_number \
  exit_kind=exit_word dollar_volume=dv60 paid=invested
cd ../../..
$PY research/experiments/pead/run.py checks --period discovery --data data/research/frozen --out $OUT/E     # section 9
```
- Want: exit codes 0, 0, 0. E gives 3 for bad input. `compare.py` gives 0 only if all four limits hold.
- Expected in the list of `compare.py`: four lines "only one side has it" (`b_date`, `R_date`, `exit_kind`, `net_pct`).
- `compare.py` looks at the main rule only. Compare N1 to N4, costs and Tiered from the two `summary.json`.
- The `$OUT` folder is absolute because F starts in its own folder. F refuses an `--out` that already holds a result; E writes over it.
- On a stop because of unread releases E prints them, F writes `not_read.csv`; no result is shown before that.

**The chain on made-up folders** (`bash chain.sh FOLDER OUT [copy of E]`): with E as it is, `compare.py` exit 1. With the scratch
copy of E that follows reading 35 (`W/patched_e/pead`, my edit, not for use): exit 0 on folders `base`, `profit` and real size.
The exact lines above, with a made-up folder, without `--real` and with the repaired copy of E, gave 0, 0, 0.

| Real size | Seconds | Largest working memory |
|---|---|---|
| E discovery with neighbours (repaired copy; same arithmetic) | 37 | **3,137 MB** |
| F, all tests | 94 | 1,453 MB |
| compare.py | 5 | 162 MB |
| E checks, section 9 (repaired copy) | 82 | 3,139 MB |
| precheck.py | 3 | not measured |

After E is changed, in `research/agents/G_referee` with `../../../.venv/Scripts/python.exe`:
`referee.py run s01 --seed 1 --stocks 320`, `third_count.py`, then
`bash chain.sh ../../../data/research/agents/G_referee/folders/base ../../../data/research/agents/G_referee/chain/again`; want three times "exit 0" and a fourth for section 9.
The harness was tried with the repaired copy (folder s19, `PEAD_PARENT`): same result.

## 4. Not checked, and rules bent
- The frozen folder: its checksums, the start of `irx.json`, `items`, and every count of `precheck.py` are unknown to me.
- Validation (2015-2020), the lock files and the Holdout gate were not run.
- An error that both programs share would be seen only where I counted for myself: the 47 labelled kinds and `third_count.py`.
  Eligibility as a whole, thresholds, slots, the EW basket, bootstrap and section 9 rest on E and F agreeing with each other.
- Section 9 was compared on four folders. Tests 3 and 10 were not compared group by group.
- E went slightly over the memory limit of about 3 GB that I was given (3.14 GB in four runs of 37 to 82 seconds).
- `W/patched_e` is a changed copy of E in my own data folder. E's own folder is untouched. Running the programs wrote `__pycache__`.
- I listed the file names of `research/agents/P5_export` once, and read none of them.
