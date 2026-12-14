# Volatility forecast: confirmation run registration

Written 2026-12-15, BEFORE the confirmation data (2018-10-01 .. 2025-10-15) was fetched. Nothing below may change
after the fetch. The run happens once (`scripts/confirm.py`).

## What has been seen (design data, cannot confirm anything)
- 2007-2019 daily bars of 22 funds (`design_hist/`), and the desk's 290-bar cache 2025-10-16 .. 2026-12-10
  (`spent_290/`, 26 funds). The 2026 window has been scored many times (first attempt x5, four designers, four reviewers).
- First attempt (rolling pooled log-HAR) failed its own rule on the 2026 window. Recorded as inconclusive.

## Data and harness
- Confirmation forecast dates: 2020-01-02 .. 2025-10-15; a target window must end by 2025-10-15.
- Source: Yahoo daily bars, auto_adjust=True, same route as the desk. A data-quality check (no losses computed) runs first.
- `scripts/volkit.py`: proxy V = overnight log gap^2 + Garman-Klass; trailing window 290 bars, at least 250 bars of
  history; a fund launched inside the range loses its first 20 bars. Fits use design bars <= 2019-12-31 only.
- Loss: QLIKE. Primary target: V (OHLC proxy). Second target: squared close-to-close log return (floor 2.5e-7).
- Statistic: per date, mean loss within each underlying group (volkit.META), then mean over groups present that day.
  Ratio = sum over dates (model) / sum over dates (baseline).
- Test, one-sided "model has lower loss": BOTH a HAC Diebold-Mariano t (Bartlett, lag max(10, 2h)) AND a studentised
  circular block bootstrap (block 10 at h=1, 22 at h=5, 9,999 draws, seed 20261215) must reject.

## Challengers (two, Holm: the smaller p-value is tested at 0.025, the other at 0.05)
1. `cand_ewma/candidate.py` `ewma_mix3` (PRIMARY: lowest overfitting risk in review; no regression at runtime).
2. `cand_har/candidate.py` `har_lev_fixed`, file unchanged from the design panel (no z floor added).
Not entered: `proxy_pair_comp_har` (18 variants, long contamination after one gap), `combo_ec_har_guard` (guard
parameter is noise; does not beat the plain rolling HAR).

## Decision rule
A challenger is ADOPTED AS BETTER THAN A SIMPLE AVERAGE only if, on the primary target at h=1:
- it rejects (both tests, Holm level; a challenger's p-value = the largest of its p-values across the three simple
  baselines and the two tests) against each of ewma94_ohlc, ewma94_c2c and b20_ohlc, with ratio < 1; and
- at h=5 its ratio against each of the three is < 1; and
- on the second target its ratio against each of the three is < 1 at h=1 and h=5; and
- level guard: mean realised close-to-close variance / mean forecast within 0.90-1.10 at h=1 and h=5.
If both pass, the lower h=1 QLIKE wins; within 1%, ewma_mix3 wins (simpler).

Separately (SIMPLE claim): "an EWMA beats the desk's current 20-day close-to-close figure" holds for ewma94_ohlc or
ewma94_c2c if, against b20_c2c, both tests reject at 0.025 at h=1 with ratio < 1 on BOTH targets, and the h=5 ratio is
< 1 on both targets. If both hold, the one with the lower second-target QLIKE at h=1 is preferred (the consumers
think in close-to-close volatility).

Outcomes: challenger adopted -> candidate for wiring. No challenger but SIMPLE holds -> the EWMA is the candidate for
wiring. Neither -> nothing is wired; the desk's current number stays.
No fund-count rule and no point threshold gate. Diagnostics only: asset-class ratios, per-fund ratios, first/second
half, ratio without the 5 most extreme dates.

## Known limits (stated before the run)
- Back-history is supporting evidence: the designs were chosen knowing the literature and 2026 data. It is not a
  forward test.
- Four crypto funds enter only from 2025 (launch 2024 + 250 bars), so the panel is mostly the 22 older funds.
- ERX/ERY changed from 3x to 2x in March 2020; the proxy is on each fund's own bars so this is a level shift only.
- Wiring anything is a separate step: trading-safety-review first, and the size cap already decides most sizes.
b8ce5713de72b55ee4cedc86c2d09cc0f54f9f1344359b5ddcaecd1f7371a837 *C:/Users/Bryan/AppData/Local/Temp/claude/3455fa822073bd42/253a3727-c278-4662-8183-70f23ee1a257/scratchpad/har2/cand_ewma/candidate.py
33ae2b78458d5edee8caedb97ee64b988a97bc337c32ee0c6920764cf1b28b5e *C:/Users/Bryan/AppData/Local/Temp/claude/3455fa822073bd42/253a3727-c278-4662-8183-70f23ee1a257/scratchpad/har2/cand_har/candidate.py
09be6b1e9a53a1a50aca47717f88fc20d548c9a8b9304008651b0284d914fed0 *C:/Users/Bryan/AppData/Local/Temp/claude/3455fa822073bd42/253a3727-c278-4662-8183-70f23ee1a257/scratchpad/har2/scripts/volkit.py
a285c2c34ccb793b97c96bd52045ce2ea7cd424d423eff7da6acb3d9ce5528db *C:/Users/Bryan/AppData/Local/Temp/claude/3455fa822073bd42/253a3727-c278-4662-8183-70f23ee1a257/scratchpad/har2/scripts/confirm.py

Pre-fetch fix (dry run on design data 2018-07..2019-12 found a block-reshape crash in confirm.py; protocol unchanged).
In confirm.py output dm_t > 0 means the first-named model is better. Final confirm.py hash before fetch:
286a42a4de265ec97e0b54b88e0eced47fe3e36f3feddf639a0f0bd14e0d4aa5
