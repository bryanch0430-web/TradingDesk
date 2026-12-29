# PEAD Discovery Report (2005–2014)

**VERDICT: `FAIL`** — Discovery did not pass the locked statistical gates. Per the preregistered stop rule (`research/RESEARCH_PLAN.md` Section `PEAD 預先登記` and `HANDOFF.md` Section 6), **Validation (2015–2020) was NOT run and Holdout (2021+) remains CLOSED / UNOPENED.**

## 1. Period, Frozen Input, and Locked Gates

- **Period:** `discovery` — base day `b` from `2005-01-03`, exit by `2014-12-31` (`2,502` trading sessions between first entry `2005-01-21` and last exit `2014-12-29`).
- **Pre-run data freeze commit:** `392cd7334ee7b39030723439e653f596c58950d3` (`data/research/frozen/eps.parquet` SHA-256 `49dafe6e58d21e618bda6be6c49c13bb53ebd88535be454ca8b3fe7b5ba74740`; `G_referee/precheck.py` exit `0`).
- **Program E output:** `data/research/pead_run/E/{summary.json,checks.json,trades.parquet,daily.parquet,filings.parquet,report.md}`.
- **Note on earlier run stop (before calculation):** E's first invocation exited `3` (Reading 26 / D11) after flagging 3 unread Discovery filings (`0001283699-14-000020`, `0001283699-14-000033`, `0001397187-14-000076`) before any return was computed. Those 3 filings were fetched, parsed with locked `pead_eps.py` (all `table:diluted`, `ok`), appended to `frozen/eps.parquet`, re-frozen (`392cd733`), verified by `precheck.py`, and Discovery was executed once.

| Locked Gate | Value | Requirement | Result |
| --- | ---: | ---: | --- |
| `net_profit_usd` | `$1,483.66` (`HK$11,572.56`) | `> 0` | PASS |
| `alpha_t_spy` (Newey-West lag 21) | `0.8088` | `>= 2.0` | **FAIL** |
| `alpha_t_ew` (Newey-West lag 21) | `1.7330` | `>= 2.0` | **FAIL** |
| **Overall Discovery Gate** | — | All 3 pass | **`FAIL`** |

## 2. Main Rule H1 Summary & Statistical Uncertainty

| Metric | Value |
| --- | ---: |
| Filings processed / Events in pool | `210,147` / `44,598` |
| Executed trades | `2,813` (all `2,813` exited `planned`; `0` `delist_loss > 0`) |
| Unique companies (`cik`) / symbols / `sid` / entry dates | `1,186` / `1,205` / `1,182` / `1,042` |
| First entry / Last exit / Sessions | `2005-01-21` / `2014-12-29` / `2,502` (`9.93` yr) |
| Gross profit / Costs / Net profit (USD) | `$16,149.69` / `$14,666.03` / `$1,483.66` |
| Net profit (HKD @ 7.80) | `HK$11,572.56` |
| Costs as share of gross profit | `90.81%` |
| Gross / Cost / Net per trade (% of `$1,280` target) | `+0.4485%` / `0.4073%` / `+0.0412%` |
| Gross / Cost / Net per trade (% of invested `paid`) | `+0.4600%` / `0.4154%` / `+0.0446%` |
| Clustered SE / Student-t / 95% CI (on invested `paid`) | `0.5609%` / `0.0794` / `[-1.0664%, +1.1555%]` |
| Clustered SE / Student-t / 95% CI (on `$1,280` target) | `0.5513%` / `0.0747` / `[-1.0508%, +1.1332%]` |
| Block bootstrap 95% CI (10,000 draws; on `$1,280`) | `[-1.1368%, +1.2250%]` |
| Block bootstrap 95% CI (F, on invested `paid`) | `[-1.1542%, +1.2486%]` |
| Win rate / Avg win / Avg loss (net) | `1,473 / 2,813` (`52.36%`) / `+$91.31` (`+7.26%` paid) / `-$99.27` (`-7.89%` paid) |
| Mean capital invested / Max concurrent positions | `22.10%` / `91` (out of `100` slots; `0` `no_slot`) |
| Turnover (`paid + received` / `$128k` / yr) | `5.57x/yr` (`283.3` round-trip trades/yr) |
| Cumulative / Annualized arithmetic return on `$128k` (gross) | `+12.62%` / `+1.27%/yr` (vol `7.97%`) |
| Cumulative / Annualized arithmetic return on `$128k` (net) | `+1.16%` / `+0.12%/yr` (vol `7.97%`) |
| Compound total return / CAGR on `$128k` (net) | `-1.99%` / `-0.20%/yr` |
| Sharpe ratio (excess `y - E*rf`; bootstrap 95% CI) | `-0.0271` (`[-0.4273, +0.4926]`) |
| Monthly profit factor | `1.0180` |
| Max drawdown (additive equity) | `22.65%` (peak `2007-06-04` `$137,532.61` -> trough `2011-11-25` `$106,387.52`) |
| Longest underwater duration | `1,907` sessions (`2007-06-05` to `2014-12-29`) |
| Alpha vs SPY (per year, fixed cap) | `+0.63%/yr`, beta `1.2455`, t(21/10/63) = `0.81 / 0.78 / 0.85`, 95% CI `[-0.77%, +2.11%]`, Holm p `0.6279` |
| Alpha vs EW (per year, fixed cap) | `+1.09%/yr`, beta `1.0943`, t(21/10/63) = `1.73 / 1.74 / 1.80`, 95% CI `[-0.04%, +2.31%]`, Holm p `0.1246` |
| Alpha t without unknown-ending loss (SPY / EW) | `0.81 / 1.73` (identical; `0` open trades affected) |
| Reconciliation `trades - days` USD | `-3.64e-12` |

> **Low-power statement (`RESEARCH_PLAN.md` Section 8 / `HANDOFF.md` Section 7):** Because entry-month clustered standard error is `0.55%` (on `$1,280`) / `0.56%` (on invested), this study has low statistical power. **`FAIL` means "not shown to be tradable"**, not "proven zero edge". The Discovery run rules out an average net gain above roughly `+1.22%` per trade (on `$1,280`, block bootstrap; `+1.25%` on invested), and nothing below that.

### Filing Funnel

| Status | Count |
| --- | ---: |
| `amendment_or_other_form` | 2,398 |
| `base_before_the_period` | 851 |
| `before_item_2_02` | 14,115 |
| `dollar_volume_below_10m` | 61,845 |
| `ear_not_above_threshold` | 39,282 |
| `earnings_not_up` | 1,280 |
| `earnings_unreadable` | 365 |
| `filing_in_45_days_before` | 16,318 |
| `no_close_on_R` | 9 |
| `no_close_on_b` | 2,447 |
| `no_sid` | 7,992 |
| `not_common_stock` | 5,877 |
| `planned_exit_after_the_period` | 7 |
| `price_below_5` | 23,315 |
| `reaction_after_the_period` | 1 |
| `stale_filing` | 25,587 |
| `traded` | **2,813** |
| `traded_on_too_few_sessions` | 5,370 |
| `wrong_company` | 275 |
| **Total filings** | **210,147** |

## 3. Per-Trade Economics at HK$10,000 (~USD 1,280, FX 7.80)

| Component (Average per Round-Trip Trade) | USD | HKD (@ 7.80) | % of `$1,280` |
| --- | ---: | ---: | ---: |
| Gross P&L (`received - paid`) | `+$5.7411` | `+HK$44.78` | `+0.4485%` |
| Entry commission (IBKR Fixed) | `-$1.0003` | `-HK$7.80` | `-0.0781%` |
| Exit commission (IBKR Fixed) | `-$1.0003` | `-HK$7.80` | `-0.0781%` |
| Entry spread & slippage | `-$1.5850` | `-HK$12.36` | `-0.1238%` |
| Exit spread & slippage | `-$1.5938` | `-HK$12.43` | `-0.1245%` |
| Entry exchange/audit fee | `-$0.0001` | `-HK$0.00` | `-0.0000%` |
| Exit exchange/audit fee | `-$0.0001` | `-HK$0.00` | `-0.0000%` |
| Exit regulatory fee (SEC/FINRA) | `-$0.0341` | `-HK$0.27` | `-0.0027%` |
| **Total cost** | **`-$5.2137`** | **`-HK$40.67`** | **`-0.4073%`** |
| **Net profit** | **`+$0.5274`** | **`+HK$4.11`** | **`+0.0412%`** |

Mean invested amount per trade was `$1,254.60` (median `$1,262.72`; integer shares, average `41.8` shares at `$51.78` entry price). Fixed-plan commissions and open spreads consume `90.81%` of the gross drift.

## 4. Neighbours (Exploratory Only; Never Promoted)

| Setting | Trades | Net USD | Net / trade (`$1,280`) | SE | Over SPY | Over EW | Alpha t (SPY) | Alpha t (EW) | Sharpe |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `H1` (main, 20d, top 10%) | 2,813 | `$1,484` | `+0.04%` | `0.55%` | `+0.16%` | `+0.35%` | `0.81` | `1.73` | `-0.03` |
| `N1_hold10` | 2,817 | `-$11,463` | `-0.32%` | `0.36%` | `-0.20%` | `-0.04%` | `-0.89` | `-0.14` | `-0.23` |
| `N2_hold40` | 2,778 | `$51,906` | `+1.46%` | `0.66%` | `+0.84%` | `+0.69%` | `1.58` | `1.79` | `0.27` |
| `N3_top_fifth` | 5,431 | `-$9,978` | `-0.14%` | `0.52%` | `-0.07%` | `+0.12%` | `-0.16` | `0.72` | `-0.10` |
| `N4_close_to_close` | 2,813 | `-$5,704` | `-0.16%` | `0.57%` | `+0.01%` | `+0.24%` | `0.29` | `1.31` | `-0.10` |

Note: Even `N2_hold40` does not reach `alpha_t >= 2.0` against either benchmark (`1.58` SPY, `1.79` EW).

## 5. Section 9 Diagnostic Tests (Program E)

### Test 1: Entry One Session Later
- `2,813` trades, net `$830.13` (`+0.02%` per trade, SE `0.52%`), alpha t SPY `0.68`, EW `1.86`.

### Test 2: Costs & Break-Even
| Cost Scenario | Net USD | Net / trade (`$1,280`) | Alpha t (SPY) | Alpha t (EW) |
| --- | ---: | ---: | ---: | ---: |
| No costs | `$16,149.69` | `+0.45%` | `2.29` | `3.50` |
| Fixed plan (`x1`, main) | `$1,483.66` | `+0.04%` | `0.81` | `1.73` |
| All costs `x1.5` | `-$5,849.35` | `-0.16%` | `0.06` | `0.82` |
| All costs `x2` | `-$13,182.37` | `-0.37%` | `-0.68` | `-0.10` |
| IBKR Tiered plan | `$4,338.13` | `+0.12%` | `1.10` | `2.08` |
| Reading 18 higher 2018–2020 spreads | `$1,483.66` | `+0.04%` | `0.81` | `1.73` |

- **Break-even cost multiple:** `1.10x` (net profit = 0), `1.54x` (SPY alpha = 0), `1.95x` (EW alpha = 0).
- **Break-even position size (Fixed):** `$1,072` (net profit = 0), `$425` (over EW = 0). (F reports `$1,081` Fixed, `$472` Tiered.)
- **Important warning:** Small/mid-cap open spreads in 2008–2017 are likely underestimated by `2.3x`–`3.4x`; at `1.5x` or `2x` costs the strategy loses money decisively.

### Test 3: Concentration by Year, Best Trades, and Best Companies
- Only 5 of 10 years positive (`2005`: `+$5,622`, `2009`: `+$5,297`, `2012`: `+$1,491`, `2013`: `+$5,183`, `2014`: `+$10,886`). Worst years: `2008` (`-$9,969`), `2011` (`-$12,839`).
- **Without best 1% of trades** (`29` trades, `+$12,965.52`): `-$11,481.86` (`-0.32%`/trade, t_spy `-0.34`, t_ew `0.36`).
- **Without top 10 companies** (of `1,186`; `+$7,449.55` = `502.11%` of total net profit): `-$5,965.89` (`-0.17%`/trade, t_spy `0.13`, t_ew `0.97`).

### Test 4: Random Stock Control (Same Dates)
- `2,813 / 2,813` trades matched, `1,000` draws (median `215` control stocks, min `59`).
- Net: H1 `+0.04%` vs control `-0.61%` (95% `[-0.97%, -0.23%]`), diff `+0.65%`, one-sided `p = 0.001`.
- Gross: H1 `+0.45%` vs control `-0.20%` (95% `[-0.57%, +0.18%]`), diff `+0.65%`, one-sided `p = 0.001`.

### Test 5: Same EAR Rule, Other Earnings
- `earnings_not_up`: `1,274` trades, net `-$2,685.17` (`-0.16%`/trade, t_spy `-0.77`, t_ew `-0.69`).
- `earnings_unreadable`: `365` trades, net `+$2,891.09` (`+0.62%`/trade, t_spy `0.46`, t_ew `0.31`).
- All large reactions (`any`): `4,452` trades, net `+$1,689.58` (`+0.03%`/trade, t_spy `0.26`, t_ew `1.00`).

### Test 6: Equally Large Moves Without an Earnings Filing Within 10 Sessions
- `18,859` jump trades, net `-$126,035.49` (`-0.52%`/trade, t_spy `-1.58`, t_ew `-4.92`).
- Size/window-matched (`2,813 / 2,813` H1 trades): net diff `+0.88%` (t `0.48`), over SPY `+0.89%` (t `0.74`), over EW `+1.45%` (t `2.08`). Median move: jumps `8.6%` vs H1 `10.2%`.

### Test 7: Fake Dates (30 Sessions Earlier, Any Large Reaction)
- E: `3,890` fake-date trades, net `-$26,390.60` (`-0.53%`/trade, t_spy `-1.59`, t_ew `-2.53`). Median EAR `2.8%`. (Compare vs all large true reactions: `+$1,689.58`, t_ew `1.00`.)

### Tests 8, 9, and 11: Other Yardsticks
- **Test 8 (Factors: MKT, SMB, UMD):** alpha `+0.55%/yr`, t(21) `0.80`; loadings MKT `1.19` (t `44.54`), SMB `0.46` (t `10.05`), UMD `0.11` (t `2.11`).
- **Test 8 (Own SIC industry, `93.5%` peer coverage):** alpha `+0.63%/yr`, t(21) `1.02`, over peers `+0.20%`/trade.
- **Test 9 (SPY + 70% dividends, 40 ex-days):** alpha `+0.46%/yr`, t(21) `0.59`, over SPY+div `+0.12%`/trade.
- **Test 11 (Equal weight per position, on active capital):** SPY alpha `+4.72%/yr` (t `1.18`), EW alpha `+4.05%/yr` (t `1.16`).

### Test 10: Dollar Volume and Price Groups
- **Dollar volume:** `$10–25M` (`1,204`, `+$2,534`, `+0.16%`, t_ew `0.77`); `$25–100M` (`1,157`, `-$355`, `-0.02%`, t_ew `1.47`); `>$100M` (`452`, `-$696`, `-0.12%`, t_ew `1.70`).
- **Price:** `<$10` (`98`, `-$1,349`, `-1.08%`, t_ew `-0.09`); `$10–25` (`599`, `-$4,021`, `-0.52%`, t_ew `0.31`); `$25–50` (`1,131`, `+$2,263`, `+0.16%`, t_ew `1.33`); `>=$50` (`985`, `+$4,590`, `+0.36%`, t_ew `1.89`).

### Small Accounts (Informational Only; Decide Nothing)
- **10 slots (`$12,800`):** `874` trades; highest-EAR-first net `$13,025` (`10.2%/yr`, DD `18.9%`); random-fill median `$9,875` (`7.8%/yr`, DD `24.0%`, 5%–95%: `$8,071`–`$11,438`, `36%` DD `>25%`, `0%` loss).
- **2 slots (`$2,560`):** `216` trades; highest-EAR-first net `$1,707` (`6.7%/yr`, DD `44.8%`); random-fill median `$628` (`2.5%/yr`, DD `56.4%`, 5%–95%: `-$701`–`$1,940`, `23%` loss, `100%` DD `>25%`).

## 6. `panel2` Flag Bit 4 (`OPEN_BAD`) Check on Executed Trades

Per `HANDOFF.md` Section 7, `panel2` marks opening prices that use later same-day prices with `OPEN_BAD` (`flags & 4`, defined in `research/agents/R2_panel/common.py`). Across all `2,813` executed Discovery trades (`2,813` matched at entry, `2,813` matched at exit):
- **Entry with `OPEN_BAD` (`flags & 4`):** **1 trade** (`MFE`, `sid=4732`, `entry_day=2005-08-01`, `entry_price=30.9766`, `net=-$41.18`, `flags=262` = `OPEN_VWAP | OPEN_BAD | HI_BAD`).
- **Exit with `OPEN_BAD` (`flags & 4`):** **0 trades**.
- **Either entry or exit:** **1 / 2,813 (`0.036%`)**.
- Also checked: `CLOSE_FIXED` = `0` entry / `0` exit; `OPEN_LATE` = `0` entry / `0` exit.

## 7. Next Step

Stop. Do not run Validation or open Holdout. Do not modify rules after seeing Discovery results.
