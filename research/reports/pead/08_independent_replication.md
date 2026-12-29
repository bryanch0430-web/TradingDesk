# Independent Replication Report (Program E vs Program F, Discovery 2005–2014)

**Result: `PASS` (exact reconciliation on the locked main rule and neighbours).** Both programs independently confirm the Discovery verdict is **`FAIL`**.

- **E output:** `data/research/pead_run/E/{summary.json,checks.json,trades.parquet,daily.parquet}`
- **F output:** `data/research/pead_run/F/{summary.json,trades_main.csv,daily_main.csv,series_without_end_row.csv}`
- **Comparison file:** `data/research/pead_run/differences.csv`
- **`compare.py` exit code:** **`0`** (runtime: E `14s` + checks `20s`; F `28.3s`, peak memory `1,199 MB`).

## 1. Four Locked Agreement Checks (`HANDOFF.md` Section 6)

| Check | Program E | Program F | Difference | Tolerance | Result |
| --- | ---: | ---: | ---: | ---: | --- |
| Identical trades | `2,813` | `2,813` | `100.000000%` (`2,813 / 2,813`) | `>= 99%` | **PASS** |
| Net gain per trade (on invested) | `0.044560%` | `0.044560%` | `-4.163336e-17` pp | `<= 0.02` pp | **PASS** |
| Total net profit (USD) | `$1,483.661784` | `$1,483.661784` | `1.226014e-13` USD (`~0%`) | `<= 1%` | **PASS** |
| Alpha t vs SPY (NW lag 21) | `0.808802` | `0.808802` | `4.440892e-16` | `<= 0.10` | **PASS** |
| Alpha t vs EW (NW lag 21) | `1.732982` | `1.732982` | `-7.327472e-15` | `<= 0.10` | **PASS** |

Additional main-rule checks:
- Gross USD: `$16,149.6905` (E) vs `$16,149.6905` (F).
- Cost USD: `$14,666.0287` (E) vs `$14,666.0287` (F).
- Sharpe: `-0.027147` (E) vs `-0.027147` (F).
- Monthly profit factor: `1.018045` (E) vs `1.018045` (F).
- Max drawdown: `22.6456%` (E) vs `22.6456%` (F).
- Mean invested share: `22.1003%` (E) vs `22.1003%` (F).
- Eligible pool: `44,598` (E) vs `44,598` (F).
- Bootstrap 95% CI on `$1,280` net gain: `[-1.1368%, +1.2250%]` (E) vs `[-1.1368%, +1.2250%]` (F).
- Bootstrap 95% CI on SPY alpha/yr: `[-0.7683%, +2.1067%]` (E) vs `[-0.7683%, +2.1067%]` (F).
- Bootstrap 95% CI on EW alpha/yr: `[-0.0365%, +2.3059%]` (E) vs `[-0.0365%, +2.3059%]` (F).

## 2. Contents of `differences.csv`

All 4 rows in `data/research/pead_run/differences.csv` are schema-only (extra columns present in F's CSV that were not renamed onto E's Parquet):

```csv
where,key,field,a,b,size
trade,(column),b_date,True,False,only one side has it
trade,(column),R_date,True,False,only one side has it
trade,(column),exit_kind,True,False,only one side has it
trade,(column),net_pct,True,False,only one side has it
```

Zero numeric trade-level or daily-level differences exceeded `compare.py` tolerances.

## 3. Neighbours & Section 9 Cross-Check

| Setting / Test | E Trades | F Trades | E Net USD | F Net USD | E t_spy / t_ew | F t_spy / t_ew |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `N1_hold10` | 2,817 | 2,817 | `-$11,462.58` | `-$11,462.58` | `-0.8947 / -0.1418` | `-0.8947 / -0.1418` |
| `N2_hold40` | 2,778 | 2,778 | `+$51,906.27` | `+$51,906.27` | `1.5759 / 1.7904` | `1.5759 / 1.7904` |
| `N3_top_fifth` | 5,431 | 5,431 | `-$9,977.91` | `-$9,977.91` | `-0.1599 / 0.7206` | `-0.1599 / 0.7206` |
| `N4_close_to_close` | 2,813 | 2,813 | `-$5,703.69` | `-$5,703.69` | `0.2925 / 1.3149` | `0.2925 / 1.3149` |
| Test 1 (`delay1`) | 2,813 | 2,813 | `+$830.13` | `+$830.13` | `0.6812 / 1.8612` | `0.6812 / 1.8612` |
| Test 2 (`cost_1.5x`) | 2,813 | 2,813 | `-$5,849.35` | `-$5,849.35` | `0.0647 / 0.8241` | `0.0647 / 0.8241` |
| Test 2 (`cost_2x`) | 2,813 | 2,813 | `-$13,182.37` | `-$13,182.37` | `-0.6766 / -0.0987` | `-0.6766 / -0.0987` |
| Test 4 (random control) | 2,813 | 2,813 | diff `+0.65%` (`p=0.001`) | control `-0.60%` (`p=0.001`) | — | — |
| Test 5 (`not_up`) | 1,274 | 1,274 | `-$2,685.17` | `-$2,685.17` | `-0.7677 / -0.6868` | `-0.7677 / -0.6868` |
| Test 5 (`unreadable`) | 365 | 365 | `+$2,891.09` | `+$2,891.09` | `0.4646 / 0.3056` | `0.4646 / 0.3056` |
| Test 6 (jumps no filing) | 18,859 | 18,859 | `-$126,035.49` | `-$126,035.49` | `-1.5826 / -4.9230` | `-1.5826 / -4.9230` |
| Test 8 (factors, invested) | — | — | alpha `+0.55%/yr` | alpha `+0.55%/yr` | `0.7962` | `0.7962` |
| Test 8 (own industry) | — | — | alpha `+0.63%/yr` | alpha `+0.63%/yr` | `1.0165` | `1.0157` |
| Test 9 (SPY + 70% div) | — | — | alpha `+0.46%/yr` | alpha `+0.46%/yr` | `0.5941` | `0.5937` |
| Test 11 (EW per position) | — | — | `+4.72% / +4.05%` | `+4.72% / +4.05%` | `1.1760 / 1.1551` | `1.1760 / 1.1551` |

*Minor diagnostic differences noted (none affects the main rule or verdict):*
1. **Test 7 (`fake_any` — 30-session-shifted placebo):** On real data, E generated `3,890` fake-date trades (`-$26,390.60`, t_spy `-1.59`, t_ew `-2.53`) vs F's `3,844` trades (`-$29,725.60`, t_spy `-1.69`, t_ew `-2.63`), due to minor edge differences in shifted-event overlap/window exclusion (similarly, in Referee G's synthetic `section9.py` check prior to Discovery, `fake_any` had `836` vs `836` trades with 2 swapped placebo trades, `$17.69` diff). Both sides show fake dates strongly underperform.
2. **Test 2 break-even size:** E reports `$1,072` (Fixed net=0) / `$425` (over EW=0); F reports `$1,081` (Fixed) / `$472` (Tiered), due to grid/interpolation method.
3. **`planned_exit_after_the_period` funnel label:** E counts `7` (post-EPS filter); F counts `13` (includes `not_up`/`unreadable` above cut-off). Executed trades match identically (`2,813` vs `2,813`).
4. **Small accounts (random fills):** Minor Monte Carlo seed difference (`10`-slot median `$9,875` vs `$9,775`; `2`-slot median `$628` vs `$621`); deterministic highest-EAR-first fills match to the penny (`$13,024.64` and `$1,707.13`).

## 4. Warnings on Series Stopping Without `delist.parquet` Rows

- **F warning:** `22` thin series stopped before the end of Discovery (`2014-12-19` to `2014-12-30`) with no `delist.parquet` row (`F/series_without_end_row.csv`). **0** had an open main trade and **0** were in the EW basket at the time.
- **E fact:** `169` series (`98` silent `>20` sessions) stopped without a `delist.parquet` row across the loaded window; `without_loss_for_unknown_endings` produces byte-identical profit (`$1,483.661784`) and alpha t (`0.808802 / 1.732982`).
