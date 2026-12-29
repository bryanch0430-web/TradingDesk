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
