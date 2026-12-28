"""Agent F: independent second implementation of the PEAD preregistration (RESEARCH_PLAN.md, commit afeffd8).

Written from the specification alone. Only made-up data has been used. Real data is started by the lead with
replica.run and a list of frozen hashes.

  sessions, bars, market   calendar, price store (one sorted key, binary search), delistings, interest
  adapter                  knows file and column names; refuses 2021+ and Nasdaq-100 products
  events                   acceptance time -> b, R, EAR, eligibility, threshold, signal
  trades                   fills, slots, long ledger (one row per trade and day)
  bench, stats, study      SPY and basket, Newey-West and the rest, one whole period with the tests of
                           section 9
  run, fake, ../compare    command line, made-up input, comparison of two results

Section 12a of the plan (readings fixed by the lead, commit 75359f1) is followed too: only earnings per share
read from a table count, no net income fallback; prices in whole hundredths of a cent; a list of all common
stocks is required for real data; the result without the loss on delistings of unknown reason is shown.

How passages that can be read in two ways were read
 1 Acceptance exactly at the close: R is the next session (its close is not after acceptance), b the
   session before.
 2 "One session after / before" counts sessions s with report date < s <= New York acceptance date. A
   report dated Tuesday and accepted Tuesday 17:00 has distance 0, so b = Tuesday. No report date:
   dropped.
 3 Unknown time: accepted after the close of the filing date F. b = last session <= F, R = first session >
   F.
 4 45 days: calendar dates, day 45 included; every Item 2.02 filing of the company counts, also a dropped
   one and an 8-K/A. Same day: known time before unknown time, then accession number.
 5 Median volume: over 60 sessions ending at b, a day without a trade counts as 0. b itself needs a
   closing price.
 6 Share class: highest median volume at b, chosen before the price and volume rule is applied.
 7 A signal that cannot be bought (no opening price, no whole share) takes no slot. EAR ties: accession
   number.
 8 A row without an opening price counts as "no trade" for entry and exit; the exit moves to the next
   opening price.
 9 Delisting: booked at the open of the session after the last trade, in the benchmark basket too. Normal
   exit costs are charged on that amount, also for a takeover.
10 No price from the planned exit to the end of the period: closed at the last price on the last session,
   with costs; the count is in exit_kinds as period_end. A stock whose bars stop before the last loaded
   session without a delisting row counts as delisted without a known reason (30% or 55% loss); the notes
   name them. For missing data that is no delisting, give a row with the last loaded session as last day.
11 Half-spread: volume = the 60-session median at b for both sides, period = day of each fill.
12 Shares after a split may be fractional at the exit; fees are not rounded to cents. The Tiered plan uses
   the Nasdaq auction fee for every stock (dearer than NYSE).
13 The basket holds every common stock that passes, also two classes of one company.
14 Net gain per trade in percent = net / dollars really invested (shares x opening price); also shown / 1280.
15 Newey-West without a small-sample factor. Sharpe with n - 1. Bootstrap blocks run around the end of the
   sample.
16 Jumps without a filing: one-day move above the same quarterly cut-off, no filing in the 10 sessions
   before or after. Fake dates: shown for the jump alone and with the later earnings figure (which looks
   ahead).
"""
