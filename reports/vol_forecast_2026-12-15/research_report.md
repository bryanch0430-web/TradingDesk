# FINAL REPORT (edited): volatility / leveraged-ETF / sizing research for the paper desk

Read-only step. Nothing was built, no repository file was read or written by the editor, and the editor made no web request. Section 3 is an offline evaluation spec only; wiring anything into size, decay, stops or the prompt is a separate, gated step. Paths are repository-relative.

**Source tags**

| Tag | Meaning |
|---|---|
| FT-V | Full text read by a verifier |
| FT-R | Full text read by the reporter only |
| ABS / SNIP / SEC | Abstract only / search snippet only / secondary source |
| DER-V | Derivation or simulation re-derived by a verifier |
| DER-R | Reporter's derivation, not re-derived |
| CODE-V | Desk code read (not run) by a verifier |
| CODE-C | Desk code read by the critic only |
| CTX | Given in the task context; not found in the repository |
| GAP-FT / GAP-ABS / GAP-SNIP / GAP-DER | **Gap research, single pass**: full text / abstract / snippet / own derivation or synthetic simulation. Never adversarially verified; ledger status is UNCHECKED. |
| ED | Editor's arithmetic or design choice in this revision; not verified |

Three evidence tiers result: verifier-checked, reporter-only, and gap research (single pass). Anything in sections 3–6 that rests on the third tier says so inline.

---

## 1. PAPER VERDICT

Gong & Müller (2026), *J. Empirical Finance* 88:101729. Unchanged from the draft; the critic raised nothing here.

| Finding | Page | Tag |
|---|---|---|
| Random-forest classifier on 172 technical indicators; trained on global stocks 1981–2004, tuned on ETFs 2005–2010, applied unchanged monthly to about 9,000 equity ETFs | pp. 2, 5–6 | FT-R |
| Top-minus-bottom decile 0.76%/month gross (t=2.76), 2011–2022; Carhart alpha 0.59% (t=2.00) | Table 2, p. 7 | FT-V |
| Shortest horizon tested is one month | p. 7, Fig. 5 p. 8 | FT-V |
| US-focus ETFs 0.48% (t=1.60) | Table 4, p. 10 | FT-V |
| High-liquidity ETFs 0.52% (t=1.29) | Table 6, p. 13 | FT-V |
| Stock-trained models fail on bond ETFs (random forest −0.12%, t=−0.33) | Table 8, p. 14 | FT-V |
| Commodity ETFs excluded; leveraged, inverse and crypto funds never mentioned | pp. 3, 15 | FT-V |
| 2023–24, the only post-design window: 1.31%/month, t=1.44 | Table A.6, p. 18 | FT-V |
| Momentum and past-return groups rank ETFs; stand-alone trend (t 1.55 / 1.29) and volume (t 0.25 / −2.45) groups do not | Table 3 p. 9, Table A.5 p. 18 | FT-V |
| Six-feature logit 0.75% (t=2.78) against the full forest 0.76% | Tables 2, 3, A.5 | FT-V |
| Break-even cost printed as 53 bp and 12 bp | pp. 11–12 | FT-V |
| No multiple-testing correction across about 43 equity long-short specifications; implied gross Sharpe about 0.80 | — | DER-V, in passing |

**Verifier corrections**
- Subgroups: no subgroup difference is tested; the US 95% interval (about −0.11% to +1.07%) contains 0.76%; Table 6 uses a different, undescribed subsample. Read as "no evidence for transfer", not "evidence against".
- 2023–24: factor-adjusted rows of Table A.6 are internally inconsistent; use the raw figure only.
- Trend and volume rows were re-tuned outside the stated grid.
- Simple versus complex: XGBoost earns 0.83% (t=3.36); the standard error is about 0.28%/month, so the paper cannot rank models; the six features are not a momentum set.
- Break-even: the cited formula has no leading factor of two; defensible figures are 13–26 bp (full replacement) and 3–6 bp (50% sticky).

**Transfers:** nothing buildable. Three evaluation habits (the transfer claim paper-20 is UNCHECKED; its numbers are verified): always include the simplest baseline; fix the model then judge once on an untouched window; check a pooled model per asset class.

**Does not transfer:** monthly horizon against intraday to 3 days; 26 symbols in 12 themes cannot form deciles; bond funds fail and metals / crypto are absent; no daily-reset mechanics; long-short construction; needs a tree learner, an indicator library and a vendor stock panel (ruled out by the no-install rule); it forecasts return rank only, so it is neither evidence for nor against any variance forecast.

---

## 2. EVIDENCE TABLE

### 2a. Credible out-of-sample evidence at intraday to 5 days

| Approach | Evidence strength | Horizon | Data needed (desk has it?) | Verification |
|---|---|---|---|---|
| Log, square-root or WLS HAR against a level HAR: 1-day QLIKE about 6–16% lower | Strong, on 5-minute RV with 1,000-day windows | 1 / 5 / 22 d | 5-minute RV history: **no** | range_vol-04 CONFIRMED; -13 PARTLY ("not linear in variance", not "log specifically") |
| Daily-range HAR against RV-HAR: the range costs +13–16% QLIKE at 1 d, +9–20% at 5 d | Strong; three equity indices | 1 / 5 / 22 d | Daily OHLC: **yes** | range_vol-04 CONFIRMED (FT-V) |
| Signed prior-day return in a log-HAR: S&P 500 1-day QLIKE ratio 0.9585. The cross-index range is withheld (see note below). | Moderate; 5-minute RV, equity indices only | 1 d | Daily returns: **yes** | FT-V (Kambouroudis Table 2); range_vol-14 UNCHECKED |
| Own-underlying implied-vol index inside a log-HAR: S&P 500 ratio 0.8093. Not better than the leverage variants in a minority of the indices studied. No 5-day test. | Strong at 1 d on equity indices with 5-minute RV | 1 d | IV index series: **unverified at runtime** (tsfm-19 UNCHECKED) | tsfm-14 PARTLY |
| Tuned single exponential smoother on log RV beats HAR(1,5,22) at 1 day in log-MSE on stock indices; estimated decay averages 0.62 against the conventional 0.94; the 0.94 smoother is about 20–45% worse than the tuned one on most series | Mixed: one working paper; MSE in logs; HAR unusually weak there; 5-minute RV | 1 d only | 5-minute RV: **no**; the idea transfers to the OHLC proxy only by derivation | GAP-FT (Proietti 2015), gap research, single pass; UNCHECKED |
| Estimated EWMA on realized covariances (decay 0.921) beats HAR on QLIKE (14.105 vs 14.382), loses on squared-error loss (12.379 vs 12.305) | Mixed; 10 stocks, multivariate, no significance reported | 1 d only | Realized measures: **no** | GAP-FT (Bollerslev–Patton–Quaedvlieg WP), single pass; UNCHECKED |
| Separate overnight and open-to-close volatility models beat a single daily ARCH out of sample, by a small margin | Mixed; 280 US stocks 2000–2009 | 1 d | Daily open/close: **yes** | GAP-FT (Blanc et al.), single pass; UNCHECKED |
| Pooled coefficients across assets | Mixed (7.1, range_vol-10 and -20) | 1 d, 20 d | Daily OHLC: **yes** | range_vol-10 PARTLY; contrary FT finding |
| Rest-of-day return predicts the last 30 minutes: S&P futures 6.18 bp and Russell 6.00 bp per 1%; on prior-day negative-gamma days 6.63 against 0.82 | Strong statistically; gross; futures to May 2020 | Last 30 min; partial reversal over 1–3 d | Real-time 15:30 return and dealer gamma: **no** | CONFIRMED (FT-V); letf-12 PARTLY |
| Index-level daily and weekly reversal since about 2000: MAC(5) −0.036 (t=−2.11) | Strong descriptively; ends 2016 | 1–5 d | Daily closes: **yes**, but undetectable in 290 bars (SE about 0.059) | CONFIRMED (FT-V) |
| Daily-reset decay identity (Avellaneda–Zhang) | Exact | Any | Daily bars plus fee and rate: **yes** | letf-01, -02 CONFIRMED |
| Leveraged-fund rebalance demand A×(L²−L)×r; creations offset 14–51% (US equity funds 2006–2014) | Strong on mechanics; price effect small and transitory | Near the reset | Fund assets: partial | letf-10, -14 CONFIRMED |
| Any dynamic vol model against a static one for a vol-targeted position: +29 bps/yr; rolling RV to HAR about +2 bps | Strong, at 20 d on 5-minute RV | 20 d; 1 d in two preprints | — | sizing-05, -06 CONFIRMED |

Note on withheld ranges: the draft quoted cross-index ranges for a nine-index study. The critic recalls (unchecked) that the index set may include a Nasdaq-100 row. The editor cannot confirm the endpoints, so only the named S&P 500 figures are kept. The orchestrator should not restate the ranges without checking the rows.

### 2b. No credible evidence at the desk's horizon or data

| Approach | What exists | Verification |
|---|---|---|
| Range-HAR against EWMA on the same range proxy | 1 d: nothing found. 5 d: one unreviewed preprint, descriptive EWMA row, no test. No readable source gives an out-of-sample decay for an EWMA fed with Parkinson or Garman-Klass variance. | range_vol-06 CONFIRMED; -09 PARTLY; gap2-13 GAP-ABS negative finding, single pass |
| HAR against a tuned EWMA at 5 days; HExp against a single tuned EWMA at any horizon | Nothing found. The HExp source has no single-EWMA column and tests 20 days only. | gap2-12 GAP-FT, gap2-13, single pass |
| Updating the day's variance forecast after the open (gap plus opening range) | No out-of-sample study found after about 20 searches; in-sample kernel evidence only | gap4-10 GAP-SNIP, single pass |
| Session share of variance for gold, silver, Treasury and bitcoin funds | No usable published number; equity-only figures exist | gap4-13, -14 single pass |
| Underlying-scaled against own-fund vol forecast | No study found | letf-08 UNCHECKED |
| Foundation models for volatility | Best margin about 4.1% QLIKE (5-minute RV, 1,000-day context; the draft's 1.6% was refuted, see 7.2). No daily-OHLC test. | tsfm-01, -02 CONFIRMED; -03, -06 PARTLY |
| Foundation models or ML for direction | No skill against no-change on S&P futures at 5–120 min; stock results die under a per-position cost | PARTLY / CONFIRMED |
| HMM or jump-model regimes | Months-long regimes, 2,000–3,000-day fits; no test against VIX or MA trend | tsfm-08 CONFIRMED; -11 UNCHECKED |
| VIX term-structure slope | In-sample only at 1 d (adj. R² 0.009) | tsfm-12 CONFIRMED |
| Technical rules, MA alignment | Fail in 1987–96 out of sample and on S&P futures (adjusted p 0.90) | PARTLY |
| First-half-hour momentum | Unstable; pooled out-of-sample R² −1.71% on equity futures | PARTLY |
| Pre-FOMC drift | Gone after 2015 (ABS); 2011–2023 about 20 bp the night before, reverting (FT-V) | CONFIRMED |
| Stops as a return source; sigma multiples; sqrt-time scaling of stops; take-profit | Abstract-level only; no empirical calibration found | sizing-11, -12 CONFIRMED at ABS; -14 PARTLY |
| Implied vol alone at 1 d | Worst forecaster in nearly all indices of one study, but it is a 30-day index rescaled; horizon-matched IV untested | sizing-16 PARTLY; tsfm-16 CONFIRMED |
| Vol-targeting alpha | Negative in 72 of 103 real-time strategies; two abstract-level counter-examples | sizing-02 UNCHECKED |
| The ETF paper | Monthly only | Section 1 |

---

## 3. VOLATILITY MODEL

### 3.1 Does the literature expect a range-based HAR to beat EWMA?

**No expectation can be stated, at either horizon, and no size.**

- **1 day.** No like-for-like out-of-sample comparison on a range proxy was found (reporter, four verifier searches, and gap research). The nearest evidence points the other way: with a precise variance input a tuned single smoother matched or beat HAR at 1 day, loss-dependently (GAP-FT, single pass: log-MSE in Proietti; QLIKE but not squared error in Bollerslev–Patton–Quaedvlieg).
- **5 days.** One unreviewed preprint (Appiah et al., arXiv 2611.38494, FT-V): per-instrument log-HAR beats EWMA-GK(0.94) by 0.024–0.037 absolute QLIKE units, target without the gap, at least 1,008 days per instrument, descriptive EWMA row, no paired test. The gap cannot be converted to a ratio. Nothing found against a tuned EWMA.
- **The comparison baseline matters more than the model.** A 0.94 decay is the convention for squared returns. The desk proxy is far less noisy in logs (simulated noise variance 0.24–0.36 for gap² + GK at overnight share 0.1–0.4, against 4.93 for a squared return; GAP-DER). A local-level derivation, calibrated on equity-index estimates, puts the log-domain decay for the desk proxy near 0.72–0.75 with a sensitivity envelope of 0.57–0.82 (GAP-DER, evidence strength WEAK, single pass). Level-domain published estimates are slower (0.921). A 20-day mean has a centre of mass of about 9.5 days against about 3 days for decay 0.75.
- **The desk's first build** (CTX; not found in the repository): 0.954 (1 d) and 0.901 (5 d) against the same-proxy 20-day mean. On 147 dates the 5-day figure does not exclude a true ratio of 1 (DER-V). The first-build breadth failure (16–18 of 26) is nearly uninformative: probability about 0.22 under a true 5% gain against about 0.12 under none (GAP-DER, assumed calibration). Record that build as **inconclusive**, not negative.

Plain answer: a range-based HAR may well only reproduce a faster EWMA. The build's central question is HAR against a fast EWMA on the same proxy, which the first build never asked.

### 3.2 Design decisions

- Forecast per fund. Evaluate by underlying (12 underlyings; bull, inverse and 1x funds of one underlying form one cluster).
- Pooled coefficients are the gated form. A per-fund-coefficient variant of C4 is a **reported, non-gating row** wherever a fund has at least 500 training rows (the draft's "sample-size necessity" argument does not hold on long back-history; evidence on pooling is mixed).
- Group-level forecasting (proxy / L²) is not a candidate: daily tracking is verified for US equity index funds only, and the metals 2x funds reset at 13:25/13:30 ET on a futures subindex.
- Refit daily (FT-V).
- Offline only. `event_desk/har_vol.py` is imported only by its own test (CODE-V); nothing consumes it. It contains no evaluation code and no evaluation script or first-build number was found in tracked files (CODE-C).

### 3.3 Common definitions

**Inputs.** The existing loader returns auto-adjusted bars rounded to 4 decimals (CODE-C), so there is no separate unadjusted close and the draft's AdjClose/Close recipe cannot be implemented. Use the loader's adjusted O, H, L, C as returned. The loader file also contains a second vendor client, so "one vendor for every bar" is unverified; record the vendor per bar. Audit every split, reverse-split and distribution date for spurious gaps. Run the `data-quality-check` skill on any newly pulled data first.

**Proxy** (formula matches the existing module; handling does not, see below):
- o = ln(O_t / C_{t−1}); u = ln(H/O); d = ln(L/O); c = ln(C/O); r = o + c.
- GK = 0.5·(u−d)² − 0.3863·c². S = max(GK, 0) is the **session variance**. **V = o² + S** is the **full-day variance**.
- Floor both at ε = 1e-4 × the fund's expanding median.
- Invalid bars (H < max(O,C), L > min(O,C), non-positive price, |o| > 1.0) are dropped and counted; windows of 5 and 22 are over valid bars; report the count per fund.
- These three handling rules are the new harness's frozen settings. The existing module differs: absolute floor 1e-8, silent skipping, and exp(s²/2) instead of residual smearing (CODE-C). Do not describe the harness as "the same as the module".

**Targets:** for X ∈ {S, V}: Y₁ = X_{t+1}; Y₅ = mean(X_{t+1..t+5}); Y₃ = mean(X_{t+1..t+3}) (descriptive; 3·Y₃ on V is the cumulative for decay).

**Shared pieces:** LR_{i,t} = expanding mean of X_i through t (minimum 60). A fund enters once it has 120 valid days. Training rows at origin t are origins s with s+h ≤ t.

**Level correction (identical for every log-domain model, ED following gap2-15):** K_t = mean over funds and training origins of Y_h / (uncorrected forecast), winsorised at its 99th percentile, estimated on training rows only. Forecast = uncorrected forecast × K_t.

### 3.4 Candidate set (6)

The wired 20-day close-to-close variance is a seventh, non-candidate **incumbent row** scored on the same targets (see 3.6 item 9).

| # | Name | Specification | Estimated parameters | Basis |
|---|---|---|---|---|
| C1 | EWMA(0.94), mandated baseline | f_t = 0.94·f_{t−1} + 0.06·X_t, levels. Initialise at the mean of the first 22 X. Same per-day f for every h. | 0 | Mandated. range_vol-19 and sizing-19 UNCHECKED. |
| C2 | ROLL20, mandated baseline | f_t = mean(X_{t−19..t}) | 0 | Mandated; like-for-like with the first build. |
| C3 | Fast log-EWMA(0.75) | m_t = 0.75·m_{t−1} + 0.25·ln X_t; initialise at the mean of the first 22 ln X; forecast = exp(m_t)·K_t. Same decay at every h. | 0 (one level scalar) | Gap research, single pass: derivation gives 0.72–0.75, envelope 0.57–0.82, strength WEAK. The decay is fixed from outside evidence and never tuned on test data. |
| C4 | Pooled centered log-HAR(1,5,22) | See 3.5 | 4 per h | range_vol-11 (in passing), -13 PARTLY, -10 PARTLY |
| C5 | C4 plus a signed-return term | See 3.5 | 5 per h | HAR-L S&P 500 ratio 0.9585 (FT-V; 5-minute RV). The sign flip for inverse funds is an untested inference. |
| C6 | Pooled centered HExp | See 3.5 | 3 per h | range_vol-11 (in passing): HExp 49.2% against HAR 46.2% at 20 d only. Never tested against a single tuned EWMA (gap2-12, single pass). The weight form is an own adaptation. |

Changes from the draft: the fixed 50/50 HAR/EWMA(0.94) combination is dropped (it is an EWMA mixture, and the slot is needed for C3). C5 is a full challenger; the C5-versus-C4 nested contrast is reported descriptively. This removes the draft's contradiction between 3.5 and 3.6.

**Descriptive side rows, never gating:** level EWMA at 0.90, 0.92 and 0.97; log EWMA at 0.65 and 0.85; a recursively chosen decay (grid 0.50–0.97, step 0.01, chosen on data strictly before each origin, pooled, minimum 100 days) with its path reported; the per-fund-coefficient C4; C6's component weights. If C6's weight sits on its two fastest components, report it as equivalent to a single EWMA.

### 3.5 Specifications for C4, C5 and C6

**C4.** x1 = ln X_t; x5 = ln mean(X_{t−4..t}); x22 = ln mean(X_{t−21..t}). Pooled OLS, one coefficient vector, separate per h and per target:
ln Y_h − ln LR = b0 + b1(x1 − ln LR) + b5(x5 − ln LR) + b22(x22 − ln LR) + e.
Forecast = LR · exp(fit) · K_t. Insanity filter: a forecast outside the min–max of that fund's past Y_h is replaced by LR.

**C5.** Add γ·n1, n1 = min(s_i·r_{i,t}, 0) / √LR_{i,t}; s_i = −1 for inverse funds, +1 otherwise. γ is pooled over the seven equity-linked underlyings and fixed at 0 for gold, silver, Treasury and crypto funds.

**C6.** x = X/LR. For centre of mass c ∈ {1, 5, 25}: E_c(t) = ρ_c·E_c(t−1) + (1−ρ_c)·x_t, ρ = 0.5, 0.8333, 0.9615; initialise at the mean of the first 22 x. Pooled WLS without intercept, weights 1/max(E₅, 0.25): Y_h/LR − 1 = Σβ_c(E_c − 1) + e. Forecast = LR·(1 + Σβ_c(E_c − 1)), floored at 0.1·LR, plus the insanity filter.

**Dropped:** MEM / range-GARCH (weak support); the 50/50 combination; HARQ, jump and semivariance terms (need intraday data); group-level proxy pooling; HAR plus implied-vol index (conditional on Q5); any foundation model (needs installs). Raw own-fund gap² as a separate regressor is not added: two studies found it unhelpful and overnight returns are far fatter-tailed than intraday (kurtosis 62.6 against 12.9; GAP-FT, single pass).

### 3.6 Evaluation protocol to pre-register

This replaces the draft's gate. Items marked (gap) rest on gap research, single pass.

1. **Two targets, each tied to a use.** (gap)
   - **Gate S, session variance S at h=1:** governs any figure used for same-day entries that exit before the close. Those trades do not bear the gap.
   - **Gate V, full-day variance V at h=1, with h=5 not worse:** governs holds that cross a close, and the decay estimate.
   - h=3 is descriptive. A model may pass one gate and not the other.
2. **Loss.** QLIKE = Y/f − ln(Y/f) − 1 is the only gating loss. MSE on Y/LR is reported, never gates.
3. **Design.** Expanding window, daily refit, every setting in 3.3–3.5 frozen in writing before any test loss is computed.
4. **One statistic** (gap; the aggregation both published panel frameworks prescribe, GAP-FT). For date t: average the loss within each underlying over its funds present that day, then average over the underlyings present that day, giving L̄_model,t and L̄_base,t. d_t = L̄_base,t − L̄_model,t. The reported ratio is Σ_t L̄_model,t / Σ_t L̄_base,t with the **same weighting**. An underlying enters on the first date one of its funds has 120 valid days. This fixes the estimand for staggered inceptions; the crypto underlyings are inside the statistic from their entry date. Sensitivity rows: the balanced sub-panel of funds present throughout, and the plain equal-fund daily mean.
5. **Test.** One-sided H0: E[d_t] ≤ 0. **Both** of the following must reject:
   - a HAC Diebold-Mariano t-test on d_t (Bartlett kernel, lag = max(10, 2h, block length below));
   - a whole-date circular block bootstrap of the studentised mean of d_t, block 10 for h=1 and 22 for h=5, at least 9,999 draws.
   - This reverses the draft, which made the DM test descriptive. Reason: the un-studentised ratio bootstrap was 2–4 times oversized under heavy-tailed proxy noise while the HAC test stayed at or below nominal (GAP-DER, assumed calibration). The verifier-checked result that a Newey-West DM test rejects a true null 8–14% of the time at nominal 5% (DER-V) and the gap-3 single-look figure of 0.057–0.074 at 252 dates are not reconciled with that; they used different data-generating processes. Hence: calibrate lag, block and critical value on a synthetic null before unblinding, with the synthetic null built from the already-seen 147 dates or from assumed parameters, **never** from the confirmatory sample.
6. **Baselines.** A challenger must beat C1 **and** C2. A regression challenger (C4–C6) must also beat C3 by the same test to be preferred over it; otherwise, if C3 passes, C3 wins.
7. **Multiplicity.** Holm across the four challengers C3–C6 within each gate; the two gates split alpha 0.025 each (Bonferroni). Family-wise size over four correlated challengers was only bounded in gap research (6–8% benign, 12–17% pessimistic, at nominal 5%), not simulated.
8. **Decision rule.** Adopt a challenger for a gate only if:
   - the test in item 5 rejects against C1 and against C2 at the Holm-adjusted level;
   - the point ratio is below 1.00. There is **no** 0.95 threshold. A threshold set at the hoped-for gain passes about half the time at any sample size (GAP-DER; analytic). 5% is the planning effect only;
   - Gate V only: the h=5 ratio against C1 is below 1;
   - level guard: pooled mean(Y/f) within 0.9–1.1 at h=1 and h=5 (and h=3 for Gate V);
   - winner = lowest QLIKE among passers; within 1%, fewer parameters wins.
   The level guard's effect on size and power is not simulated.
9. **Inconclusive or fail.** Nothing is wired and **the incumbent 20-day close-to-close figure stays** (the draft's "keep the lower of C1 and C2" was wrong: neither is wired). Any later proposal to replace the incumbent needs its own comparison on a common target, plus a per-fund check of mean V against mean squared close-to-close return (reset-to-reset for the metals 2x funds). Garman-Klass is biased low in discrete time and the truncation and floor push up; the size of the net bias for trending leveraged funds was not researched (gap 5, open).
10. **Diagnostics, never gating.** Count of the 12 underlyings with ratio below 1; the four asset-class block ratios (equity, metals, Treasuries, crypto); per-fund ratios; within-pair gaps as a data-quality flag; share of fund-days with Y > 1.5625·f; first half against second half; ratio after dropping the 5 dates with the largest |d_t|; funds with overnight share above 0.5 as a block. The draft's 9-of-12 and four-block breadth gates are removed: no published test prescribes a count rule, the count behaves like far fewer than 12 or 26 independent votes, and a high bar costs up to 25 points of power when gains are uneven (GAP-FT for the first point, GAP-DER for the rest). The draft's "low-overnight-share fallback" pass path is removed; Gate S replaces it.
11. **Sample needed.**
    - The 147 dates of 2026 are seen. They may debug code, feed the synthetic null and be used to measure the planning input s1 (below). They can never confirm.
    - Size-adjusted power on 147 dates, 26 assets (DER-V, synthetic): 5% gain 0.35–0.65 at 1 day and 0.08–0.18 at 5 days; 10% gain at 5 days 0.17–0.43.
    - The draft's "about 600 unseen dates" came from the nominal power table and is withdrawn.
    - Gap research, single pass, assumed calibration, a **different** compound rule (pooled ratio bootstrap at the Holm worst-case level plus an 18-of-26 ticker count): pass rate for a true 5% gain 0.30 (150 dates), 0.54 (300), 0.84 (600), 0.97 (1,000); across calibrations at 600 dates 0.34–0.96; for a true 10% gain 0.89 at 150 dates and at least 0.84 at 300+ in all but the pessimistic case. **The gate written above has not been simulated; its size and power are unknown.**
    - Planning formula (GAP-DER): dates for 80% power at one-sided 0.0125 ≈ 9.5 × (s1/δ)², s1 = sd of the pooled loss ratio × √T. With the assumed s1 ≈ 0.40: about 610 dates for 5%, about 150 for 10%. At 0.00625 per comparison (two gates) the constant is larger; not computed. s1 must be measured on the seen dates before committing.
    - h=5: no feasible sample confirms a 5% gain, so h=5 stays "not worse".
12. **Where the confirmatory dates come from is not settled** (Q2). Both sources have defects:
    - **Back-history** before the roughly 290-day window. Clean only if the loss differential is independent across the two periods. With a slowly drifting edge an earlier-block 5% test rejected 18–31% unconditionally and 27–61% given a favourable later block; an embargo of 22–66 days removed little (GAP-DER, illustrative drift sizes). The specification was chosen knowing later data and literature covering the same years. If used: freeze first, re-estimate coefficients recursively inside the block only, embargo at least 22 days plus the horizon, and report it as **supporting evidence**, not combined with any other p-value. The crypto funds' short history (launch year unverified) makes the earlier block a smaller panel.
    - **Forward dates.** All fall after 2026-12-04, i.e. under the 23/5 session, where the vendor's daily open/high/low definition is unconfirmed (Q3). About 252 forward days detect a gain near 10%, not 5%. Repeated looks need a pre-committed schedule: naive 1.96 at each look gives 13–23% overall false positives in theory and 16–36% with an estimated HAC variance (GAP-DER). An O'Brien-Fleming-shaped schedule (looks at 63/126/189/252 days, |z| 4.05 / 2.86 / 2.34 / 2.03) kept power but realised size was 0.056–0.092. Those boundaries are two-sided and not adapted to a one-sided test, Holm, two baselines or two gates; no primary source derives them for this statistic. Treat as a starting point to recalibrate, not as final.
    - "Single look" therefore applies to a back-history run only. Forward shadow-logging is legitimate only under a frozen look schedule.
13. **Skills.** Run `backtest-check` on every harness output before any ratio or verdict is trusted or reported.

---

## 4. LEVERAGED-ETF NUMBERS

### 4.1 Drag approximation

**The coefficients are correct.** From Avellaneda–Zhang, (b²−b)/2 × underlying variance equals (L−1)/(2L) × σ_etf² for bull funds and (L+1)/(2L) × σ_etf² for inverse funds: 1/3 and 2/3 for ±3x, 1/4 and 3/4 for ±2x (FT-V; algebra DER-V). `event_desk/analytics.py` line 86 uses exactly this (CODE-V). Higher-order understatement at crisis volatility is 1–8% (DER-V).

What the number means and omits:
1. It is a flat-path log shortfall, not an expected loss: fund N-day return minus b × underlying return ≈ ((b²−b)/2)·(R² − V); zero mean for uncorrelated returns, positive in trends, negative in chop (DER-V). Opposite-sign outcomes up to about 3–5% at 3–5 days.
2. It is second-order at 1–3 days: 1.7% to 10.4% of the 1-sigma move (DER-V, in passing).
3. Carry is omitted: ((1−b)·r − f)/252 per day (DER-V). Per 1 percentage point of short rate: +3x pays 0.79 bp/day, +2x pays 0.40, −3x is credited 1.59 and −2x 1.19 before any swap or borrow spread. Fee 0.35–0.38 bp/day for the ProShares funds read (0.88–0.95%/yr, FT-V). No short rate and no financing spread was sourced.
4. Decay accrues only across a NAV reset; a round trip between two resets pays none. Intraday effective leverage is (b+x)/(1+x): a +3x fund down 10% runs 3.22, a −3x fund −3.44 (DER-V).
5. Reset times differ:

| Funds | Reset (ET) | Status |
|---|---|---|
| Gold ±2x | 13:30 | Issuer pages, FT-V |
| Silver ±2x | 13:25 | Issuer pages, FT-V |
| Bitcoin +2x, S&P +3x | 16:00 | Issuer pages, FT-V |
| 14 Direxion funds | 16:00 assumed | **Unverified** |
| Treasury pair | 16:00 assumed; early close on bond-market early-close days | SNIP only |

Gap 6 (Direxion reset times, fees, swap spreads, variance scaling for non-equity funds) returned **no research result**. These stay unverified. `event_desk/rebalance_flow.py` line 21 hard-codes 16:00 for every fund (CODE-V). The reset time has changed before (2014 filing, FT-V), so it should be a per-fund config value with an as-of date and an "unverified" flag where applicable.

### 4.2 Own-vol versus underlying-vol forecasting

- No study compares the two (letf-08 UNCHECKED).
- Close-to-close they are the same quantity for US equity index funds 2006–2011: slope about 1.00, asset-weighted R² at least 0.99, with a wide per-fund spread (minimum R² 0.730) (FT-V). Nothing is verified for gold, silver, Treasury or crypto funds.
- Recommendation: forecast each fund's own variance, cluster by underlying in evaluation. Group pooling stays open (Q7).

### 4.3 Funds with a near-24-hour underlying, and the session/overnight split

- **The gap² term erodes the proxy's efficiency.** Efficiency against the squared close-to-close return by overnight share f (DER-V re-run): 8.8× at 0.10, 8.5× at 0.20, 5.8× at 0.35, 3.6× at 0.50, 1.84× at 0.73, 1.20× at 0.91.
- **Shares.** Verified only for equities, and old: overnight about 26% of close-to-close variance for S&P 500 stocks 2000–2009 (GAP-DER arithmetic on a full-text table), so full-day sigma ≈ 1.16 × session sigma. A uniform-clock benchmark for a 24/7 underlying gives overnight 0.73 and a ratio of 1.92 (GAP-DER). Bitcoin's actual share is probably about 0.55–0.65 on weekdays (SEC press summary plus verifier arithmetic). Gold, silver, Treasuries and ether: no usable published figure; the one Treasury source places the largest half-hour (08:30 releases) inside an ETF's overnight gap (GAP-FT, 1994 cash market, WEAK).
- **Consequence.** Sizing or stopping a same-day trade from full-day sigma overstates its risk by roughly 15% for equity funds and possibly 60–90% for the 24/7 funds. This is why 3.6 has a separate Gate S.
- **Weekends.** For a 24/7 underlying a Friday-close to Monday-open gap spans 65.5 hours against 17.5 for a weeknight: 3.74× the gap variance at an even clock rate (GAP-DER). The true multiple is lower by an unmeasured weekend discount (snippet-level figures only; not used). For equity funds a weekend adds little (snippet-level; a non-trading-day HAR adjustment improved QLIKE by 1.41% on equity indices, GAP-ABS). A freely fitted per-fund weekend multiple from about 58 weekends has a 95% band of roughly ×0.66–×1.51 even under normality (GAP-DER), so do not fit one per fund.
- **Actions, all measurement, none wired:** per underlying, from existing daily bars, measure mean(o²)/mean(V), with bootstrap intervals and a winsorised version; split Monday / post-holiday gaps from others; for the Treasury pair split release days from others (dates only, no Nasdaq-100 product involved).
- Any post-open update of the day's forecast (gap plus opening range) is unproven; shadow-log only. Two weeks of delayed 5-minute bars cannot support an intraday variance profile.

### 4.4 Rebalance flow

- A×(L²−L)×r with signed leverage is already in the desk code and both pair members add (CODE-V).
- The 0.5 / 0.64 / 0.85 multipliers are the reporter's extrapolation. Show the flow as an upper bound with the published 14–51% average offset (US equity funds 2006–2014).
- Expected drift for a 3x US equity fund is about 18 bp per 1% rest-of-day move: gross, conditional on prior-day negative gamma the desk cannot observe, and partly reversed (−0.15 next day, t=−1.70; −0.29 over two days) (FT-V).
- For gold and silver the window is the last half hour of the futures session, 13:00–13:30 and 12:55–13:25 ET: gold 1.09, silver 2.93 (FT-V). Treasury futures end at 15:00 ET.
- Not an entry signal with delayed bars (letf-15 UNCHECKED).

---

## 5. SIZING AND STOPS

### 5.1 Which horizon drives what

| Quantity | Driver | Status |
|---|---|---|
| Size, same-day entry exiting before the close | 1-day **session** sigma (from S), computed once at entry | Gap research, single pass; unwired; needs Gate S and the 4.3 measurement first |
| Size, hold crossing a close | 1-day **full-day** sigma (from V); weekend handling for 24/7 funds is open | Unwired |
| Decay | Cumulative full-day variance over the resets actually crossed: zero if none, 3·f₃ for a 3-day hold. Decay error is about twice the vol error (−20% vol gives −36% decay, DER-V), so the level guard matters as much as QLIKE. | DER-V |
| Stop distance | k × the sigma matching the hold. Scaling by √(time remaining or held) is **unproven**: it assumes variance accrues evenly through the session, which published intraday profiles contradict qualitatively (reverse-J shape, GAP-FT) and no profile numbers are available. Present it as a rough reference only. | No evidence |

Do not re-size on refresh: with the full spread charged, a perfect 1-day forecast is −95.4 bp/yr against Log-HAR (FT-V).

Until Gate S exists, the desk keeps sizing same-day entries from the full-day figure. That errs toward smaller size and wider stops; it is conservative, not correct.

### 5.2 Is a better forecast economically meaningful?

**For return, barely. Its value is risk control and correct decay and stop inputs.**

- Utility mapping: about 200 bps of utility per unit of QLIKE at Sharpe 0.4 and risk aversion 2 (DER-V). The draft applied this to the first-build ratios against the close-to-close baseline (0.936, 0.838), a cross-proxy comparison that this report's own AVOID list forbids. Using the like-for-like ratios instead (0.954 and 0.901; CTX, not found in the repository, and the first build is inconclusive) and a base QLIKE of 0.2–0.6: about 2–6 bps/yr at 1 day and 4–12 at 5 days, or about 1–3 and 2–7 after ×0.6 for the 0.75%/day budget (ED arithmetic; unverified inputs). Order of magnitude: single-digit basis points a year, conditional on a positive edge.
- Published anchors (5-minute RV settings): static to 21-day rolling +29 bps; 21-day RV to HAR about +2 bps; a 5.7% QLIKE cut at 1 day +6.6 bps (FT-V). The "+45.5 bp perfect-forecast" figure is zero-cost only and is not a bound.
- A "5% QLIKE gain" on a noisy daily proxy is a large forecast improvement: most of the measured loss is irreducible proxy noise (in the gap simulation 0.32 of 0.40), so a 5% cut in total loss needs roughly a 24% cut in the forecast-error part (GAP-DER, assumed calibration).
- **The cap often decides the size.** Size = min(cap room, 0.75%/vol), so the cap binds whenever forecast daily vol is below 3% with full room (CODE-V: `event_desk/portfolio_risk.py` lines 146 and 258, `event_desk/agent.py` line 235). Measuring how often it binds is the cheapest go/no-go (section 6, rank 1).
- Under-forecasting is the costly direction; the asymmetry is definition-dependent: 2.25× for equal 20% arithmetic errors, 1.49× for equal log errors, symmetric in realized risk (DER-V).
- An upward-only rule, max(model, baseline), is safe. Tail benefit by error correlation: P(realized risk > 1.25× target) falls from 13.2% to 4.8% at correlation 0.5, 7.9% at 0.8, 10.5% at 0.95; a plain +5% inflation gives 8.7% (DER-V). Both arguments must be on the same scale (the module's `vol_20d_proxy_pct`, not the close-to-close figure), and there are two sizing paths: `event_desk/analytics.py` lines 90–94 and `event_desk/portfolio_risk.py` lines 257–258 (CODE-V).
- Resting on UNCHECKED claims: vol targeting is risk control and not alpha (sizing-02, -03); edge uncertainty dominates vol error by about 10:1 (sizing-15).

### 5.3 Stops

- Noise-touch rate for a stop k sigmas away over T days is 2Φ(−k/√T): 31.7% at k=1, 13.4% at 1.5, 4.6% at 2 over a full day; a 20% vol under-forecast lifts a 2-sigma stop to 11.0% (DER-V). This is a driftless even-accrual model; see the caveat in 5.1.
- The prompt line "stop near one implied sigma" (`event_desk/agent.py` lines 235–236 and 277–278) is inconsistent: the implied sigma's horizon follows the event calendar, so the same-day touch rate runs from about 68% (h=0.25 d) and 41% (h=1) to 15% (h=3) and 3% (h=7) (CODE-V and DER-V).
- No empirical calibration of k or of take-profit rules exists. Calibrate from the desk's own excursion log, which requires the 5-minute bars to be archived; today they roll off after about two weeks.

### 5.4 Implied move

- `event_desk/implied_move.py` line 83 scales by √(h/365) in calendar days. Against a per-trading-day sigma the mismatch is √(h·252/365): 0.83 at h=1, 1.44 at h=3, 2.2 at h=7 (CODE-V).
- Do not replace the realized forecast with implied at 1 day. An event-day upward override is UNVERIFIED.
- The implied move is not stored, so a horizon-matched implied regressor can never be tested until it is archived.

**Every change to size, stop, decay, fee/carry lines or anything the trading model reads needs the `trading-safety-review` skill, explicit user approval and a desk restart.** No exceptions for "display-only" items.

---

## 6. OTHER ADDITIONS

Ranked by value per effort, simple version first. All use data the desk has, with no installs. Nothing here may start without the user's scope confirmation (Q1).

| Rank | Addition | Effort | Safety review | Basis |
|---|---|---|---|---|
| 1 | Offline go/no-go measurements, before any harness | Small | No (read-only analysis, no wiring) | tsfm-20 CONFIRMED; letf-18 PARTLY; gap1-15, gap2 and gap4 recommendations (single pass) |
| 2 | Implied-move unit fix | Small | **Yes** (feeds stop guidance) | sizing-17 CONFIRMED |
| 3 | Decay block rewrite, per-fund reset-time config, context-label text fixes | Small | **Yes** (changes prompt inputs; touches fee/carry handling) | letf-01, -02, -06, -17 CONFIRMED; -03 PARTLY |
| 4 | Stop guidance rewrite | Medium | **Yes**; prompt bump and restart | sizing-14 PARTLY |
| 5 | Forward archive of delayed 5-minute bars and the option-implied move | Small | No prompt change, but it writes desk data: user approval and a restart needed | Critic gap 5; gap4 recommendation 3 (single pass) |

Details:
1. **Go/no-go measurements** (in this order; stop if the first says the forecast cannot matter):
   - share of fund-days where the 25% cap binds, and the distribution of the size change between the incumbent and any candidate on uncapped days; the user sets the materiality threshold (Q9);
   - overnight variance share per underlying (4.3);
   - s1: recompute the per-date losses on the seen 147 dates and block-bootstrap the pooled loss ratio; convert with T ≈ 9.5 × (s1/δ)²;
   - first-order autocorrelation of the differenced log proxy by family, as a check on the 0.75 decay (implied decay solves ρ1 = −θ/(1+θ²)); on seen dates only, recorded before any confirmatory run.
   Then, and only then, the harness of section 3.
2. **Implied-move unit fix.** Express the implied sigma per trading day and show its horizon.
3. **Decay block.** Keep the coefficients; label "flat/chop-case shortfall; a trend adds back"; add the carry line per 1% of short rate and the 1-sigma N-day reference; show zero when no reset is crossed; per-fund reset time with as-of date and an "unverified" flag for the Direxion funds and the Treasury pair. Text labels: rebalance flow "upper bound, context only, partly reverses"; K-line alert expectancies "descriptive, n = …"; a calendar flag for FOMC, CPI and employment days as a volatility flag with no directional tilt (partly UNCHECKED; the module computes no returns).
4. **Stop guidance.** Replace "near one implied sigma" with k × the hold-matched sigma and the noise-touch table, marked as a reference model; log each trade's maximum adverse and favourable excursion in sigma units.
5. **Archive.** Save the rolling 5-minute window and the implied move daily so that a realized-variance target, an intraday profile, the excursion log and an implied regressor become testable later. Bars are delayed 15–20 minutes; that is fine for an archive. A valid test of a late-day effect still needs about 1,000–1,900 sessions (DER-V).

### AVOID

**Models:** any time-series foundation model (no-install rule; small or absent margins); the paper's random forest and 172 indicators; daily-feature ML direction classifiers; HMM or jump-model regime flips as triggers; VIX term structure, breadth or credit lead-lag as signals; a HAR/EWMA(0.94) mixture presented as a new model.

**Evaluation:**
- gating on MSE; gating on a single un-studentised ratio bootstrap or a single short-lag HAC p-value;
- a point loss-ratio threshold set at the hoped-for effect;
- a ticker-count or underlying-count breadth gate; per-asset or per-cluster tests that ignore cross-sectional dependence (published size 45–80% under factor dependence, GAP-FT);
- treating the 147 seen dates, or any re-score of them, as confirmation; reading the first-build breadth result as negative;
- tuning the EWMA decay, weighting, block length, target or sample start after seeing test losses;
- comparing QLIKE ratios across proxies or against published RV-based ratios;
- back-transforming a log-domain forecast with a bare exp() before QLIKE;
- combining a back-history p-value with a forward one as if independent; reading forward results at 1.96 on every look;
- quoting the gap-research power numbers as desk-specific before s1 is measured.

**Sizing and stops:** letting a lower model forecast raise size or tighten a stop; re-sizing on every refresh; max(model, close-to-close) across mixed scales; raw implied vol as the 1-day forecast; any tilt long into FOMC; treating √time stop scaling or a post-open update as validated.

**Leveraged-fund handling:** decay as an expected loss or charged to same-session round trips; a 16:00 reset for every fund; hard haircut multipliers on flow; flow as an entry signal; the equity overnight share applied to metals, Treasury or crypto funds; a 3× calendar weekend multiple on equity funds; a freely fitted per-fund weekend multiple.

**Numbers not to quote:** 0.76%/month as a desk edge; the 53 bp break-even; "+45.5 bp" as a ceiling; the Barbon et al. figures (UNVERIFIABLE); "about 600 dates"; the snippet-level figures (75% of volatility in the session, weekend at 75% of weekday, 10% weekend variance, decay-by-horizon values); the invalid Student-t rows of the gap simulation; the cross-index ranges withheld in 2a.

**Inputs:** any Nasdaq-100-linked input, including its volatility index and that index's row in any published table; vendor volatility-index bars without a data-quality pass (UNCHECKED).

---

## 7. CLAIMS LEDGER

Load-bearing claims only. "In passing" = a verifier checked without issuing a verdict.

### 7.1 Verifier-tier claims

**Paper**

| Claim | Status | Correction or note |
|---|---|---|
| paper-05 headline 0.76% (t=2.76) | CONFIRMED | 0.64% (t=1.96) for 2016–22 is prose-only |
| paper-06 shortest horizon one month | CONFIRMED | Fig. 5 itself not seen |
| paper-07 group results | CONFIRMED | Trend and volume rows post-hoc re-tuned |
| paper-08 simple matches complex | PARTLY | Forest-specific; no difference test; features are not momentum |
| paper-09 US-focus 0.48% (t=1.60) | CONFIRMED | Insignificance, not a smaller effect |
| paper-10 high-liquidity 0.52% (t=1.29) | CONFIRMED | Different undescribed subsample |
| paper-11 turnover and break-even as printed | CONFIRMED | — |
| paper-12 break-even overstated | CONFIRMED | 13–26 bp and 3–6 bp |
| paper-13 2023–24 result | CONFIRMED | Raw figures only |
| paper-15 bond ETFs fail | CONFIRMED | Stock-trained model only |
| paper-18 bias assessment | In passing | Rest UNCHECKED |
| paper-19, -20 transfer assessment | UNCHECKED | "NEGATIVE" labels overstated |

**Range volatility** (weakest-verified area: 2 of 10 checked claims confirmed, 10 never checked)

| Claim | Status | Correction or note |
|---|---|---|
| range_vol-01 range ≈ RV from about 5 returns | UNCHECKED | Parkinson and GK efficiency constants re-derived |
| range_vol-03 proxy noise; proxy-only ratios | PARTLY | GK biased low in discrete time; the four first-build ratios not in the repo |
| range_vol-04 range-HAR penalty | CONFIRMED | Two tables disagree for one index |
| range_vol-06 preprint HAR versus EWMA-GK | CONFIRMED | Absolute units; per-instrument; at least 1,008 days |
| range_vol-07 EWMA within 0.005 of GARCH | PARTLY | Look-ahead normalisation. Not used. |
| range_vol-09 expected edge "a few percent" | PARTLY | Size unknown |
| range_vol-10 pooling better | PARTLY | Not significant within any class; 20-day R² |
| range_vol-11 centering, HExp, filter, gap² | In passing | Numbers hold; 20-day horizon only |
| range_vol-12 short windows cost up to 20% | PARTLY | Not used |
| range_vol-13 log versus level; smearing; filter | PARTLY | Reductions 6–16% |
| range_vol-14 leverage terms (Corsi–Reno) | UNCHECKED | Supported by FT-V HAR-L instead |
| range_vol-15 QLIKE and MSE robust | In passing | — |
| range_vol-16 QLIKE ≈ c_proxy + s²/2 | PARTLY | Formula drops a term |
| range_vol-17 date-averaged panel test | Method UNCHECKED by a verifier | Supported at source by gap1-01/-02 (GAP-FT, single pass) |
| range_vol-18 power | PARTLY | Nominal table not usable; "600 dates" withdrawn |
| range_vol-19 EWMA decay grid | UNCHECKED | Gap research found no range-EWMA decay in the literature |
| range_vol-20 no study under 1,000 days | Contradicted | A 630-day study exists; per-stock slightly ahead of pooled |

**Leveraged ETFs**

| Claim | Status | Correction or note |
|---|---|---|
| letf-01 Avellaneda–Zhang formula | CONFIRMED | — |
| letf-02 desk coefficients right | CONFIRMED | Understatement 1–8% |
| letf-03 flat-path shortfall | PARTLY | Opposite sign up to about 3–5% |
| letf-04 drag second-order | In passing | — |
| letf-05 carry omitted | In passing | Direxion fees and financing spreads unverified |
| letf-06 no decay between resets | CONFIRMED | 16:00 verified for two funds only |
| letf-07 fund variance = b² × underlying | PARTLY | US equity index funds 2006–2011 only |
| letf-08 forecast per underlying group | UNCHECKED | — |
| letf-09 breadth double-counted | UNCHECKED | Consistent with gap1-13 (single pass) |
| letf-10 rebalance formula | CONFIRMED | In desk code |
| letf-12 last-30-minute effect | PARTLY | 6.18 / 6.00; silver 2.93; partial reversal |
| letf-14 creations offset | CONFIRMED | Fixed multipliers are extrapolation |
| letf-15 not an entry signal | UNCHECKED | — |
| letf-17 metals reset 13:30 / 13:25 | CONFIRMED | Has changed historically |
| letf-18 proxy efficiency collapses | PARTLY | Closed-form corrected |

**Sizing**

| Claim | Status | Correction or note |
|---|---|---|
| sizing-02 no alpha out of sample | UNCHECKED | Two counter-examples at abstract level |
| sizing-03 tail control robust | UNCHECKED | — |
| sizing-05 utility table | CONFIRMED | — |
| sizing-06 1-day model differences | CONFIRMED | — |
| sizing-07 QLIKE to bps | Re-derived, no verdict | Now applied to like-for-like ratios only (ED) |
| sizing-08 asymmetry | PARTLY | 2.25× is definition-specific |
| sizing-09 QLIKE matches the sizing loss | UNCHECKED | — |
| sizing-10 max rule | PARTLY | "Halves" only at correlation 0.5 |
| sizing-11, -12 stops literature | CONFIRMED (ABS) | Conditions unread |
| sizing-14 noise-touch | PARTLY | Horizon-dependent |
| sizing-15 edge error dominates | UNCHECKED | — |
| sizing-16 implied versus HAR | PARTLY | 30-day index rescaled |
| sizing-17 unit mismatch | CONFIRMED | √(h·252/365) |
| sizing-18 decay needs cumulative variance | PARTLY | Module unused; proxy differs from close-to-close |
| sizing-19 EWMA is hard to beat | UNCHECKED | Partly supported at 1 day by gap2-2 and gap2-5 (single pass, loss-dependent) |

**Direction**

| Claim | Status | Note |
|---|---|---|
| imom-rest-of-day; imom-gamma-conditioning | CONFIRMED | Barbon figures UNVERIFIABLE |
| index-reversal | CONFIRMED | Ends 2016 |
| technical-data-snooping | PARTLY | — |
| ml-daily-features | CONFIRMED | — |
| tsfm-daily-stocks-large; tsfm-index-futures-intraday | PARTLY | — |
| fomc-drift-decay | CONFIRMED | — |
| local-power | PARTLY | Session counts 3.5–5× too low |

**Foundation models and regimes**

| Claim | Status | Note |
|---|---|---|
| tsfm-01, -02 | CONFIRMED | Loss-specific; zero-cost column only |
| tsfm-03, -06 | PARTLY | See 7.3 |
| tsfm-08 | CONFIRMED | No significance test |
| tsfm-11, -17, -19 | UNCHECKED | — |
| tsfm-12 | CONFIRMED | — |
| tsfm-14 HAR plus IV | PARTLY | Not uniformly better than leverage variants |
| tsfm-15, -16, -20 | CONFIRMED | — |

### 7.2 Gap-research claims (single pass; every row is UNCHECKED by a verifier)

| Claim | Read level | Used for |
|---|---|---|
| gap1-01, -02: both panel frameworks prescribe a DM test on the per-date cross-sectional mean loss differential with a HAC variance; valid for small N and strong dependence | GAP-FT | 3.6 items 4–5 |
| gap1-03: short HAC lags over-reject with persistent loss differentials (11–13% at T=1,000 in one design) | GAP-FT (prose, not table cells) | Lag and block choice |
| gap1-04: no published breadth rule; un-decorrelated cluster tests oversized | GAP-FT | Breadth demoted |
| gap1-05: QLIKE is the higher-power loss | GAP-FT | Single gating loss |
| gap1-06: Patton 2011; Romano–Wolf stepdown | GAP-SNIP | Not used |
| gap1-07 to -15: synthetic size and power of a compound rule; threshold-at-effect is a coin flip; breadth behaviour; planning formula | GAP-DER, assumed calibration; MC error up to 0.016 | 3.6 items 8, 10, 11. Not the gate as written. Student-t rows invalid, excluded. |
| gap2-1 to -3: tuned smoother on log RV, decay 0.62 average; beats HAR at 1 day in log-MSE; 0.94 is 20–45% worse | GAP-FT; strength MIXED for the HAR comparison; unclear whether the constant was re-estimated per window | 3.1; C3 |
| gap2-4, -5: level-domain decay 0.921; EWMA beats HAR on QLIKE, loses on squared error | GAP-FT | 3.1; side row 0.92 |
| gap2-6: HEAVY gains 0.29–0.47 | GAP-FT, garbled table | Not used |
| gap2-7: local-level steady-state gain κ = (−q + √(q²+4q))/2 | GAP-DER (standard result, numerically checked) | C3 |
| gap2-8: log-proxy noise variances | GAP-DER simulation | 3.1 |
| gap2-9: decay 0.72–0.75, envelope 0.57–0.82 | GAP-DER, WEAK; borrowed equity-index calibration | C3's fixed decay |
| gap2-10: 5-day optimum only 0.00–0.02 slower | GAP-DER | Same decay at both horizons |
| gap2-11, -14 | GAP-SNIP (summariser output) | Not used |
| gap2-12, -13: negative findings on HExp and on range-EWMA decay | GAP-FT / GAP-ABS | 2b; C6 framing |
| gap2-15: log back-transform bias | GAP-DER | Common level correction |
| gap3-01 to -04: fixed-sample tests invalid under repeated looks; anytime-valid methods need bounded scores or are unproved under serial correlation | GAP-FT (two via summariser) | 3.6 item 12 |
| gap3-05 to -08: look-schedule false-positive rates and boundaries | GAP-DER; two-sided; no primary source for the DM case | 3.6 item 12, as a starting point |
| gap3-09 to -11: split-point and window mining inflate size (15–25% at nominal 5%) | GAP-FT | Freeze-everything rule |
| gap3-12 to -14: backward validation clean only under independence | GAP-DER, illustrative drift | 3.6 item 12; Q2 |
| gap3-15 to -17: unbalanced panels allowed; weighting is an estimand choice; asset-day pooling 54% size | GAP-FT / GAP-DER | 3.6 item 4 |
| gap3-18, -19 | GAP-SNIP | Not used |
| gap4-01: separate overnight / session models win out of sample, modestly | GAP-FT, MIXED | Gate S |
| gap4-02: equity overnight share about 26% | GAP-DER from a full-text table | 4.3 |
| gap4-05, -06: overnight kurtosis 62.6 vs 12.9; a gap's effect confined to the next session | GAP-FT | No raw gap² regressor |
| gap4-07 to -09: own-gap terms unhelpful; target definition can flip a result | GAP-FT (4 stocks) / GAP-ABS | Two gates |
| gap4-10: no study of a post-open update | GAP-SNIP negative | "Unproven" label |
| gap4-11, -12: intraday-profile gains 2–7% QLIKE; reverse-J shape | GAP-FT | Stop caveat |
| gap4-13, -14: Treasury and metals shares unknown | GAP-FT (1994) / negative | Measure, do not assume |
| gap4-17, -18, -21: clock benchmarks; weekend multiple; estimation precision | GAP-DER, WEAK | 4.3 |
| gap4-03, -04, -15, -16, -19, -20, -22 | GAP-SNIP / GAP-ABS | Context only; figures not quoted as fact |
| gap4-23: effective leverage after an intraday move | GAP-DER | Same identity as 4.1 item 4; not a new finding |

### 7.3 Refuted or withdrawn statements (dropped from the reasoning)

| Statement | Correction |
|---|---|
| "Every HAR study used at least 1,000 days" | A 630-day-window study exists |
| "Pooled is the only defensible choice" | Evidence mixed; per-fund variant now reported |
| "Weekly refit" | Refit daily |
| "Expected HAR edge is a few percent" | Unknown |
| "EWMA(0.94) within 0.005 of GARCH" | That row is a fitted regression |
| "Jump and semivariance variants are 18–26% worse" | Mostly a scale-estimation effect |
| "TTM needs at least 512 bars and is worse at 256" | Shorter branches exist |
| "Best foundation-model margin anywhere is 1.6%" | About 4.1%; table 2b corrected |
| "HAR-IV beats every non-IV variant" | False in a minority of the indices |
| "No Lag-Llama return study"; "No post-2019 FOMC evidence" | Both exist |
| "1.0048 is the best blind MAE ratio" | Point ratio 1.007 |
| "End-of-day flow does not apply to metals"; "gold and silver effect is a quarter of equity" | Effect sits at 12:55–13:30 ET; silver is 2.93 |
| "3 × 4.18 = 12.5 bp for a 3x US fund" | About 18 bp |
| "The max rule roughly halves the tail" | Only at correlation 0.5 |
| "A one-sigma stop is touched 32% of the time" | 3% to 68% by horizon |
| "135 / 567 sessions suffice" | About 1,000–1,900 |
| "Brock et al. fail the Reality Check" | In-sample result survives |
| "Paper break-even 53 bp" | 13–26 bp |
| **Withdrawn in this edit:** "at least about 600 unseen dates" | From the nominal table; replaced by 3.6 item 11 |
| "Point QLIKE ratio ≤ 0.95 as a pass condition" | Caps the pass rate near one half at a true 5% gain |
| "9 of 12 groups and four blocks ≤ 1.00 as a gate" | No published basis; demoted to diagnostics |
| "Newey-West DM descriptive only; un-studentised ratio bootstrap gates" | Both tests required, calibrated on a synthetic null |
| "C4 tested only as a nested contrast" alongside "C4 in the Holm family" | One role: full challenger (now C5) |
| "Crypto funds reported separately" alongside "crypto block must pass" | Inside the statistic from entry; block ratio is a diagnostic |
| "If inconclusive keep the lower of C1 and C2" | Keep the wired incumbent |
| "Proxy is the same as the existing module" | Formula matches; floor, bar skipping and back-transform differ |
| "a_t = AdjClose/Close" recipe | Not implementable with an auto-adjusted loader |
| "The first build failed" | Inconclusive; underpowered below roughly a 10% gain |
| "Value 4–12 bps/yr, up to 20" built on 0.936 / 0.838 | Cross-proxy; replaced in 5.2 |
| "Ranks 2 and 5 need no safety review" | They change prompt inputs and fee handling; review required |
| "No Nasdaq-100-linked figure appears in this report" | Could not be confirmed for the withheld cross-index ranges |
| "The request was to build as well" | The relayed request in this step is "keep going"; scope is unconfirmed |

---

## 8. OPEN QUESTIONS FOR THE USER

Nothing proceeds on a default. Each row gives the editor's recommendation; the user decides.

| # | Question | Recommendation |
|---|---|---|
| Q1 | **Scope.** May any build start, and how far? The project rules require scope confirmation first; the desk is a live paper desk. | Approve only rank 1 of section 6 first (read-only measurements on a scratch copy, no wiring). Decide on the harness after seeing them. |
| Q2 | **Confirmatory sample.** (a) back-history pulled from the network for 26 funds, single look, reported as supporting evidence because it can be biased by regime drift; (b) forward dates under a frozen look schedule, about a year to detect a gain near 10%, all under the 23/5 session; (c) both, kept separate. | (c), with (a) explicitly labelled supporting. Any pull needs approval, then `data-quality-check` and a split audit, offline location only. |
| Q3 | **23/5 session.** Did the vendor's daily open, high and low change from 2026-12-07? Until confirmed, later dates are a separate segment, which blocks option (b). | Confirm with the vendor before any forward test starts. |
| Q4 | **Minimum effect of interest.** 5% or 10% QLIKE? At 10% roughly 150–300 dates may suffice; at 5% roughly 600 or more (single-pass simulation, assumed calibration). | Choose after s1 is measured. |
| Q5 | **Two gates or one.** Session-variance and full-day gates split alpha and cost power. Is same-day sizing the priority? | Keep both only if the overnight-share measurement shows a material gap for several underlyings; otherwise one gate on V. |
| Q6 | **If a gate passes:** display-only, or upward-only into size? | Display plus shadow log. Wiring needs approval, `trading-safety-review`, both sizing paths changed together, a restart. |
| Q7 | **Implied-vol index as a HAR regressor**, and group-level forecasting. | Not in this build. Never a Nasdaq-100 volatility index. |
| Q8 | **Short rate and financing spread for the carry line.** None sourced. | User-set config constant; until then show carry per 1% of rate. |
| Q9 | **Reset times and fees for the 14 Direxion funds and the Treasury pair** (no research result). | Flag "unverified" in config; user or a later research step reads the issuer documents. |
| Q10 | **Materiality threshold for the cap-binding / size-change check.** | User sets the number before the measurement is read. |
| Q11 | **Where are the first-build losses and ratios?** Not found in tracked files; ignored and hidden paths were not searched. | If not recoverable, recompute on the seen dates and store absolute QLIKE levels. |
| Q12 | **Archive 5-minute bars and the implied move going forward?** | Yes, if approved; it writes desk data and needs a restart. |
| Q13 | **Is the 5-minute macro snapshot real-time or delayed? Unify the two sizing paths?** | Show the data timestamp; leave the sizing paths untouched in this build. |

---

## 9. WHAT THE CRITIC FOUND AND WHAT REMAINS OPEN

**Fixed in this edit**
- The gate: one statistic with a stated weighting; both HAC and studentised whole-date bootstrap tests required; the 0.95 point threshold, the breadth gates and the extra fallback pass path removed; the nominal "600 dates" withdrawn.
- The baseline problem: a fast EWMA on the same proxy (decay fixed at 0.75 from outside evidence) is now a candidate that regression models must beat; the 50/50 mixture is dropped; slower and faster decays are non-gating side rows.
- Contradictions resolved: the signed-return model's role; crypto funds' place in the statistic; the inconclusive branch (incumbent stays); "single look" versus forward logging; per-fund coefficients as a reported row; table 2b's 1.6%; the cross-proxy value range in 5.2; the proxy described as "same as the module"; safety-review flags in section 6.
- Constraint items: every prompt-input or fee-handling change now requires `trading-safety-review`; Q1 and Q2 need confirmation, with no proceed-by-default; `backtest-check` is required on harness output; the cheap go/no-go comes first in the build order; cross-index ranges that might include a Nasdaq-100 row are withheld; absolute local paths removed from the report body.
- Target mismatch: session variance gets its own gate for same-day trades; √time stop scaling and post-open updating are labelled unproven.

**Added from gap research (single pass, not adversarially verified)**
- Panel-test aggregation at source; synthetic size and power of a similar compound rule; the planning formula.
- Evidence that a tuned smoother rivals HAR at 1 day, and a derived decay for the desk proxy.
- Repeated-look inflation and a starting look schedule; the conditions under which back-history is clean.
- Session / overnight split evidence and clock benchmarks for 24/7 underlyings.

**Still open**
1. The gate as written has never been simulated. Its false-positive rate and pass probability are unknown, including the level guard, the two-gate alpha split, a true four-challenger Holm and the 5-day horizon.
2. s1, the autocorrelation of the loss differential and the cross-asset loss correlation are assumed, not measured. The first-build per-date losses were not found, so they must be recomputed on the seen dates.
3. Disagreement on HAC test size (8–14% in the verifier's simulation, at or below nominal in gap 1, 0.057–0.074 in gap 3) is unresolved; only a synthetic-null calibration with the real statistic settles it.
4. The decay 0.75 is a weak derivation borrowed from equity-index realized variance. It may be wrong for gold, silver, Treasury, biotech and crypto underlyings. Whether the test can separate 0.75 from 0.85 at feasible sample sizes is unknown.
5. Whether a tuned EWMA still matches HAR at 5 days: no source found.
6. The confirmatory sample is not chosen (Q2, Q3, Q4). Forward boundaries are not adapted to this one-sided, multi-comparison gate.
7. Gap 5 was not researched: the bias of gap² + truncated Garman-Klass against close-to-close (reset-to-reset) variance for trending, high-volatility funds; the least-biased single-day OHLC estimator; how much a 5-minute realized target would cut the dates needed.
8. Gap 6 returned nothing: Direxion and Treasury-pair reset times and early-close behaviour, expense ratios, swap financing spreads, and whether variance scales with the squared multiple for gold, silver, Treasury and crypto funds.
9. Overnight shares, weekend multiples and intraday variance profiles for the desk's own funds are unmeasured. No published session share exists for the non-equity underlyings.
10. No evidence exists for any stop-distance rule; calibration depends on an archive that does not exist yet.
11. The Nasdaq-100 exposure of the withheld cross-index ranges, and of the "minority of indices" count, was not checked.
12. Process: most reporters, verifiers and gap researchers had no second review. Gap-research scratch scripts and outputs sit in the session scratchpad under `C:\Users\Bryan\AppData\Local\Temp\claude\3455fa822073bd42\253a3727-c278-4662-8183-70f23ee1a257\scratchpad\` (`gap1\gate_mc.py`, `gap1\main.json`, `gap1\sens.json`, `gap1\mix.json`, `gap2_ll.py`, `gap2_noise.py`, `gap3\seq_dm_sim.py`, `gap3\outA.txt`, `gap3\outB.txt`, `gap3\outC.txt`), which a reboot can clear. No repository file was created or changed in any step, and this editing step ran no command and made no web request.