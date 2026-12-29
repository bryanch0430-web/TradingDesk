"""Names in the frozen data folder, from research/datasets/FROZEN_FORMAT.md. If a column or a word there
changes, this is the only file to change.

Left: name inside the program. Right: name in the file.
"""

BARS_FILE = "bars_{year}.parquet"
BARS = {
    "sid": "sid",
    "symbol": "symbol",
    "d": "d",
    "open": "open_ok",
    "close": "close_ok",
    "dv": "dv",
    "adj": "adj",
}

EVENTS_FILE = "events.parquet"
EVENTS = {
    "event_id": "event_id",
    "cik": "cik",
    "accession": "accession",
    "form": "form",
    "symbol": "symbol",
    "sid": "sid",
    "category": "category",
    "exchange": "exchange",
    "items": "items",
    "accepted": "acceptance",  # UTC, with or without a time zone mark
    "filed": "filing_date",
    "report": "report_date",
    "dropped": "drop_reason",
}

SECURITIES_FILE = "securities.parquet"
SECURITIES = {
    "sid": "sid",
    "cik": "cik",
    "symbol": "symbol",
    "category": "category",
    "exchange": "exchange",
    "is_common": "is_common",
}

DELIST_FILE = "delist.parquet"
DELIST = {"sid": "sid", "last_day": "last_day", "reason": "reason", "exchange": "exchange"}

EPS_FILE = "eps.parquet"
EPS = {
    "accession": "accession",
    "eps": "eps",
    "eps_year_ago": "eps_year_ago",
    "method": "method",
    "status": "status",
}

# Half-spread of one side in basis points: `base` and the surcharge of each kind of fill, by model, year of
# the fill and dollar volume in USD. Between two volumes the program draws straight lines in logs.
SPREAD_FILE = "spread.csv"
SPREAD = {
    "model": "model",
    "year": "year",
    "volume": "adv_usd",
    "base": "base_bps",
    "open": "surcharge_open_bps",
    "auction": "surcharge_auction_bps",
}
SPREAD_WORDS = {"main": "main", "second": "second"}  # reading 18

IRX_FILE = "irx.json"
CHECKSUMS_FILE = "checksums.txt"  # one line per file with its name and SHA-256

# used by the checks of section 9 only
FACTORS_FILE = "factors.parquet"
COMPANIES_FILE = "companies.parquet"
SPY_FILE = "spy.json"  # for its dividends
FACTORS = {"market": "Mkt-RF", "size": "SMB", "momentum": "Mom"}  # daily, decimals, the day is the index
COMPANIES = {"cik": "cik", "sic": "sic"}

# words, compared in lower case without spaces at the ends
FORMS = frozenset({"8-k"})  # an amendment is no event, but it counts for the 45-day rule
COMMON = frozenset({"common"})
EXCHANGES = {
    "nyse": "NYSE",
    "new york stock exchange": "NYSE",
    "amex": "AMEX",
    "nyse american": "AMEX",
    "nyse mkt": "AMEX",
    "nyse amex": "AMEX",
    "american stock exchange": "AMEX",
    "nasdaq": "NASDAQ",
}
REASONS = {"takeover": "takeover", "bankruptcy": "bankruptcy", "cause": "cause", "unknown": "unknown"}
DROPPED = frozenset({"no_sid", "other_share_class", "wrong_company"})  # no event, but the 45-day rule sees it
READABLE_EPS = "table:"  # start of `method` (reading 1)
EPS_STATUS = {"ok": True, "unreadable": False}
SPY = "SPY"
