# Frozen input of the PEAD study: files, columns, words

Folder `data/research/frozen/` (git-ignored). Two programs read it that do not know each other. This page is the only
description they share. Rules are in `research/RESEARCH_PLAN.md`, section "PEAD 預先登記", with the readings of 12a.

| File | One row per | Columns |
|---|---|---|
| `bars_YYYY.parquet` | security and session, 2004 to 2020 | `sid` int32; `symbol`; `d`; `open_ok` (null: no trade by 10:00, reading 28); `close_ok`; `dv` dollars traded; `adj` split factor (shares held per share bought on the first day of the series; `price x adj` runs on over a split); others may be ignored |
| `events.parquet` | filing with Item 2.02 (before 2004-08-23: Item 12), forms 8-K and 8-K/A, all companies that have a listed security at some time | `event_id`; `cik` int64; `accession`; `form`; `symbol`; `sid` Int32, null if no security; `category`; `exchange`; `acceptance` UTC, null if not in the header; `filing_date`; `report_date`; `items`; `drop_reason` |
| `securities.parquet` | sid | `sid`; `cik`; `symbol`; `category`; `exchange`; `is_common` bool |
| `delist.parquet` | sid whose series ends for good before the end of the files | `sid`; `last_day` (last session with a bar); `reason`; `exchange` |
| `eps.parquet` | filing whose press release was read | `accession`; `eps`; `eps_year_ago`; `net_income`; `net_income_year_ago`; `method`; `confidence`; `status` |
| `spread.csv` | model, year, dollar volume | `model`; `year`; `adv_usd`; `base_bps`; `surcharge_open_bps`; `surcharge_auction_bps` |
| `companies.parquet` | cik | `cik`; `sic` |
| `factors.parquet` | session | index = day; `Mkt-RF`, `SMB`, `HML`, `RMW`, `CMA`, `Mom`, `RF`, decimals a day |
| `irx.json`, `spy.json` | | Yahoo chart files of ^IRX and SPY, cut at 2020-12-31 (SPY only for its dividends) |
| `checksums.txt` | file | SHA-256, two spaces, file name; every file of the folder has a line |

## Words
- `category`: `common`, `partnership`, `canadian`, `adr`, `fund`, `other`. Only `common` can be an event or be in the EW basket.
- `exchange`: `NYSE`, `AMEX`, `NASDAQ` or empty.
- `reason`: `takeover` (last price is paid; also a series that goes on under another sid), `bankruptcy`, `cause`, `unknown`
  (these three: minus 30% NYSE and AMEX, minus 55% Nasdaq).
- `drop_reason`: empty, or a fact about the security that no program can see for itself: `no_sid` (no security found in the price
  files), `other_share_class` (another class of the company had the higher dollar volume), `wrong_company` (symbol belongs to another
  company). Such a row is never an event but still counts for the 45-day rule. Stale, repeated, cheap or thin events are **not**
  marked: each program applies these rules itself.
- `status`: `ok` (method starts with `table:` and both EPS figures present) or `unreadable`. A filing without a row was not read;
  if a program needs it (announcement return above the threshold), it must stop and list it, not treat it as unreadable.

- `is_common`: true exactly if `category` is `common`. Empty `exchange`: neither an event nor in the basket; if such a series ends, minus 55%.

## Spread
Half-spread of one side in basis points = max(`base_bps`, 0.005 / price x 10,000) + surcharge. Between two values of `adv_usd` the logs of
the three figures are joined by straight lines in log volume; outside the grid the end value holds. `model` = `main` (reading 18) or
`second`. `year` = year of the fill. `adv_usd` = 60-session median dollar volume at b, for both sides of a trade.
