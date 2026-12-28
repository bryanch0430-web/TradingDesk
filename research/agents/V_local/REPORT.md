# V_local: skeptic check of D1_livefiles and D2_swing (2026-12-28)

Read only. Everything here is CONFIRMED (I ran the code or opened the source) unless marked UNCONFIRMED or NOT CHECKED.
M = `C:/Users/Bryan/Documents/S3-event-research`. W = `M/.claude/worktrees/pead`. S = `M/.claude/worktrees/swing-research/reports`.

## Conclusion

Both reports hold up. I could not refute any main finding.

- **D1:** the warning was a false alarm. The timing is now tighter than D1 had it: the script created its copy of the database at 00:51:02.031,
  and `desk.db-shm` was stamped at 00:51:02.054, 0.02 seconds later. Production code equals git and local `main`.
- **D2:** all the numbers I recalculated match, from the raw 5-minute bars up, with different code (pandas and statsmodels). The -0.58% net is a
  small-position result (USD 64 to 319) and must not be used for a USD 1,280 position.
- **For PEAD:** none of this is evidence for or against earnings drift. The one useful number is the commission on USD 1,280: 0.157% a round trip
  under the project's fixed-fee rule (UNCONFIRMED against IBKR's page), and only for shares priced above about USD 6.40. At USD 2 a share the same rule gives 0.50%, at USD 1 it gives 1.00%.

## Verdicts

| Id | Verdict | How I checked it |
|---|---|---|
| D1 F1 | UPHELD | Opened `rehearse.py` itself. The check compares size and time of `desk.db*` and hashes nothing. `git grep` over all local branches finds the text only in two status files of `research/pead` |
| D1 F2 | UPHELD | Transcript line 351 against `stat` today: `desk.db` and `-wal` have the same size and time, `-shm` moved. Its present time, 01:21:11.7, comes 2.4 seconds after transcript line 1019 opened the database with `mode=ro`; the link is by timing |
| D1 F3 | UPHELD | Own synthetic test (`v_shm.py`) and file creation times, see section 1 |
| D1 F4 | UPHELD | Own hasher (`v_blob.py`), whole tree: main checkout 605 of 610 against HEAD, swing-research 627 of 627, desk-practice-fees 613 of 613. Production folders also equal `main` |
| D1 F5 | UPHELD | `git diff HEAD --numstat`, file times, no removed line in the two logs, both script hashes match the audit log |
| D1 F6 | UPHELD | The diff names `Documents/market-lab`; that folder does not exist. In the start scripts the name appears only in comments |
| D1 F7 | UPHELD | `git log --all` gives 0 commits for the five files. The user decision stays NOT CHECKED. See new finding 2 |
| D1 F8 | COULD_NOT_CHECK | Checking it means opening the 2026 prices. I confirmed only that the separate file exists and that D1's report holds no price |
| D1 F9 | UPHELD | All 13 files equal the blobs in commit 2e6dedd. Three of the worktrees also hold an untracked `logs/desk/worker.log`; all three are empty, so nothing would be lost |
| D2-1 | UPHELD | min 64, median 191, mean 213, max 319 USD; `v1_cost.py` uses 1276.57 x size / 100 |
| D2-2 | UPHELD | V1 79 trades +0.3328% t 1.388, V2 78 trades +0.2720% t 1.128, from raw bars |
| D2-3 | UPHELD | +0.5613 gross, +0.2285 benchmark, 1.1450 commission, -0.5838 net, -0.8122 excess minus commission |
| D2-4 | UPHELD | 0.1567% commission, net +0.4046 (t 1.21), excess after commission +0.1761 (t 0.73), +0.0195 with double commission. No order passes 146 shares |
| D2-5 | UPHELD | -0.5787 and -0.5838 |
| D2-6 | PARTLY | Right that 0.57% is a tiered figure from the original approvals, and D2's 0.590% reproduces on the filled shares. But the source rule exists and gives 0.565%, see section 2 |
| D2-7 | UPHELD | The same two trades cannot buy a share; the other 77 average -0.6895% (t -2.30) |
| D2-8 | UPHELD | 61 of 84 readable; the unreadable reply says REDUCE against an original VETO, so 61 of 85. Kappa 0.37 on readable replies |
| D2-9 | UPHELD | Day average +0.105% (t 0.42), 15.38 of 26.29 points on 2026-11-04, -0.041% without SOXS, +0.077% without the best 3 |
| D2-10 | UPHELD | Limits 1.729 and 1.734, p 0.091 and 0.137 |
| D2-11 | UPHELD | -0.5789 with the stop, -0.6838 with the assumed spread. The 0.10% itself is an assumption |

## 1. D1: could anything else have touched the file?

- I looked for a gap: the command was issued at 00:50:50.98 but `-shm` was stamped 11 seconds later. Nearly all of the gap lies before the script file existed:
  `rehearse.py` was created at 00:51:01.72, `copy.db` at 00:51:02.031, and `-shm` was stamped at 00:51:02.054.
- Synthetic test with a database of about the same size (`v_shm_out.txt`): connecting changes nothing; the first read moves the time of `-shm`, and only `-shm`.
- An ordinary read-write open behaves differently: on close it changes `desk.db`, `-wal` and `-shm` together, in time and size. The live files do not show
  that, so no desk process opened and cleanly closed the database after 2026-12-25 17:55.
- The code imported by the script opens the default database only inside functions, never on import. `set_fees` was given the copy.
- Logged tool calls between 00:47:00 and 00:51:25 that name `desk.db`: the script itself, a later listing, and one sub-agent start at 00:47:47.
- `immutable=1` missed 4,000 of 17,000 rows in my test, so D1's warning about it is right.

## 2. D2: details

- 87 trades from the raw bars: largest gap to the published table is 0 for entry and gross, and 9e-16 for excess.
- My reading of the 255 raw AI replies agrees with every stored verdict; the 6 stored as UNAVAILABLE are the 6 that are not one JSON object.
- **Where 0.57% comes from (`v_fee57_out.txt`).** The rule is in `S/cost_plan_code/cost_plan.py`, lines 10 to 20. It sizes every buy on a flat USD 1,276.57 account
  in whole shares, applies the 1% cap to the commission only, and adds small regulatory, clearing and exchange fees. With that rule I get mean USD 164, 1.348% on the fixed plan
  and 0.565% on the tiered plan, which round to the published USD 164, 1.35% and 0.57%. D2 used the shares filled in the replay instead (mean USD 161), hence 0.590%.
  The exchange fee of USD 0.003 a share is the proposal's assumption. No conclusion changes.
- For D2-8 on all 85: 46 + 15 = 61 the same, 48.1 expected by chance, kappa 0.35 (worked out by hand from the table of answers).
- V1 approved 79 of the 85 usable proposals. So its result is nearly the result of all proposals (+0.269%, t 1.20), not a test of the reviewer.
- Commission rule: IBKR's own pricing page refused my request (HTTP 403) and I did not try to get round it. A search limited to IBKR's sites returned fixed
  USD 0.005 a share, minimum USD 1.00, maximum 1%, and tiered USD 0.0035, minimum USD 0.35. UNCONFIRMED: search text only, not the page. The proposal file also
  lists three of the desk's fills that match the fixed rule; I did not open the database to verify them.

## 3. New findings

1. **The 0.157% commission depends on the share price.** (Project's fee rule, UNCONFIRMED against IBKR's page.) It holds only up to 200 shares an order, so above about USD 6.40 a share. On USD 1,280, fixed plan, round trip:
   USD 5 gives 0.20%, USD 3 gives 0.33%, USD 2 gives 0.50%, USD 1 gives 1.00%. No trade in the swing sample tests this (lowest entry price USD 8.77).
   The PEAD cost model must use the real share price, not a flat percentage. The project's own cost script also adds regulatory fees, about 0.002% here.
2. **The S3 pre-registration "seal" is not independent proof of timing.** The seal line and the run line in the audit log are one millisecond apart
   (18:58:59.942 and .943Z) because the same script writes both. By file time the pre-registration was saved at 02:57:38 and the result at 02:59:00 Taipei,
   82 seconds later. The order is right, but file times are the only evidence, and nothing is in git. The hash in the log equals the file today.
3. **The live `desk.db` alone may not be complete.** `desk.db-wal` holds 4.2 MB that may not yet be merged. Copying only `desk.db` can lose the newest records. The next ordinary
   start of the desk will merge it and change all three files, so a later "files changed" result will then be expected. I did not open the database, so what the log holds is NOT CHECKED.
4. **Stock information from 2026 is in D2's report.** Section 7 and the findings list quote a 2026 price of one stock and other 2026 stock statistics. D1 put such figures in a separate file; D2 did not.
   Agents that must stay blind should skip that section.

## 4. Rule 3 disclosure

Through my task text and D2's report I saw the items in D2 section 7: one 2026 price and a split of SNDK, a remark on MSTR in November 2026, and average moves of some stock groups
and leveraged single-stock funds. None is an earnings or PEAD result, and I used none. I did not open D1's price file or the harness copy, and I never parsed `d/daily.json`. I printed
nothing from transcript lines 324 and 333; `calls.py` read the input of the call on line 324 only to print the tool name.

## 5. Run notes and what I did not check

- Today I found no desk process, and only port 4002 (IB Gateway) listening of the ports 8001, 8002, 8003, 5173 and 4002. I did not connect.
- `v_shm.py` ran under the main checkout's Python with `-B`, to use the same SQLite as the original script. One search of the home folder ran into the time limit and I stopped it.
- Contents of `desk.db`, `.env` files, the H0 result and ledger (QQQ returns), and whether the user approved the H0 run.
- Whether the replay behind the proposals saw future data, and the 5-minute bars against a second source.
- The 20-day volatility: I took it from the published table, because the daily file also holds single stocks.
- The Excel file, the 3-day and 5-day results, the pair trades, and the published "excess" of refused groups.
- GitHub. `origin/main` is the local copy only.

## 6. Files

`v_swing.py`, `v_swing2.py`, `v_fee57.py` (D2), `v_shm.py`, `v_blob.py`, `calls.py`, `tx.py` (D1), and `*_out.txt`. The synthetic database is in `W/data/research/agents/V_local/shm/`.
