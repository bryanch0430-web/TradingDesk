# Trading costs for one USD 1,280 round trip in a US stock (IBKR Hong Kong client)

Agent K (trading costs). All web pages were read on 2026-12-28. "CONFIRMED" = the page or document was opened, or the
code was run. "UNCONFIRMED" = seen only in a search result, inferred, or assumed.

## 1. Answer

Round trip = buy + sell, whole shares, no currency conversion. Case A is a floor. Case B is an estimate, and the real cost can be higher.

**Case A, fees only.** Both orders fill in the auction at exactly the price the back-test uses. This is the lower limit, and it is CONFIRMED arithmetic:
0.16-0.21% on Fixed, 0.06-0.21% on Tiered (high end = share price 5).

**Case B, the spread is paid on both sides.** Low end = share price 50 or more, high end = 10 to 25. The 1x spread already contains a doubling for the
open, which is my assumption (section 7), so these totals are UNCONFIRMED estimates.

| Stock group | Fixed, 1x | Fixed, 2x spread | Tiered, 1x | Tiered, 2x spread |
|---|---:|---:|---:|---:|
| Large (S&P 500) | 0.22-0.26% | 0.27-0.36% | 0.12-0.21% | 0.17-0.31% |
| Mid (liquid, not S&P 500) | 0.36-0.57% | 0.55-0.98% | 0.26-0.52% | 0.46-0.93% |
| Small (middle third by volume) | 0.56-1.24% | 0.96-2.31% | 0.46-1.18% | 0.87-2.26% |

At a share price of 5 the 1x figures are 0.41% (large), 0.62% (mid) and 1.28% (small) on Fixed; Tiered is no cheaper there for Nasdaq-listed stocks (NYSE-listed, large: 0.39%).

- **The fees are certain. The spread is not.** Fees are 16-17 bps per round trip on Fixed and 6-11 bps on Tiered at prices
  of 10 and above. For anything outside the S&P 500 the spread is the larger part, and its level at the open is an assumption.
- **Tiered is cheaper from a share price of about 6.65 upward**, by about 1.1 to 1.3 USD per round trip at prices of 25 and above.
- **Auction orders are not free on Tiered.** MOO and MOC cost 0.0010 to 0.0016 USD per share on NYSE and Nasdaq.
- **Currency conversion can cost more than all other fees.** A manual HKD/USD order costs at least USD 2.00, so converting
  before and after every trade adds 0.31%. Keep the money in USD, or use automatic conversion (0.03% each way).
- **Regulatory fees do not matter here.** SEC fee plus TAF was never more than 0.61 bps of a sale since 2005 (share price 5; less at higher prices).
- **Apply the stress multiplier to the spread only**, not to the published fees (section 9).
- **For 2005-2020: use the 2026 fee schedule for every year** (IBKR's Fixed rate and minimum were the same on every archived page opened from January 2006 on). Use the spreads of case B for 2010-2020 and
  double them for 2005-2009. The spread part is a judgement (section 10).

## 2. Which IBKR entity and page apply

- CONFIRMED: residents of Hong Kong are excluded from the group whose accounts open with the US company (notice at the foot of
  the HK stock page). The HK site belongs to Interactive Brokers Hong Kong Limited. So the page to use is
  https://www.interactivebrokers.com.hk/en/pricing/commissions-stocks.php
- CONFIRMED: IBHK keeps US securities with its US affiliate, Interactive Brokers LLC:
  https://www.interactivebrokers.com.hk/en/general/security-investor-protection.php
- CONFIRMED: the US page (https://www.interactivebrokers.com/en/pricing/commissions-stocks.php) shows the same Fixed and Tiered
  rates and the same third-party fees. It also has a commission-free "Lite" column that the HK page does not have.
- Not checked: which plan this account is on now, and any real statement or fill.

## 3. Current fees (2026)

Source for every line unless noted: the HK stock page above. All CONFIRMED on that page.

| Item | Fixed | Tiered (up to 300,000 shares a month) | Side |
|---|---|---|---|
| Commission per share | 0.005 | 0.0035 | both |
| Minimum per order | 1.00 | 0.35 | both |
| Maximum per order | 1% of value | 1% of value (a note lower on the page says 0.5%; neither binds here) | both |
| Exchange fee | included | extra, see section 4 | both |
| Clearing (NSCC/DTC) | included | 0.0002 per share, max 0.5% of value | both |
| Pass-through | none | commission x 0.000175 (NYSE) + commission x 0.00056 (FINRA) | both |
| SEC Section 31 fee | 0.0000206 x value | same | sell |
| FINRA TAF | see below | same | sell |
| Consolidated Audit Trail | 0.000003 per share | same | both |

- TAF: the page shows 0.00 because of a fee holiday from 2026-10-01 to 2026-12-31. The standing 2026 rate is 0.000195 per share,
  maximum 9.79, and no change is planned for 2027 and 2028 (Federal Register 2024-27764 and 2026-19393, CONFIRMED). I use 0.000195.
- The HK "Other Fees" page still shows an SEC fee of 0.00 and a TAF of 0.000166 for option exercises. It is out of date. The SEC order
  for 20.60 per million from 2026-04-04 is Federal Register 2026-04233 (CONFIRMED).
- Fixed and exchange fees: the third-party row for Fixed lists regulatory fees only, and the 2016 and 2019 archived pages say exchange
  fees are included. One footnote on the current page is worded for both columns, so a first MOO fill on Fixed should be checked.
- API: an order sent directly to an exchange through the API cannot use Tiered and costs 0.0075 per share. SMART-routed API orders can use
  Tiered. SMART-routed MOO and MOC orders go to the primary listing exchange. (https://www.interactivebrokers.com.hk/en/accounts/fees/alternate-exchange-commissions.php ,
  https://www.interactivebrokers.com.hk/en/trading/ordertypes.php , CONFIRMED)
- An unfilled order carried to the next day counts as a new order for the minimum. A modified order may be charged a second minimum. (CONFIRMED)

## 4. Auction fees under Tiered

USD per share, stocks at 1.00 or more. Pages: https://www.interactivebrokers.com.hk/en/accounts/fees/ + the file named. CONFIRMED.

| Listing exchange | MOO | MOC | Limit-on-open / limit-on-close | Taking liquidity in normal trading | File |
|---|---:|---:|---:|---:|---|
| Nasdaq | 0.0015 | 0.0016 | 0.0015 / 0.0016 | 0.0030 | INETstkfee.php |
| NYSE | 0.0010 | 0.0010 | 0.0010 / 0.0011 | 0.0030 | NYSEstkfee.php |
| NYSE Arca | 0.0015 | 0.0012 | 0.0006 / 0.0006 | 0.0030 | ARCAstkfee.php |
| NYSE American | 0.0005 | 0.0005 | 0.0005 / 0.0005 | 0.0030 | AMEXstkfee.php |
| Cboe BZX | 0.0013 | 0.0011 | same | 0.0030 | BATSstkfee.php |

The tables below use the Nasdaq rate, the highest one. At a share price of 25 the auction fee is 0.6 bps per side; at 5 it is 3 bps.

## 5. SEC Section 31 fee and FINRA TAF by date

The SEC site was not opened (project rule). The rates come from the SEC orders as published in the Federal Register, whose documents are at
https://www.federalregister.gov/d/<document number>. Machine-readable copies: `sec31_rates.csv` and `taf_rates.csv`.
Both fees apply to sales only. Rates change in the middle of the year, so use the date, not the calendar year.

| Effective | USD per million sold | Date | Federal Register | Note |
|---|---:|---|---|---|
| 2003-04-01 | 46.80 | CONFIRMED | 03-5282 |  |
| 2004-02-22 | 39.00 | CONFIRMED | 03-11091 | stated in 04-4802 |
| 2004-04-01 | 23.40 | CONFIRMED | 04-4802 |  |
| 2005-01-07 | 32.90 | CONFIRMED | 04-10399 | appropriation 2004-12-08 plus 30 days, stated in 05-4214 |
| 2005-04-01 | 41.80 | CONFIRMED | 05-4214 | highest rate of the 2005-2020 period |
| 2006-05-03 | 30.70 | LATEST | 05-8916 | started between 2005-10-01 and 2006-05-03 (in force in 06-4192) |
| 2007-05-07 | 15.30 | LATEST | 06-4192 | started between 2006-10-01 and 2007-05-07 (in force in 07-2194) |
| 2008-01-25 | 11.00 | CONFIRMED | 07-2194 | appropriation 2007-12-26 plus 30 days, stated in E8-4335 |
| 2008-04-01 | 5.60 | CONFIRMED | E8-4335 | still applied 2008-10-01 to 2009-03-31 (E9-4738); the ordered 9.30 for FY2009 was overtaken |
| 2009-05-06 | 25.70 | LATEST | E9-4738 | started between 2009-04-01 and 2009-05-06 (in force in E9-10401) |
| 2010-01-15 | 12.70 | CONFIRMED | E9-10401 | applied from 1/15/10, stated in 2010-4530 |
| 2010-04-01 | 16.90 | CONFIRMED | 2010-4530 |  |
| 2011-05-06 | 19.20 | LATEST | 2010-10491 | started between 2010-10-01 and 2011-05-06 (in force in 2011-10964). The ordered 15.10 for FY2012 never applied (2012-1522) |
| 2012-02-21 | 18.00 | CONFIRMED | 2012-1522 |  |
| 2012-04-01 | 22.40 | CONFIRMED | 2012-5453 |  |
| 2013-05-25 | 17.40 | CONFIRMED | 2013-10194 |  |
| 2014-03-18 | 22.10 | CONFIRMED | 2014-03575 |  |
| 2015-02-14 | 18.40 | CONFIRMED | 2015-00858 |  |
| 2016-02-16 | 21.80 | CONFIRMED | 2016-00406 |  |
| 2017-07-04 | 23.10 | CONFIRMED | 2017-11555 |  |
| 2018-05-22 | 13.00 | CONFIRMED | 2018-08339 |  |
| 2019-04-16 | 20.70 | CONFIRMED | 2019-04800 |  |
| 2020-02-18 | 22.10 | CONFIRMED | 2020-00423 |  |
| 2021-02-25 | 5.10 | CONFIRMED | 2021-01341 |  |
| 2022-05-14 | 22.90 | CONFIRMED | 2022-07881 |  |
| 2023-02-27 | 8.00 | CONFIRMED | 2023-01578 |  |
| 2024-05-22 | 27.80 | CONFIRMED | 2024-08512 |  |
| 2025-05-14 | 0.00 | CONFIRMED | 2025-06214 |  |
| 2026-04-04 | 20.60 | CONFIRMED | 2026-04233 | current |

All rates are CONFIRMED. LATEST means the order gives a rule (30 days after the yearly budget law), and the day shown is the first document that
calls the rate current; the true start is earlier.

| TAF effective | USD per share sold | Cap per trade | Date | Source | Note |
|---|---:|---:|---|---|---|
| 2003-08-04 | 0.0001 | 10.00 | LATEST | 03-19660 | date the approval was published; start day not seen |
| 2004-12-01 | 0.000075 | 3.75 | UNCONFIRMED | 04-1760; 2011-10716 | derived: approved 2004-10-01, proposed start on the first day of the month after 30 days |
| 2011-07-01 | 0.000090 | 4.50 | CONFIRMED | 2011-10716; 2011-33589 |  |
| 2012-03-01 | 0.000095 | 4.75 | CONFIRMED | 2012-15806 |  |
| 2012-07-01 | 0.000119 | 5.95 | CONFIRMED | 2012-15806 | intended date stated in 2012-15806; rate still current in 2020-23141 |
| 2022-01-01 | 0.000130 | 6.49 | CONFIRMED | 2020-23141 | calendar-year schedule |
| 2023-01-01 | 0.000145 | 7.27 | CONFIRMED | 2020-23141 |  |
| 2024-01-01 | 0.000166 | 8.30 | CONFIRMED | 2020-23141; 2024-27764 | unchanged in 2025 |
| 2026-01-01 | 0.000195 | 9.79 | CONFIRMED | 2024-27764; 2026-19393 | unchanged planned for 2027 and 2028 |
| 2026-10-01 | 0 | 0 | CONFIRMED | SR-FINRA-2026-021 (not opened, finra.org blocks scripts) | fee holiday to 2026-12-31, footnote 3 of the IBKR HK stock page |
| 2027-01-01 | 0.000195 | 9.79 | CONFIRMED | 2026-19393 | after the holiday; 2027 and 2028 listed as no change |

Effect on a sale of 1,280 (`rates_output.md`): at most 0.61 bps at a share price of 5 and 0.44 bps at 50, since 2005. The highest SEC rate in
2005-2020 was 41.80 per million (from April 2005), which is USD 0.054. An error here cannot change any PEAD result.

## 6. Currency, dividends, fractional shares

**Currency (CONFIRMED,** https://www.interactivebrokers.com.hk/en/pricing/commissions-spot-currencies.php **)**

| Method | One conversion | Before and after every trade |
|---|---:|---:|
| Keep USD in the account | 0 | 0 |
| Automatic conversion, about 0.03% on the rate, no commission | 0.38 USD (0.03%) | 0.77 USD (0.06%) |
| Manual order, 0.2 bps with a minimum of USD 2.00 | 2.00 USD (0.156%) | 4.00 USD (0.313%) |

The manual cost excludes the bid-ask spread of the currency pair. Charge conversion once to the account, not to each trade. Whether automatic conversion
is switched on for this account, and whether it applies to a margin account, is UNCONFIRMED.

**Dividend tax.** US tax of 30% is withheld on dividends (CONFIRMED: https://www.interactivebrokers.com.hk/en/support/tax-nonus-initial.php and
https://www.irs.gov/individuals/international-taxpayers/nra-withholding). Hong Kong has no entry in the IRS treaty list, and IRS Publication 901 states that the
treaty with China does not cover Hong Kong (CONFIRMED: https://www.irs.gov/businesses/international-businesses/united-states-income-tax-treaties-a-to-z ,
https://www.irs.gov/publications/p901). This is a reduction of the return, not a trading cost. A back-test on dividend-adjusted prices credits the whole
dividend, so subtract 30% of it. Arithmetic: a 2% yearly yield costs 0.05% over 30 days and 0.15% over 90 days.

**Fractional shares**
- CONFIRMED (https://www.interactivebrokers.com.hk/en/trading/fractional-trading.php): advertised on the HK site, from USD 1 or 0.0001 share, not through the API, only certain
  order types, usually with an IBKR affiliate on the other side of the trade.
- UNCONFIRMED: whether Hong Kong accounts are eligible. The account-type row of that page names only Ireland and the UK.
- UNCONFIRMED: a search result for an IBKR help page says at-the-open and at-the-close orders do not support fractional shares. The page itself returned "403 Forbidden".
- UNCONFIRMED: the fee note for fractional shares is unclear. Read literally, a purely fractional trade costs 1% of its value. IBKR's examples are trades of 5 USD or less.
- **Use whole shares.** 1,280 buys 3 shares at 400 (6% left idle) and nothing above 1,280. A price ceiling removes some stocks, so the back-test needs the same rule.

## 7. Half-spreads: what the sources say

**Main source, CONFIRMED.** SEC proposal "Order Competition Rule", Federal Register 2022-27617, Table 9: average effective half-spread of marketable orders under USD 200,000, first
quarter of 2022, by group. No single stock is shown. https://www.federalregister.gov/d/2022-27617

| My label | SEC group | Price under 30 | 30 to 100 | 100 and more |
|---|---|---:|---:|---:|
| large | S&P 500 | 2.47 | 1.32 | 1.50 |
| mid | not S&P 500, top third by share volume | 10.25 | 4.89 | 5.33 |
| small | not S&P 500, middle third | 26.91 | 10.03 | 10.07 |
| micro | not S&P 500, bottom third | 53.61 | 23.60 | 17.82 |

These are bps per side, exchange column. The labels large, mid and small are mine: the SEC groups by index and volume, not by market value. The figures are weighted
by dollars traded, so a typical stock in a group is wider. They cover the whole day, not the open. The jump between a price of 25 and 50 (small: 53.8 to 20.1 bps after the
doubling) comes only from the SEC's price groups. The group under 30 includes much cheaper stocks, so the figures at 10 and 25 are probably too high.

**Other evidence**

| Period | Figure | Status |
|---|---|---|
| 1994-2005 | NYSE stocks, effective half-spread by size fifth: 8.4, 12.5, 16.5, 24.6, 46.1 bps, largest to smallest. Includes years before one-cent ticks, and only stocks that survived the whole period. Hendershott and Menkveld, https://faculty.haas.berkeley.edu/hender/price_pressures.pdf | First and last CONFIRMED in the text; the middle three come from a badly extracted table |
| May 2008 | S&P 500 quoted half-spread 1.7 bps, cited in Heston, Korajczyk and Sadka, https://arxiv.org/pdf/1005.3535 | CONFIRMED as a citation; original not opened |
| July-Aug 2013 | Stocks under USD 1 billion: effective spread 1.42 cents (10th percentile) to 25.33 cents (90th); 54% above 5 cents. SEC tick pilot order, Federal Register 2015-11425 | CONFIRMED |
| 2023 | 1,782 stocks a day on average had a quoted spread of about one cent; 2,177 had more than 15 cents. Federal Register 2024-21867, Table 3 | CONFIRMED |
| 1963-2013 | Round trips of typical value-weighted strategies cost more than 50 bps on average. Novy-Marx and Velikov, https://mysimon.rochester.edu/novy-marx/research/ToAatTC.pdf | CONFIRMED |

**The open.** I found no modern source that gives the spread in the first minutes by company size. Older evidence points both ways:
- An old study of large US stocks: 1.06% at the open against 0.62% at the close, a ratio of 1.7 (UNCONFIRMED, search result; the PDF is behind a bot check).
- Bacidore and Lipson (2001 draft): the first trade on the NYSE, in the opening auction, cost 18-28% less than the second trade; on Nasdaq it cost 2-7% more (CONFIRMED,
  https://www.darden.virginia.edu/sites/default/files/inline-files/Open_2001_WP.pdf). Both markets have changed since.
- Spreads widen around earnings news (Lee, Mucklow and Ready 1993, UNCONFIRMED, search result). PEAD trades enter exactly then.

**Values used at 1x:** SEC figure x 2 for the open (ASSUMPTION), but never below half of a one-cent tick divided by the price. The one-cent tick stays until November 2027
(Federal Register 2026-26206, note 1001, CONFIRMED). The floor binds for large stocks at 5 and 10.

**Auction or not.** An order filled in the opening auction trades at one price and pays no bid-ask spread as such. The spread figure then stands for other losses: price pressure
from many buyers at the open, and the gap between the data vendor's "open" and the official auction price. An order sent after 09:30 pays the spread in full. Real MOO fills could therefore be cheaper than the tables, but I have no evidence for a lower number.

## 8. Results

Script: `costs.py`; output: `costs_output.md`; all 864 cases, including NYSE, Arca and American auctions, orders that take liquidity, the micro group and an exit at the close:
`cost_table.csv`. The script first reproduces IBKR's published examples (three Fixed examples, the 1% cap example, and the 1,349.41 Tiered example) and stops if one fails.

**A. Schedule fees only (USD; bps of notional), whole shares**

| Price | Shares | Notional | Fixed buy | Fixed sell | Fixed RT | Tiered buy | Tiered sell | Tiered RT (Nasdaq auction) | Tiered RT (NYSE auction) | Tiered RT (remove liquidity) | Cheaper |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 5 | 256 | 1280 | 1.28 (10.0) | 1.36 (10.6) | 2.64 (20.6) | 1.33 (10.4) | 1.41 (11.0) | 2.74 (21.4) | 2.49 (19.4) | 3.51 (27.4) | Fixed |
| 10 | 128 | 1280 | 1.00 (7.8) | 1.05 (8.2) | 2.05 (16.0) | 0.67 (5.2) | 0.72 (5.6) | 1.38 (10.8) | 1.26 (9.8) | 1.77 (13.8) | Tiered |
| 25 | 51 | 1275 | 1.00 (7.8) | 1.04 (8.1) | 2.04 (16.0) | 0.44 (3.4) | 0.47 (3.7) | 0.91 (7.1) | 0.86 (6.7) | 1.06 (8.3) | Tiered |
| 50 | 25 | 1250 | 1.00 (8.0) | 1.03 (8.2) | 2.03 (16.2) | 0.39 (3.1) | 0.42 (3.4) | 0.82 (6.5) | 0.79 (6.3) | 0.89 (7.1) | Tiered |
| 100 | 12 | 1200 | 1.00 (8.3) | 1.03 (8.6) | 2.03 (16.9) | 0.37 (3.1) | 0.40 (3.3) | 0.77 (6.4) | 0.76 (6.3) | 0.80 (6.7) | Tiered |
| 400 | 3 | 1200 | 1.00 (8.3) | 1.03 (8.5) | 2.03 (16.9) | 0.36 (3.0) | 0.38 (3.2) | 0.74 (6.1) | 0.73 (6.1) | 0.75 (6.2) | Tiered |

**B. Half-spread per side at the open, 1x (bps)**

| Price | large | mid | small | micro |
|---:|---:|---:|---:|---:|
| 5 | 10.0 | 20.5 | 53.8 | 107.2 |
| 10 | 5.0 | 20.5 | 53.8 | 107.2 |
| 25 | 4.9 | 20.5 | 53.8 | 107.2 |
| 50 | 2.6 | 9.8 | 20.1 | 47.2 |
| 100 | 3.0 | 10.7 | 20.1 | 35.6 |
| 400 | 3.0 | 10.7 | 20.1 | 35.6 |

**C. FIXED: buy at open + sell at open, Nasdaq auction fee. USD and % of notional; multiplier on spread only**

| Price | Size | Buy 1x | Sell 1x | Round trip 1x | Round trip 1.5x | Round trip 2x |
|---:|---|---:|---:|---:|---:|---:|
| 5 | large | 2.56 / 0.20% | 2.64 / 0.21% | 5.20 / 0.41% | 6.48 / 0.51% | 7.76 / 0.61% |
| 5 | mid | 3.90 / 0.31% | 3.98 / 0.31% | 7.89 / 0.62% | 10.51 / 0.82% | 13.13 / 1.03% |
| 5 | small | 8.17 / 0.64% | 8.25 / 0.64% | 16.42 / 1.28% | 23.30 / 1.82% | 30.19 / 2.36% |
| 10 | large | 1.64 / 0.13% | 1.69 / 0.13% | 3.33 / 0.26% | 3.97 / 0.31% | 4.61 / 0.36% |
| 10 | mid | 3.62 / 0.28% | 3.68 / 0.29% | 7.30 / 0.57% | 9.92 / 0.78% | 12.55 / 0.98% |
| 10 | small | 7.89 / 0.62% | 7.94 / 0.62% | 15.83 / 1.24% | 22.72 / 1.77% | 29.61 / 2.31% |
| 25 | large | 1.63 / 0.13% | 1.67 / 0.13% | 3.30 / 0.26% | 3.93 / 0.31% | 4.56 / 0.36% |
| 25 | mid | 3.61 / 0.28% | 3.65 / 0.29% | 7.26 / 0.57% | 9.88 / 0.77% | 12.49 / 0.98% |
| 25 | small | 7.86 / 0.62% | 7.90 / 0.62% | 15.76 / 1.24% | 22.62 / 1.77% | 29.48 / 2.31% |
| 50 | large | 1.33 / 0.11% | 1.36 / 0.11% | 2.69 / 0.22% | 3.02 / 0.24% | 3.35 / 0.27% |
| 50 | mid | 2.22 / 0.18% | 2.25 / 0.18% | 4.48 / 0.36% | 5.70 / 0.46% | 6.92 / 0.55% |
| 50 | small | 3.51 / 0.28% | 3.54 / 0.28% | 7.05 / 0.56% | 9.55 / 0.76% | 12.06 / 0.96% |
| 100 | large | 1.36 / 0.11% | 1.39 / 0.12% | 2.75 / 0.23% | 3.11 / 0.26% | 3.47 / 0.29% |
| 100 | mid | 2.28 / 0.19% | 2.31 / 0.19% | 4.59 / 0.38% | 5.86 / 0.49% | 7.14 / 0.60% |
| 100 | small | 3.42 / 0.28% | 3.44 / 0.29% | 6.86 / 0.57% | 9.28 / 0.77% | 11.69 / 0.97% |
| 400 | large | 1.36 / 0.11% | 1.39 / 0.12% | 2.75 / 0.23% | 3.11 / 0.26% | 3.47 / 0.29% |
| 400 | mid | 2.28 / 0.19% | 2.30 / 0.19% | 4.58 / 0.38% | 5.86 / 0.49% | 7.14 / 0.60% |
| 400 | small | 3.42 / 0.28% | 3.44 / 0.29% | 6.86 / 0.57% | 9.28 / 0.77% | 11.69 / 0.97% |

**C. TIERED: buy at open + sell at open, Nasdaq auction fee. USD and % of notional; multiplier on spread only**

| Price | Size | Buy 1x | Sell 1x | Round trip 1x | Round trip 1.5x | Round trip 2x |
|---:|---|---:|---:|---:|---:|---:|
| 5 | large | 2.61 / 0.20% | 2.69 / 0.21% | 5.30 / 0.41% | 6.58 / 0.51% | 7.86 / 0.61% |
| 5 | mid | 3.96 / 0.31% | 4.03 / 0.32% | 7.99 / 0.62% | 10.61 / 0.83% | 13.24 / 1.03% |
| 5 | small | 8.22 / 0.64% | 8.30 / 0.65% | 16.52 / 1.29% | 23.41 / 1.83% | 30.30 / 2.37% |
| 10 | large | 1.31 / 0.10% | 1.36 / 0.11% | 2.66 / 0.21% | 3.30 / 0.26% | 3.94 / 0.31% |
| 10 | mid | 3.29 / 0.26% | 3.34 / 0.26% | 6.63 / 0.52% | 9.26 / 0.72% | 11.88 / 0.93% |
| 10 | small | 7.56 / 0.59% | 7.61 / 0.59% | 15.16 / 1.18% | 22.05 / 1.72% | 28.94 / 2.26% |
| 25 | large | 1.07 / 0.08% | 1.10 / 0.09% | 2.17 / 0.17% | 2.80 / 0.22% | 3.43 / 0.27% |
| 25 | mid | 3.05 / 0.24% | 3.09 / 0.24% | 6.14 / 0.48% | 8.75 / 0.69% | 11.37 / 0.89% |
| 25 | small | 7.30 / 0.57% | 7.34 / 0.58% | 14.63 / 1.15% | 21.50 / 1.69% | 28.36 / 2.22% |
| 50 | large | 0.72 / 0.06% | 0.75 / 0.06% | 1.48 / 0.12% | 1.81 / 0.14% | 2.14 / 0.17% |
| 50 | mid | 1.62 / 0.13% | 1.65 / 0.13% | 3.26 / 0.26% | 4.48 / 0.36% | 5.71 / 0.46% |
| 50 | small | 2.90 / 0.23% | 2.93 / 0.23% | 5.83 / 0.47% | 8.34 / 0.67% | 10.85 / 0.87% |
| 100 | large | 0.73 / 0.06% | 0.76 / 0.06% | 1.49 / 0.12% | 1.85 / 0.15% | 2.21 / 0.18% |
| 100 | mid | 1.65 / 0.14% | 1.68 / 0.14% | 3.33 / 0.28% | 4.61 / 0.38% | 5.89 / 0.49% |
| 100 | small | 2.79 / 0.23% | 2.81 / 0.23% | 5.60 / 0.47% | 8.02 / 0.67% | 10.44 / 0.87% |
| 400 | large | 0.72 / 0.06% | 0.74 / 0.06% | 1.46 / 0.12% | 1.82 / 0.15% | 2.18 / 0.18% |
| 400 | mid | 1.63 / 0.14% | 1.66 / 0.14% | 3.29 / 0.27% | 4.57 / 0.38% | 5.85 / 0.49% |
| 400 | small | 2.77 / 0.23% | 2.80 / 0.23% | 5.57 / 0.46% | 7.99 / 0.67% | 10.40 / 0.87% |


**Exit at the close instead of the open** (entry at the open; exit uses the all-day spread without the doubling). Round trip in %, at 1x / 1.5x / 2x spread:

| Price | Fixed large | Fixed mid | Fixed small | Tiered large | Tiered mid | Tiered small |
|---:|---:|---:|---:|---:|---:|---:|
| 5 | 0.41 / 0.51 / 0.61 | 0.51 / 0.67 / 0.82 | 1.01 / 1.42 / 1.82 | 0.42 / 0.52 / 0.62 | 0.52 / 0.68 / 0.83 | 1.02 / 1.43 / 1.83 |
| 10 | 0.26 / 0.31 / 0.36 | 0.47 / 0.62 / 0.78 | 0.97 / 1.37 / 1.77 | 0.21 / 0.26 / 0.31 | 0.42 / 0.57 / 0.72 | 0.92 / 1.32 / 1.72 |
| 25 | 0.23 / 0.27 / 0.31 | 0.47 / 0.62 / 0.77 | 0.97 / 1.37 / 1.77 | 0.15 / 0.18 / 0.22 | 0.38 / 0.53 / 0.69 | 0.88 / 1.28 / 1.69 |
| 50 | 0.20 / 0.22 / 0.24 | 0.31 / 0.38 / 0.46 | 0.46 / 0.61 / 0.76 | 0.11 / 0.12 / 0.14 | 0.21 / 0.29 / 0.36 | 0.37 / 0.52 / 0.67 |
| 100 | 0.21 / 0.24 / 0.26 | 0.33 / 0.41 / 0.49 | 0.47 / 0.62 / 0.77 | 0.11 / 0.13 / 0.15 | 0.22 / 0.30 / 0.38 | 0.37 / 0.52 / 0.67 |
| 400 | 0.21 / 0.24 / 0.26 | 0.33 / 0.41 / 0.49 | 0.47 / 0.62 / 0.77 | 0.11 / 0.13 / 0.15 | 0.22 / 0.30 / 0.38 | 0.36 / 0.51 / 0.67 |

The micro group costs 0.8-2.4% per round trip at 1x, both at the open. I would not trade it at this position size.

## 9. What the multiplier should apply to

Apply 1.5x and 2x to **half-spread, slippage and price pressure** only. These are estimates.
Keep at 1x: commission and minimum, clearing, pass-through, SEC fee, TAF, audit-trail fee. These are published prices.
For the exchange fee, take the worst case (Nasdaq auction, or 0.0030 when taking liquidity) instead of multiplying it.
Handle currency conversion as a scenario and dividend tax as a return adjustment.

Multiplying everything overstates the stress for large stocks: at a price of 50 on Fixed, the 2x round trip is 0.43% instead of 0.27%. For small stocks the difference
is minor (1.13% against 0.96%). The column `rt_pct_all_costs_mult` in `cost_table.csv` holds that version.

## 10. What to assume for 2005-2020

**Question first.** To test whether the rule would work for this account now, apply the 2026 fee schedule to all years. That is my recommendation. The history below shows it is also close to what IBKR charged then.

IBKR's own pages in the Internet Archive, https://web.archive.org/web/<date>/<page>, CONFIRMED:

| Page date | Fixed ("bundled", "flat rate") | Tiered ("unbundled", "cost plus") |
|---|---|---|
| 2005-04-21 (US) | 0.01 per share up to 500 shares, min 1.00, all fees included | not shown |
| 2006-01-01 (US) | 0.005, min 1.00 | 0.0035, **min 0.70** |
| 2011-12-16 (US) | 0.005, min 1.00 | min 0.70 |
| 2013-02-21 (HK) | 0.005, min 1.00 | 0.0035, **min 0.70** |
| 2015-08-17 (US) | not opened | 0.0035, min 0.35 |
| 2016-03-29 (US) | 0.005, min 1.00, sales fee now passed on | 0.0035 (2016-02-20 page) |
| 2019-10-18 (HK) | 0.005, min 1.00 | 0.0035, min 0.35 |

- Fixed is safe for the whole period. Only 2005 differs, and only below a share price of about 13: at 5 it was 2.56 instead of 1.28 per order.
- Tiered at 0.35 is too low for 2006 to at least February 2013. The minimum fell to 0.35 between then and August 2015. With 0.70 the round-trip fees are 1.61 instead of 0.91 at a price of 25 (Fixed: 2.04).

**Spreads for 2005-2020 (judgement, UNCONFIRMED).** Values per side at the open, at 1x:

| Period | Rule | Large | Mid | Small |
|---|---|---:|---:|---:|
| 2010-2020 | section 7 values | 3-10 bps | 10-21 bps | 20-54 bps |
| 2005-2009 | twice the section 7 values | 5-20 bps | 20-41 bps | 40-108 bps |

The doubling for 2005-2009 puts mid and small stocks near the 1994-2005 NYSE figures times two for the open (25-33 and 49-92 bps). It is generous for S&P 500 stocks outside the 2008-2009 crisis.
A better way is to estimate each stock's spread from its own daily high, low and close before 2021 (Corwin-Schultz or Abdi-Ranaldo method) and use the table as a floor. I did not do this.

## 11. Points for the lead's engine (read only, nothing changed)

1. `research/experiments/engine.py:10-12` gives every single stock a flat 4 bps half-spread. That is about right for S&P 500 stocks above 12.50 (I use 2.6-4.9). At a price of 5, half a tick alone is 10 bps, and mid and small stocks need 10-54 bps at the open.
2. `engine.py:48` uses a flat 0.45 per order for Tiered. By my schedule the true figure is 0.36-0.47 at prices of 25 and above, about 0.70 at 10, and 1.33-1.41 at 5.
3. `engine.py:59` multiplies commission as well as spread.
4. **Fees and ticks depend on the real historical price.** With split-adjusted prices the share count, the per-share fees, the half-tick floor and the "price under 5" filters are wrong. Use the unadjusted price of that day. I did not check which price the PEAD data will carry.

## 12. Not confirmed, not checked

- No source for the modern spread at the open, nor on the day after earnings. The factor 2 is an assumption, and it drives the mid and small results.
- No spread table by market value for 2010-2020.
- How pages were read: `curl` with a browser-style user agent for IBKR, IRS and paper PDFs; about 50 calls to the public Federal Register interface; about 16 pages from the Internet Archive. Nothing was sent to sec.gov.
- IBKR's help pages, finra.org and one paper site refused automated reading (403 or a bot check). I stopped there each time. TAF rates come from the Federal Register instead; the fee holiday is on the IBKR HK page.
- Exact start days of four Section 31 rates and two TAF rates (marked LATEST or UNCONFIRMED in section 5).
- Price impact of a USD 1,280 order: assumed to be zero beyond the spread.
- Margin interest, market-data fees and US estate tax are outside this report. The IBKR HK stock page states no platform fee and no account minimum.
- The best check is cheap: compare one real or paper MOO fill, its fee line, and the official opening price.

## 13. Incident (PROTOCOL rule 3)

While reading IBKR's fractional-share page I saw four single-stock price levels dated 2025-11-11 in a marketing table (META, GOOG, MSFT, NFLX). No return, range or earnings reaction was shown.
They were used for nothing, and the saved page was deleted. The exact text is in `HOLDOUT_INCIDENT.md`, kept apart so that this report does not spread it.
A saved copy of IBKR's order-types page held the same kind of table; its price rows were not read and the copy was deleted.
Rule 4: one search result came from an article about a Nasdaq-100 product and showed spread figures by company size. The article was not opened and the figures are not used.

## 14. Files and commands

- `costs.py`, `costs_output.md`, `cost_table.csv` - `W/.venv/Scripts/python.exe W/research/agents/K_costs/costs.py W/research/agents/K_costs`
- `rates.py`, `rates_output.md`, `sec31_rates.csv`, `taf_rates.csv` - `... rates.py W/research/agents/K_costs`
- `fetch_fr.py` (Federal Register downloads), `html2txt.py` (page to text)
- Saved pages: `W/data/research/agents/K_costs/pages`, `fr`, `wb`, `papers`
