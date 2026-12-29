# PEAD project: decisions and incidents (UTC+8, 2026-12-28)

| Time | Item | Who decided |
|---|---|---|
| 13:05 | Research branch `research/pead` cut from `research/autonomous-edge` (`9634e49`) in its own worktree | task text |
| 13:20 | More than six agents allowed ("ultracode") | user |
| 13:25 | Contact detail for sec.gov request headers, set by the user as the environment variable SEC_CONTACT | user |
| 16:25 | Stock prices with delisted names from the Hugging Face set `mito0o852/OHLCV-1m`. Its licence is unclear: none stated, and the credited vendor restricts redistribution. The user was told and chose it over survivor-only Yahoo data and over paid Sharadar data (USD 39-69). Raw and daily files stay out of Git and are not passed on | user |

## Holdout protection
- Price loaders refuse 2021 and later: `fetch_dev.py` cuts while reading, `hf_daily.py` refuses the month before any request.
- `stocks.py` (old) prints single-stock moves with no date limit, and `fetch_stocks.py` (old) downloads to December 2026. Do not run either.

## Possible exposure of 2021+ information (all reported by the agents themselves)
| Who | What was seen | Effect |
|---|---|---|
| Old round 4 records (before this project) | Average trade and win rate of validation trades include exits after 2020-12-31 (trades assigned by entry date) | S01-S09 averages only; daily statistics are clean. Not to be recomputed |
| V_engine | The stored averages above, beside a rerun on cut data | No single stock; not used |
| A1 | Title of a blog post with per-trade PEAD figures, period unknown | Not opened, not used |
| C2 / V_literature | One published PEAD figure for 2001-2024 | Not used for design |
| V_costs | Two single-stock price levels of 2025-11-11 in an incident file | Not used |
| D2 / V_local | One 2026 price, a split and group statistics of leveraged funds from the swing records | Not single-stock earnings data |

None of these is a PEAD result on the project's stock holdout. The holdout prices have never been on this machine's research folders.

## Technical incidents
| Time | What happened | Effect and repair |
|---|---|---|
| 17:52 | Two download runs (from 2004 and from 2013) met at 2019-09 and wrote to the same temporary file. One run stopped with an error, although the shell reported exit code 0 | 2019-09 was rebuilt separately and compared cell by cell: identical (largest difference 5e-16 in dollar volume). All other files match their log line. Temporary files now carry the process number |
| 16:58 | The agent that should write the main simulator returned a design but no code | Started again in two steps |
| 18:05 | Price files complete: 204 of 204 months, 32,818,250 rows, 2004-01-02 to 2020-12-31, no double keys, no missing session | Checked against the NYSE calendar and the build log, not against the exit code |
| 18:06 | The minute data changed on 2020-12-15 (share classes spelled `CMCSA` instead of `CMCS.A`; about 1,000 symbols end the day before) and holds over-the-counter stocks from 2020-12-18 | Would look like delistings in the last 12 sessions. 498 pairs joined by `hf_symbol_fix.py` (20 of them trade over USD 10 million a day). GOOGL has no rows after 2020-12-14: treated as missing data, not as a delisting. Over-the-counter symbols are not in the universe. Discovery (to 2014) is not touched |

## 29 December 2026 (UTC+8)
| Time | What happened | Effect and repair |
|---|---|---|
| morning | The session was interrupted; two background workflows stopped | Their agents had practically finished; the open parts were started again in one workflow |
| morning | The event table used old security numbers after the price table had been renumbered. A plain join would have put about 17,300 events on other companies | The export maps the numbers again and asserts the symbol of every event |
| morning | Agent Q2 found false opening prices, missed splits and wrong joins in the price table | Second version `panel2` (readings 28 to 30); the first version stays untouched |
| 13:44 | Referee G: programs E and F agree on 230,647 made-up trades. `compare.py` stops because E does not follow reading 35; tests 4 to 8 of section 9 are defined differently | Open, see `HANDOFF.md` step 2 |
| 14:54 | Checker T2: `panel2` usable after a short list of repairs | Open, see `HANDOFF.md` step 1 |
| 14:56 | The user ended the session and asked for a handoff | Workflow stopped; agent R3 had changed nothing. No PEAD return was computed, nothing was pushed |
| 15:03 | The list of press releases was made from an older event table without 17,381 of the frozen filings (2,793 of them common stocks, 2005 to 2020) | Open, see `HANDOFF.md` step 4 |

## 29–30 December 2026 (UTC+8, New Lead Close-out)
| Item | Decision / Event | Effect and verification |
|---|---|---|
| Takeover | New lead researcher took over strictly inside `C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead` (branch `research/pead`) | No trading, no broker, no QQQ/Nasdaq-100, no 2021+ data |
| Readings 36–40 locked | Appended rows 36–40 to `research/RESEARCH_PLAN.md` section `12a` before final price repairs or any performance run | Committed `8d516d5d0e38892557ea820d76f7dfae2c9763ee` |
| `panel2` repairs (R3 + T3) | Applied 41 `certain` rows of T2 `repairs.csv` plus vetted `likely` rows; excluded all 65 survivor-only Kind K spin-offs; retained `BWXT` Kind J (`28.00`/`1.171607`); tightened `solid` rule after catching 2x misprints on `MHS 2004-02-12`, `AMG 2007-01-25`, `VXF 2008-09-19`; fixed `DWDP` & `DISC.B` CIK lines | Subagent `R3_prices` aborted at 851s (0 tokens / 0 edits), so lead completed R3 directly. `test_r2.py` 35 passed, `T3_panel/verify.py` exit 0, `check.py cells` 0 unlisted/adj mismatches |
| Linked-worktree quirk | `antigravity-delegation-mcp` `isolation="worktree"` branched from main checkout instead of the linked `pead` worktree | `E_updates` and `F_updates` edited `pead` worktree directly; future delegation avoided `isolation="worktree"` |
| E & F blind updates + Referee G | Implemented Readings 35, 38, 39 and D1–D3 blindly across E and F; Referee G verified `s01` 100.00%, `chain.sh` 4x exit 0 (577/577 100.00%), D1–D3 probes 0 diffs, `section9.py` exact match except minor synthetic `test 7 fake_any` 836 vs 836 (2 swapped placebo trades, `$17.69`) | E pytest 259 passed, F pytest 258 passed |
| Frozen tables (P6 + Q5) & EPS | Rebuilt `frozen/` on `panel2` with `cik_periods.parquet` & Reading 33 BDC `fund` rule (`N-54C`), 2 consecutive byte-identical builds without `--loose`; rewrote `pead_candidates.py` on `frozen/events.parquet` + `XNYS`, fetched 5,573 missing releases (1 transient HTTP 502 recovered), parsed 24,070 filings with locked `pead_eps.py` | Initial freeze commit `88a9706e2f4e949ed67f430669e4f2928fe45239`, `precheck.py` exit 0 |
| 3 unread Discovery filings | E's first Discovery invocation exited `3` (Reading 26 / D11) before any calculation on 3 unread filings (`0001283699-14-000020`, `0001283699-14-000033`, `0001397187-14-000076`) | Fetched & parsed (`table:diluted`, `ok`), updated `frozen/eps.parquet` (`49dafe6e...`) and `checksums.txt`, committed `392cd7334ee7b39030723439e653f596c58950d3`, re-verified `precheck.py` exit 0 |
| Discovery executed once -> `FAIL` | Ran E, E checks, F, and `compare.py` once on Discovery (2005–2014). Net profit `$1,483.66` (PASS), `alpha_t_spy = 0.8088` (FAIL), `alpha_t_ew = 1.7330` (FAIL). E vs F: 2,813/2,813 (100.000000%), `compare.py` exit `0` | Committed `ebab942ff7793c8d1e5148a5eea9c4fe36f52975`. **Validation NOT run; Holdout (2021+) remains CLOSED / UNOPENED** |
