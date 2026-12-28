# A1_edgar - SEC EDGAR as a source of earnings events and point-in-time earnings figures

Date checked: 2026-12-28. All URLs below were read on that date.
CONFIRMED = I read the primary source (SEC page through the WebFetch tool, or the file itself) or ran the code.
UNCONFIRMED = third-party claim, search-engine summary, or my own inference.
WebFetch returns text through a small summarising model, so quotes from SEC pages are short and should be re-read before being cited formally.

## Short answer

1. EDGAR gives a usable, free, survivorship-free list of earnings EVENTS from 2004-08-23 (8-K Item 2.02). It can be stretched back to about 2003-07-28 with old Item 12. Before that there is no usable code.
2. EDGAR has NO analyst forecasts. The only earnings surprise that EDGAR alone supports is "this quarter against the same quarter a year ago" (seasonal random walk).
3. Structured (XBRL) earnings exist only from mid-2009 (about 500 largest firms), mid-2010 (other large accelerated filers) and mid-2011 (everyone else). They arrive with the 10-Q/10-K, not with the press release.
4. Before that, EPS must be parsed from press-release text. One public GitHub mirror has done this for 2004-2011. Its quality is only moderate, and it has no licence.
5. The time stamp in the submissions data is NOT safe to use as it stands.
   - CONFIRMED: copies of SEC files from 2022-2023 carry Eastern time labelled as UTC, and a public mirror built in November 2026 mixes three different clocks, company by company. Which clock applies depends strongly on whether the company is still alive.
   - UNCONFIRMED: that the SEC's own bulk zip had this mixture. It rests on the mirror's build script and commit date. Its state today is unknown.
   - Reading such times with one fixed zone gives errors that differ between living and dead companies, including look-ahead for dead ones. The entry rule in section 9 uses only the filing DATE, so it does not depend on any of this.
6. The binding problem is not events. It is linking dead companies to a ticker and a price: the ticker field is blank for them.

## 0. Compliance notes (read this)

- No scripted request went to any sec.gov host. SEC pages were read only with the WebFetch and WebSearch tools, as the task allowed.
- Accidental exposure 1: a web-search result TITLE (dev.to/lizhuojunx86) read "My PEAD backtest's edge fell from 1.21% to 0.25% per trade once I checked announcement times against SEC filings". Sample period unknown, so it may include 2021+. I did not open the page and did not use the number. The title appeared in two searches.
- Accidental exposure 2: a search summary of arXiv 2611.39750 (S&P 1500, 2016-2026) said that in "29 to 37% of events" the price completes half its move before the EDGAR time. This is an aggregate announcement-window figure over a period that includes 2021+. It is not a drift figure and names no stock. I then asked only for timestamp facts from that paper.
- No price or return of any single stock was seen.
- Mirrors: I read byte ranges, not whole files, from GitHub `BenReingold/sniper-data` (about 2.0 MB of a 27.9 MB file, 1.2 MB of 34.0 MB, 1.2 MB of 13.1 MB, plus a few smaller ranges). I also read small test files from `dgunning/edgartools` and `jadchaar/sec-edgar-downloader`. I did not open the `qc/` backtest folder of the mirror.
- Request pacing: the three sampler runs against GitHub were launched in one step. Their output files are timed 13:35, 13:36 and 13:38, so they probably ran one after another, but I cannot prove there was no overlap. Other small GitHub reads also ran in parallel with web searches. The one-request-at-a-time rule may therefore have been broken briefly.
- The single request to regulations.justia.com carried a browser-style User-Agent ("Mozilla/5.0"). It got a 403 and I did not retry.
- About 4.5 MB of mirror samples are kept, from a repository with no licence.
- Two sites refused access (federalregister.gov redirected to an "unblock" page; regulations.justia.com returned 403). I stopped there. nlp.stanford.edu failed at the TLS handshake three times.
- Warning for the Hugging Face / Zenodo agent: `BatuhanECB/sec-filings-forward-return-2026` (by its name) and `RudrakshNanavaty/earnings-call-data` (its README says it joins Yahoo prices, 2005-2025) appear to contain 2021+ stock returns or prices. Do not open their data.

## 1. Fields, time zone, item codes

### Fields - CONFIRMED
Source: two public copies of real submissions JSON files, `dgunning/edgartools data/company_submission.json` (Tesla, committed 2022-12-12) and `jadchaar/sec-edgar-downloader tests/test_data/sample_api_responses/CIK0000320193*.json` (Apple, committed 2023-09-04).
Each filing has: `accessionNumber, filingDate, reportDate, acceptanceDateTime, act, form, fileNumber, filmNumber, items, size, isXBRL, isInlineXBRL, primaryDocument, primaryDocDescription`. The company header has `cik, name, tickers, exchanges, sic, category, fiscalYearEnd, formerNames (with dates)` and more.
The main file holds "at least one year of filings or the 1,000 most recent, whichever is more"; older filings are in linked files such as `CIK0000320193-submissions-001.json` (https://www.sec.gov/search-filings/edgar-application-programming-interfaces). The bulk `submissions.zip` contains the same JSON files.

`reportDate` on an 8-K is the "date of report" the company typed. It is not verified by EDGAR. Do not use it to time a trade.

### Item codes - CONFIRMED for Apple, whole history
`items` is filled for all of Apple's older 8-Ks (1996-2013); none is empty. Old codes are single numbers.
- 2003-04-16 and 2003-07-16 earnings 8-Ks: `7,9`
- 2003-10-15 to 2004-07-14 earnings 8-Ks: `12,7`
- from 2004-10-13: `2.02,9.01`

So Item 12 IS given, and between 2003-03-28 and about 2003-07-28 earnings releases sit under Item 9, where they cannot be told apart from Regulation FD disclosures by code. The reason is documented: SEC release 33-8216 told firms to use Item 9 until EDGAR was ready (https://www.sec.gov/files/rules/final/33-8216.htm), and release 33-8255 says EDGAR 8.6, with Items 10-13, would be available on 2003-07-28 (https://www.sec.gov/files/rules/final/33-8255.htm). CONFIRMED.

### Acceptance time before 2002 is missing - CONFIRMED for Apple
130 of 988 rows in Apple's older file have `T00:00:00` as a placeholder. The last is 2002-04-10. Real times start on 2002-05-14 (one odd exception in 1994).

### Time zone - the most important finding
- Officially, the acceptance time is Eastern: the SEC webmaster FAQ describes it as "Time (EST) at which the submission was accepted by EDGAR" (https://www.sec.gov/about/webmaster-frequently-asked-questions). CONFIRMED.
- The raw filing header has `<ACCEPTANCE-DATETIME>20191115060224` with no zone (Apple 8-K 0001193125-19-292676, copy in the jadchaar test data). CONFIRMED.
- The JSON adds a `Z` (which means UTC). Whether the digits really are UTC has CHANGED over time and differs by company file.

How I tested it (`tz_rule.py`): EDGAR accepts filings 06:00-22:00 Eastern, and live filings begun after 17:30 Eastern get the next business day as `filingDate`. Only the right clock satisfies both rules.

| File | Rows (8-K, 10-Q, 10-K) | Breaks of the 17:30 rule if digits are Eastern | if UTC | if shifted twice |
|---|---|---|---|---|
| Tesla copy, Dec 2022 | 203 | 0 | 16 | 19 |
| Apple copy, Sep 2023 | 151 | 1 | 19 | 19 |
| Apple older file, Sep 2023 | 178 | 0 | 12 | 67 |

So in 2022-2023 the digits were Eastern time wrongly labelled `Z`. CONFIRMED for these two companies.

The mirror `sniper-data/earnings_dates/8k_202.csv` was committed on 2026-11-08. Its script `scripts/build_earnings_dates.py` reads the SEC bulk `submissions.zip` and only strips the `Z`. That the file really came from that run is UNCONFIRMED (I did not see the zip). For the same Apple and Tesla filings its digits are exactly 4 or 5 hours later than in the 2022-2023 copies (Apple 59 + 23 filings, Tesla 51 + 20). CONFIRMED (`crosscheck.py`).

Then I calibrated the clock per company on a 7% byte sample of that file (`calibrate_clock.py`: 1,115 companies, 31,057 filings; 656 companies had enough filings and one clear answer, 77 were ambiguous):

| Last Item 2.02 filing | Digits are Eastern | true UTC | shifted twice |
|---|---|---|---|
| 2020 or earlier (dead or stopped) | 303 | 16 | 1 |
| 2021-2025 | 57 | 13 | 3 |
| 2026 (alive) | 0 | 234 | 29 |

After choosing one clock per company, only 136 of 27,978 filings (0.49%) still break the EDGAR rules, and 602 of 656 companies have none. CONFIRMED for the sample.
Check for an artefact: a company cut off at the end of a byte slice can look dead. Without the 40 companies at slice ends the first row becomes 291 / 11 / 1 and the last row 0 / 228 / 29, so the pattern stays.

This agrees with edgartools issue #1501 (https://github.com/dgunning/edgartools/issues/1501), where several people measured the same three states against filing index pages in September-October 2026, uniform within a file. That thread also reports that all files it re-checked on 2026-10-28 were true UTC. The mirror committed on 2026-11-08 is still mixed. The two do not agree fully: perhaps the bulk zip and the API differ, or the mirror used an older zip. I cannot tell. The state today (2026-12-28) is unknown.

Why it matters (`timing_rules.py`):
- Applied to the mirror, read everything as UTC: for dead companies, 3,423 of 3,987 after-close releases (86%; 37% of all their filings) appear to come BEFORE 16:00 on the same day. A test would "buy" at a close that came before the news. That is look-ahead, and it hits dead companies only.
- Read everything as Eastern: for living companies, 34% of all filings are pre-open releases that appear to come after 09:30. That costs a late entry, not look-ahead.

## 2. Since when, and how completely

### Rule - CONFIRMED
- Item 12 of Form 8-K: earnings releases made after 2003-03-28 must be furnished within FIVE business days (68 FR 4819, https://www.govinfo.gov/content/pkg/FR-2003-01-30/html/03-1977.htm, text read directly).
- From 2004-08-23 it became Item 2.02 with the same substance (release 33-8400, https://www.sec.gov/files/rules/final/33-8400.htm). The general deadline is FOUR business days. The part I read does not state the Item 2.02 deadline separately; it is not in the list of exceptions.
- The rule does not force a company to issue a release. It only requires furnishing one that was issued.
- Foreign private issuers that file 20-F/6-K are not on 8-K, so they are missing by design. UNCONFIRMED (general knowledge, not checked in the rule text).

### Coverage I measured - arithmetic CONFIRMED on a sample, interpretation UNCONFIRMED
Company-quarters 2011-2020 with XBRL figures in a 10-Q/10-K, share that has an Item 2.02 8-K within 100 days after quarter end (`coverage.py`, sample of `quarters.csv`):

| Quarterly revenue | Company-quarters | With Item 2.02 |
|---|---|---|
| none reported | 1,604 | 19.1% |
| under $10m | 3,158 | 32.4% |
| $10m-100m | 1,762 | 84.0% |
| $100m-1bn | 2,047 | 91.2% |
| $1bn and more | 654 | 94.5% |

Read with care: this measures the mirror's matching, not legal compliance. Any Item 2.02 8-K in the window counts, even one that is not the earnings release. The filers include companies without listed shares. "None reported" also contains firms whose revenue tag is not in the mirror's list.
My reading (UNCONFIRMED): for firms large enough to trade normally, coverage is roughly 84-95%; for tiny firms it is poor, and the gap is not random.
Third-party figure, UNCONFIRMED: a GitHub project reports 91% (2010) to 97% (2021) of index members covered, with 97-98% of dates from Item 2.02 (https://github.com/omerk1/stocks_analysis/pull/229).

I found NO published compliance rate for the first years (2003-2005).

### Item 2.02 is not only quarterly earnings - CONFIRMED
- In 2020 Tesla filed eight Item 2.02 8-Ks: four in the first days after quarter end (01-03, 04-02, 07-02, 10-02) and four about three weeks later (01-29, 04-29, 07-22, 10-21). The first group is probably its deliveries release (inference; I did not open the filings).
- In the sample, 2010-2020, 68.1% of company-years have exactly four Item 2.02 8-Ks, 15.8% have fewer, 16.1% have more.
- arXiv 2611.39750 says 6.4% of S&P 1500 firm-quarters have more than one.

A filter is therefore needed (section 9).

## 3. Lag from press release to SEC acceptance

What is published:
- Ben-Rephael, Da, Easton, Israelsen, "Who Pays Attention to SEC Form 8-K?" (2018 draft, https://www.lehigh.edu/~jms408/Israelsen_2018.pdf, Table 3B, Feb 2010-Dec 2015, 27,734 Item 2.02 filings): filed on the event day 82.92%, one business day later 12.98%, two 2.09%, three 1.26%, four 0.75%. CONFIRMED (read in the PDF). The event day there is the date of report on the form (page text around their footnotes on the "conformed period of report"), so it is the company's own statement.
- Berkman and Truong (2009, Journal of Accounting Research 47(1)): more than 40% of announcements were after hours; the reaction then appears one trading day after the Compustat or I/B/E/S date. UNCONFIRMED (abstract through search only).
- SEC FAQ: filings are often visible on sec.gov "within 1-3 minutes" of the time stamp, with no guarantee. CONFIRMED.
- Rogers, Skinner, Zechman (2017, "Run EDGAR Run"): in 2012-2013 the median public posting delay was 36 seconds. UNCONFIRMED (abstract through search only).
- arXiv 2611.39750 says acceptance often comes after the newswire but, in the part I read, gives no number.

I found NO published distribution in minutes between the newswire and SEC acceptance. A figure of "254 minutes" appeared in a search summary, but the page it seemed to point to does not contain it. Do not use it.

Bias from treating acceptance as the release time: acceptance is a latest-possible time.
- For a drift trade entered afterwards, the error is mostly late entry, so the test is cautious rather than optimistic.
- For a surprise measured by the price reaction, the error is worse: the reaction may fall on the day before, so the window must start one session earlier.
- About 13% of releases are one business day early and about 4% are two or more days early (2010-2015 table above).

Session mix after per-company calibration (sample, `calibrate_clock.py`). CONFIRMED on the sample:

| Year | Before 09:30 | 09:30-16:00 | After 16:00 |
|---|---|---|---|
| 2005 | 23.2% | 39.0% | 37.8% |
| 2010 | 31.6% | 28.3% | 40.1% |
| 2015 | 32.8% | 18.4% | 48.8% |
| 2020 | 36.6% | 12.8% | 50.6% |

The large in-session share in the early years is probably filing delay after a morning release, not true in-session news (inference). So the acceptance time is a weaker guide in 2004-2010 than later.

## 4. XBRL figures

### First years - CONFIRMED (https://www.sec.gov/info/smallbus/secg/interactivedata-secg.htm)
| Group | Periods ending on or after |
|---|---|
| Large accelerated, US GAAP, float above $5bn (about 500 firms) | 2009-06-15 |
| Other large accelerated, US GAAP | 2010-06-15 |
| All others, smaller companies included | 2011-06-15 |

The first tagged report must be a 10-Q (for domestic firms). The first exhibit had a 30-day grace period, so XBRL could arrive after the 10-Q itself.

### First-reported against restated - CONFIRMED on real files
Each fact has `start, end, val, accn, fy, fp, form, filed, frame`. The same quarter appears once per filing that shows it, so versions can be separated by `filed` and `accn`. Traps:
1. `fy` and `fp` describe the FILING, not the fact. In Kraft Heinz data the quarter ending 2016-04-03 appears with fy 2016 Q1, 2016 FY, 2017 Q1 and 2017 FY. Always identify a quarter by `start` and `end`.
2. `frame` is attached to the LAST filed version. Kraft Heinz net income for the quarter ending 2017-04-01 was $893m when first filed (2017-05-04) and $883m after restatement (2019-06-07); the `CY2017Q1` frame carries the restated $883m. The SEC page says the same (frames use the latest filing). So the frames API is NOT point-in-time. Do not use it for a backtest.
3. The earliest `filed` date is not always the original report. In the first XBRL year, prior-year quarters appear only as comparison columns a year later (Mastercard: the quarter ending 2008-06-30 is first "filed" 2009-07-31).
   Rule: accept a value as "first reported" only if `filed` is within about 100 days of `end` (year-end longer).
4. Firms with several share classes may tag EPS only per class; companyfacts then has no company-level EPS. UNCONFIRMED (https://github.com/JacobTDang/Nemo_IB/issues/187, title and search text only).

Financial Statement Data Sets: "as filed", one row per number per filing, from filings of 2009-04-15 (the 2009q1 file is empty). They include `accepted`, `filed`, `prevrpt` (later amended) and the XBRL file name, which often starts with the ticker. They cover filings with financial statements, not earnings 8-Ks. CONFIRMED (https://www.sec.gov/files/financial-statement-data-sets.pdf). The time zone of `accepted` is not stated there.
Caution: the SEC reprocessed these files in December 2024, so today's files are not byte-identical to what was first published. CONFIRMED (dataset page).

### Splits - CONFIRMED with Mastercard
The data shows a tenfold change in share count and EPS between the 10-Q of 2013-10-31 and the 10-K of 2014-02-14. That this is its 10-for-1 split of January 2014 is general knowledge, not something I looked up.
Nothing is adjusted across filings; each filing is on its own share basis.
- Quarter ending 2013-03-31: EPS 6.23 when filed 2013-05-01, 0.62 when filed 2014-02-14 and later. Diluted shares: 123m, then 1,230m.
- Taking the first-filed value for both years gives 0.73 (Q1 2014) against 6.23 (Q1 2013): a false crash in earnings.
- Taking both numbers from the SAME accession is always consistent: the 10-Q of 2014-05-01 shows 0.73 and 0.62.

Rule: take this quarter and the year-ago quarter from the same filing, or use net income in dollars.
A second trap: EPS divided by a Yahoo price mixes split bases, because Yahoo closes are adjusted for later splits. UNCONFIRMED here (Yahoo belongs to the lead).

### Fourth quarter
- Some 10-Ks hold a table of all quarters, so a tagged three-month Q4 value exists, for this year and the year before. I saw this in two companies (Mastercard, Kraft Heinz); how common it is was not measured. Mastercard has Q4 EPS for 2009-2019 and none after. CONFIRMED for Mastercard.
- SEC release 33-10890 removed the required quarterly table, effective about 2021-02-10. UNCONFIRMED (search summaries only; the primary page was blocked).
- If there is no Q4 value: Q4 net income = full year minus nine months. For EPS this subtraction is only approximate (different share counts) and breaks when a split falls inside the year.
- Q4 figures come with the 10-K, often weeks after the release.

## 5. Dead companies and tickers

- EDGAR keeps the filings of dead companies, and the bulk file contains all filers. CONFIRMED indirectly: 320 calibrated companies in the sample had their last Item 2.02 filing in 2020 or earlier, for example K-Tron (CIK 20).
- Their `tickers` field is blank: 1 of 53 stopped filers had a ticker, against 23 of 23 filers active in 2026. Overall 30% of sampled Item 2.02 companies have a current ticker. CONFIRMED on a small sample.
- `company_tickers.json` covers current names only, and the SEC does not guarantee it. `cik-lookup-data.txt` (13 MB) gives all CIK and name pairs, old names included, no tickers. CONFIRMED (https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data).

Free ways to get historical tickers:
| Method | Years | Problem |
|---|---|---|
| Parse "(NYSE: XXX)" from the press release | 2004+ | The mirror's table has a hit for 83% of sampled companies, but with errors: K-Tron (KTII) also shows "GS" |
| File-name prefix in the Financial Statement Data Sets (`instance`) | 2009+ | The prefix is a habit, not a rule |
| SEC fails-to-deliver files: date, CUSIP, symbol, name | 2004+ | UNCONFIRMED details; the files contain a PRICE column, so do not open 2021+ files |
| CIK to CUSIP from 13D/13G filings (`leoliu0/cik-cusip-mapping`, `reeyarn/cik_cusip_mapping`) | not stated | No dates in the final file; archived 2025-04-02; no licence stated on the page |
| `fja05680/sp500` index member list (MIT) | 1996+ | Index members only; sometimes later tickers |

Even with a ticker, a price history for dead stocks is needed. EDGAR has none.

## 6. Access policy

CONFIRMED on SEC pages (short quotes):
- "Current guidelines limit users to a total of no more than 10 requests per second", counted across all machines (https://www.sec.gov/about/privacy-information). An IP over the limit is limited until the rate stays below the threshold for 10 minutes.
- The SEC "does not allow 'unclassified' bots or automated tools to crawl the site" (same page).
- "Please declare your user agent in request headers", with the sample `User-Agent: Sample Company Name AdminContact@<sample company domain>.com`, `Accept-Encoding: gzip, deflate`, `Host: www.sec.gov` (https://www.sec.gov/about/webmaster-frequently-asked-questions).
- No key and no account are needed for data.sec.gov.

What the user must supply: going by the SEC's sample, a name (person or company) and a contact e-mail address, sent in the User-Agent header with every request. The SEC gives only the sample format; it does not say how the address is checked. No registration is mentioned. The user has to decide this; I did not invent any.

## 7. Sizes

| File | Size | Status |
|---|---|---|
| submissions.zip | about 1.5-1.6 GB | UNCONFIRMED, third-party (https://github.com/mkab/company-data-pipeline/issues/5 and others) |
| companyfacts.zip | about 1.4 GB | UNCONFIRMED, same |
| Financial Statement Data Sets | 13 KB (2009q1) to 121.92 MB (2025q3) per quarter | CONFIRMED (SEC dataset page) |
| cik-lookup-data.txt | 13 MB | CONFIRMED (SEC page) |

Both zips are rebuilt nightly at about 03:00 Eastern. CONFIRMED. They are always "today's" version, with no archive of old versions, so save the file and its hash.
Two downloads would cover everything except press-release text. No crawling is needed for events or XBRL.

## 8. Free mirrors without an account

| Mirror | Content | Assessment |
|---|---|---|
| GitHub `BenReingold/sniper-data` | `earnings_dates/8k_202.csv` (27.9 MB, all filers' Item 2.02 8-Ks, 2004-08-23 to 2026-11-06, about 434,000 rows by extrapolation); `entities.csv`; `cik_tickers.csv`; `fundamentals/press_release_2004_2011.csv` (13.1 MB, EPS, prior-year EPS and revenue parsed from press releases); `xbrl_eps_1.csv`; `quarters.csv` | Best find. Created 2026-11-08, no licence, single author, code written with an AI assistant |
| GitHub `cihankaradogan/sec-8k-earnings-dates` | CIK and filing date of Item 2.02 8-Ks, 2010-01 to 2015-01-10 (1.7 MB) | The README also promises a file to 2019, but the repository tree does not contain it |
| Stanford NLP "stock-event" corpus (https://nlp.stanford.edu/pubs/stock-event.html) | S&P 500, 2002-2012: 8-Ks 1.4 GB, EPS 17 MB (reported AND consensus), prices 100 MB | UNCONFIRMED: the site failed three times. A lead worth retrying: the only free source seen here with pre-2009 consensus |
| GitHub `AlbertPerez7/stocks-earnings-dates` | Earnings dates, S&P 500 and top Nasdaq names | UNCONFIRMED: from its description it covers index members only, so survivorship bias is likely. Data source not checked, files not opened |
| Hugging Face names seen (NOT opened, other agent) | `ZipLime/sec-8k-events`, `shaw276/tickerbell-sec-8k-events`, `CyberMax-tools/tickerbell-sec-8k-events`, `CyberMax-tools/eventwren-sec-8k-events`, `hammerlabs/sec-restatement-8k-402`, `anonymous-md/EDGAR_FILINGS_DATASET`, `khaihernlow/financial-reports-sec`, `paperswithbacktest/Stocks-Daily-EdgarFilings`, `RudrakshNanavaty/earnings-call-data`, bucket `cv6375/sfd-v1-bucket` | From search results only. The CyberMax ones cover only the latest 20 business days |
| Zenodo, Harvard Dataverse | nothing found | One search each. EDGAR-CORPUS (arXiv 2109.14394) is annual reports only |
| Notre Dame SRAF (https://sraf.nd.edu/data/stage-one-10-x-parse-data/) | 10-K/10-Q texts with headers | No 8-Ks |

Quality of `sniper-data`:
- Event list: complete against the older SEC copies. All 82 Apple and all 71 Tesla Item 2.02 8-Ks are present, with none extra. CONFIRMED.
- It has only code 2.02, so no Item 12 events before 2004-08-23. CONFIRMED (script).
- Its times are a mixture of three clocks (section 1). Its own note says "is Eastern time", which is wrong for living companies. CONFIRMED.
- Press-release EPS: EPS and prior-year EPS found for 37% (2004) to 69% (2010) of the sampled Item 2.02 filings. The author claims 92.9% correct against XBRL (commit message, UNCONFIRMED). My own check: when a release about a year later exists, its prior-year EPS equals the first parsed EPS in 76.5% of 1,483 cases. The rest mixes parse errors with real restatements and splits, so true accuracy lies somewhere above 76.5%, not known.
- `quarters.csv` must NOT be used for a surprise. Its XBRL rows compare first-filed values across filings, so splits create false surprises. Mastercard Q4 2013 to Q3 2014 rows show EPS 0.52 / 0.73 / 0.80 / 0.87 against 4.86 / 6.23 / 6.96 / 7.27. CONFIRMED.
- It also dates the 10-Q value at the 8-K date, a small look-ahead if the two differ.

## 9. Pipeline

### Which events, for which years
| Period | Code | Use |
|---|---|---|
| before 2003-03-28 | none | Not possible |
| 2003-03-28 to about 2003-07-27 | Item 9 | No: mixed with Regulation FD |
| about 2003-07-28 to 2004-08-22 | Item 12 | Possible, five-day deadline; not in the mirror |
| 2004-08-23 to a cut-off in late 2020 | Item 2.02 | MAIN SAMPLE. The cut-off must leave room for the reaction window AND the holding period to end before 2021-01-01, otherwise the test needs closed prices. The lead sets it |
| 2021-01-01 onward | Item 2.02 | Closed holdout |

Steps:
1. From `submissions.zip` (after the user approves the contact details), read every JSON file including the `-submissions-NNN` files. Keep form `8-K` (not `8-K/A`) with item `2.02` or `12`. Save the zip's hash and date.
2. Choose one event per company-quarter with information known on the 8-K date only. Project the quarter end from the company's earlier 10-Q/10-K `reportDate`s, then take the first Item 2.02 8-K in a fixed window after it (the window length must be fixed in advance; note that very early filings may be sales or deliveries releases, as with Tesla).
3. Do NOT drop an event because no matching 10-Q/10-K follows. That would select on a later filing: companies that announce and then go bankrupt, are taken over or file late would vanish, which is survivorship bias. Keep such events, flag them, and report their number. Definitions A and B below have this problem by construction, because they need the later 10-Q/10-K. Definitions C and D do not.
4. Timing, simplest safe rule: ignore the clock. Enter no earlier than the open of the first session AFTER `filingDate`. In the calibrated 2010-2020 sample this is never early. It is exact for the 40.0% accepted 16:00-17:30, enters at the next open for the 20.1% accepted in session, and is one session late for the 33.1% accepted before the open and the 6.9% accepted after 17:30.
5. Only if entry on the release day matters: calibrate the clock per company file with `tz_rule.py`, drop ambiguous files, and spot-check against index pages. Never apply one zone to all files.
6. Link to prices by CIK, then dated ticker, then the price source. Report how many events are lost, separately for living and dead companies. If the loss is concentrated in dead companies, the test is biased upward and must say so.

### Which surprise
| Definition | Source | Known at | Years | Point-in-time? |
|---|---|---|---|---|
| A. Net income change against the same quarter a year ago, divided by the standard deviation of its own past changes | XBRL, both values from the same filing | 10-Q/10-K `filingDate` | Changes from mid-2009 / 2010 / 2011 by size; with 8 past changes, about two years later | Yes, if the event is the 10-Q/10-K date. No split problem. Companies that never file the report are missing |
| B. As A, but dated at the 8-K | XBRL | assumes the release showed the same number | same | Only by assumption |
| C. EPS now minus EPS a year ago, both printed in the same press release | Exhibit 99 text | 8-K date | 2004-08 onward | Yes, but parse errors, and missing for 31-63% of filings in the mirror |
| D. Price reaction around the filing | EDGAR date plus prices | after the window closes | 2004-08 to the late-2020 cut-off | Yes; needs no earnings figure. Not EDGAR alone |
| E. Against analyst consensus | not in EDGAR | - | - | Not possible |

Recommendation for the preregistration (a design proposal, not a result):
- Cleanest from EDGAR alone: definition A with entry after the 10-Q/10-K date, roughly 2011-2020 for large firms and 2013-2020 for smaller ones. It answers a weaker question: by then the 8-K news is already days or weeks old.
- Longest and most robust in data terms: definition D, 2004-08-23 to the late-2020 cut-off. Use a reaction window of three sessions: the one before `filingDate`, `filingDate`, and the one after. Enter at the open of the second session after `filingDate`. This needs no clock at all and also catches releases that came one business day before the filing (about 13% in 2010-2015). It misses the roughly 4% that came two or more days earlier.
- Definition C could add an earnings-based surprise for 2004-2020 at the release date, but the exhibits must be fetched from sec.gov (about 163,000 filings for 2004-2011 alone by extrapolation from the mirror; at least two requests each).

What cannot be tested with EDGAR data: the analyst-forecast version of PEAD, anything before mid-2003, and a survivorship-free price test without a source of prices for dead companies.

## 10. Not checked
- No SEC bulk file was opened. All statements about its content come from copies on GitHub.
- The state of the clocks in today's bulk files.
- Whether the item field is complete for companies other than Apple and Tesla before 2004.
- The exact Item 2.02 deadline wording, and the final text of release 33-10890.
- The papers by Berkman and Truong, Rogers et al., deHaan et al. (only abstracts or search text). Leads for Agent C: deHaan, Shevlin and Thornock (2015, JAE 60(1)); Arif, Marshall, Schroeder and Yohn (2019, JAE 68(1)) on 10-Ks released together with earnings.
- Whether the mirror's owner permits reuse (no licence).

## 11. Files in this folder
`tz_rule.py`, `mirror_sample.py`, `analyse_8k202.py`, `calibrate_clock.py`, `crosscheck.py`, `coverage.py`, `timing_rules.py`. Samples are in `data/research/agents/A1_edgar/`. They include the SEC JSON copies (`sub_fixture.json` = Tesla, `aapl.json`, `aapl001.json`, `khc.json`) and `ma.json`, which I cut down to EPS and diluted shares for periods before 2021.
Re-run: `python tz_rule.py <json files>`; `python calibrate_clock.py <sample_8k_202.csv> <this folder>`; `python timing_rules.py <sample_8k_202.csv> <this folder>`; `python crosscheck.py <data folder> <data folder>`; `python coverage.py <data folder> <this folder>` (reads small ranges from GitHub again).
