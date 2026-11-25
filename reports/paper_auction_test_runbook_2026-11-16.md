# Paper auction-order test — runbook for Monday 2026-11-16

Script: `scripts/paper_auction_order_test.py`. Paper account only (aborts unless exactly one `DU…` account on port 7497).
1 share of QQQ. Without `--submit` it is a dry run.

US is on EST (UTC−5), so Taipei = ET + 13 h.

| Step | Command | Allowed window (ET, Mon 16 Nov) | Taipei time |
|---|---|---|---|
| 1. MOO buy 1 | `.venv/Scripts/python -I -W ignore scripts/paper_auction_order_test.py open --submit` | 04:00 – 09:27:30 | Mon 17:00 – 22:27:30 |
| 2. MOC sell residual (or buy 1 then cancel if flat) | `.venv/Scripts/python -I -W ignore scripts/paper_auction_order_test.py close --submit` | 15:00 – 15:40 | Tue 04:00 – 04:40 |
| 3. Reconcile (read-only) | `.venv/Scripts/python -I -W ignore scripts/paper_auction_order_test.py reconcile` | 16:05 – 19:55 | Tue 05:05 – 08:55 |

## When you need to be at the computer (Taipei time)

| When | What you do | Time needed |
|---|---|---|
| Mon 16 Nov, about 22:00–22:20 (deadline 22:27:30) | Check TWS paper is logged in; run step 1 | about 5 min |
| Tue 17 Nov, 04:00–04:40 (closing auction is at 05:00) | Run step 2 | about 5 min |
| Tue 17 Nov, any time 05:05–08:55 | Run step 3 | about 2 min |

- **TWS must be running at the moment each command runs.**
- **Leave it running from Monday evening until step 3 is done.** You do not have to sit with it in between.
- **Do not close TWS before 05:00** after step 2. IBKR normally keeps a submitted MOC order on its own servers even if TWS disconnects, but that has not been verified for this account. To keep the test clean, TWS stays open through the 05:00 auction.
- Step 3 is read-only, so it can wait until you wake up, as long as it runs before 08:55.
- **TWS auto-logoff / auto-restart time** (Global Configuration → Lock and Exit) must not fall between 22:00 Mon and 09:00 Tue Taipei.

Before step 1:
- TWS **paper** logged in, API enabled on port 7497, "Read-Only API" off (orders need write access).
- No open QQQ order and no QQQ position in the paper account (the script aborts otherwise).
- TWS daily auto-logoff / restart time set so that TWS is still running at 04:00–04:40 Taipei.

What gets recorded (audit log `logs/trial_and_data_access_log.jsonl`): order status, any reject code and message,
fill price and time for the paper account. Account ids are masked.

Not part of this test: the 09:24:58 ET snapshot (user instruction: wait until the real-account status is confirmed).

Checked 2026-11-15: a dry run of `open` outside the window aborts as designed
("outside allowed window … now Sat 14:27:34" ET), and the audit record shows FAILED / aborted.
