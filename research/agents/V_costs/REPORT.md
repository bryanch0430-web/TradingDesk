# Check of agent K (trading costs)

Agent V_costs, 2026-12-28. CONFIRMED = I opened the source or ran the code. UNCONFIRMED = not proven by me.
"Half-spread" = cost per side. Two sources below publish FULL spreads; I halved them where stated.

## 1. Answer

- **K's fees are right.** I read the IBKR Hong Kong pages again and recomputed all 864 rows with my own code: no mismatch.
- **K's spread figures are the weak part, and better sources exist.** K wrote that no modern source gives the spread at the open. There are two:
  one for the opening auction by company size, one for the first minutes of trading in large stocks.
- **One cost number for "the open" is not enough. The order type decides:**
  - Market-on-open order filled in the auction: K's 1x is too high for a typical S&P 500 stock.
  - Market order in the first five minutes: K's 1x was too low for large stocks in 2016 (10.6 bps per side against 2.6-4.9).
  - Market order from about 09:35-09:40: K's factor 2 fits large stocks. For mid and small stocks I found nothing.
- **Do not double the spreads for 2005-2009.** Measured spreads in 2006 were 1.0-1.4 times the 2010-2016 level; in 2008 1.5-1.7 times.
- **Do not estimate each stock's spread from daily highs and lows.** For S&P 500 stocks this gives about ten times the measured spread.
- **The price files are split-adjusted.** For 14% of the stocks alive in December 2020 the real price cannot be rebuilt from the file.

## 2. Verdicts

| Id | Verdict | Short reason |
|---|---|---|
| K1 | UPHELD | Rates read again on the HK page; own code gives the same USD amounts |
| K2 | UPHELD | All five exchange pages read again; every value matches |
| K3 | UPHELD, one wording fix | All 29 SEC rates and the TAF rates match. "0.61 bps" holds only at a share price of 5 or more |
| K4 | UPHELD | Honest gap, no effect |
| K5 | UPHELD | Page read again. Incomplete: buying without converting creates a USD loan at 5.64% a year |
| K6 | UPHELD | IBKR and two IRS pages read. But `engine.py` already withholds the 30%, so do not subtract it twice |
| K7 | UPHELD | Table 9 read again; it is a half-spread (stated under Table 7) |
| K8 | PARTLY | Arithmetic right; inputs for the open are off, in both directions |
| K9 | UPHELD | Reproduced |
| K10 | UPHELD, now CONFIRMED | Files are split-adjusted; some splits are not listed |
| K11 | PARTLY | Tiered minimum of 0.70 was still there on 2014-01-22 |
| K12 | PARTLY | 2010-2020 is usable; the doubling for 2005-2009 and the "better" method are not |
| K13 | UPHELD | Page read again; the unconfirmed parts stay unconfirmed |
| K14 | UPHELD | Incident file exists; no saved page with that table is left |

## 3. Fees (K1, K2, K5)

Sources, opened by me on 2026-12-28: https://www.interactivebrokers.com.hk/en/pricing/commissions-stocks.php , the five exchange fee pages under
https://www.interactivebrokers.com.hk/en/accounts/fees/ , https://www.interactivebrokers.com.hk/en/pricing/commissions-spot-currencies.php .

`v1_fees.py` (own code, exact fractions, own spread rule) against `K_costs/cost_table.csv`: **864 rows, 0 mismatches.** This proves K's arithmetic, not K's spread assumptions.

| Price | Fixed, round trip | Tiered, round trip (Nasdaq auction) |
|---:|---:|---:|
| 5 | 2.64 USD (20.6 bps) | 2.74 (21.4) |
| 10 | 2.05 (16.0) | 1.38 (10.8) |
| 25 | 2.04 (16.0) | 0.91 (7.1) |
| 50 | 2.03 (16.2) | 0.82 (6.5) |
| 100 | 2.03 (16.9) | 0.77 (6.4) |
| 400 | 2.03 (16.9) | 0.74 (6.1) |

Tiered becomes cheaper at 6.65 with the Nasdaq auction rate (CONFIRMED). With the NYSE rate it is already cheaper at 5.

**Is the exchange fee inside the Fixed price?** Still open. Note 2 of the page ("plus the applicable exchange ... fees") is attached to the maximum charge of both plans.
But the Fixed column lists regulatory fees only, and IBKR's page of 2014-01-22 says the flat rate includes exchange fees. If it were charged, it would add
6 bps per round trip at a price of 5 and 0.6 bps at 50. The first real fill will show it.

**Not in K's numbers: the loan.** The HK page https://www.interactivebrokers.com.hk/en/trading/margin-rates.php shows 5.640% a year on USD loans up to 100,000.
A margin account that holds only HKD and buys a US stock without converting pays about 0.46% over 30 days and 1.39% over 90 days. That is more than most
costs in K's tables. Convert once, or model the interest. How this account is set up was not checked.

## 4. Spread at the open (K8)

### Opening auction (market-on-open order)
Goyal, Jegadeesh and Wu, "Price Impact in Closing Auctions, Opening Auctions, and Continuous Markets", manuscript of December 2025 on the JFQA site,
https://jfqa.org/wp-content/uploads/2026/01/25551_Price_Impact.pdf , NYSE and Nasdaq stocks, 2012-2021, Table 5 model A. Model: impact = coefficient x square root of (order / average daily volume).

| Size group in the paper | Impact of an order of 1% of daily volume, NYSE / Nasdaq | USD 1,280 order (my calculation), NYSE / Nasdaq |
|---|---:|---:|
| Large (above the NYSE median) | 13 / 66 bps | daily volume 110M: 0.5 / 2.3 bps; 6M: 2.0 / 9.7 |
| Small (NYSE 20th-50th percentile) | 17 / 114 | 20M: 1.4 / 9.1; 5M: 2.7 / 18.2 |
| Micro (below the 20th percentile) | 33 / 159 | 5M: 5.3 / 25.5; 0.6M: 15.4 / 73.5 |

- The coefficients come from a table that the text extraction scrambled. Only the first one (3.34) is also in the text. The order of rows is taken from the paper's closing-auction table, where the text confirms it.
- A USD 1,280 order is far below the sizes the model was fitted on, so the right column is an extrapolation, not a measurement. It assumes a balanced auction; joining an existing imbalance should cost less.
- The sample holds only stocks with a trade shortly before the open, so mostly the more liquid ones.
- The authors conclude that opening auctions are illiquid and much more expensive than closing auctions. An exit in the closing auction is cheaper.

Reading: K's 1x (large 2.6-4.9 bps, mid 10-21) is on the high side for auction fills in liquid stocks and roughly right for less liquid Nasdaq stocks.
This holds only if the back-test's "open" is the official auction price. I did not check that for the price files.

### Market order after 09:30
Bogousslavsky and Collin-Dufresne, "Liquidity, Volume, and Volatility", draft of December 2019 (published in the Journal of Finance in 2023 under the title "Liquidity, Volume, and Order Imbalance Volatility"),
https://swlb1.aeaweb.org/conference/2020/preliminary/paper/fay8TyZ8 . Figure 9: median effective spread in 5-minute steps, top fifth by market value. I read the values off the chart and halved them.

| Large stocks, bps per side | 2006 | 2016 |
|---|---:|---:|
| Whole day (Table 1) | 2.7 | 1.8 |
| 09:30-09:35 | 5.8 (2.2x) | **10.6 (5.8x)** |
| 09:35-09:40 | 3.8 (1.4x) | 3.5 (1.9x) |
| 10:00-10:05 | 2.5 (1.0x) | 1.9 (1.0x) |

- The first bar may contain the opening auction print itself; the draft does not say. So 5.8x may overstate what a market order pays.
- Two years, large stocks only. **For mid and small stocks the factor stays unknown.**
- Large, Fixed, price 50: round trip 0.37% in the first five minutes (2016) against K's 0.22%. Waiting until about 10:00 brings the spread back to the daily level.

### Spread by size and year
Same draft, Table 1, mean over stock-days, halved by me. Stocks above USD 5 and above USD 100 million; fifths by market value.

| Bps per side | 2006 | 2008 | 2010 | 2012 | 2014 | 2016 |
|---|---:|---:|---:|---:|---:|---:|
| Top fifth | 3.3 | 4.1 | 2.5 | 2.3 | 2.3 | 2.4 |
| Third fifth | 8.0 | 10.7 | 6.8 | 6.4 | 8.1 | 7.5 |
| Bottom fifth (median value about USD 0.2 billion) | 31.4 | 48.3 | 26.4 | 31.3 | 34.8 | 35.2 |

K said no table by market value exists for 2010-2020. This one covers 2002-2017 (even years printed). It supports K's all-day figures for mid stocks. For small stocks K's 10 bps at prices of 30 and above
is low: the bottom fifth averages about 35. At 35 per side, whole day, Fixed, price 50, the round trip is 0.87%; doubled for the open it is 1.57%, not 0.56%.

## 5. 2005-2009 and the "better way" (K12)

- **Doubling is too much.** From the table above: 2006 is 1.40, 1.11 and 0.98 times the 2010-2016 average (top, third, bottom fifth); 2008 is 1.74, 1.48 and 1.51 times. Doubling would lean the test towards rejection.
- K's two anchors are quoted correctly. Hendershott and Menkveld (2014), Table 1: 8.41, 12.46, 16.50, 24.60, 46.12 bps (all five now CONFIRMED). Heston, Korajczyk and Sadka: 1.7 bps for the S&P 500 in May 2008. The second one speaks against the doubling for large stocks.
- **Daily high-low-close estimators fail here.** K recommends Corwin-Schultz or Abdi-Ranaldo with the table as a floor. `v3_lowfreq.py`, development files only, full spread in bps:

| Year | S&P 500 files: Corwin-Schultz | Abdi-Ranaldo | Abdi-Ranaldo, monthly correction | Measured from trades, top fifth | SPY: Corwin-Schultz |
|---|---:|---:|---:|---:|---:|
| 2006 | 56 | 61 | 40 | 6.7 | 22 |
| 2008 | 128 | 143 | 92 | 8.3 | 72 |
| 2012 | 54 | 61 | 38 | 4.7 | 23 |
| 2016 | 57 | 65 | 44 | 4.8 | 23 |

  A one-cent spread on SPY was under 1 bp. The groups are not identical (index members against the top fifth), but the gap is 6 to 17 times. Chen and Velikov report the same problem, an upward bias of 25-50 bps after 2003
  (https://www.federalreserve.gov/econres/feds/files/2020039pap.pdf , section 2.2). A floor does not help, because the error is upward.

## 6. Engine and prices (K9, K10)

- `v5_engine.py` runs `research/experiments/engine.py` unchanged on one invented stock with a flat price: Fixed round trip **3.02 USD at a price of 5 and at 50**; Tiered 1.92; with mult=2 exactly double (6.04 and 3.85).
  Fees alone are 2.64 at a price of 5, and with half a tick per side 5.20. The engine has no per-share fee, no tick floor, no whole-share rule and no SEC or TAF fee.
- This matters only if the PEAD test reuses `engine.py`. `research/experiments/pead` is still empty.
- The engine already withholds 30% of dividends (`engine.py:7`, `:35`, `:36`). Do not subtract it a second time.
- `v2_prices.py`: the file shows AAPL at 23.056 on 2014-06-06. Times 28 (the two later splits listed, 7 and 4) this is 645.57, a whole-cent price. So the files are split-adjusted, and listed splits can be undone.
- Of 561 stocks still trading in December 2020, **81 (14%)** have closes that are not whole cents after their last listed split. A later adjustment (a split after 2020, or a spin-off) sits in the price, and `fetch_dev.py` drops
  events after 2020. For these stocks the share count, the per-share fee, any minimum-price rule and "can USD 1,280 buy one share" are all wrong, and the size of the adjustment is knowledge from after 2020.

## 7. History (K3, K11, K13, K14)

- K3: fetched by myself: 05-4214, 2026-04233, 2026-19393, 2024-27764. The other SEC orders and the older TAF filings were checked in K's saved Federal Register copies: all 29 SEC rates are in the texts. Older TAF: 0.000075, 0.000090, 0.000095, 0.000119 and the 2022-2024 steps are in the texts;
  and so is the start value 0.0001 (03-19660 and 04-1760).
- K3 wording: at a share price of 2 the two fees are about 1.2 bps, so "at most 0.61" needs "at a price of 5 or more".
- K11: archive pages I fetched myself: 2014-01-22 (flat rate 0.005, minimum 1.00; cost-plus 0.0035, **minimum 0.70**) and 2016-03-29 (Tiered minimum 0.35). So the 0.70 minimum lasted until at least January 2014. The 2014 page already passes the sales fee on to flat-rate clients; K dates that to 2016.
  The rows for 2005, 2006, 2011, 2013, 2015 and 2019 were read only in K's saved copies, which show no snapshot date. The Internet Archive was offline for part of the session.
- K13: the HK page says fractional shares work on all platforms except the API, from USD 1 or 0.0001 share. It names account types only for Ireland and the UK. The rule about auction orders was not found.

## 8. Missing from K's report

1. **Partnerships.** A foreign seller of a US publicly traded partnership has 10% of the sale proceeds withheld since 2023-01-01 (https://www.irs.gov/individuals/international-taxpayers/partnership-withholding ), and IBKR withholds 37% of distributions
   (https://www.interactivebrokers.com.hk/en/support/tax-nonus-initial.php ). On USD 1,280 that is about USD 128 per sale. Exclude them from the universe. Some exceptions exist; I did not study them.
2. The USD loan interest (section 3).
3. The two spread sources (section 4).

## 9. Suggested settings for the lead

1. Fees: K's schedule, at the real price of the day, whole shares, multiplier 1.
2. Decide the order type first and write it into the preregistration. Auction fill: the 1.5x/2x stress on K's 1x spread is a fair upper test. Market order at 09:30: use at least 10 bps per side for large stocks.
3. Spread by year and size: the table in section 4, not K's doubling. Odd years and the second and fourth fifths are not printed there and must be interpolated.
4. Do not feed daily high-low spread estimates into the test for large stocks.
5. Get split events up to today without prices, or drop price-level rules. This is a holdout question for the lead.

## 10. Not checked

- Spread at the open for mid and small stocks, and on the day after earnings: no source found.
- Whether the "open" in the price files is the official auction price.
- The account's plan, currency setting and any real fill.
- The published Journal of Finance version of the spread paper (only the 2019 draft was read).
- K's reading of the Bacidore-Lipson paper was checked in K's saved copy only (18% and 28% on the NYSE, 2% on Nasdaq are there; the 7% was not looked for). The Novy-Marx and Velikov line (more than 50 bps on average) is in K's saved copy.

## 11. Files

`v1_fees.py` (fees and 864 rows), `v2_prices.py` (split adjustment), `v3_lowfreq.py` and `v3_output.txt` (daily estimators), `v4_open_cost.py` and `v4_output.txt` (cost at the open), `v5_engine.py` (engine), `h2t.py`, `pdfstreams.py` (helpers), `INCIDENTS.md` (two protocol slips of mine).
Pages and papers: `W/data/research/agents/V_costs/`. Nothing was sent to sec.gov or Yahoo.
