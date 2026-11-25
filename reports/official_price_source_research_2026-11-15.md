# Official auction-price source: research notes (2026-11-15)

Facts only, with sources. No source has been chosen; that decision is the user's.
Items marked UNCONFIRMED could not be read directly: several official pages returned 403, 404 or 401.

## Trade-condition codes (verified by our own request)
Source: Massive `/v3/reference/conditions` (stocks, trade).
- Run: `scripts/s1_6d_massive_conditions.py`, 55 conditions returned.
- Raw file: `data/raw/official_price/massive_reference_conditions_stocks_trade.json` (SHA-256 in the manifest).

| SIP code | Massive id | Name | Updates consolidated open/close |
|---|---|---|---|
| UTP `O` | 25 | Opening Prints | yes |
| UTP `6` | 8 | Closing Prints | yes |
| UTP/CTA `Q` | 16 | Market Center Official Open | no |
| UTP/CTA `M` | 15 | Market Center Official Close | no |
| UTP `X` | 9 / 41 | Cross Trade / Trade Thru Exempt (both mapped to `X`) | yes |
| CTA `O` / `6` | 17 / 19 | Market Center Opening / Closing Trade | yes |

QQQ is Nasdaq-listed (UTP). On 2026-11-12 the IBKR NASDAQ tick `6 X` at 16:00:00 therefore matches **Closing Prints**.
For the open, the matching codes would be `O` (Opening Prints) and/or `Q` (official open). Neither appeared in the 1,017 ticks stamped 09:30:00.

## IBKR historical ticks (docs: interactivebrokers.github.io/tws-api/historical_time_and_sales.html)
- Exactly one of startDateTime or endDateTime is set. A request with only endDateTime returns ticks *ending* at that time.
- numberOfTicks is capped at 1,000. More may be returned so that the last second is complete. No paging cursor is documented.
- UNCONFIRMED:
  - whether `Q` / `M` ticks appear in historical TRADES;
  - the timestamp resolution;
  - whether any API field gives an "official open/close".
- The IBKR trade-conditions page returned 403. A search snippet says Q = official open and M = official close.

## Massive (formerly Polygon), from its docs
- `/v3/trades/{ticker}` returns per-trade conditions, so it can identify opening and closing prints. It is **not** in Stocks Starter; it needs **Developer** (10 years) or Advanced (paid).
- `/v1/open-close` does not say its open/close are official auction prices.
- Massive's blog: `Q` is not sent by every UTP participant. When `M` is absent, the last eligible trade is the center's close.

## Nasdaq
- Nasdaq.com has "Historical NOCP" pages per symbol. The samples showed "Data is currently not available". The QQQ page is UNCONFIRMED.
- Paid sources with NOOP/NOCP or cross data: Data-On-Demand and TotalView-ITCH (NOII).
- What the Nasdaq.com historical "Open" and "Close/Last" columns mean is UNCONFIRMED.

## IB HK commissions for US stocks (search snippet; page returned 403)
- Fixed: USD 0.005 per share, minimum USD 1.00, maximum 1% of trade value.
- Tiered: USD 0.0035 per share up to 300,000 shares a month, minimum USD 0.35.
- The tiered maximum is unresolved (one snippet says 0.5%).
- Differences from the US page: UNCONFIRMED (the US page also returned 403). These match the spec constants (USD 1.00 / USD 0.35).
- Pass-through, SEC fee and FINRA TAF details: UNCONFIRMED.

## Which candidates can identify the auction print
| Candidate | Close | Open | Cost |
|---|---|---|---|
| IBKR historical TRADES ticks | yes (`6` seen) | not found: attempt 3 (ending 09:30:01) returned the full 09:30:00 second (1,017 ticks) with no `O`/`Q`; 09:30:01 onward not examined | current access |
| Massive `/v3/trades` | condition ids 8 / 15 | ids 25 / 16 | paid Developer plan |
| Massive daily, Nasdaq.com table, yfinance | no flag | no flag | free |
| Nasdaq NOCP / NOOP files or pages | official | official | free history UNCONFIRMED; full feeds are paid |
