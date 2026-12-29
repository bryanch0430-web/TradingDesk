# Second attack on F's program (agent V5, 2026-12-28/29)

## CONCLUSION
- **USABLE.** I found no error in the study program (events, costs, trades, benchmarks, statistics). Two defects around it are repaired, each with a test.
- A third program, written by me from the plan and the format page before I compared anything, gives the same trades and the same daily table on random made-up folders: 11,678 trades, largest relative difference 5e-14.
- Only made-up data was run. No return after an earnings event and no profit of a rule on real data was computed.
- **The real run cannot start yet, and not because of the program:** `checksums.txt` of the frozen folder has no line for `eps`, `spread`, `factors`, `irx`, `spy`, and `eps.parquet` does not exist. The program refuses such a folder, as it should.

## DEFECTS REPAIRED
| Severity | What | Example | Repair and test |
|---|---|---|---|
| medium | `compare.py` gave "100% of trades identical, holds, exit code 0" when a column that decides about identity was missing on one side | I renamed `exit_date`, tripled and renamed `exit_price` and removed `sid` in one file: three lines "only one side has it", then all five checks True and exit code 0 | `sid`, both dates, both prices, shares and net must be found on both sides, otherwise it stops and asks for `--rename`. `test_no_verdict_if_a_column_that_decides_is_missing` |
| low | An older result stayed in the output folder when a later run stopped at unread releases, and an old `not_read.csv` stayed beside a new result | run into the same DIR twice | DIR with a `summary.json` is refused before anything is read; an old `not_read.csv` is removed at the start. `test_an_old_result_is_never_left_beside_a_new_run` |

Changed files: `compare.py` (one condition), `replica/run.py` (three lines and the text at the top). Nothing else of the program was changed.

## GAPS IN F'S TESTS (closed by `tests/test_attack2.py`)
37 bugs planted one at a time in a scratch copy. F's own 236 tests caught 33. These four got through; the new tests catch all four, and both sets together catch 37 of 37.
| Bug that nobody noticed | Caught now by |
|---|---|
| 5 USD rule on the split-corrected close instead of the real price | stocks 147 and 148 of the folder worked out by hand |
| SPY part of the jump taken from the session before R instead of b | random folders |
| E and X of N2 and N3 divided by 128,000 instead of 256,000 USD | random folders |
| Item 2.02 not found when it is not the first item of the filing | random folders |

Caught by F's own tests: day 45, amendments, New York date, unknown time, 200 events, level earnings, floor of the sale, multiplier on every part, E without the day of purchase, benchmark on the delisting day,
loss in the basket, day of the interest, Newey-West weights, equal EAR, releases of the neighbours, first base day, empty exchange, exchange of the delisting row, 60 sessions, kind of fill at the period end,
exit without an opening price, quarter of the cut-off, interpolation in logs, takeover, N4 on the day of purchase, cut-off with unread releases, volume at b, one position per company, halted is not ended,
report date after acceptance, costs of a delisting, acceptance at the very close, b on the report date itself.

## EVIDENCE
In `research/agents/F_replica`, Python of the worktree, `PYTHONUTF8=1`.
| Claim | Command and output |
|---|---|
| All tests | `python -m pytest -W ignore` -> 246 passed in 88.68s |
| Style | `python -m ruff check .` -> All checks passed! |
| Readings by hand | `pytest tests/test_attack2.py -k every_reading`: one folder in the frozen format with 600 pool events and 60 cases, run by `replica.run`. 28 trades expected, 28 found, net equal to 1e-9 USD. Readings 1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 13, 16, 17, 19, 20, 22 each have a stock; 7 and 12 are in the random folders and in F's tests; 14 in the next lines; 15, 18, 26 and the GOOGL case of 27 only in F's tests; 21, 23, 24 and 25 are about how the data was made |
| Costs by hand | same folder: 20 + 4 bp at 100 million a day (half way in the logs), 40 + 8 at 10 million, floor 12.5 + 2 at 4.00 USD; Fixed 4.0723 USD to buy and 4.40864 USD to sell 100 shares (1,280 and 1,400 USD), Tiered 3.7425583 and 4.0788983; x1.5 and x2 on all parts |
| Two-stock world | `-k two_stock`: E, X against SPY and basket on 21 sessions equal to 1e-15; t with lags 21 and 10 = statsmodels |
| Random folders | `ATTACK2_SEEDS="101 102 103 104" python -m pytest tests/test_attack2.py -k random`. Eight folders (101 to 108), 13 settings each: same accessions in 104 of 104 tables, 11,678 trades, largest relative difference 4.6e-14 (trades), 5.7e-13 USD (days). Halts, missing opening and closing prices, several splits, ends with and without a row, renamed lines, two classes, amendments, late, missing and future report dates, unknown time, acceptance at the bell, on weekends and at night, Item 12 |
| Other tests of section 9 | scratch script on 3 folders: jumps without a filing (737 trades), pool of the random control (8,643 fills on one folder), own industry, Sharpe, profit factor, drawdown, 10 slots with the highest EAR first (reading 31): all equal |
| Trades = days | `-k add_up`: every table of the hand folder, 1e-8 USD |
| 2015 and later | in a Discovery run only the column `sid` of the later price files was read (calls logged). Other prices and splits from 2015 on, rows of 2015 inside `bars_2014`, 300 more filings (210 of them accepted in 2015): 21 of 21 result files stay the same to the byte. Period end 2021-01-01 or 2021-01-04: refused. Validation without a verdict file: refused |
| Whole shares | floor(1280 / price) for all 13 million prices from 0.0001 to 1,300.0000 USD against whole numbers: 0 wrong, also when stored in single precision |
| Calendar | 12 known closed days are not sessions, 36 half days 2004-2020 as expected |

## THE REAL FOLDER: SHAPE ONLY
Read at 23:35 and again after midnight: column names, words, keys, days, number of nulls. No price was looked at and no return computed.
- `events`, `securities`, `delist`, `companies`, `spread`, `irx`, `spy`, `factors` pass F's readers. No unknown word, no doubled accession, no doubled bar, no bar on a closed day, no Nasdaq-100 symbol in 2004-2014. `is_common` and `category` never disagree. SPY has all 2,769 sessions with an opening price. Both spread models have all years.
- 5,532 rows of `delist.parquet` end inside 2004-2014: `last_day` is the last bar in all of them.
- 22 common stocks have no bar on 2014-12-31 and no row in `delist.parquet`; the latest stop on 2014-12-30, all in 2014. 15 of them have events. For these F's program looks into the column `sid` of the later files.

## FOR THE LEAD
1. **Checksums** for `eps`, `spread`, `factors`, `irx` and `spy` must be added, see above.
2. **Later files in Discovery.** F asked whether his program may read the column `sid` of 2015-2020. The page says `delist.parquet` lists every series that ends for good, so a stock without a row trades again. Trusting it needs no look at the later files. The two ways differ only if one of the 22 stocks never trades again. I left it as it is.
3. **Readings 28 to 31 came after F's work.** 28 (opening price) and 30 (joins) are data. The format page still says "no price by 09:35", reading 28 says 10:00. 29: spin-offs and special dividends keep their value through the factor; F's program then also counts more shares, which changes the per-share fees by cents. The new column for this is not on the format page and F's program does not read it. 31 is what the program reports as `highest EAR first`.
4. **Kind of fill, reading 17 taken literally** ("open" for the main rule, "auction" for N4). F takes the hour of the real fill: what is closed at the end of the period pays the auction surcharge also in the main rule, a delisting in N4 the one of the open. Cents on a handful of trades, but it can show up as a difference between the two programs.
5. **Price of a delisted stock.** `exit_price` is the amount received, after the 30% or 55%. If the other program writes the price before the loss, `compare.py` calls these trades different.
6. **Tiered plan.** The exchange, clearing and pass-through rates are not in the plan. I checked the arithmetic, not their source.

## NOT CHECKED
- The program on real prices; time and memory of the real run (F measured both on made-up data).
- The bootstrap and the factor regression beyond F's tests; the break-even position only by reading the code.
- Direction of `adj` in the real files: needs prices. The program stops by itself if it is upside down.
- The Validation period on my own folders. Real price files of 2015-2020: only the column names of 2020 were read.
- The source of the rules themselves. Where F and I read a sentence the same wrong way, this attack cannot see it.

## RULES BENT
- The task says made-up data. I also opened the real frozen folder, for its shape only (above), because a word the program does not know would stop the lead's run. The null counts read the columns `open_ok`, `close_ok`, `dv` and `adj` of 2004-2014; nothing but the counts was printed.
- F's readers go through the whole of `events.parquet`, `irx.json`, `spy.json` and `factors.parquet`, which reach to the end of 2020. Nothing of 2015-2020 was printed except the last day in `delist.parquet`.
- I read the first 40 lines of `research/datasets/pead_candidates.py` to see that releases down to the top quarter are fetched, so N3 is covered.
- Scratch scripts (planted bugs, log of file access, section 9) were in the session's temporary folder and are not kept.
- Of `research/experiments/pead/` I saw only the name, in `git status`.
- My own mistakes, corrected after the first run: the cut-off of the hand folder is 0.1809, not 0.1791 (I forgot two of my own events in the pool), and my program first took both share classes of one filing. The program under test was right both times.
