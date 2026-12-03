# Paper closing-auction (MOC) test — run it yourself, Wed 18 Nov 2026 (US session)

For running without Claude. Every run writes its own audit record to `logs/trial_and_data_access_log.jsonl`,
so Claude can check the results later.

## UPDATE 2026-11-26: use IB Gateway (paper), not TWS
- The script now connects to port **4002** (IB Gateway paper) by default. The commands below are unchanged.
- Use `--port 7497` only if you run TWS paper instead.
- Do not run TWS and Gateway at the same time.
- In Gateway, untick "Read-Only API" (Configure → Settings → API → Settings), or orders will be rejected.
- The 2026-11-18 and 2026-11-25 scheduled runs both failed: TWS was logged off, then locked (Error 438). No order was sent either time.

## UPDATE 2026-11-17: steps A2 and B are scheduled — you do NOT need to type them

Windows Task Scheduler has two one-time tasks, created with the user's approval:

| Task | Runs (Taipei) | Command | Output file |
|---|---|---|---|
| `S3_paper_close` | Wed 2026-11-18 22:45 | `close --early --submit` | `logs\sched_close_2026-11-18.txt` |
| `S3_paper_reconcile` | Thu 2026-11-19 05:30 | `reconcile` | `logs\sched_reconcile_2026-11-18.txt` |

- Both tasks have WakeToRun on, a 10-minute limit, and only run while you are logged on to Windows (a locked screen is fine).
- **All you do:** on Wed 09:30, log in to TWS **paper**, then leave the PC on and do not log off Windows.
- **Do not run A2 by hand as well** — the scheduled run would then abort because an open QQQ order exists.
- **Afterwards:** delete both tasks in Task Scheduler, or Claude will.
- The command line was tested on 2026-11-17 as a dry run outside the window; it aborted as designed.

## State before you start
- Paper account holds **1 QQQ share**: bought by the MOO test, filled 2026-11-16 09:30:05 ET.
- **No open QQQ orders.** The first MOC sell (stuck in `PendingSubmit`) was cancelled on 2026-11-17.
- 2026-11-18 is a full NYSE session (16:00 ET close), checked with exchange_calendars.

## Times (Taipei)

| Taipei time | ET | What |
|---|---|---|
| Wed 09:30 | Tue 20:30 | Computer on, TWS **paper** logged in. Leave it running. |
| **Wed 22:35 – Thu 04:40** | Wed 09:35 – 15:40 | Step A: send the MOC sell (any time in this window) |
| Thu 05:00 | Wed 16:00 | Closing auction (nothing to do) |
| **Thu 05:05 – 08:55** | Wed 16:05 – 19:55 | Step B: reconcile (read-only) |
| Thu 09:00 | — | TWS auto-logoff (already set) |

**Do not let the computer sleep, and do not close TWS between step A and 05:00 Thursday.**

## Commands (PowerShell)

Open PowerShell and go to the project folder first:
```
cd C:\Users\Bryan\Documents\S3-event-research
```

**Step A1 — dry run (sends nothing):**
```
.\.venv\Scripts\python.exe -I -W ignore scripts\paper_auction_order_test.py close --early
```
Expected: `DRY RUN: would send MOC_SELL_1 (1 share QQQ, MOC/DAY) to paper`.
If it prints `ABORT…` or `outside allowed window…`, stop and do not send.

**Step A2 — send (run ONCE only):**
```
.\.venv\Scripts\python.exe -I -W ignore scripts\paper_auction_order_test.py close --early --submit
```
- Expected: `MOC_SELL_1: status=...`. Status `PreSubmitted` or `Submitted` = accepted.
- `PendingSubmit` (what happened on Monday) means TWS has the order but the API had not seen it confirmed yet. Leave it; **do not run A2 again**. A second run would abort anyway, because an open QQQ order exists.
- `Cancelled`, `Inactive` or an error code = rejected. Note the message; do not retry.

**Step B — reconcile (read-only), Thu 05:05–08:55 Taipei:**
```
.\.venv\Scripts\python.exe -I -W ignore scripts\paper_auction_order_test.py reconcile
```

| Output | Meaning |
|---|---|
| `position QQQ=0.0; open test orders=0; fills=1` (or more) | MOC sell executed — test complete |
| `position QQQ=1.0; open test orders=0` | MOC did not execute (order dropped or rejected) |
| `position QQQ=1.0; open test orders=1` | MOC order still open after the close — unexpected; tell Claude next time |

## Do not
- Do not run any command with `--submit` more than once.
- Do not use `open --submit` (the MOO test is already done).
- Do not change TWS settings.
