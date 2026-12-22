# Can the desk make money? Problems and methods (2026-12-22)

Scope: "the system" is read as `event_desk`, the LLM paper-trading desk. S3 and `patterns` get one paragraph each (section 7).
Method: read-only queries on `data/desk/desk.db`, plus the 2009-2026 daily bars in `reports/vol_forecast_2026-12-15/data/`.
No orders, no desk API calls and no code changes were made. QQQ, TQQQ and SQQQ are excluded everywhere.
This is an evaluation of a paper system, not investment advice.

## 1. Answer

**The desk shows a small paper profit, but there is no evidence yet that it has an edge.**

- 14 closed trades made **+$768 net**, about 0.6% of the account. The sample is too small and too clustered to separate skill from luck.
- Funds it bought kept rising that day, but so did funds it sold and funds its own gate blocked. Entry *timing* added nothing (-0.03% against an average entry in the same fund on the same day).
- Daily candle alerts showed no predictive value over 17 years. Most news arrives too late for the desk's own rule.
- It was connected for 47% of market minutes, and for none of the last 30 minutes on any day that ended with a position.
- Published research gives no strong support, after costs, for any method the desk uses.

The best route to profit is not another signal. It is to keep the desk running, stop changing it, and measure the AI against a
no-AI control.

## 2. Needs action now

State in the database as of 2026-12-21 12:52 UTC (last worker activity):

- No desk process is running. The desk had no connected minute in the 12-21 session.
- IB Gateway was refusing connections, so `RECONCILIATION_REQUIRED` is active. New BUYs stay blocked until a full reconcile succeeds.
- Last known holdings (12-20 19:16 UTC): **LABU 7 and TECL 19**. The LABU market-on-open SELL was last seen as `PRE_SUBMITTED`; whether it
  filled on 12-21 is unknown. No exit monitor is watching TECL.

## 3. What the paper record says

| Measure | Value |
|---|---|
| Closed round trips | 14 (8 winners, 1 flat before costs) |
| Gross / net of commission | +$798.70 / +$768.23 (about $1 per order assumed where the broker did not report it) |
| Mean net return per trade | +0.86%, standard deviation 2.36%, t = 1.4 |
| Without the best trade (FAZ, +$438) | +$331 |
| Without the best two | +$112 |
| Inverse funds / bull funds | +$849 / -$81 |
| Average position | $4,356, 3.4% of the account |

- **Account gain is not trading gain.** Net liquidation rose $819. About $82 of that is interest and currency, not trades.
- **Grouped by entry day there are only 5 observations.** Their t is 2.3; 2.8 is needed at 5% with so few.
- **Outages did not create the profit.** Closing every trade at the same day's close would have given about +$738 gross on these 14, against +$799 actual. The small difference hides two large ones: about +$258 on the 12-11 FAZ and -$151 on the 12-15 group.
- **Paper fills are generous.** Every filled BUY executed within about 5 seconds, at or near the quoted ask, and the quote came from the free
  Alpaca IEX feed, not the full market. Each extra 10 bps per side would remove $122, 16% of net profit.

### AI decisions against alternatives

22 BUY decisions on 6 days (17 filled), measured on the desk's own 5-minute bars:

| Group | n | To same-day close | Note |
|---|---|---|---|
| BUY | 22 | +0.97%, 73% positive | t = 2.1 on 6 day-averages; 2.6 needed |
| SELL | 16 | +1.44% | price after the desk sold; 4 days |
| BUY blocked by the evidence gate | 4 | +1.51% | 3 days |
| HOLD | 2,525 | -0.09%, 50% positive | mostly both sides of a fund pair |
| Watch fired, AI bought | 9 | +2.11% | best-looking subgroup |
| Watch fired, AI held | 35 | -0.12% | within-day permutation p = 0.13: could be chance |

The BUY result looks good alone. Next to the SELL and blocked rows it looks more like "funds in play kept moving that week" than skill in choosing.
It is a hypothesis to test: one short market stretch, and I looked at about 15 subgroups.

## 4. Problems, ranked by effect on profit

**P1. The desk is usually off when it matters.** Connected 1,833 of 3,900 market minutes over 10 sessions (47%). On all six sessions that ended with a
position (12-11, 14, 15, 17, 18, 21) it had 0 connected minutes in the last 30, which is when the default plan exits. The earlier diagnosis found manual PC shutdowns at 02:00-04:00 Taipei.

**P2. The strategy keeps changing.** Seven prompt versions made live decisions in 13 days (v2.7, 3.0, 3.1, 3.4, 3.5, 3.8, 3.9). Each change restarts the evidence.
With this volatility, the number of *independent* trades needed is below. Same-day trades overlap, so the real need is higher.

| True net edge per trade | For t = 2 | For 80% power |
|---|---|---|
| 1.0% | 23 | 44 |
| 0.5% | 90 | 175 |
| 0.25% | 357 | 699 |

**P3. News arrives too late to trade.** The NEWS playbook needs a catalyst less than about 30 minutes old.

- 920 of the 1,328 news runs were already older than that when they arrived.
- Finnhub/Yahoo items arrive at least 18 minutes after publication, with a median of 139 minutes even after 4+ hours of continuous running. The delay is therefore not caused by restarts.
- That source alone triggers 48% of all AI runs. All news together: 1,328 runs, 2 BUY decisions.
- Faster feeds exist already: Seeking Alpha (median 2.5 min) and Fed press (1 min). Whether fast news makes money here is untested.

**P4. Daily candle alerts do not predict.** I ran the desk's own `kline.py` over 2009-2026 (22 funds, about 103,000 bars), buying at the next open and
selling at that close. Return in the direction the alert claims, one fund per underlying, before costs:

| Period | Alerts | Return vs the fund's average | t |
|---|---|---|---|
| 2009-2019 | 20,982 | -0.03% | -0.8 |
| 2020-2025 | 12,091 | **-0.14%** | -2.1 |
| 2025-10 to 2026-12 | 1,890 | +0.13% | +1.1 |

Most BULL codes (20-day breakout, bull engulfing, three up) were followed by *weaker* returns in the first two periods. That reversed in the
third, so trading the opposite is not supported either. The 5-minute setups have only 8 days of data and show nothing: pullback
-0.50% and RSI divergence -0.24% per day-average, both within noise.

**P5. The same-day plan has no tailwind.** Average daily return of the leveraged funds, before costs:

| | Bull funds, open to close | Bull funds, overnight | Inverse funds, open to close | Inverse funds, overnight |
|---|---|---|---|---|
| 2009-2019 | +0.02% | +0.12% (t 4.5) | -0.08% | -0.08% |
| 2020-2025 | +0.00% | +0.12% (t 2.2) | -0.06% | -0.08% |

A same-day trade starts from zero and must earn all its profit from prediction. This is not a reason to hold overnight mechanically:
buying each close and selling each open costs more than 0.12% at 10 bps per side.

**P6. Even a real edge is small at this size.** A true +0.5% per trade, 5 trades a week, at 3.4% per position, is about 4% a year on the account.
The personal goal of 1% a day would need about +29% on an average single position. More size only helps after an edge is shown; before that it scales the losses equally.

**P7. Selling and then rebuying the same fund.** Five times the desk rebought a fund within a day of selling it, and four of those at a higher price. The gaps total
about -$288, mostly ERY (10.20 to 10.73) and FAZ (38.82 to 40.21). This is a measurement from five cases, not proof that holding is better.

**P8. The AI's confidence carries no information.** Conviction was between 0.40 and 0.55 on every BUY, so it cannot be used for sizing or ranking.

**Checked and not a leading problem:** tight stops. A 2.5% stop sits inside a normal day's range for most of these funds (SOXL falls 2.5% below its open on 56% of days),
but only 1 of the 17 filled BUYs (LABU) reached its stop on the entry day. Watch it; do not change it yet.

## 5. External evidence

Evidence was gathered by a research subagent; "abstract" or "snippet" means the full paper was not read. Entries marked (repo) come from the earlier, partly verified
report in `reports/vol_forecast_2026-12-15/research_report.md`.

| What the desk does, or could do | Evidence | Rating |
|---|---|---|
| Trade headlines with an LLM | Works mainly in small stocks before costs. [One study](https://arxiv.org/html/2304.07619v6) (full): size-weighted Sharpe falls from 1.28 to 0.09 at 10 bps cost, and the overnight-news version decays from 6.54 (2021) to 1.22 (2024). [S&P products react to macro surprises within 5 ms](https://econpapers.repec.org/RePEc:oup:rfinst:v:31:y:2018:i:12:p:4650-4687.) (abstract) | Weak |
| Moving-average reclaim, RSI divergence | No support found for leveraged ETFs. Moving-average rules fail out of sample on S&P futures (repo) | Weak |
| Opening-range breakout | [Independent replication](https://www.mql5.com/en/blogs/post/776235) (full; unrefereed, author sells software): about zero after costs | Weak |
| Trade the last 30 minutes in the day's direction | Best of the group. About 6 bps per 1% index move, before costs, data to 2020 (repo, verified). At 3x that is about 18 bps, close to round-trip cost. No clean test after 2020 found | Mixed |
| Hold overnight | [SPY over about 30 years](https://elmwealth.com/night-shift/) (full): nearly all gains came overnight, but the authors say costs would erase a night-only trade | Mixed |
| 200-day trend filter, volatility sizing | Can reduce risk; [real-time versions of 103 volatility-managed strategies](https://econpapers.repec.org/RePEc:eee:jfinec:v:138:y:2020:i:1:p:95-117) generally did worse (abstract) | Mixed, risk control only |
| Short-term trading in general | [Taiwan 1992-2006](https://econpapers.repec.org/RePEc:eee:finmar:v:18:y:2014:i:c:p:1-24) (abstract): under 1% of day traders were reliably profitable after fees | Assume no skill until shown |

## 6. Recommended plan

**Simple version (do this first)**

1. **Restore the desk and protect the close.** Start IB Gateway, then the desk, and confirm LABU and TECL. Then either keep the PC on until 05:00 Taipei on trading
   nights, or do not open one-day trades on nights when it will be off.
2. **Cut the two weak triggers.** Keep Finnhub/Yahoo headlines and daily candle alerts as background context, but stop them from starting research. That removes 56% of AI
   runs (1,001 of 1,785). They produced 2 of the 22 BUYs, both FAZ and both winners (part of the 12-11 trade, and +$55 on 12-14), so this saves effort; it is not a proven profit gain.
3. **Then stop changing the strategy.** Bug fixes only.
4. **Add a no-AI shadow control.** For each trigger, record what these would have earned on the same bars and costs: buy everything that meets the playbook, buy a
   random eligible fund at the same time, do nothing. It needs no orders and is the only item here that shows whether the AI adds value.

**Formal gate (optional, if you want a firm yes or no)**

- Write the rule down before the first trade. Suggested: 60 entry days; mean net return per entry day above zero with t of at least 2 after an extra 10 bps per side; and better than the control.
- With day-to-day variation as seen so far (1.0%, from only 5 days), this passes about 60% of the time if the true edge is 0.5% per trade, and almost always if it is 1%.
- So a pass is meaningful. A miss means "not shown", not "proven worthless". If the AI also fails to beat the control, replace the entry strategy instead of tuning it on the same data.
- Raise size only after a pass, in steps, on paper.

**One new method worth logging:** last-30-minute direction, as a no-order log. It has the best outside evidence, but its expected size is close to cost, and the desk currently blocks new BUYs in that window.

**Not recommended:** adding indicators, reversing the candle alerts, raising size now, or treating a 200-day trend filter as a source of profit. On the seven funds with constant leverage I
tested, the filter gave lower risk-adjusted returns in all 7 in 2009-2019, and lower in 3, equal in 1 and higher in 3 in 2020-2025. It did reduce drawdowns in the later period (UPRO -77% to -51%), so it is a risk tool.

## 7. The other two lines

- **S3 is finished as a profit idea.** Its pre-registered gate returned STOP on 146 events: -50 bps per event after doubled costs, and -9 bps before any costs. No variant was tested here.
- **`patterns` has no results yet, by design.** Its last processed session is 2026-12-03. Every session not run on time is lost as forward evidence, so either resume it or pause it formally. The project notes say sessions from 12-07 need the Massive timestamp fix first.

## 8. Trust level of these numbers (`backtest-check`)

| Check | Result |
|---|---|
| Look-ahead | PASS. Alerts use bars up to day t and enter at the t+1 open; BUY tests enter at the first 5-minute bar after the decision |
| Survivorship | CAVEAT. Only funds that exist today; affects P5 levels more than P4 |
| Costs | Trades: commission included, spread as filled on paper. P4 and P5 are before costs, so real results are worse |
| Fills | FAIL for the live record: paper fills on IEX quotes. UNKNOWN how real fills would differ |
| Data quality | Usable with caveats: 0 duplicates, 0 missing days, 0 OHLC errors; 3,269 zero-volume bars before 2020; ERX/ERY changed leverage in 2020 (left out of the trend-filter count) |
| Overfitting | 22 alert codes x 2 horizons x 3 periods were viewed; single codes with t above 2 are not findings |
| Reproducibility | Database read as of 2026-12-21 12:52 UTC. Scripts are in `reports/desk_profit_research_2026-12-22_code/`; they expect the three data archives unpacked in `hist/` beside them |
| Statistics | FAIL for the live record: 14 trades, under the 30 minimum |

**Overall: LOW trust in the +$768 as evidence of an edge. MEDIUM trust in P4 and P5. HIGH trust in P1 to P3, which are direct counts from the database.**

## Addendum, 2026-12-22: no-AI comparison built, IBS tested

**Comparison tool.** `python -m event_desk.shadow --since <freeze date> [--trades]` (read-only; see `event_desk/ARCHITECTURE.md`). First run, 2026-12-08 to 12-21, 7.5 bps a side, same-day exit, simulated prices:

| Arm | Trades | Days | Net per trade | Net per day |
|---|---|---|---|---|
| AI | 21 | 6 | +0.78% | +0.61% (t 1.5) |
| No-AI rule | 48 | 8 | +0.67% | +0.56% (t 1.5) |
| Average fund | 21 | 6 | -0.16% | -0.15% |
| IBS | 28 | 6 | -0.64% | -0.53% (t -0.5) |

AI minus rule: -0.10% a day (t -0.2, 8 days). Status `NOT_ENOUGH_DATA` (6 of 60 entry days, 7 prompt versions mixed).

**IBS** = (close - low) / (high - low). Buy below 0.2, fixed before the test. Seven leveraged long equity funds, entry at the next open, exit at that day's close, t clustered by day:

| Period | Trades | Gross | Net, 7.5 bps a side | Net, 15 bps a side |
|---|---|---|---|---|
| 2009-2019 | 3,280 | +0.256% | +0.106% (t 0.8) | -0.044% |
| 2020 to 2025-10 | 2,142 | +0.437% | +0.287% (t 1.6) | +0.137% |
| 2025-10 to 2026 | 408 | +0.148% | -0.002% (t 0.0) | -0.152% |
| All | 5,830 | n/a | +0.165% (t 1.6) | +0.015% (t 0.2) |

- Buying at the signal day's close instead gave +0.49%, +0.72% and +0.96% gross to the next close. That fill needs the close before it is known, so it is an upper bound.
- Thresholds 0.10 to 0.30 were all positive before cost in all periods, so the effect does not hang on one threshold.
- No reliable next-open effect in the gold, silver and Treasury funds.
- Holding until IBS > 0.8 (entry and exit at the next open): 58-68% wins from 2009 to 2025-10, with drawdowns of 43-89%. In the latest period 5 of 7 funds lost money.
- Decision: logged as an information-only arm; it cannot change the status. Not a trading rule.
- Limits: only funds that still exist, adjusted daily bars, assumed fills at the official open, QQQ/TQQQ/SQQQ excluded, no data for 2000 or 2008.
- Scripts: `ibs.py`, `ibs_net.py` in the code folder; they need the downloaded `hist/` price data, which is not in the repo.
