# Z_critic: what is still missing before a PEAD rule can be preregistered

Written 2026-12-28. Research only. W = `C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead`; paths like `A3_prices:90` mean `W/research/agents/A3_prices/REPORT.md`, line 90.
CONFIRMED = I ran the code or read the line quoted. "Report X says it was not checked" counts as CONFIRMED only for that statement.
UNCONFIRMED = my reasoning, or nobody has measured it. No earnings-rule performance was computed.

## 1. Answer

1. **With the files on disk now, a credible test is not possible.** The prices are the problem, not the events. The only daily stock files are Yahoo files of S&P 500 survivors. The project's own plan already refused this test for that reason (`W/research/RESEARCH_PLAN.md:49`), and `NEXT_ACTIONS.md:5` says it needs paid data and the user's approval. Nothing found in phase 1 removes that objection.
2. **With better prices it becomes possible to run, but it will probably not be able to confirm an edge.** I measured the noise with fake events (section 4). An "all signals, top 10%" test on the S&P 500 finds a true net edge 80% of the time only if the edge is about **0.6% per trade** (all 16 years together), 0.8% (2005-14) or 0.75-0.94% (2015-20). The agents' plausible **gross** effect is 0.2-0.6% per trade, and one round trip costs about the same (0.2-0.6%).
3. **So the useful question is not "is there an edge?" but "can we rule out an edge big enough to matter?"** That question can be answered, if the smallest edge worth having is written down before the test.
4. **Three answers must come from the user before any more engineering:** which price data, how much capital in total, and how small an edge is still worth trading. If the smallest useful edge is below about 0.4% net per trade, the honest record is "cannot be tested with this data".

## 2. Facts still open or contradictory

| # | Question | What the reports say | State |
|---|---|---|---|
| 1 | **Which price source?** | Sharadar (USD 39): nobody has seen its prices (`A3_prices:223`, `V_data:168`). Free 1-minute set: no licence, source terms forbid redistribution (`A3_prices:38`), no split table and no split rule built (`A3_prices:90`), small and dead companies never checked (`A3_prices:253`) | OPEN, user decision plus a check |
| 2 | **How much capital?** | The task says USD 1,280 a position. C3 wants 10 positions, USD 12,800 (`C3_implement:131`). The plan also describes an account that holds only HK$10,000 in total (`RESEARCH_PLAN.md:79`), which is one position | CONTRADICTORY, user decision |
| 3 | **Which stocks?** | C3: S&P 500 plus S&P 400 (`C3_implement:132`). A3: no free S&P 400 list before 2010-12-31 (`A3_prices:194`), and no index list is needed if a dollar-volume filter is used. Such a filter needs unadjusted, market-wide prices, so it depends on question 1 | CONTRADICTORY |
| 4 | **When did the news come out, and which window measures it?** | C3 starts the window at `reportDate` (`C3_implement:127`). A1 says never use that field to time a trade (`A1_edgar:40`) and proposes three sessions around `filingDate` with entry one session later than C3 for filings before the open (`A1_edgar:273`). The two rules buy on different days | CONTRADICTORY |
| 5 | **Which filing is "the" announcement?** | "First per quarter" is not defined. I find 10.2% of company-quarters with two or more Item 2.02 filings; 8-11.5% of the first ones are followed by another within 45 days (`z1_events.py`). A preview is then picked and the real report falls inside the holding period | OPEN |
| 6 | **How to join a filing to a price?** | V_data: ticker of the day (`V_data:23`). V_engine: company number plus dates, because today's ticker is wrong for XOM, MRK and others (`V_engine:94-98`). These fix different faults. Nobody ran both and compared | OPEN |
| 7 | **What is the fill?** | Cost at the open depends on the order type: about 0.5-2.3 bps per side in the auction (extrapolated) against 10.6 in the first five minutes (large stocks, 2016) (`V_costs:13`, `:91`). Whether the files' "open" is the auction price is unchecked (`V_costs:164`). Spread for mid and small stocks at the open, and for any stock after earnings: no source (`V_costs:163`). Fractional shares with opening orders: unconfirmed for Hong Kong (`V_engine:109`) | OPEN |
| 8 | **Does the benchmark remove survivor bias?** | B3 says subtracting the equal-weight basket removes it (`B3_stats:144`). B2 says it removes the average bias only, not the bias of a rule, and the direction is unknown (`B2_universe:213`). B2 is right: see section 3, point 1 | CONTRADICTORY |
| 9 | **Which simulator?** | The old engine has blocking faults for single stocks. B1's replacement fails three edge cases (`V_engine:107`). `research/experiments/pead/` is empty | OPEN |
| 10 | **Is 2005-2020 fresh data?** | No. S01, a price stand-in for PEAD, was already tried on it with 8 settings. And C3 chose the signal and the 20-day hold from papers that cover the same years up to 2019 (`C3_implement:24`, `:139`). A pass on 2005-2020 is a replication, not new evidence | CONFIRMED, not written down anywhere |
| 11 | **Where would holdout prices come from?** | The 1-minute set ends in 2026-03 (`A3_prices:14`). Sharadar data must be deleted within 30 days after a one-month plan (`A3_prices:23`). Yahoo misses companies that died after 2020. No report plans the holdout source | OPEN |
| 12 | **Which surprise is the one main signal?** | C3 recommends the price reaction (`C3_implement:127`). A1 lists EPS from press releases as a third choice (`A1_edgar` section 9, definition C). An uncommitted file `W/research/datasets/sec_press.py` that fetches press releases appeared while I worked, so an EPS signal seems to be under way. In the papers read, the change in EPS is the weaker signal in liquid stocks: in the cheapest-to-trade third it nets 0.10% a month against 0.62% for the price reaction (long minus short, 1973-2012; `V_literature` section 4.6). In a public copy, EPS could not be read from 31-63% of releases (`A1_edgar` section 9), and nobody checked whether the unreadable ones are random. Better EPS does not repair the prices | OPEN, must be ONE signal, chosen before any result |
| 13 | **Does the account hold US dollars?** | Never checked (`V_costs:165`). A margin account with Hong Kong dollars only borrows US dollars at 5.64% a year (`V_costs:60`), about 0.4% over a 20-session hold (my arithmetic). Converting by hand for each trade costs 0.31% (`K_costs` section 1). Either one is as large as the effect | OPEN, user can answer |

Closed by the checkers and safe to rely on: the clock in the present SEC file (nine companies to fix), completeness of the ZipLime event list, the fee schedule, and the Newey-West code.

### Prior looks and exposures (from the verdicts only, no figures repeated)
No report has one list. The lead needs one, because the lead has now read all of it.
- **About PEAD itself and including years after 2020:** the factor result in C2-11; the "one post-2020 result" C2 logged (C2-16); a blog headline A1 saw (period unknown); an announcement-window figure A1 saw (2016-2026).
- **Single stocks after 2020, not PEAD:** round 4 trade averages (73 stored cells, reprinted in part by B1); price levels seen by K and V_costs; one headline seen by C3; items in D2's caveats; group figures seen by B3; split factors in Yahoo files; three EPS figures seen by A2.
- **On disk, unopened:** two copies of a 2022 thesis (`V_literature:174`).

The first group matters most: the direction of PEAD after 2020 is no longer blind.

## 3. Why a test on the free data would be invalid, and which way each fault pushes

"Flatters" = makes the long-only rule look better than it was. "Artifact" = only the back-test has it, so it invalidates the test. "Real" = the live account would suffer it too, so it belongs in the test.

| # | Fault | Direction | Kind | Size |
|---|---|---|---|---|
| 1 | **Missing companies (Yahoo S&P 500).** Of S&P 500 events left after dropping late and repeat filings, the right company's file exists for 52% (2005), 63% (2010), 73% (2015), 88% (2020) (`z2_sp500.py`) | **Flatters** absolute returns and any comparison with SPY. **Unknown** against the same survivors' basket | Artifact | About 2.6 points a year in 2000-14 and 0.9 in 2015-20 on the average stock (`B2_universe:206`), so roughly 0.2% and 0.07% per 20-day trade (my arithmetic). That is as large as the effect sought |
| 1b | The gap is **not neutral to the signal.** Missing companies had fewer positive EPS surprises: the gap is 4.5 points in 2010-14 (95% range 0.7 to 8.3) and 5.4 in 2015-20 (2.1 to 8.7). For the top 10%, which is what a rule would buy, the gap is 1.1 points in 2010-14 (-1.5 to 3.6, so not shown) and 3.0 in 2015-20 (0.9 to 5.1) | Shows that a rule is hit differently from its basket; the sign for returns is not measured | Artifact | CONFIRMED on EPS only. The `sue` column was never checked against the SEC (`V_data:170`) |
| 2 | **Two opposite omissions inside point 1.** Missing takeovers lose a buyer's premium (hurts). Missing decliners lose large falls (flatters) | Partly cancel | Artifact | Rough: 279 takeovers and 198 size exits in 21 years of 500 names give about 0.05% per trade each way. UNCONFIRMED arithmetic with an assumed 25% premium |
| 3 | **Unrepaired splits (free 1-minute set).** A missed 2-for-1 split in the holding period looks like -50%. A missed reverse split looks like a gain of several hundred percent, in the signal or in the trade | Forward: **hurts**. Reverse: false winners in the signal (dilutes) or false profits in the trade (**flatters**) | Artifact | Files of S&P symbols: 0.33% of 20-day holds contain a forward split in 2005-14 and 0.16% in 2015-20, worth -0.16% and -0.08% on the average trade (`z3_splits.py`). Reverse splits are few (23 and 15), and the largest ones belong to small companies that reused a symbol (`z3b.out`: 250-for-1, 51-for-1). Without the two largest in each period they are worth about +0.2%, with them +0.35% and +0.92%. Each is close to the size of the effect. Small companies are probably worse (UNCONFIRMED) |
| 4 | **Bad prints.** Closes off by over 5% on 1% of stock-days in September 2008; false opens on 0.2% (`V_data:111`). A top-10% sort collects such errors | Signal errors dilute (**hurts**). Entry errors go both ways. A filter that uses later prices would **flatter** | Artifact | Concentrated in 2008-09 |
| 5 | **Stale opens in Yahoo before about 2006-08.** On the day PEAD would buy, the open equals the previous close on 11-14% of cases in 2001-05 (`V_engine:100`) | Probably **flatters**: winners tend to rise overnight, and a stale open gives that rise away for free. UNCONFIRMED | Artifact | 2005-07 |
| 6 | **Late filing time.** 35% of filings in 2005 were accepted during market hours, 22% in 2010, 7% in 2020 (`z1_events.py`), against about 3-7% of true releases in market hours (`C3_implement:74-75`). Most of the difference is morning news filed later the same day | **Hurts**, more in the early years. It also makes "drift faded over time" impossible to read, because the signal gets sharper over time | Partly real: an account that waits for the 8-K suffers it, one that reads newswires does not | One session of delay costs 0.13-0.17 points in C3's chart readings |
| 7 | **Dropping late filers** (C3's rule) removes 18.0% of the events of dead and 16.1% of those of living companies in 2005-09, 6.5% and 5.9% in 2015-20 | Nearly **neutral** to survival | Neither | % of events. A worry I can close. CONFIRMED |
| 8 | **EPS on another share basis than prices** (`V_engine:99`), and reverse splits written back into DoltHub (`V_data:109`) | EPS too large against an adjusted price after later splits, so future winners get **larger** surprises of either sign: a look-ahead that probably **flatters**. DoltHub: false giant surprises in distressed names, probably **hurts**. Both UNCONFIRMED | Artifact | Avoided completely by using the price reaction as the signal |
| 9 | **Last price instead of a delisting return** (`A3_prices:62`) | **Flatters** in bankruptcies, about right in cash takeovers | Artifact | Small for a 20-day hold in liquid winners (UNCONFIRMED) |
| 10 | **Costs.** 4 bps per side for every stock (old engine) is too low outside large stocks; doubling 2005-09 spreads is too harsh (`V_costs` section 5) | First **flatters**, second **hurts** | Artifact | 0.1-1% per trade for small stocks |
| 11 | **Look-ahead traps already found.** Buying at the same day's open for filings accepted in market hours (`V_data:108`, 22% of events); price or whole-share rules on Yahoo prices that hide later splits, 14% of stocks alive in December 2020 (`V_costs:134`); nine companies whose clock is wrong (`V_data:52`) | **Flatters** | Artifact | Not measured; avoidable in full |
| 12 | **Real handicaps a test must keep:** whole shares, wide spreads after earnings, few slots in a few crowded weeks. 72% of a quarter's events fall in its four busiest weeks (`z1_events.py`) | Leaving them out **flatters** | Real | With 10 slots most signals are never bought |

**Net direction.** Yahoo S&P 500 files: more likely to flatter than to hurt, but not provably so against their own basket. Free 1-minute set as it is: no overall direction, because the split errors push both ways and are as large as the effect. Neither gives a number that can be trusted within 0.2% per trade.

## 4. Would a negative result still tell us something?

**Noise measured with fake events** (`z4_placebo_noise.py`): random dates between earnings seasons, S&P members, top 10% by a 3-day move, 20-day hold minus the basket. No earnings date was used and no average return was printed. This is a best case, because real earnings winners are more volatile.

| Test | Trades | Standard error, trades independent | Standard error by quarter | Edge found 80% of the time |
|---|---|---|---|---|
| Top 10%, 2005-14 | 1,254 | 0.25% | 0.33% | 0.81% |
| Top 10%, 2015-20 | 944 | 0.24% | 0.38% (0.30% without Q1 2020) | 0.94% (0.75%) |
| Top 10%, 2005-20 | 2,199 | 0.18% | 0.25% | **0.63%** |
| Top 20%, 2005-20 | 4,365 | 0.11% | 0.15% | **0.36%** |

- The trade counts are for members with a usable Yahoo file, not for a complete S&P 500 file, which would have about 1.1-1.9 times as many.
- The correlation between trades of one quarter comes out at 0.02-0.04 for the top 10%. V_literature assumed 0.01-0.02 (`V_literature:154-162`), so its power figures are still a little too kind.
- **More stocks help only up to a floor.** With unlimited trades and a correlation of 0.02 the limit is about 0.5% in each segment (`z5_gates.py`). A market-wide file improves honesty more than power.
- **Three filters in a row reject almost everything.** With t of at least 2, then at least 1, then 5% on the holdout, a true net edge of 0.3% per trade passes all three about 1-2% of the time, 0.5% about 7-12%, 1.0% about 68-80%. (Normal approximation; the holdout is assumed as noisy as 2015-20.)

**So:**
1. **"Did not pass" carries almost no information about an edge of 0.2-0.5%.** It would fail either way.
2. **An upper limit does carry information.** If the measured net average is zero, the one-sided 95% limit is about 0.4% per trade for all years together (about USD 5 a trade). A result written as "any edge above X is excluded" is worth having. "No edge" is not.
3. **On Yahoo data a negative is informative in one case only:** the rule fails to beat an outside index (SPY, or an equal-weight index fund) although missing companies lift the average stock by 1-3 points a year. Then the bias helped and the rule still failed. Failing against the survivors' own basket is unclear, because the direction is unknown. This assumes the average bias also holds for the picks (UNCONFIRMED; 1b shows they differ).
4. **On the unrepaired 1-minute file a negative means nothing,** because missed forward splits, bad prints and late entries can hide a real edge, while missed reverse splits can create a false one.
5. **A positive result on either file means little** and must not open the holdout.
6. The holdout is also only about six years, so it cannot confirm a plausible edge either. Opening it would spend it for nothing.
7. The well-powered test (all signals) is not what the account earns (1 to 10 slots). Both must be reported, and only the first can decide.

## 5. What to do before preregistration, in order

Checks 1 and 2 cost nothing but an answer from the user and can end the project. Do not build anything before them.

1. **Fix total capital, currency held, number of positions and the smallest edge worth trading.** Ask the user. Example: 0.4% net on USD 1,280 is USD 5 a trade; 80 trades a year with 10 positions is about USD 410, with one position about USD 41. *If the answer is below about 0.4% net per trade: write "cannot be tested with this data" and stop.* (The 0.4% follows from the upper limit in section 4; using it as a stop line is my judgement.)
2. **Choose the price source.** Ask the user: pay USD 39 (or USD 299 to keep the raw data), accept the unclear rights of the free set, or stop. *If neither: stop. Do not run PEAD on the Yahoo S&P files "as a first look": that uses up the development years on data that cannot decide.*
3. **Test the price file before joining it to events.** Fixed list written in advance: about 30 dead, 30 small and 20 large names, including Lehman, Wachovia, Regions, one forward split, one reverse split, one spin-off, one takeover, one bankruptcy. Compare last trade date, closes, opens and split days with a second source. *Go only if the pass limits, set in advance, are met for dead and small names separately.*
4. **Fix the stock universe with facts known on the day, then count.** Trailing dollar volume from unadjusted prices, common stocks only, no partnerships, funds or test filers. Print eligible events per quarter, dead and living separately. About 3,400-3,600 events of listed companies per quarter remain before a volume filter (S&P 500: 410-470).
5. **Measure noise again on that real event count** with fake dates (reuse `z4_placebo_noise.py`), then write the stopping rule: if the upper 95% limit is below the smallest useful edge, the idea is closed; if the lower limit is above zero, it goes on; otherwise "undecided". Decide here whether to pool 2005-2020 and whether the main rule is the top 10% or the top 20%.
6. **Write the event table once and freeze it.** Decide: the one main signal (price reaction, or EPS against a year ago), preview filings, late filings (one session or less), the reaction window, entry day by filing time, and the last entry date so that every trade closes in 2020. Remove the seven test filers, use ZipLime times for the nine wrong clocks. Require "entry after acceptance" for every row. Publish the count lost at each step, dead and living separately. If EPS from press releases is used, that includes the releases that could not be read.
7. **Join events to prices by both keys and list the disagreements.** Ticker of the day, and company number with dates. XOM, MRK, SYY, APA, BLK, CB and WM must come out right. *If the loss for dead companies is much larger than for living ones, state the bias before the test, or stop.*
8. **Choose the order type and the price field together.** Check on the file that "open" is the opening auction. Ask IBKR, or read in the account, whether whole-share opening and closing auction orders work. Consider buying at the **close** of the entry day as the main rule: the open is the weakest field in both price sources, closing auctions are cheaper (V_costs section 4), and C3 reports a negative intraday return for winners (`C3_implement`, section 3.5). Changing this after results are seen is not allowed.
9. **Prove the simulator on made-up data.** Missing day, delisting at a loss, takeover, both kinds of split, tied ranks, a dividend on a missing day, a trade that crosses 2020-12-31. Then plant a known edge and a zero edge in fake prices and check that the whole chain finds one and not the other.
10. **Close the holdout holes and write the exposure list.** Delete or move the two thesis copies, blank the 73 round 4 cells, disable `fetch_stocks.py`, plan where holdout prices will come from, count S01's 8 settings as earlier trials, and state that 2005-2020 is a replication.

**My reading of the odds (a judgement, UNCONFIRMED; only the standard errors are measured):** the most likely honest ending is "an edge above about 0.4-0.6% per trade is excluded, a smaller one cannot be tested, and a smaller one would not pay for this account". If the user agrees that this sentence is not worth USD 39 and several days, stopping now is a sound result.

## 6. My own measurements

Run with `PYTHONUTF8=1 PYTHONDONTWRITEBYTECODE=1 W/.venv/Scripts/python.exe W/research/agents/Z_critic/<script>`; outputs in `W/data/research/agents/Z_critic/z*.out`. All took under 20 seconds.

| Script | What | Limits |
|---|---|---|
| `z1_events.py` | 276,070 Item 2.02 events of 8,485 listed companies, 2005-2020: session, lag, repeats, clustering | "Dead" uses last trading dates up to 2026 (dates, not prices) |
| `z2_sp500.py` | S&P 500 events, coverage by the right Yahoo file, link with the EPS surprise. Needs `z1` first | Joined by ticker of the day; 13 wrong spans removed by hand at month ends; `sue` not checked against the SEC |
| `z3_splits.py` | How often a split falls in a holding period | S&P survivors only, so small companies are not covered; averages for reverse splits rest on 15-23 cases, some of them small companies that reused a symbol |
| `z3b_reverse.py` | The largest reverse splits behind the `z3` average | Same limits as `z3` |
| `z4_placebo_noise.py` | Noise with fake events | Survivors only; dates between seasons; no costs; 200 random draws share one price history |
| `z5_gates.py 0.33 0.38` and `0.33 0.30` | Pass rates and limits | Arithmetic, normal approximation |

## 7. Disclosures

- My task text and the reports contain the exposures listed in section 2. I repeat no post-2020 figure. I did not open any incident file, the thesis copies, `a12_round4.out` or D2's section 7.
- No price or return dated 2021 or later was read. The price panel used in `z4` ends on 2020-12-31 (checked in the code). No average return was computed for display.
- No web request, no request to sec.gov or Yahoo. Nothing bought.

## 8. Not checked

- I did not re-verify the literature, the fees or the vendor pages. I rely on the V reports.
- C1, C2, D1, D2, V_local and parts of K were read only through the verdicts or by search.
- The direction of bias in returns (section 3) is reasoning except where a size is given.
- Noise for small and mid stocks, and for real earnings winners.
- Whether Sharadar's terms fit this use, and whether keeping derived results is enough for later audits.
