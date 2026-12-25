# AI trigger v5: progress log

Branch `event-desk/ai-trigger-v5`, started 2026-12-24 from `bdf2021`. Paper only. Newest iteration last.
Each iteration records: hypothesis, change, evidence, decision. QQQ, TQQQ and SQQQ are never used.

## Known before the first iteration
- 52 signal ideas were already tested (`edge_search_2026-12-22.md`). Any new idea counts on top of these.
- Practice account: USD 1,276.57. The minimum commission is about USD 1 an order, so a round trip costs about 0.63% of a 25% position and about 2% of a 7% position (the first practice BUY: 2 TMV, USD 0.90 on USD 89.74).
- First practice session (2026-12-22): 97 AI runs, 1 BUY filled, 163 HOLD decisions.
- The next restart also puts prompt v4.1 live. This is a confound for any before/after comparison.

## Iteration 1: does ML beat simple rules after costs? (rules fixed before running)

**Hypothesis.** A model using daily features can pick, among 7 bull equity funds, a 5-day trade whose return clears the practice account's cost.

**Data.** yfinance adjusted daily bars to 2026-12-23. Features from the 1x index funds SPY, SMH, XLK, XLF, IBB (XBI from 2009), IWM, XLE, plus VIX and the 10-year yield. Outcomes from the real funds UPRO, SOXL, TECL, FAS, LABU, TNA, ERX.
**Timing.** Features up to the close of day t. Entry at the open of t+1, exit at the open of t+6.
**Cost.** 0.63% commission + 0.10% spread = 0.73% a round trip.
**Training.** Labels are 3 x the index fund's return over the same 5 days. Walk-forward, expanding window from 2000, a gap of 6 trading days between the last training label and the test block. Tests cover 2010-01 to 2026-12.
**Features (fixed).** Returns over 1, 5, 20, 63 and 252 days divided by volatility; distance from the 200-day mean; IBS; RSI(2); 20-day volatility; volatility against its 252-day median; VIX; VIX against its 10-day mean; 20-day change of the 10-year yield; breadth (share of the 7 above their 200-day mean); rank by 63-day return.

| Id | Policy |
|---|---|
| M1 | Ridge regression |
| M2 | Gradient-boosted trees (depth 3, 200 rounds, learning rate 0.03, minimum leaf 200) |
| M3 | Deep learning: one GRU (24 units) on 20 days of returns, range and volume ratio, average of 3 seeds |
| R4 | No model: hold UPRO while SPY is above its 200-day mean, checked every 5 days; pay cost only on a switch |

M1 to M3 choose every 5 trading days: buy the fund with the highest forecast if that forecast is above the cost, else stay in cash.

**Controls.** Average of the 7 funds over the same 5 days; UPRO held all the time.

**Pass rule (M1 to M3).** Net mean per trade above zero AND above the average fund on the same dates, with one-sided p below 0.05/56 for the second, positive in 2010-2015, 2016-2020 and 2021-2026. The five possible start days are all reported, to show how much depends on the calendar.
**R4** is market exposure, not a prediction. It is judged on yearly return, drawdown and ratio against UPRO held all the time.
**Use if it passes.** Shadow arm only: there is no untouched holdout left. If it fails, no reshaping of features on the same data.

### Result (simulated, 2010-01 to 2026-12): all three models FAIL
Range over the five possible start days, 514 to 586 trades each, after 0.73% cost:

| Model | Net per trade | Against the average fund | Best t against the average fund (3.1 needed) |
|---|---|---|---|
| M1 ridge | -0.32% to +0.31% | -0.33% to +0.07% | 0.3 |
| M2 trees | -0.40% to +0.16% | -0.18% to +0.09% | 0.3 |
| M3 GRU (deep learning) | -0.16% to +0.91% | -0.39% to +0.44% | 1.7 |

- M1 ranked the funds slightly the wrong way round (correlation -0.028, t -2.5).
- M3 looks good on one start day (+0.91%, t 2.0) and not on the others. That is what chance looks like.
- At double cost only that one case stays above zero.
- **R4 trend rule:** 15.6% a year, ratio 0.58, worst drawdown -58%. UPRO held all the time: 27.2%, 0.74, -75%. The rule cuts drawdown but gives a lower ratio.
- The average fund gained 0.72% gross over 5 days, about one round trip of cost.

**Decision.** No ML or DL model goes into the desk, not even as a shadow arm. Ideas spent: 56. Features will not be reshaped on this data.
**Lesson for the trigger.** At this account size, cost decides the result: fewer trades, not too small, held longer.

**Trust (`backtest-check`): MEDIUM for the failure.** Look-ahead: features end at close t, entry at the next open, training labels end before the test block. Survivorship: only funds alive today. Costs: x2 reported. Fills: official open assumed. Data check: 0 duplicates, 0 bad bars, 1 missing LABU day, no difference above 20 bps from the earlier archive. Scripts: `ai_trigger_v5_code/` (price files are not in the repo; `getd.py` downloads them).

## Iteration 2: who wakes the AI (built 2026-12-24, prompt v5.0)

**What the desk's own records say** (both databases, 2026-12-07 to 12-22):

| Trigger | AI runs | BUY decisions | Rate |
|---|---|---|---|
| KLINE_WATCH (set by the AI itself) | 45 | 9 | 20% |
| MTF_SETUP | 208 | 11 | 5% |
| KLINE_ALERT | 195 | 1 | 0.5% |
| NEWS | 1,431 | 3 | 0.2% |

- **8 of the 9 watch BUYs came from watches set during a NEWS run.** The news runs worked as a market scan. Cutting them without a replacement would have removed the best trigger.
- KLINE_WATCH was missing from the queue order, so it waited behind all news.

**Hypothesis.** One review an hour can replace the scan, with far fewer AI runs and the same watches.

**Changes**
1. Trigger: weak triggers wait for an hourly review; strong ones go at once; watches come second in the queue, after exits.
2. Context: the review gets the held-back items without duplicates, held funds first, and the cost limit.
3. Functions: `trigger_gate.py`, the review scan, a BUY commission limit (1.0% round trip), and a fair no-AI comparison.

**Evidence (replay of the archived run, `gate_replay.py`).** 1,874 runs on 12 days = 156 a day. With the gate: 30 a day at once, plus at most 6 reviews (77% fewer).
- Of 22 BUY decisions, 2 would have been held back directly (1 media news, 1 counter-trend setup).
- 9 more came from watches, and **all 9 watches were set during runs the gate now holds back** (8 media news, 1 counter-trend). They depend on the hourly review setting equally good watches.
- So only 11 of the 22 BUYs do not depend on the review.
- **There is no profit figure for this iteration.** It has only saved AI runs on paper. A past-data test cannot settle it, because replays are not allowed to set watches.

**Commission limit: built, not active.** A BUY can be refused when buy plus sell commission is above a set % of the position. The key `max_round_trip_commission_pct` is commented out in `desk.toml`. At 1.0% it would refuse about 19 of the 24 BUY decisions so far, which conflicts with the user's x5 sizing, so the user decides. The 1.0 comes from only 22 trades (0.97% average gain to the same close, before costs).

**Found while testing**
- `BREAK_HIGH` watches need a `target_price`; the new prompt did not say so. Fixed.
- Candle alerts from Friday evening would have been dropped before Monday's review. Fixed: only headlines age out.
- An error in the commission check could have stopped a SELL in the same run. Fixed: it refuses that BUY only.
- Not fixed, separate work: the text "OAuth session expired and could not be refreshed" is treated as a short glitch, not a login failure (`llm_health._CLI_AUTH_RE`), so the desk keeps retrying the Claude CLI.

**To judge it live**
- Watches set per review, and BUYs per watch.
- `python -m event_desk.shadow --since <restart date>`: AI minus RULE, net. 60 entry days are needed for a verdict.
- Confound: the restart puts prompt v4.1 (costs shown to the AI) and v5.0 live together, so their effects cannot be separated.

**Not tested: the real AI.** Three past reviews were sent to the AI on scratch databases and all failed on the expired Claude login. The path was tested with a scripted AI instead: 22 funds in, one watch and two decisions out.
**Restart: done 2026-12-24 06:31 UTC**, see the section below. The first attempt that day waited for the Claude CLI and IB Gateway logins.
**Tests (commit `531e7ae`).** All 94 desk test files pass, run file by file with `DESK_DIFF_BASELINE=676971a` (the branch point); `ruff check event_desk` is clean. This includes both tests that compare SELL outcomes with the branch point. Against `main`, `test_phase4_buy_freshness` fails with and without this change, because `main` does not have the practice-account commits.
**Safety review (`trading-safety-review`).** No blocker. SELL outcomes are unchanged in the comparison tests. The only new check on orders can only refuse a BUY, and it is off. Safe for paper: yes. Safe for live: not assessed (the desk has no live path).

### Live on paper since 2026-12-24 06:31:10 UTC (prompt `desk-agent-v5.0`, code `531e7ae`, commission limit off)

Use this for the comparison: `python -m event_desk.shadow --since 2026-12-24`.

**First minutes, market closed**
- Paper account (`DU...`, port 4002) connected; reconciliation OK; no ERROR lines in the worker log.
- The gate held back 12 weak triggers (11 candle alerts, 1 media news). The exit review and the items on the held fund went to the AI at once.
- First runs with the real AI on v5.0: 1 exit review (Opus) and 2 news runs (Haiku), all status OK.
- **TMV exit.** The desk was off from 2026-12-22 18:59 UTC, so the planned exit day (12-22) was missed. The review said SELL (TIME_STOP, about -1% before the sale). A market-on-open order for 2 TMV is with the broker for the 14:30 UTC open, not filled yet.
- The outage backfill estimates an exit at 44.80 on 12-22. That is a simulation for display only and sends no order.

**Not seen yet:** an hourly review with the real AI. The first is due 2026-12-24 15:00 UTC (10:00 New York). It is a half day (close 18:00 UTC), so the reviews planned after the close should not run.

**This is a smoke check, not profit evidence.** The TMV sale closes a trade opened under the old prompt, so it does not count for v5.

## Iteration 3: does the hourly review set watches as good as the old news runs did? (rules fixed 2026-12-24 before any result)

**Why.** All 9 past watch BUYs came from runs the gate now holds back. If the review does not replace them, v5 loses the desk's best trigger.

**Hypothesis.** The hourly review sets enough watches, and they are no worse than the old ones.

**Test.** `reports/ai_trigger_v5_code/review_replay.py` replays the hourly reviews of 2026-12-10, 11, 15, 16, 17 and 18 (the days the old desk set watches) with the real AI on scratch copies: old watches and runs removed, flat account, no broker. `watch_score.py` scores old and new watches with the same rules on stored 5m bars.

**Pass mark**
- Enough: at least 1 triggered watch a day on average.
- Not worse: the mean excess return to the next day's close (against the average fund over the same minutes) is not below the old watches' by more than one standard error (clustered by day).

**What it cannot show.** Six days cannot prove a profit, and this scores watches, not the BUYs the AI would make after them. A pass means "no sign of damage", no more. If it fails, one prompt change may be tried on these days, and it then counts as fitted to them.

**Result (v5.1, 31 reviews, 0 errors): FAIL on "enough".** 3 watches set, 2 triggered in 6 days (0.3 a day; the mark is 1). Too few to compare quality. The old desk set 77 on the same days, 42 triggered, mean excess to the next close +1.40% (standard error 1.86).
- The reviews bought directly 7 times instead (not part of the pass mark). Mean to the close +1.98%, to the next close +0.37%, before costs. All 7 are inverse funds on 3 sell-off days, in effect one bet, so this is not evidence of a profit.
- Cause: the AI often answers HOLD "for lack of confirmation" without setting the watch that would catch it.

**Side finding, fixed in v5.1 (`9eb8567`).** Every `claude -p` call also loaded the user's own Claude setup: CLAUDE.md, plugin hook text (about 5,400 tokens) and `advisorModel`, which sometimes added a second model and made a run 3 to 10 times slower. `--setting-sources ""` keeps it out. All desk results so far were made with that text in the prompt; its effect on decisions was not measured.

**Dropped after a check.** Reclassifying the expired-login error (it would keep Claude off for up to an hour after a new login); skipping triggers on a fund that is already being sold (47 of 1,874 runs, 2.5%).

### Iteration 3b: the one allowed prompt change (written before running; fitted to these six days)

**Change.** Tell the AI what a watch is: it buys nothing, and when it fires the AI decides again with fresh data. If a fund is a HOLD only because the entry confirmation is missing, it must set the watch.
**Mark.** The same: at least 1 triggered watch a day, and quality not more than one standard error below the old watches.
**If it fails:** go back to v5.1 text, and let some media news through at once again instead.

**Result (prompt v5.2): PASS, adopted for the live paper desk.** Each version was replayed twice, because AI answers vary. 31 reviews per run, 0 errors in 124 reviews.

| Run | Watches set | Triggered (a day) | Mean excess to next close (standard error) | Direct BUYs |
|---|---|---|---|---|
| Old desk, same days | 77 | 42 (7.0) | +1.40% (1.86) | not compared |
| v5.1, run 1 | 3 | 2 (0.3) | too few | 7 |
| v5.1, run 2 | 3 | 2 (0.3) | too few | 4 |
| v5.2, run 1 | 14 | 8 (1.3) | +1.40% (1.62) | 3 |
| v5.2, run 2 | 17 | 12 (2.0) | +0.07% (1.89) | 7 |

- The prompt change does what it was meant to do in both runs. The review still triggers far fewer watches than the old desk did (1 to 2 a day against 7).
- **This is not a profit result.** All the averages are within one standard error of zero, before costs of at least 0.63% to 1% a round trip. v5.2 was also chosen on these same six days.
- Direct BUYs average +1.3% to +2.6% to the close, but every one is an inverse fund on 2 or 3 sell-off days.
- Limits of the replay: flat account at every review, and what the AI would do after a watch fires was not replayed.

### Restarted on prompt v5.2, 2026-12-24 08:53 UTC (code `749ecd0`)

- All 94 desk test files pass; `ruff check event_desk` is clean. Order, risk, sizing and store code is identical to the first v5 restart (06:31 UTC).
- v5.0 was live for 2 hours 20 minutes with the market closed, so every market session since the restart runs on v5.2. The start date for the comparison stays 2026-12-24.
- Stop tuning on the six replay days: more changes would only fit them better. The next evidence has to come from live paper sessions: watches per review, BUYs per watch, and AI minus RULE.

## Iteration 4: v5.2 on days it was not chosen on, and what the AI does after a watch fires (rules fixed 2026-12-24 11:15 UTC, before any result)

**Why.** v5.2 was picked on six days, so its watch count there may flatter it. The replays also stopped at the watch: nobody has tested whether a fired watch becomes a BUY. If it never does, the hourly review earns nothing.

**Part A: unused days.** Reviews of 2026-12-08, 09, 14 (archive) and 12-22 (live database copy), only the hours in which the desk was receiving news. One run.
- Mark: at least 0.19 triggered watches per review (the same rate as 1 a day on the first six days).
- Quality is reported, not marked: 4 days are too few.

**Part B: after the watch.** Every watch that fired in part A and in both v5.2 runs of iteration 3b is sent to the AI as the live desk would send it, at the minute it fired (`watch_replay.py`).
- Main number: BUYs per fired watch. The old desk had 9 of 45 (20%).
- Also reported: return of the BUYs against the fired watches the AI refused, to the close and to the next close, and net of commission. Exploratory, because most of these days were used before.

**Whatever the result, the prompt does not change today.** A failure is recorded as a lead for new live days. There is no untouched data left after this.

**Result A: PASS.** 16 reviews, 10 watches, 8 triggered = 0.50 per review (mark 0.19). Return after the trigger: to the close +0.11% (standard error 0.62), to the next close +3.92% (1.66), all before costs and without a stop. Do not lean on the second number: it is 4 days, and most of it is two sell-offs held overnight in inverse funds.

**Result B: the chain works.** 28 fired watches, 9 BUYs (32%; old desk 20%), but uneven: 5 of 8, 1 of 12 and 3 of 8 in the three runs.
- The 9 BUYs averaged +0.34% to the close and the 19 refused watches +0.47%. The AI's choice among fired watches added nothing that can be seen.
- Cost is the most common reason for a refusal.
- **All 9 BUYs were cut by the second AI check (the risk reviewer), 7 of them by half**, after the first AI had judged the cost at the larger size. This led to iteration 5.

## Iteration 5: the risk reviewer cuts every trade (rules fixed 2026-12-24 11:45 UTC, before any result)

**What the records show (both databases, no returns used).** 31 BUY proposals: 0 approved, 24 cut, 7 vetoed. The usual cut is exactly half.
- On the practice account the sizes are multiplied by 5 (user decision) before the review. The reviewer is not told. It calls the difference an error ("Use 2%, as rationale states") and both surviving BUYs were cut exactly back to the size before the x5: TMV 25% to 10%, SOXS 10% to 2%.
- The fee is at least USD 1 an order, so a cut makes the trade dearer: 0.63% a round trip at 25% of the account, 1.57% at 10%, 7.8% at 2%. TMV paid about 2%.

**Hypothesis.** The cuts come from missing facts. A reviewer that knows about the x5 and the commission cuts less often and vetoes the trades that are not worth taking.

**Change (review text `v2`).** Each proposal also shows the agent's own size and the loss at the stop as % of the account. A `sizing` block gives the multiplier as the owner's decision and the commission at each real size. The reviewer keeps every power it has. No cap, stop, order rule or fail-closed rule changes.

**Test (`reviewer_replay.py`).** The 31 recorded proposals and the 9 of iteration 4, at practice sizes, reviewed by the real AI with the old and the new text on the same context. Plus 4 bad proposals that must not be approved.

**Marks, all needed**
1. Median round-trip commission of the BUYs that survive is at most 1.0%.
2. The reviewer still cuts or vetoes at least 1 proposal in 4.
3. None of the 4 bad proposals is approved.

One text, no second try. If it fails, the reviewer stays as it is and the user decides.

**Result: FAIL on mark 1, so the new text is NOT live.** 38 of the 40 proposals could be rebuilt (SBIT and IBIT dropped).

| | Approved | Cut | Vetoed | Median commission of the survivors | Bad trades approved |
|---|---|---|---|---|---|
| Old text | 0 | 30 | 8 | 1.57% | 0 of 4 |
| New text (`v2`) | 2 | 16 | 20 | **1.08%** (mark 1.0%) | 0 of 4 |

- The new text does what it was meant to: fewer trades, larger ones, and more plain refusals. It trades 18 of 38 proposals instead of 30.
- It still cuts most sizes to the desk's own volatility limit (`suggested_max_pct`, about 10 to 19% for these funds). With USD 1,277 and a USD 1 minimum fee that means about 1.05 to 1.6% a round trip. **The x5 sizing cannot reach 25% on most funds without breaking that limit.**
- So the mark of 1.0% was close to out of reach for this account. That is a reason to ask the user, not to move the mark.
- Saved on branch `event-desk/reviewer-facts` (`34749e5`), not merged.

**The levers left, all the user's decision**
1. Use the new reviewer text anyway.
2. The fee plan. The desk's own fills match IBKR's fixed plan: USD 1 minimum an order, at most 1% of the trade (0.90 on 89.74). The tiered plan is believed to have a USD 0.35 minimum plus small exchange fees, which would cut the cost of a USD 180 position from about 1.1% to about 0.4 to 0.5% a round trip. **Not confirmed:** IBKR's fee page could not be read automatically. Check it in the client portal.
3. A larger practice account.

**Small error found, not fixed.** The cost table shown to the AI ignores the 1% ceiling, so at size 1 it says 3.13% where the real cost is about 2.0%. Sizes 2 and up are right.

**Checked for tonight's half day.** No new BUYs from 17:30 UTC and the pre-close exit check uses the real 18:00 UTC close (`calendar.new_position_cutoff`, `exits._eod_window`, run for 2026-12-24).

**Live scorecard.** `python reports/ai_trigger_v5_code/live_score.py` follows each day from review to watch, BUY, reviewer, order and fee. Read-only.

## Idea 57: does holding longer pay for the cost? (simulated, daily bars 2010-01 to 2026-11, 7 bull funds)

Rules, script and full tables: `ai_trigger_v5_code/holding_time/`. Every fund-day is an entry at the open, so this measures no skill. Main numbers recomputed separately with a second short script: same results.

Index above its 200-day mean, cost 1.10% a round trip:

| Sold at | Gross | Net | t | 5th percentile, before cost |
|---|---|---|---|---|
| Same close | -0.02% | -1.12% | -31.6 | -5% |
| Close of t+4 | +0.50% | -0.60% | -3.2 | -13% |
| Close of t+9 | +1.12% | +0.02% | 0.0 | -17% |
| Close of t+19 | +2.36% | +1.26% | 1.6 | -24% |

- **A same-day trade starts 1.1% behind and gets nothing from the market.** The entry has to supply all of it.
- Break-even needs about 6, 9 or 17 more trading days at 0.75%, 1.10% or 2.00% cost.
- No holding time is solid (preset bar: t of 2 in each period and 3.33 pooled). The gain at t+19 is market exposure, with a much larger tail. Stops cut the tail and the gain together.
- Inverse funds were not studied (no files).

**Decision: no change to the holding plan.** What it does support: lower the cost per trade, or trade only when the expected move is clearly above it.

### Restarted with `risk-review-v2`, 2026-12-24 12:05:52 UTC (code `ae20d2d`, user decision)

- The user chose to put the new reviewer text live although it missed the 1.0% mark (1.08%).
- **Safety review (`trading-safety-review`).** One finding, fixed before the merge (`62f9a11`): the new cost figures were worked out outside the error handling of every AI run, so an odd account value could have failed a run that also held a SELL. No cap, stop, order rule or fail-closed rule changed; the reviewer can still only lower or refuse a BUY. Expected effect: larger paper BUYs, up to the existing limits. Safe for paper: yes. Safe for live: not assessed.
- All 94 desk test files pass on the merged code; `ruff check event_desk` is clean.
- After the restart: paper account `DU...` on port 4002 connected, reconciliation OK without mismatches, no ERROR lines, TMV sale still PRE_SUBMITTED, 3 rechecks still deferred to 14:31 UTC.
- No market session ran between the v5.2 restart and this one, so the comparison still starts on 2026-12-24, with v5.2 and `risk-review-v2` together. Their effects cannot be separated.

## First live session with v5.2 and `risk-review-v2`, 2026-12-24 (half day)

- **TMV sale:** 2 at 44.95, 14:30:07 UTC, one order, position 0, exit incident closed, reconciliation OK. Trade result: +0.16 on price, -1.80 commission, **-1.64 USD**. This BUY was made before v5.2.
- The 4 rechecks deferred to 14:31 UTC ran (all HOLD).
- **First live review, 15:00 UTC:** OK in 28 s, 27 items held back for it, no BUY (UPRO overextended on 5m), 1 watch set (UPRO 5m `RECLAIM_VWAP`).

## Iteration 6: two faults found in the first live hour (code `b961730`, not live when written)

**1. Setups fired on yesterday's bars.** Just after the open the newest 5m bar is still the previous session's 20:55 UTC bar. The scan took it for a new setup: 6 of the 7 MTF events of this session's first 20 minutes, and 32 on 6 days in both databases (12-10, 15, 17, 18, 22, 24). They used 28 AI runs, all HOLD, so the cost was AI calls. It also started the 60-minute cooldown of that fund and setup, which can hold back a real one. Now a setup counts only when its 5m bar is from today's session.

**2. The commission shown to the AI and the reviewer ignored IBKR's 1% cap** (this corrects "Sizes 2 and up are right" above, which was true for the AI's table, not for the reviewer's). The reviewer saw 15.66, 7.83 and 3.13% at 1, 2 and 5% of the account; the real cost is about 2%. The TMV orders paid 1.007% and 1.002%. In iteration 5 only 1 of 20 vetoes named the commission, and that figure (1.6% at 10%) was right, so there is no sign that it changed a verdict. Not tested again with the AI. (Corrected below: the trading AI did quote the overstated figure.)

Not changed: `cost_refusal` (off) and the P&L fee estimates still leave the cap out. Both overstate the fee of an order below USD 100.

**Checks:** new tests failed before the change and pass after; all 94 desk test files pass; `ruff` clean. No cap, stop, order or sizing rule changed. No profit claim: this removes wasted calls and a wrong figure.

**Seen, not changed:** a watch can fire on a bar that was already complete when the watch was set (for example TECL 2026-12-18, set 15:42, fired 15:44 UTC). Bars arrive about 15 minutes late, so this is not clearly wrong. Look at it when there are more live watches.

## Iteration 6, continued (2026-12-24, 16:50 UTC)

**Correction on the fee error.** The trading AI also saw figures without the 1% cap, and it quoted 3.14% (really 2.00%) in 5 of the 7 runs from 15:00 to 16:49 UTC: both reviews, ERX, UPRO, TECL. All were HOLD, and each named other reasons too (spread of 95 bps, weak volume, bear divergence, early close). Whether 2.00% would have changed one is unknown; not replayed.

**A watch could fire on yesterday's bar too.** 45 fired watches in both databases: 1 real case (SOXL 2026-12-10, set before the open, fired 14:30 UTC on the 20:55 UTC bar of the day before). 5 others fired on a bar that had ended just before the watch was set; with bars arriving about 15 minutes late these were probably new to the AI, so they stay as they are (this answers "Seen, not changed" above). Now a 5m or 1h watch waits for a bar of today. Held funds, and unknown holdings, are exempt, so no warning on a position is delayed.

**What the price did after a signal** (`ai_trigger_v5_code/after_signal.py`, read-only, descriptive, no rule tested). First signal per fund and day, entry at the first 5m bar after it, 10 days (2026-12-08 to 12-22), before cost:

| Signal | Cases | Mean to the close | Median | Close above +0.63% | Close above +2% |
|---|---|---|---|---|---|
| Automatic setup | 122 | -0.31% | -0.01% | 46 | 17 |
| Watch set by the AI | 17 | +0.52% | +0.62% | 8 | 5 |

0.63% is the round-trip fee at the 25% limit of this account, about 2% that of a small position. Buying every setup would have lost before cost, so the HOLDs on setups were right on average. 17 watches on 10 days say nothing solid, and funds move together, so the real number of cases is smaller. No change to the desk.

**Checks (watch rule):** the new test failed before the change and passes after; all 94 desk test files pass (first run was void: wrong path, nothing collected; the second is the one that counts); `ruff check event_desk` clean. Only the timing of AI calls changes: no order, size, stop or limit rule.

## Iteration 7: the AI reads the fee table by days instead of by size (rules written before the test)

**Fault.** The table is keyed by the size the AI may answer (1, 2, 3, 5). In 9 of the 12 places where it quoted the size-1 fee since v5.0 it called it the fee "at 1 day" ("3.14% at holding_days=1"). The fee does not depend on the holding time: the same trade at size 5 pays 0.63%. So the AI weighed moves against up to five times the real cost. This is a bigger error than the missing 1% cap, which changed the size-1 figure only.

**Change (prompt v5.3).** Keys now read `size_pct=1` and so on, and the prompt says: read it at the size you would answer; it is the same for any holding_days. No size, cap, stop or order rule changes.

**Test.** The real AI answers the live runs of 2026-12-24, 15:00 to 17:05 UTC again, 2 times with v5.2 and 2 times with v5.3 (`ai_trigger_v5_code/fee_replay.py`). v5.3 goes live only if all three hold:

1. every run completes;
2. at most 1 in 10 of its fee quotes ties the fee to the holding time;
3. at most a quarter of its answers to automatic setups are BUY, because those setups lost 0.31% on average before cost.

If not, v5.2 stays and the other fixes go live without it. The runs are the ones that showed the fault, so this tests the reading, not profit.

**Result (17:05 UTC): v5.3 passes all three.** 8 runs, 2 repeats per text (`fee_replay_results/`):

| | v5.2 | v5.3 |
|---|---|---|
| Runs completed | 15 of 16 (1 invalid JSON) | 16 of 16 |
| Runs that tie the fee to the holding time | 3 of 16 | 0 of 16 |
| BUY answers | 0 | 0 |

- The answers did not change: all HOLD with both texts. So the misreading did not cost a trade in these 8 runs. The AI now names 0.63% at size 5 and still finds the move before the early close too small, or the setup broken.
- The v5.2 arm here showed the fault less often than the live runs did. 16 runs per text is a small test, on the runs that showed the fault, on one half day.
- What it is worth: a right figure in front of the AI on full days with larger moves. No profit claim.

**Checks and safety review (`trading-safety-review`):** all 94 desk test files pass, `ruff check event_desk` clean. The relabelled table is only shown to the AI; no code reads its keys back (`cost_refusal` works the fee out itself and is off). No size, cap, stop, order or fail-closed rule changes. Possible effect: more paper BUYs on full days, within the existing limits. No findings. Safe for paper: yes. Safe for live: not assessed.

## First session closed, desk restarted on v5.3 (2026-12-24, half day)

`live_score.py` for the whole day (v5.0 to v5.2): 27 AI runs, 1 not OK (the correct `STALE_DATA` refusal of ERX). 41 items held back for the review. 3 reviews, 3 watches set, 2 fired (0.67 per review; replays 0.26 to 0.50). **No BUY proposed.** One order: the TMV sale, fee 1.00%. Account 1,274.93 USD, no position, no open order at the close. One half day says nothing about profit.

**Restart:** `event-desk/ai-trigger-v5` and `main` were fast-forwarded to `20d4ec2` (user request) after the 18:00 UTC close. Worker and API stopped 18:01:57 UTC, restarted 18:03:40 UTC. Paper account `DU...` on port 4002 connected, reconciliation OK without mismatches, API 200, no ERROR lines, prompt v5.3, lease generation 5.

The next session is Monday 2026-12-28, the first with all four fixes. v5.3 starts there; 2026-12-24 belongs to v5.2.

**Looked at, not changed:**

- Invalid JSON from the AI: 2 of about 2,000 live runs.
- AI calls on signals after the cutoff for new positions, when no BUY is possible: 3 in 11 trading days.

## Iteration 8: the desk is switched off before the close (2026-12-24, 19:15 UTC)

**Question.** What can still change without spending another idea on the price history? Looked at operation and cost, not at signals.

**Finding 1: running time.** `ai_trigger_v5_code/coverage.py` (read-only, minutes with a connected account snapshot, 2026-12-07 to 12-24):

- Connected for 47% of US market hours. On 2 of the 13 full trading days it was not connected at all.
- The same-day exit window (30 to 2 minutes before the close, 04:30 to 04:58 Taipei) was fully covered on 1 of 13 full days and partly on 1 more. The half day of 12-24 was covered.
- On 5 nights it still held funds when it stopped, so these stayed overnight. The default plan of the playbooks is to leave on the same day.
- Windows' own records agree: the PC is usually shut down by hand between 01:30 and 04:45 Taipei.
- The 14:00 and 15:00 New York reviews (03:00 and 04:00 Taipei) are lost on most days too.

**Change.** `shutdown_after_close.bat` / `.ps1`: started before going to bed, it shuts the PC down 15 minutes after the US close, using the desk's calendar. It is optional and changes nothing in the desk. Dry runs are right for a normal day, before the open, after the close, a holiday, a half day, summer time and a bad date. The real shutdown command was not run.

**Finding 2: the fee plan is known.** Reported commissions in `order_fills`: 1.000 USD plus small exchange fees for 7 to 116 shares, 1.86 USD for 357 shares, and 1.0% on the two 90 USD orders. This is IBKR's fixed plan (0.005 USD a share, minimum 1 USD, at most 1%), as the desk assumes. The tiered plan has a minimum of 0.35 USD, so a round trip on the largest position here (about 318 USD) would cost about 0.24% and not 0.63%. Whether the paper account follows a change of plan is unknown.

**Finding 3: rechecks at the open.** `REVALIDATE_RTH` led to 0 BUYs in 44 runs, and to 5 SELLs of held funds. Not changed: v5 already holds back most of the off-hours news that caused them.

**Not repeated:** longer holding (idea 57) and all price signals. No new idea was spent.

**How late signals are** (raised by the desk screen session, measured read-only): a watch on 5-minute bars fires about 12 minutes after its bar closed (41 cases, 8 days, p10 11, p90 15). IBKR delivers the bars late and they are stored as "not delayed". The price moved +0.19% on average in that time (standard error 0.16, funds move together), so no cost of the delay is shown. Not changed. Alpaca's free feed has fresher bars but covers a small part of the volume, which VWAP and volume rules need.

## Desk screen live (2026-12-25, 02:43 UTC, user request)

Merged `claude/desk-screen-triggers-a2899d` (`4613d46`) into `event-desk/ai-trigger-v5` (`2b606e7`): current-triggers card, status strip on every tab, auto-refresh that recovers after an outage, read-only `/api/desk/status` and `/api/desk/triggers`. On the merged tree: 95 desk test files clean (3,556+ tests), 188 page tests, `ruff` clean, page builds. Checked in the browser on a copy of the database, with an API outage and at phone width.

Only the API was restarted. The worker (pid 16648, started 2026-12-24 18:03 UTC) kept running on prompt v5.3; no trading rule changed. All six status checks were clear after the restart. Not yet seen in a real market session.

**Found on the live page and fixed:** two requests failed with 502 when the page opened. Python's built-in server queues only 5 new connections; with 40 at once, 7 of 200 were refused on the live API. The queue is now 128 (`api._DeskHTTPServer`): 6 of 600 refused before, 0 of 600 after, on a spare port. The page recovered by itself, so this only caused false alarms. 19 test files that use the API pass; the full suite was run just before this change, not again after it.
