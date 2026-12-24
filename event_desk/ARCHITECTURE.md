# event_desk safety baseline: architecture

This describes the code of the P0 hardening branch (Phases 1 to 3), read from the code, not from memory. Pointers are
`file:function` (no line numbers, they rot). `RISK_POLICY.md` is the policy text; where this file and the code differ,
the code wins and the difference is a bug in this file. Where something is not implemented, this file says so.

Phase 1 = single trade-authorisation gate, worker lease, backup/restore (schema v1).
Phase 2 = ledgers, commission status, order state machine, executions, reconcile runs and the lock (schema v2).
Phase 3 = exit incidents, position epochs and lots, BUY parameter rule, pre-close BUY cutoff (schema v3). Its Inactive-order change (section G) was withdrawn: Inactive broker orders are not counted as working, same as Phase 2.

## 1. Purpose and non-goals

### Purpose

`event_desk` is an LLM-driven desk that watches a universe of 22 ETFs (`config/desk.toml` `[[etf]]`; the four crypto funds IBIT, BITU, SBIT and ETHA were removed on 2026-12-18) and trades them in
an IB Gateway **paper** account, with SQLite as the system of record. The safety baseline makes four things true:

1. An order can only leave the process through one path, and every check on that path is repeated right before the
   broker call (section 3).
2. Two processes can never both place orders (lease, section 2), and a process that loses the lease stops placing.
3. The desk's own record (orders, executions, positions) is compared with the broker continuously, and a disagreement
   stops new BUYs until a clean comparison (section 5). Exits are never blocked by that stop.
4. The database can be backed up, restored and migrated without silently losing safety state (section 9).

### Paper only

- `ibkr.py`: `ALLOWED_PORTS = (PAPER_PORT,)` with `PAPER_PORT = 4002`, host `127.0.0.1`. `ibkr.check_port` raises
  `BrokerError` for any other port, before any connection is made. Every connection goes through `ibkr.connect`, which
  calls `ibkr.check_paper_accounts`: the login must manage exactly one account, it must start with `DU`, and it must equal
  the configured account (`DESK_PAPER_ACCOUNT` env var, else `[execution] paper_account`; `settings.configured_paper_account`).
- `risk.evaluate_and_reserve` also refuses a port other than 4002, a snapshot whose source is not `ibkr_paper`, a
  read-only Gateway, and an expected account that does not start with `DU`.
- There is exactly one `ib.placeOrder` call (`ibkr._place_order`) and one `ib.cancelOrder` call (`ibkr.PaperExecutor._send_cancel`)
  in the package. `tests/test_desk.py` asserts that the source contains exactly one `ib.placeOrder(`.
- `[execution] mode` is `paper_submit` or `log_only`. Anything else, including a missing value, does not submit
  (`risk.evaluate_and_reserve`: `mode != "paper_submit"` is a rejection).
- No live-account code path exists. Nothing in this document describes one.

### Isolation from the other lines of this repository

Three rules, one per work line of this repository (S3, patterns, desk): (1) `event_desk` does not import or read `s3/`, `patterns/`,
`patterns_core/`, `s3api/`, `patternsapi/` or `panel/`; (2) it reads and writes only `data/desk/`, `logs/desk/` and its own
`event_desk/` package (`settings.DATA`, `settings.LOGS`); (3) the IBKR order-reference prefix `desk:` (`authz.ORDER_REF_PREFIX`)
is how reconcile recognises the desk's own orders, so it must never change.

`settings.ROOT` is the parent of the `event_desk` package directory, so `settings.DATA` is the `data/desk/` of whichever
checkout the code runs from. A second checkout has its own database, kill switch and baseline file unless it is pointed
at the same files.

### The LLM has no order or config powers

- The Claude CLI is called with `--tools "" --strict-mcp-config --setting-sources ""` and secret variables removed from its environment (`llm.call_claude_cli`).
  It cannot reach files, MCP servers or the network from the CLI.
  The user's own Claude Code setup (CLAUDE.md, plugin hooks, `advisorModel`) is not loaded, so it cannot change a decision.
- Its only tools are the functions in `agent.TOOLS`, executed by `agent.py` in the worker process. They are read-only
  data lookups, plus `set_kline_watch` / `cancel_kline_watch` (`watches.py`), which write a watch row that later wakes
  research. No tool places, modifies or cancels an order, changes `desk.toml`, the kill switch, the lock, the lease, or an exit incident.
- The model's output is a list of decisions (`BUY`/`SELL`/`HOLD` with size, stop, holding days). It is validated
  (`llm.validate`), grounded (`llm.ground_buy_evidence`), optionally reviewed by a second model (`risk_review.py`,
  fail closed), and then handed to `risk.evaluate_and_reserve`, which is ordinary code that does not trust it.
  The guards in `llm.py` can only turn a BUY into a smaller BUY or a HOLD; they never touch SELL or HOLD.
- Exits are not automatic. The exit monitor only enqueues a `POSITION_EXIT` event; the model decides SELL or HOLD
  (section 11).
- Old news skips the AI (`worker.skip_old_news_once`, `[news] max_ai_news_age_minutes = 30`, user decision 2026-12-22):
  before each claim, a PENDING live NEWS event published more than 30 minutes ago becomes `EXPIRED_BACKLOG`, unless it
  names a held fund (broker snapshot or an open position epoch). Never skipped: any other event type, a replay, a redo the
  user asked for. Unknown holdings or an error skip nothing; the 4-hour rule (`max_pending_news_age_hours`) still applies.
  The article stays in `news_items` for the AI's news lookups. 0 or missing = off.
- Trigger policy v5 (`trigger_gate.py`, `[trigger_policy]`, 2026-12-24): before each claim, `worker.gate_weak_triggers_once` holds back
  media NEWS, KLINE_ALERT and counter-trend MTF_SETUP events (`EXPIRED_BACKLOG`, `events.error = "gate:<reason>"`), and
  `worker.scan_scheduled_review_once` queues one `SCHEDULED_REVIEW` an hour (10:00 to 15:00 New York) that shows the AI all of them
  together. At once as before: exits, watches, revalidation, trend setups, official (`high_impact_sources`) or pushed news, a redo, and
  anything naming a held fund. Unknown holdings, an error or an unusable section hold nothing back. A review is skipped when nothing was
  held back and nothing is held, when it is more than `review_max_late_minutes` late, or within 10 minutes of the end of new BUYs.
  Queue order: exits, watches, MTF setups, the review, candle alerts, revalidation, news. `worker --once` does not use the gate for
  its manual poll. `enabled = false` switches both off.
- Model routing (`llm.select_model`, `[llm]` in `desk.toml`): routine media NEWS / REVALIDATE_RTH -> `fast_model`
  (Haiku); MTF_SETUP, KLINE_WATCH and official high-impact news -> `intraday_model`; KLINE_ALERT and price
  POSITION_EXITs -> `postclose_model` (Sonnet); a POSITION_EXIT whose own `payload.reason_code` is `EOD_EXIT` /
  `TIME_STOP` -> `time_exit_model` (claude_cli) / `anthropic_time_exit_model` (anthropic_api), Claude Opus 5.5 since
  2026-12-18 (empty = `postclose_model`). A non-empty `[llm] model` overrides all of it; Poe / DeepSeek / Qwen have
  their own models. A token / rate limit on the primary runs `fallback_providers` (each with its own model); any other
  error fails the run. A time exit first retries any failure of its model ONCE on the same provider with the model
  routed without the time-exit key (no cooldown if that answers; its own error then follows the rule above). The BUY risk review uses the model routed without the time-exit key. Opus trades cost and
  latency for a deeper hold / sell review; the EOD window is 30 minutes before the close.

## 2. Processes and the worker lease

### Processes

| Process | Started by | Opens the DB | Talks to IBKR | Can place orders |
|---|---|---|---|---|
| worker | `python -m event_desk worker` (`__main__.worker_cmd`, `worker.DeskWorker.run_forever`) | read-write, one `DeskStore` | yes (client ids 731 read, 732 trade, 733 NAV) | yes, only through `PaperExecutor.submit_order` |
| API | `python -m event_desk api` (`api.make_server`, `ThreadingHTTPServer` on `127.0.0.1:8003`) | read-write `DeskStore` (it runs migrations and `migrate_legacy_files` on open) | has a `PaperExecutor` for quotes, bars and snapshots | no: `submit_order` is called only in `worker.py`; the API never sets a lease checker |
| CLI commands | `reconcile`, `backup`, `restore`, `kill`, `unkill`, `status`, `backfill`, `replay`, `run`, `step`, `holdings`, `quote` (`__main__.main`) | per command; every command that opens a `DeskStore` also migrates | `reconcile`, `holdings`, `quote` | no (`run` and `step` are `LOG_ONLY`; the legacy `ibkr.submit` raises) |

The API's routes (`api.handle_request`) are GET views plus three POSTs: `/api/desk/decisions/<id>/redo` (enqueues an
event), `/api/desk/watches/<id>/cancel` (cancels a watch) and `/api/desk/events/news` (ingests a news item). All three
write database rows; none can transmit an order. The Host header must be `127.0.0.1` or `localhost`, or empty (an empty header is accepted).

### The lease (`lease.py`, table `worker_lease`)

- One row per lease name (`desk-worker`): `worker_instance_id`, `lease_generation`, `lease_expires_utc`, `released_utc`.
- `lease.acquire` (inside `BEGIN IMMEDIATE`): if a row exists, is not released and has not expired, it raises `LeaseHeld`.
  Otherwise it takes over and adds one to `lease_generation`. The generation is never reset, so it is a fencing token.
- `lease.renew` raises `LeaseLost` if the row is no longer ours (other instance, other generation, released, expired) or
  if the clock went backwards more than 5 s relative to the stored renewal.
- `lease.assert_held` is the fence: it raises `LeaseLost` unless the row is ours and live, and also raises if called
  inside an open transaction.
- Defaults (`[worker]`): TTL 90 s (`lease_ttl_seconds`), renewed every 15 s (`lease_renew_seconds`).

### How the worker uses it (`worker.DeskWorker`)

1. `acquire_lease` (called first in `run_forever`) also installs `executor.lease_checker = assert_lease_held`.
2. `start_lease_heartbeat` starts a daemon thread that renews every `lease_renew_seconds`. It uses the shared `DeskStore`
   connection under the store's lock (not a second connection, despite the comment in `desk.toml`). A `LeaseLost`
   in the thread sets `active_lease = None` for good; there is no automatic re-acquire. `raise_if_lease_lost` makes the main loop exit non-zero.
   Any other renewal error is logged and retried at the next beat; the lease then simply expires if it never succeeds.
3. A `LeaseLost` seen on any thread (for example inside a research thread) goes through `_note_lease_lost`, so no
   further event is claimed.
4. `release_lease` (shutdown, in the `finally` of `run_forever`): sets `active_lease = None` first, so every submit that
   has not passed its final check is refused; waits up to `SHUTDOWN_DRAIN_SECONDS` (60 s) for the executor's submit lock,
   i.e. for a submit already past its final fence; then stops the heartbeat and releases the row. If the drain times
   out the row is not released and expires by TTL.
5. `PaperExecutor._check_lease` raises `LeaseLost` when no `lease_checker` is set (fail closed). The API's executor
   has none, so it could not submit even if called.
6. `reconcile` and `restore` CLI commands take the same lease (`__main__._cli_lease`, `_CliLeaseHeartbeat`), so they are
   refused while a worker holds it. `reconcile` holds it for its whole run. `restore` holds it only until just before the
   file swap (heartbeat stopped, connection closed); the restored file has its own lease row, so from the swap on only
   `STOP_ORDERS` protects it (section 9).

### Startup order (`worker.DeskWorker.run_forever`)

1. `acquire_lease`. A second worker gets `LeaseHeld` and does not start.
2. `start_lease_heartbeat`.
3. `store.recover_uncertain_orders(grace_seconds=0)`: every non-replay `PENDING_SEND` order becomes `PENDING_RECONCILE`
   (never re-sent). This is the crash recovery for an order whose send outcome is unknown.
4. `store.recover_stale_running_runs(active_lease_generation=gen)`: `RUNNING` research runs and `PROCESSING` events of an
   older lease generation, or older than the stale cutoff, become `INTERRUPTED` / `FAILED`. Orphaned `POSITION_EXIT`
   events move their incident back to `TRIGGERED` (`worker._orphaned_exit_incidents`).
5. `reconcile_once()` (section 5). Only after it returns does the loop start: no event is claimed and no news is polled
   before it. If it raises, the worker stops. If the Gateway cannot be reached it does not raise: it records an
   `INCOMPLETE` run and the loop starts anyway (see section 11).
6. The loop (about every second): lease check, recover stale runs (every 300 s), prices, news (RSS, SEC, Finnhub, Massive),
   macro, K-line / MTF / watch scans, `check_exits_once` (every 20 s), claim and process events, `reconcile_once` (every 15 s).

## 3. The single order path

```
news / K-line / MTF / watch / exit monitor
  -> events table (PENDING)
  -> worker claims an event  (store.claim_next_pending_event; POSITION_EXIT first)
  -> agent.run_research      (LLM, tools, llm.validate, grounding, risk review)
  -> risk.evaluate_and_reserve  (independent checks, atomic reservation)
       -> store.reserve_and_create_order   (BEGIN IMMEDIATE; authz.issue; PENDING_SEND row)
  -> PaperExecutor.submit_order(AuthorizedTradeIntent)  (the submit gate)
  -> ib.placeOrder
```

`worker._process_event_impl` runs the risk step and the submit step under `_exec_lock`, so risk, reservation and
submission are serialized across the research threads. Research itself runs in parallel (`[worker] research_concurrency`).
With `--no-submit`, every approved order is ended `BLOCKED` before the broker.

### 3.1 What `authz.AuthorizedTradeIntent` is

An immutable record built only by `authz.issue`. Direct construction raises (`NOT_ISSUED`), `dataclasses.replace` copies
are refused (seal), and `verify_for_submit` accepts only objects registered inside `issue` (`_ISSUED`). The guard stops
accidental and indirect construction. It does not defend against hostile code in the same process (the module says so).

Allowed shapes (`authz.ALLOWED_ORDER_SHAPES`): `BUY LMT DAY`, `SELL LMT DAY`, `SELL MKT OPG`. A `BUY MKT OPG` is named and
refused (`BUY_MARKET_ON_OPEN_FORBIDDEN`); anything else is `ORDER_SHAPE_NOT_ALLOWED`. Only `source_mode == "live"` can be
issued; `replay`, `backfill`, `manual`, `log_only` and unknown values never can (`SOURCE_NOT_AUTHORIZING`). Prices are
`Decimal`, times are timezone-aware UTC, quantity is an `int >= 1`, an LMT needs a finite price and a `quote_id`, and
a SELL needs a `position_epoch`.

### 3.2 Checks in order: `risk.evaluate_and_reserve`

For each proposal (`status` of the research must be `OK`, otherwise nothing is evaluated):

1. `HOLD` -> a `HOLD_NO_ORDER` risk row, no order.
2. `release_guard.is_excluded(symbol)` -> `REJECTED`.
3. Execution policy is chosen: `INTRADAY_LMT` in RTH; `EXTENDED_LMT` only if `extended_hours_enabled` and the trigger allows;
   `DEFER_TO_RTH` for off-hours BUY (any trigger) and off-hours SELL from NEWS / REVALIDATE_RTH / MTF_SETUP / KLINE_WATCH;
   `NEXT_SESSION_MOO` (`SELL MKT OPG`) for an off-hours SELL from POSITION_EXIT, KLINE_ALERT or other triggers.
4. Not a SELL and `RECONCILIATION_REQUIRED` set -> `REJECTED` (before any deferral; nothing is queued for later).
5. BUY only: `risk.buy_param_problems` (`size_pct`, `holding_days`, `stop_pct` must be present, numeric, finite, positive;
   `holding_days` >= 1 after truncation) -> `REJECTED` `BUY_PARAMS_INVALID`.
6. BUY only: `ibkr.exit_incident_buy_refusal` -> `REJECTED` `EXIT_INCIDENT_OPEN` (unreadable table also refuses).
7. K-line alert rules: a `KLINE_ALERT` revalidation is never deferred again and never sent off-hours; the alert is valid
   only on the first XNYS session after its `bar_date` (`risk.kline_alert_valid_session`); otherwise `EXPIRED`.
8. BUY only: `ibkr.new_position_cutoff_refusal` -> `REJECTED` `NEW_POSITION_CUTOFF` (section 8).
9. Policy `DEFER_TO_RTH` -> a `REVALIDATE_RTH` event is enqueued for just after the next open (`store.enqueue_revalidation_event`),
   risk row `DEFERRED`, stop. The origin and the first scheduled time survive re-deferral (`risk._revalidation_payload`).
10. `[llm] require_tool_before_trade`: at least one successful non-bookkeeping tool call, else `REJECTED`.
11. Mode and account gates, each a separate rejection: `is_replay`; `effective_source != "live"` (set by `risk`: `replay`,
    `backfill` for backfill-sourced events, `log_only` unless `mode == "paper_submit"`); `mode != "paper_submit"`;
    kill switch file exists; the lock again (a BUY only, because the lock may have been set meanwhile); `port != 4002`;
    snapshot source not `ibkr_paper`; `readonly_only`; configured account missing or not `DU...`; the snapshot's exact
    account differs; `NetLiquidation` or `AvailableFunds` missing; `NetLiquidation <= 0`; `ibkr.check_drawdown`
    (30% below the first-seen baseline in `data/desk/paper_baseline.json`, written once on first sight); BUY symbol not in the universe.
12. Policy-specific checks.
    - `INTRADAY_LMT` / `EXTENDED_LMT`: for `REVALIDATE_RTH`, `risk.revalidation_expiry_reason` (age, scheduled day,
      fail closed on missing timestamps); proposal age <= `proposal_ttl_seconds` (60); a live, non-delayed quote with bid, ask and time;
      quote age <= `max_quote_age_seconds` (15); spread <= `max_spread_bps` (50). The limit is the ask plus (BUY) or the bid
      minus (SELL) `limit_slippage_bps` (25), rounded to a cent in the safe direction. `quote_id` is recorded. The intent
      expires at decision time plus the proposal TTL.
    - `NEXT_SESSION_MOO`: a BUY is refused outright; proposal age <= `moo_proposal_ttl_hours`; now before the next session's
      OPG cut-off (`calendar.moo_cutoff_utc`); a positive last daily close exists for sizing. The intent expires at the cut-off.
13. `ttl_seconds > 0`, else `EXPIRED`.
14. The symbol's epoch token (`store.current_epoch_token`). A BUY whose token cannot be read is `REJECTED`; a SELL falls back to
    `risk.legacy_position_epoch`, so a SELL always has a non-empty `position_epoch`.
15. `store.reserve_and_create_order` in one `BEGIN IMMEDIATE` transaction:
    - an existing row with the same `intent_key` (`<root_event_id>:<symbol>:<action>`) -> `REJECTED_DUPLICATE_INTENT`;
    - sum the reservations of all active orders (BUY cash pro rata by remaining quantity; SELL remaining shares) and add
      broker open orders the desk has no row for;
    - BUY: `min(AvailableFunds, NLV * 100%) - reserved BUY cash`, and symbol room `NLV * 25% - held value - reserved BUY for the symbol`;
      quantity is rounded down; below one share is a rejection;
    - SELL: `held (snapshot) - reserved SELL shares`; the requested quantity is capped to that, never resized upward;
    - `is_replay` -> rejected;
    - `authz.issue` (any `AuthorizationError` becomes a rejected risk row);
    - writes `risk_checks`, `trade_authorizations` and the `orders` row (`PENDING_SEND`, with `source_mode`, `auth_id`,
      `position_epoch`, `snapshot_id`, `quote_id`, `config_hash`) in the same transaction.

### 3.3 The submit gate: `ibkr.PaperExecutor.submit_order`

It holds the executor lock (`submit_lock`) for the whole submit, and accepts only an `AuthorizedTradeIntent`.

| Step | Check (function) | Failure |
|---|---|---|
| S0 | `release_guard.assert_allowed(symbol)` | raises |
| S1 | `_check_lease` (no checker = refuse) | `LeaseLost` raised; row untouched |
| S2 | `_verify_intent_now` -> `authz.verify_for_submit` (list below) | `BLOCKED` (or `EXPIRED`), reservation released; hard codes are raised and the row is handled by the caller |
| S3 | `_lock_refusal_before_connect` (BUY while locked); `_phase3_buy_refusal` (BUY: incident, cutoff) | `BLOCKED` (`_refuse_for_lock`), only if still `PENDING_SEND` |
| S4 | `check_port`; configured account present and `DU...`; `connect` (client id 732, not read-only; one account, `DU`, equals configured) | `BLOCKED` |
| S5 | the connection is read-only (`readonly_api`) | `BLOCKED` |
| S6 | idempotency: `ib.openTrades()` or `ib.fills()` already holds this `orderRef` | never placed; status applied; `PENDING_RECONCILE` if it does not confirm working |
| S7 | `qualifyContracts` | `REJECTED` |
| S8 | `_check_lease` again, then `_verify_intent_now` again with a fresh clock, kill switch, drawdown and row (connect can take 15 s or more) | `BLOCKED` |
| S9 | `_lock_refusal_final` (lock: BUY refused, SELL cap against a fresh broker read) and `_phase3_buy_refusal` again | `BLOCKED` |
| S10 | `Order(..., transmit=True, outsideRth=False, orderRef=<desk:...>, account=<DU>)` then `ib.placeOrder` | see below |

`authz.verify_for_submit`, in order: kill switch (anything but exactly `False` refuses; unknown is `STATE_UNKNOWN`);
drawdown halt (same rule; `ibkr._drawdown_state_for_submit` reads the latest stored holdings snapshot, and an
unreadable snapshot is `None`, a refusal); issued-object registry and seal; full field re-validation; `now < expires_utc`;
not before `issued_utc` minus 5 s; `config_hash` equals the current hash of `[execution]`, `[intraday]`, `[llm.risk_review]`,
`[profitability]`, `[downtime_backfill]` (`authz.DEFAULT_CONFIG_SECTIONS`). The "current" config is the in-memory config the executor was given (`DeskWorker.__init__` sets `executor._cfg = cfg` when neither a config nor a getter was set; no getter is wired in `worker_cmd`). So the check catches a different config object inside one process, not an edit to `desk.toml` on disk: that takes effect at the next worker restart, when new orders are issued with the new hash;
the order row exists, is `PENDING_SEND`, is not a replay, has `source_mode == "live"` and `auth_id == intent.auth_id`;
`order_ref`, `intent_key`, `symbol`, `action`, `order_type`, `tif`, `quantity`, `limit_price` all equal the intent; the
position epoch token (BUY refused if it changed or cannot be read; SELL never refused, a change is only logged).

After `placeOrder` is called, the code never blocks or re-sends: if the connection fails, or the status is unclear, the row
becomes `PENDING_RECONCILE` and reconcile decides (`ibkr._submit_order_unlocked`, the `except` branch). The one exception
is a read-only rejection tied to this order (`_readonly_rejection_of_this_order`: error `reqId` equals the order id, status
not working, no fills), which ends `BLOCKED`. Any other error before `placeOrder` releases a `PENDING_SEND` row as `BLOCKED`
(`_release_unsent_row`).

### 3.4 Which checks are re-checked right before `placeOrder`

Re-checked immediately before `placeOrder` (S8 and S9, a second time after `connect`): lease; kill switch; drawdown (from the latest stored snapshot, not a
fresh broker read); intent expiry; config hash; the order row and its binding; epoch token (BUY); the lock (BUY refused; SELL
capped against a fresh broker position); BUY exit-incident block; BUY pre-close cutoff.
Checked once, earlier (S4 to S6): port; account; read-only Gateway; idempotency against `openTrades` and `fills`.

Not re-checked at submit: quote freshness and spread (the intent's TTL is the only age bound), symbol universe, the
25% symbol cap and the cash budget (both are reserved atomically at step 15 and trusted afterwards), the model's grounding,
and the SELL quantity against the broker when the lock is **not** set (the SELL was capped at reservation time against the
snapshot and active reservations). The 30% drawdown is judged on the stored snapshot, which can be older than the quote.

## 4. Order state machine (`order_state.py`)

Statuses. Active (hold their reservation): `PENDING_SEND`, `PRE_SUBMITTED`, `SUBMITTED`, `PARTIALLY_FILLED`,
`PENDING_RECONCILE`, `CANCEL_REQUESTED`. Terminal (absorbing, reservation released): `FILLED`, `CANCELLED`, `REJECTED`,
`RECONCILE_NOT_FOUND`, `BLOCKED`, `EXPIRED`. `store.ACTIVE_ORDER_STATUSES` and `TERMINAL_ORDER_STATUSES` mirror these.

Transitions (`order_state.TRANSITIONS`; a same-status write is always legal):

| From | To |
|---|---|
| `PENDING_SEND` | working states, `CANCEL_REQUESTED`, `PENDING_RECONCILE`, `FILLED`, `CANCELLED`, `REJECTED`, `BLOCKED`, `EXPIRED` |
| `PRE_SUBMITTED`, `SUBMITTED`, `PARTIALLY_FILLED` | working states, `CANCEL_REQUESTED`, `PENDING_RECONCILE`, `FILLED`, `CANCELLED` |
| `CANCEL_REQUESTED` | `FILLED`, `CANCELLED` only (never back to working, never to "uncertain") |
| `PENDING_RECONCILE` | working states, `CANCEL_REQUESTED`, `FILLED`, `CANCELLED`, `RECONCILE_NOT_FOUND` |
| any terminal | itself only |

Rules:

- Every status write goes through `order_state.check_transition`: `store.update_order_state` (illegal moves are refused,
  logged, a note is appended, and the quantity/time fields of that write are dropped), `store.record_fill_ex` (via
  `apply_broker_event` with `EV_FILL`), `store.recover_uncertain_orders` (checks `PENDING_SEND -> PENDING_RECONCILE`).
- `PENDING_SEND` means "not known to have reached the broker". Startup recovery, `worker._recover_stuck_orders_for_reconcile`
  (periodic; only for orders whose authorisation has expired past a 60 s grace, under the submit lock) and
  `_mark_uncertain_if_unsent` move it to `PENDING_RECONCILE`. Nothing ever sends a `PENDING_RECONCILE` row again.
- `PENDING_SEND` is never ended by "not listed at the broker" (the send may be in flight).
- `CANCEL_REQUESTED` is written, with `cancel_requested_utc` and `cancel_reason`, **before** `cancelOrder` is sent
  (`ibkr._cancel_if_expired`; only for `desk:` intraday LMT orders past `cancel_after_utc`; needs the lease when a lease checker is set).
  Its reservation stays. It ends only on a broker report (`Cancelled`, `Filled`) or a full-coverage "not listed".
  `ibkr._resend_cancel_if_due` sends the cancel again after `[reconcile] cancel_resend_seconds` (60) if the broker still lists
  the order as working (never for `PendingCancel`), via the same `_send_cancel`.
- Broker status mapping (`order_state.map_ib_status`): `Cancelled` / `ApiCancelled` with all shares recorded is `FILLED`, otherwise
  `CANCELLED`; all shares recorded is `FILLED` whatever the broker shows; `Filled` without the fills recorded, and `Inactive`,
  hold the row (`needs_reconciliation`); `PendingCancel` is `CANCEL_REQUESTED`; `PreSubmitted` / `PendingSubmit` / `ApiPending` are
  `PRE_SUBMITTED`; the rest working states are `SUBMITTED`; partial fills make `PARTIALLY_FILLED`. Unknown input returns `None` and
  the event is refused.
- A fill after a terminal state is recorded (`record_fill_ex`), never reopens the order, and is noted in the order's messages. Because it is recorded,
  the position comparison still agrees; the lock follows only if the fill is an over-fill anomaly (`EXECUTION_ANOMALY`).
- "Not listed" (`EV_NOT_LISTED`): with full execution coverage a complete row becomes `FILLED`; a never-filled
  `PENDING_RECONCILE` row becomes `RECONCILE_NOT_FOUND`; anything else `CANCELLED` with its recorded fills and the remainder released.
  Without coverage the row stays and the run reports a mismatch.
- A broker completed-order record (`ib.reqCompletedOrders`) can end an old row that coverage cannot reach
  (`ibkr._resolve_from_completed`, `order_state._apply_completed`): matched on `desk:` orderRef, account, symbol, action and
  quantity; status `Filled` / `Cancelled` / `ApiCancelled`; the broker's filled quantity must equal the recorded fills. Anything else
  keeps the row (`UNRESOLVED_ACTIVE_ORDER`). A failed read is incomplete coverage, never "not found".

## 5. Executions, reconcile runs, the watermark and `RECONCILIATION_REQUIRED`

### Executions (`store.record_fill_ex`, `ibkr._record_ib_fill`)

- An IB execution id of the exact shape `XXXXXXXX.XXXXXXXX.NN.RR` is split into a base and a revision `RR`
  (`order_state.split_exec_id`); any other id is its own base with revision 0. The shape is **not verified** against IBKR.
- `(broker_exec_id, exec_revision)` is unique (partial unique index `idx_fills_exec_rev`); a repeat is not inserted twice.
  A higher revision of the same base on the same order marks the lower ones `superseded = 1`; a lower revision arriving
  later is stored already superseded. Order totals (`filled_qty`, `remaining_qty`, `avg_fill_price`) are recomputed from non-superseded rows.
- Refused as anomalies (not stored): missing id, non-positive or fractional shares or price, symbol mismatch, side mismatch.
  Stored but flagged: over-fill, an id base used on another order, a status change refused by the state machine.
- A repeat of a stored fill with a `REPORTED` commission upgrades an `UNAVAILABLE` one, once (section 6).

### A reconcile run (`ibkr.PaperExecutor._reconcile_orders_unlocked`, one per 15 s; also the `reconcile` CLI)

The run holds the executor lock, so it never interleaves with a submit. Order of work (`_reconcile_body`):

1. Open orders: `reqAllOpenOrders`, then `openTrades()`; `ib.trades()` is not read. `openTrades()` drops `Inactive` orders, so an
   `Inactive` broker order is not listed and is not counted as working (same as Phase 2); its desk row is ended by the normal
   not-listed rule (section 4). An unreadable read leaves `open_orders_ok` false.
2. Executions: an explicit `reqExecutions` (required for coverage) merged with `ib.fills()` (a session cache only).
3. Positions: `reqPositions`, STK only, for the connected account (`ibkr.broker_positions`).
4. Every execution of a desk order, in any status, is recorded; a `desk:` execution with no desk row is `UNKNOWN_DESK_EXECUTION`.
5. A `desk:` broker order with no desk row is `UNKNOWN_DESK_ORDER`.
6. Every active desk row is resolved (`_reconcile_one`): listed -> status applied, expiry cancel and cancel re-send considered; not
   listed -> section 4. An unresolved row is `UNRESOLVED_ACTIVE_ORDER`.
7. Position check: positions implied by the recorded fills (`ledger.implied_positions` over the BROKER ledger) against the broker, for
   symbols the desk has fills or active orders for (`ledger.compare_positions`). A mismatch counts only if it survives a second read of
   executions and positions in the same run (`_recheck_positions`); if the second read fails the first mismatch stands.
   Manual fills in TWS (no desk `orderRef`) are not recorded; they show up here as a mismatch for symbols the desk knows.

`_finish_reconcile_run` writes a `reconcile_runs` row: `open_orders_ok`, `executions_ok`, `positions_ok`, the lease generation, the
watermark, and a result: `MISMATCH` if any mismatch, else `OK` if all three reads succeeded, else `INCOMPLETE`.
A failed connect still produces a run (`INCOMPLETE`).

### Execution coverage and the watermark (`desk_control` key `EXECUTION_COVERAGE`)

`store.advance_execution_coverage`, only when the execution read succeeded. `since_utc` is kept while the new read overlaps the old
watermark; otherwise it restarts at the new reach start. The watermark only moves forward. One read is **assumed** to be
complete back `[reconcile] execution_lookback_minutes` (30, clamped 1 to 720), never earlier than the start of the New York day
(`ibkr.execution_reach_start`). A row is "covered" if coverage starts before its `created_utc` (`order_has_execution_coverage`).

### The lock (`desk_control` key `RECONCILIATION_REQUIRED`)

- **Set by** `store.set_reconciliation_lock` from a reconcile run, with `reasons` = the sorted mismatch kinds: `POSITION_MISMATCH`,
  `UNKNOWN_DESK_ORDER`, `UNKNOWN_DESK_EXECUTION`, `EXECUTION_ANOMALY` (over-fill, id reused across orders, etc.), `UNRESOLVED_ACTIVE_ORDER`;
  or `INCOMPLETE_COVERAGE` when `store.incomplete_reconcile_streak()` exceeds `[reconcile] incomplete_runs_before_lock` (4 in `desk.toml`;
  the fifth consecutive incomplete run sets it, roughly a minute with a 15 s interval; 0 means the first). Also set by `restore`
  (`RESTORED_FROM_BACKUP`, keeping the replaced database's reasons; `__main__.restore_cmd`).
- **Reads** are fail closed: a missing key means not set; a value that is not a JSON object with `"active": false` counts as set;
  an unreadable lock counts as set (`store.get_reconciliation_lock`, `reconciliation_required`, `risk._reconciliation_lock_set`, `ibkr.PaperExecutor._lock_set`).
- **Blocks**: every BUY, at three places (`risk.evaluate_and_reserve` twice, before and after the account gates; `submit_order` S3 and S9).
  No BUY is deferred or queued while it is set.
- **Does not block**: SELLs (capped, below), cancels, reconcile itself, research, watches.
- **SELL cap**: at risk time `reserve_and_create_order` sizes a SELL as `snapshot position - active SELL reservations` (with or without
  the lock). While the lock is set, S9 re-checks against a fresh read (`_lock_refusal_final`):
  `cap = max(broker position, 0) - other active desk SELL remaining (desk rows) - other working SELLs
  the broker lists for this account and symbol without an active desk row`. The inputs are those of Phase 2 (cee5a6b): a broker order whose `orderRef` is an
  active desk SELL row (or this intent) is skipped before its quantity is read, so the desk row counts at the desk's remaining quantity and an unreadable
  broker copy never refuses the SELL. The desk-implied position is **not** part of the cap, so a missed fill never blocks an
  exit. A SELL above the cap is refused (`BLOCKED`, never resized). If the broker position, the active SELL rows or the broker order
  list cannot be read, the SELL is refused (fail closed).
- **Cleared only by** `store.clear_reconciliation_lock`, called from `_finish_reconcile_run` when the run had no mismatch and full
  coverage. It checks that the run is the latest `reconcile_runs` row, completed, `OK`, with all three flags; otherwise it logs and returns false.
  Restart, migration and restore never clear it. There is no API or CLI command to clear it by hand, and no write endpoint.
- An incomplete run with no mismatch neither sets nor clears an existing lock.

## 6. Three ledgers and the commission rule

Pure functions in `ledger.py` and `commission.py`, built from unfiltered store rows (`store.list_fills_raw`, `list_orders`,
`list_downtime_exits`). `release_guard` filtering is applied afterwards, only to what the API shows.

| Ledger | Contents | Used for |
|---|---|---|
| `BROKER_PAPER_LEDGER` | every recorded execution of orders the desk has a row for, latest revision only (`ledger.latest_revisions`) | reconcile (`implied_positions`), epochs, lots |
| `OBSERVED_STRATEGY_LEDGER` (default) | broker ledger fills whose order has `source_mode == "live"` and matches symbol and action | the trade list and P&L |
| `COUNTERFACTUAL_LEDGER` | observed plus `APPLIED` simulated `downtime_exits` with `decision_utc <= fill_utc`, each labelled and with commission `UNAVAILABLE` | display only, `?ledger=COUNTERFACTUAL_LEDGER` |

- Deterministic code (risk, sizing, drawdown, reconcile, exits, authz, lease) must not use the observed or counterfactual ledgers or
  `trades.apply_backfill`; `tests/test_phase2_ledgers.py` checks this by reading the source of those modules.
- Pairing (`trades.py`, reused): a trade is a flat-to-flat round trip per symbol on average cost. A SELL larger than the open quantity makes the
  trade `INCOMPLETE` (no P&L, left out of totals, counted by reason in `excluded_counts`). An `OPEN` trade's gross P&L is its realised part only.
- Commission. ib_async creates every fill with a blank `CommissionReport` (`execId ""`, commission `0.0`). That is **unknown, never zero**.
  `commission.classify_report` returns `REPORTED` only when the report's exec id is non-blank and equals the fill's, the currency is `USD`, and the
  amount is finite, >= 0 and <= 10000. Otherwise `UNAVAILABLE`, stored as NULL (`store._classify_fill_commission`).
  `ESTIMATED` is a property of a computed figure only; it is never stored on a fill. Fills from before v2 get `REPORTED` only for a non-zero stored commission.
- Three P&L figures per trade and total (`commission.pnl_figures`): `gross_trading_pnl` (prices only); `observed_net_trading_pnl` (gross minus
  `REPORTED`; `None` if any fill is `UNAVAILABLE`); `estimated_net_trading_pnl` (adds an estimate for `UNAVAILABLE` fills, flagged `ESTIMATED`).
  The estimate per order is `max(unavailable shares * commission_estimate_per_share, commission_estimate_per_order_min - reported commission of that order)`
  from `[profitability]` (`0.005` and `1.00` in `desk.toml`). It is an assumption, charged once per order across a ledger
  (`allocate_order_estimates`). With no estimate keys the estimated figure is `None` whenever a fill is `UNAVAILABLE`.
- Older fields in `/api/desk/trades` (`pnl_usd` and similar) keep their gross meaning. When `release_guard` hides trades the totals say so
  (`scope: VISIBLE_ROWS_ONLY`, `complete: false`).

## 7. Exit incidents, epochs and lots

### Position epochs (`positions.py`, table `position_epochs`)

- An epoch is one flat-to-held-to-flat stretch of a symbol: `epoch_id = ep:{SYM}:{n}`. The token used in intents is the open
  `epoch_id`, else `flat:{SYM}:{last n}` (`positions.epoch_token`).
- Opened by `store.sync_epochs_from_fills` (counted desk fills going flat to held, source `desk_fills`). `store.sync_epochs_from_snapshot` (a fresh
  CONNECTED `ibkr_paper` snapshot) opens one for a held symbol that has none (source `broker_snapshot`) and is the only runtime path that closes one the broker no longer holds.
  A close needs corroboration (`store._flat_basis_tx`): the two most recent stored snapshots both CONNECTED `ibkr_paper`, the newer fresh, the older at most
  `snapshot_max_age_seconds` earlier, both taken after the epoch opened and after the symbol's last counted fill, both showing it flat; or, for an epoch opened by desk
  fills (source `desk_fills`) only, one fresh flat snapshot plus counted desk fills of the epoch that include a SELL and net to <= 0. One CONNECTED snapshot with an empty or partial positions list (ib_async's `connect()` only logs a
  timed-out position sync) never closes an epoch. A disconnected or stale snapshot never changes an epoch (`snapshot_max_age_seconds`, default 120). Both run on every exit-monitor poll.
- `positions.compare_tokens` is what the submit gate uses (section 3.3). A pre-v3 label (an `order_ref` or `epoch:...`) or a missing token is "unknown" and refuses nothing.
- Lots (`positions.build_lots`): FIFO lots from counted fills joined to orders, carrying the entry `order_ref`, `research_id`, time, quantity,
  remaining quantity, price and the entry decision's `stop_pct`, `holding_days`, `playbook`. A derived view: epoch tokens, the incident engine and the API view use them; exit parameters never do.
- Entry parameters (`exits.entry_params`: the exit monitor, the plan / levels view and `risk.legacy_position_epoch` through `exits._latest_entry_for_symbol`; `backfill_state.entry_as_of` as of the gap start) come from the Phase 2 (cee5a6b) rule only, unchanged: live, the newest desk BUY row in an entry status (`order_state.ENTRY_SOURCE_STATUSES`) among the last 20 orders of the symbol; as of a time, the newest such row among the last 50 orders whose first fill is at or before that time; with that row's decision stop / holding days / playbook (a working BUY with no fill yet is still the entry live; a partly filled then cancelled add-on BUY is not; a desk lot used up with shares still held, e.g. a manual top-up, keeps that entry). The effective stop (`exits._effective_stop_pct`: the decision stop, else `default_trailing_stop_pct`), the watermark key (`exits._watermark_key`: the entry order_ref, else `cost:{avg_cost}`) and the backfill entry time (`backfill_state._entry_utc`: the entry's, else the gap start) are the Phase 2 expressions. Lots are never used for exit parameters, the watermark key, the plan view or the backfill; they are a derived view for epochs, the incident engine and display. Known limit (unchanged from Phase 2; a candidate for a later phase): the rule finds no entry when more than 20 (live) / 50 (backfill) newer order rows exist for the symbol, or when the position's own BUY ended `CANCELLED` / `EXPIRED` after a partial fill (outside the entry statuses). Then the default stop applies and there is no `TIME_STOP` / `EOD_EXIT` for a LONG fund (live, no time rule applies to any fund; in the backfill there is no `TIME_STOP`, and only an inverse fund can get an `EOD_EXIT`, its cap counted from the gap start). With no desk entry at all (a manual buy only) the defaults apply, as before.

### Exit monitor (`worker.check_exits_once`, `exits.check_position_exits`, every 20 s)

For each held STK position **whose symbol is in the configured universe** (`exits._evaluate_positions` skips others), it computes: `STOP_LOSS` (mark at or below
`avg_cost * (1 - stop_pct)`), `TRAILING_STOP` (below the watermark peak by `stop_pct` while the peak is above cost), `TAKE_PROFIT`
(`[profitability] default_take_profit_pct`, 12), `TIME_STOP` (trading days held at or past the planned maximum; inverse funds are capped at `inverse_max_holding_days`, 3),
`EOD_EXIT` (inside the window before the close on the last planned day, see `exits._eod_exit_detail`). The mark is the live bid in RTH when fresh, else the daily close
(`exits._mark_price`). A poll that raises is counted and logged and the loop goes on (`EXIT_MONITOR_HEALTH` in `desk_control`).

### Plan updates (`plan_update.py`, `worker.DeskWorker._apply_plan_update`, `exits.effective_plan`, table `position_plan_updates`)

- Request (R1): only the two explicit optional fields `new_holding_days` / `new_stop_pct` of a HOLD; a HOLD's ordinary `holding_days` / `stop_pct` are never read as a plan (the
  template shows `"holding_days": 1`). `llm.validate` carries the two fields RAW for a HOLD (no coercion, no range check, never drops or alters the HOLD) and drops them silently on a
  BUY / SELL. Absent or null = not requested. `plan_update.evaluate` refuses a bad value per field (bool, string, container, NaN, infinity, zero, negative; a fraction for days); the
  other field can still apply and the HOLD always stands. The raw carry is bounded (W3, `llm._plan_field_raw`): None, a bool, an int, a finite float or a string of at most 40
  characters is kept; anything else is stored as `"<invalid>"` (refused like any string), so a stored decision is always strict JSON.
- Source: an AI HOLD for the event's own symbol on a `POSITION_EXIT` run whose reason codes are only `EOD_EXIT` / `TIME_STOP`, with the lease, research OK, not replay / backfill /
  redo / `--no-submit`, a fresh CONNECTED `ibkr_paper` snapshot showing the symbol held, an AI HOLD (no `blocked_reason` / `risk_review`) and the entry the trigger named. W1 binding
  (`_plan_update_binding`, fail closed, no fallback): the payload names an `incident_id` (stored by `store.record_exit_drive` on every incident drive; never on the per-day fallback
  of `ingest_exit_event` nor on a manual redo) that reads back for this symbol, is in an open state, has a non-NULL `epoch_id` equal to the current open epoch, has no price reason
  (`STOP_LOSS`, `TRAILING_STOP`, `TAKE_PROFIT`) recorded for today's New York date (R4; none in the event's own payload / reason list either), and the event's `created_utc` is
  strictly later than `store.last_flat_utc`. A refused binding leaves the HOLD counted; the row stores the incident's `epoch_id`. Applied in `_process_event_impl` just before `_exit_incident_outcome`; a
  failure is logged and never fails the event.
- Bounds (R3): `new_holding_days` 1..`max_plan_extension_days` from the anchor (day 1), accepted only when the time reason is no longer due afterwards (W2): the effective last planned
  day (after the inverse cap) becomes strictly later than the current one AND is on or after the anchor day (after it on an EOD_EXIT review). 1 on an EOD_EXIT = no update; 1 on a
  TIME_STOP moves a passed day to today; a past day moved to another past day (inverse fund beyond its cap) is refused. `new_stop_pct` > 0 and strictly tighter than the current
  effective stop; at most `max_plan_updates` rows per entry key (all rows of the key count); `max_plan_updates = 0` is the off switch (nothing is ever accepted).
- Time rule (R2, `exits.time_rule`): effective last planned day = min(anchor-based day, any cap that applied before). For a SHORT fund the inverse cap counted from the ENTRY date
  binds; when the anchor-based day is later, the entry rule with the cap is used (anchor None), exactly the pre-feature rule.
- Which rows apply (R5, `store.plan_update_overlay`): same symbol and entry key (`_watermark_key`); epoch_id equal to the position epoch open now (backfill: at the gap start) when
  both are known; and always created after `store.last_flat_utc` (the later of a stored epoch close and the last counted desk SELL fill that took the net quantity to zero). Written by
  `store.record_plan_update` in one transaction (unique per research and symbol; cap and "no newer row since read" re-checked over all rows of the key; `plan_update_write_basis`).
- Readers of `exits.effective_plan`: `_evaluate_positions`, `position_plan` (plan view, chart overlay, AI preload; `plan_source` / `plan_update` only when an update applies),
  `api._effective_plans_view`, `api._trade_levels` for an OPEN trade (R6: the chart stop line is the monitor's effective stop, source `update`), `backfill_state.capture_outage_state`
  (as of the gap start), `backfill_rules.find_triggers`, `backfill.exit_plan`. No row: every reader is unchanged; a read failure falls back to the entry plan (logged). After an
  extension the after-close EOD follow-up warning names the new last planned day instead of the next-day TIME_STOP.
- Incident: only a HOLD with an ACCEPTED holding update is applied as `EV_RESEARCH_HOLD` with `plan_updated=True` (not counted in `holds`); with a price reason present the HOLD is
  always counted. It never creates, sizes or cancels an order and never touches limits, the kill switch, the lock or the gate.
- Known limits: an add-on BUY changes the entry key, so an earlier tightened stop no longer applies; the plan row is written after a lease check but not inside a lease-fenced
  transaction (same as incident moves); a LONG fund can be extended at most `max_plan_updates` x `max_plan_extension_days` trading days beyond its plan; a stale row of an older
  epoch under the same entry key still counts toward the cap.

### Incidents (`exit_incident.py`, table `position_exit_incidents`)

One incident per (symbol, epoch), opened by the first reason that fires; later reasons are appended.
States: `TRIGGERED`, `UNDER_REVIEW`, `ORDER_WORKING`, `PARTIALLY_FILLED`, `HOLD_REASSESS`, `ESCALATED`, `RESOLVED` (absorbing; `POSITION_CLOSED` or `CONDITION_CLEARED`).
`exit_incident.apply_event` is the only state change; an illegal transition is refused and logged. `store.apply_exit_incident_event` persists it. Who moves it:

| Event | Source | Effect |
|---|---|---|
| reason fires | monitor (`exits._drive_incident` -> `store.record_exit_drive`) | `TRIGGERED` (new) |
| event claimed | `worker._exit_incident_claimed` | `UNDER_REVIEW` |
| SELL order row created | `worker._exit_incident_outcome` | `ORDER_WORKING` |
| partial fill, shares still held | `worker.sync_exit_incidents` | `PARTIALLY_FILLED` |
| LLM HOLD | `_exit_incident_outcome` | `HOLD_REASSESS` until now + `hold_review_seconds` (1800), `holds + 1` (not counted when the HOLD carried an ACCEPTED holding-period plan update and no price reason; always counted otherwise) |
| research failed, risk rejected, SELL ended unfilled | `_exit_incident_outcome`, `sync_exit_incidents` | `TRIGGERED`, `attempts + 1`, except for causes kill switch, drawdown halt, disconnected snapshot, no lease (not counted; read when the outcome is applied) |
| attempts >= 3, holds >= 3, age >= 3 days | `apply_event` after each move | `ESCALATED` |
| fresh CONNECTED snapshot shows STK quantity <= 0, corroborated (`store.flat_basis`: two flat snapshots in a row, or one plus the fills of a `desk_fills` epoch netting to <= 0 with a SELL) | `exits.resolve_closed_incidents` | `RESOLVED` / `POSITION_CLOSED`, from any open state |
| due, no reason true, reasons were evaluated, no SELL active | `drive_decision` | `RESOLVED` / `CONDITION_CLEARED` |

Incident state changes other than recording an enqueue need the lease (`worker._holds_lease`, `_move_incident`). An order outcome from `sync_exit_incidents`
is applied only while the incident still names that SELL (`expected_last_order_ref`, checked inside `store.apply_exit_incident_event`'s transaction).

Driving (`exit_incident.drive_decision`):

1. A reason true now and not yet recorded for this NY date is **enqueued at once**, before every other check (kill switch, lease,
   snapshot, caps do not suppress it). This is the pre-Phase-3 behaviour, kept.
2. Otherwise a re-drive (new in Phase 3) needs all of: state `TRIGGERED`, or `HOLD_REASSESS` past `next_review_utc`, or `ESCALATED` past
   `escalated_retry_seconds` (3600); a fresh CONNECTED snapshot with broker quantity > 0; no desk SELL active, no broker open SELL, no pending
   `POSITION_EXIT` event (each must be explicitly false; unknown refuses); a reason true now; kill switch off; no drawdown halt; this worker holds the lease;
   fewer than `max_research_runs_per_day` (6) drives today; in RTH `retry_interval_seconds` (600) since the last drive, outside RTH one re-drive per session.
3. If the incident code itself raises, `_evaluate_positions` falls back to the per-NY-date enqueue (`store.ingest_exit_event`), so an exit is never later than before.

Known limits (documented, not fixed): the daily cap is per incident (`drives_by_date` of the row), so a successor incident opened after `CONDITION_CLEARED` gets a fresh cap
(and fresh `attempts` / `holds`), and first-time reasons are never capped; several reasons true on one poll create one event each, so `holds` / `attempts` can grow by more than one
per poll; whether a failed attempt counts is read from the guard state at outcome time, not trigger time.

An open incident blocks BUYs of that symbol (section 3.2 step 6, 3.3 S3/S9). An incident of a closed epoch never blocks; an `ESCALATED` one keeps blocking and keeps being re-driven.
An open incident opened without a known epoch (`epoch_id` NULL) blocks whatever the current epoch; adoption by the symbol's open epoch does not lift the block (it then blocks as
that epoch's incident); only resolution does (for a symbol no longer held, only two corroborating flat snapshots); known limit, not fixed.
Settings: `[exit_incidents]`, each a positive integer; a bad value is logged as an ERROR by `settings.load` (which still loads, so no exit is stopped) and its default is used. There is no write endpoint and no LLM tool for incidents;
`GET /api/desk/exit-incidents` is read-only.

## 8. BUY parameter rule and the pre-close cutoff

### BUY parameters

A BUY must carry `size_pct`, `stop_pct` and `holding_days`, each present, not a bool, numeric, finite and > 0, with `holding_days` >= 1 after truncation to integer.
Enforced twice: `llm.validate` drops the decision with an error (`BUY needs a positive ...`), and `risk.buy_param_problems` rejects it in `evaluate_and_reserve`
(step 5, before any deferral, nothing reserved). SELL and HOLD are exempt. Upper bounds are unchanged (`size_pct <= max_position_pct` 25, `stop_pct <= 100`).
Stored entries from before the rule are not rewritten; `exits._effective_stop_pct` and `_max_holding_days` treat a missing stop as the default stop and a zero holding period as no time limit (except the inverse cap).

### New-position cutoff

`[execution] new_position_cutoff_minutes` (30; `settings.new_position_cutoff_minutes`). A BUY evaluated in `[regular close - N minutes, regular close)` of its New York session
(`calendar.new_position_cutoff`, from `calendar.session_bounds_utc`, so half days close at 13:00 ET) is rejected, for every policy including `REVALIDATE_RTH`, never deferred
(`ibkr.new_position_cutoff_refusal` called from `risk.evaluate_and_reserve` step 8, and from `PaperExecutor._phase3_buy_refusal` at S3 and S9). A calendar that cannot answer
counts as inside the window (refuse). 0 turns it off; a negative, non-numeric, NaN or infinite value is logged as an ERROR by `settings.load` (which still loads, so exits keep running) and refuses every BUY at risk and at the gate.
A SELL is never affected. A day that is not a trading session is outside the window.

## 9. Schema versions, migration, restore, STOP_ORDERS

### Versions (`store.SCHEMA_VERSION = 5`, `PRAGMA user_version`)

| Version | Adds (`store.DeskStore._migrate_schema`) |
|---|---|
| 0 | the base tables in `store._SCHEMA` (events, research, risk checks, orders, fills, snapshots, bars, downtime tables). `user_version` was never written before Phase 1 |
| 1 | `worker_lease`, `desk_control`, `trade_authorizations`; columns `orders.source_mode/auth_id/position_epoch/snapshot_id/quote_id/config_hash`, `events.claimed_by/lease_generation`, `downtime_exits.decision_utc/source_mode`; old rows get `source_mode` (`replay` or `live`) |
| 2 | `order_fills.broker_exec_id/exec_revision/superseded/commission_status`, `orders.cancel_requested_utc/terminal_confirmed_utc/cancel_reason`, `reconcile_runs`, the unique index on `(broker_exec_id, exec_revision)`; derived `commission_status` for old fills |
| 3 | `position_epochs`, `position_exit_incidents` (one open incident per symbol and epoch, a partial unique index), epochs backfilled from counted fills; no incident is created |
| 4 | `position_plan_updates` (plan updates from an AI HOLD on a time exit, `UNIQUE (research_id, symbol)`, index on `(symbol, entry_key, id)`); no row is created |
| 5 | `buy_cap_records` (one row per BUY risk check that reached the caps: `risk_id` key, `order_ref`, `symbol`, `binding_constraint`, `initial_risk_usd`, `position_risk_usd`, `final_qty`, `record_json`, `created_utc`; index on `order_ref`); all value columns of an old order read as not recorded; no row is created |

### Migration procedure

1. `DeskStore.__init__`: `executescript(_SCHEMA)` (`CREATE TABLE IF NOT EXISTS`, `journal_mode=WAL`, `foreign_keys`, `busy_timeout 5000`), `synchronous=FULL` verified by read-back
   (`sqlite_guard.apply_durability`), a startup warning if the SQLite runtime lacks the WAL-reset fix (`sqlite_guard.check_runtime`).
2. `_migrate_schema` runs in one `BEGIN IMMEDIATE`. If `user_version` is **higher** than `SCHEMA_VERSION` it raises: the database is refused (fail closed).
3. If `user_version < SCHEMA_VERSION` and any table has a row, `_backup_before_migration` writes an online backup to `data/desk/backups/pre-migration-v<N>-to-v5-<8 hex>/`. Any failure, or a
   failed integrity check, refuses the open: no migration step runs without a verified copy. The same backup (label `exec-id-repair`) is taken before the repair of legacy execution ids when
   the version is already current but something is left to repair.
4. Steps are additive and idempotent (`_add_missing_columns` tolerates a duplicate column when the API and the worker open the file at once). No existing value is rewritten, except
   `source_mode` and `commission_status` on rows where they were NULL. `PRAGMA user_version` moves to 1, 2, 3, 4, 5 inside the same transaction; the transaction commits once, at the end.
5. Execution-id repair (`_repair_legacy_exec_ids`, `_supersede_legacy_revisions`): fills stored before v2 get `broker_exec_id` / `exec_revision` by the same split as reconcile; a collision leaves the later row NULL; lower
   revisions of a correction pair stored before v2 are marked superseded. Stored order totals of affected orders are **not** recomputed (they were summed from both revisions by old code); they are named in a warning, and
   the reconcile position check is what flags any difference.
6. The lock is not touched by migration.

### Backup and restore (`backup.py`, `__main__.backup_cmd`, `restore_cmd`)

- `python -m event_desk backup [--dest=DIR]` (default `data/desk/backups/`): the SQLite online backup API from a read-only source connection, so it runs beside a live WAL writer. The copy is
  `journal_mode=DELETE`, checked with `PRAGMA integrity_check` and `foreign_key_check`, and written with `.sha256` and `.json` files. A failing copy is deleted.
- `python -m event_desk restore <BACKUP_DB> [--force]`:
  1. Takes the worker lease (refused if a worker holds it or the row cannot be read; it returns before `STOP_ORDERS` is touched) and reads the old database's lock reasons;
     then stops (joins) its lease heartbeat and closes the connection, because the file cannot be replaced while a connection is open.
  2. `backup.restore_backup`: **first** creates `STOP_ORDERS` if it is absent (never deletes, truncates or renames it), verifies the backup against its `.sha256` and integrity checks, refuses
     if a destination exists and `--force` is absent, copies to `desk.db.restoring`, moves the old file and its `-wal`/`-shm`/`-journal` aside as `*.replaced-<stamp>`, then replaces.
  3. Opens the restored database (which migrates it if it is older) and sets `RECONCILIATION_REQUIRED` with `RESTORED_FROM_BACKUP` plus the earlier reasons. If that fails, the kill switch stays on and
     the command exits 1.
  The lease held during the command lives in the database that is replaced; after the swap the restored file has its own lease row from the backup. What protects the gap is `STOP_ORDERS`, not the lease.

### STOP_ORDERS (kill switch)

- A file, `data/desk/STOP_ORDERS` (`ibkr.KILL_SWITCH`). `python -m event_desk kill` writes it, `unkill` deletes it. `restore` creates it. Nothing else removes it.
- Checked in `risk.evaluate_and_reserve`, in `authz.verify_for_submit` at S2 and again at S8, and as a bound on exit re-drives (`worker.exit_guards`; unknown means no re-drive).
  It blocks SELLs as well as BUYs. A first-time exit reason is still **enqueued** while it is on (the event is created, research may run), but no order is issued.
- It is a plain `Path.exists()` check (`ibkr._verify_intent_now` passes the bool to `authz`). `authz` refuses a value that is not exactly a bool; a path that cannot be stat-ed is not specially handled, so a file-system error raises and the submit fails.

## 10. Operations

### Deploy order

1. Optional but recommended: `python -m event_desk kill` (creates `STOP_ORDERS`). Orders already at the broker are not affected; new ones are refused.
2. Stop the worker (Ctrl+C or terminate). Its `finally` runs `release_lease` and waits up to 60 s for an in-flight submit. Confirm the lease is released or expired
   (`python -m event_desk status` shows `worker_lease`).
3. Stop the API process (it also opens the database read-write).
4. `python -m event_desk backup` and note the printed path and `user_version`.
5. Replace the code.
6. Start the worker first. Migration happens in `DeskStore.__init__`, before the lease is acquired (so any command that opens the store migrates, including `status`, `quote`, `replay`, `reconcile`, `restore` and the API); it writes its own pre-migration backup when the version moves. Then the worker acquires the lease, recovers `PENDING_SEND` rows, and reconciles before claiming events.
   Start the API after. If the API opens first it migrates the same way; the second opener finds the version current and takes no backup.
7. Read `/api/desk/reconciliation` (section below). Run `unkill` only after the first reconcile run is `OK` with full coverage and the lock is not active. After a restore, the lock stays set until a clean run.

### What old code must never do with a newer database

- Code from **before Phase 1** (the commit before `078c42f`, which has no `user_version` anywhere in `store.py`) opens any database without checking its version. It has no lease, no
  authorisation binding, no lock, no epochs and no incidents. It would write fills without `broker_exec_id` (a correction would be counted as a new fill) and send orders without
  `auth_id` rows. Do not point it at a database that any later code has opened. If a rollback is needed, use `restore` of a pre-migration backup, not the old code on the new file.
- Code with `SCHEMA_VERSION = 3` (Phase 3, before plan updates) refuses a version 4 database the same way; roll back with `restore` of the `pre-migration-v3-to-v4` backup, not by pointing that code at the v4 file.
- Code of Phase 1 (`SCHEMA_VERSION = 1`) and Phase 2 (`SCHEMA_VERSION = 2`) refuse a version 3 database with a `RuntimeError` at open. They have already run `CREATE TABLE IF NOT EXISTS` of the base tables and set
  `journal_mode`/`synchronous`, which change nothing that matters. That refusal is the intended protection; do not remove or loosen it.
- There is no downgrade. The only way back is `restore` from a backup taken before the migration; trades and fills recorded after that backup are not in it, and the restored database starts with the lock set.
- Never delete `-wal` or `-shm` files from a database that has been opened; use `backup` and `restore`.
- Never run a second worker against the same database "to be safe": it exits on `LeaseHeld`. Never edit `desk.db` by hand while the worker runs.

### Reading the read-only views

All are GET and need no parameters. They are served by the API process, which opens the database read-write; for a strictly read-only look, open `desk.db` with a SQLite `mode=ro` URI the way `backup._ro_conn` does.

- `GET /api/desk/reconciliation` (also `overview.reconciliation`): `reconciliation_required` and `lock` (reasons, `since_utc`, `run_id`); `latest_run` (result, coverage per read, `execution_watermark_utc`, `mismatch_kinds` as counts);
  `execution_coverage` (`since_utc`, `watermark_utc`); `incomplete_run_streak`. A lock with reason `INCOMPLETE_COVERAGE` and a latest run that is `OK` and full means it will clear on the next run.
- `GET /api/desk/exit-incidents` (also `overview.exit_incidents`): incidents (open, and resolved within 72 hours) with state, reasons, `attempts`, `holds`, `next_review_utc`, `last_order_ref`; `monitor_health`
  (consecutive failures, last error); the epoch of every held STK symbol; `unmonitored_positions` (held, but not in the universe or hidden by `release_guard`; symbol and quantity only; a hidden symbol is only counted).
- `GET /api/desk/trades?ledger=<NAME>` and `/api/desk/trades/<id>`: no parameter is `OBSERVED_STRATEGY_LEDGER`; an unknown name is 422. Read `ledger`, `commission_status`, and the three P&L figures together; `ledger_totals.complete: false`
  means a filtered subset.
- `GET /api/desk/overview`: holdings from the latest stored snapshot; it calls the broker (and saves a snapshot) only if there is none or a refresh is forced.

### Overnight lean (`overnight.py`, prompt v4.0)

`agent._build_preloaded_context` calls `overnight.lean_for` for the position under a `POSITION_EXIT` review and adds `overnight_lean` to it. The module is pure and a failure in it is logged and ignored, so an exit review never depends on it. Rules, evidence and the off switch: `RISK_POLICY.md`.

### AI versus no-AI comparison (`shadow.py`)

`python -m event_desk.shadow --since <freeze date> [--trades]` prints whether the AI's BUYs beat simple rules on the same triggers.

- It opens `desk.db` with `mode=ro`, writes nothing and calls no model, broker, network or API. The worker does not import it, so it needs no restart and may run while the desk runs.
- Arms: AI (every BUY decided, filled or not), RULE (the entry playbooks read mechanically), RANDOM (the average universe fund at each AI entry), IBS (information only), cash (0).
- All arms: first 5m open after the decision, same-day last 5m close, first position per underlying per day, 7.5 bps a side. Stops are not simulated, and prices are bars, not fills.
- Triggers the gate held back count for RULE, priced from the moment they were held back, so the control does not get weaker.
- RULE approximates two playbooks: news direction is taken from the fund's chart, and every upside watch counts as a confirmation. RANDOM is an average, so its win rate and t are not comparable with the others.
- Status: `NOT_ENOUGH_DATA` below 60 entry days; `PASS` needs t >= 2 after 10 bps a side extra and a higher mean than RULE and RANDOM; otherwise `NOT_SHOWN`, which is not proof that the AI has no value.
- Bars come from the desk's own cache. Days whose 5m bars were never stored are listed as "bars missing" and are not guessed.

### Recording a missed SELL fill (`missed_fill.py`)

For an order that filled while the desk or IB Gateway was off and whose execution the broker no longer returns: the desk stays at `MISMATCH` and every BUY is refused.

1. `python -m event_desk.missed_fill` lists the orders it can fix.
2. Add `--order-ref`, `--price`, `--time` (with its UTC offset) and `--commission` from the broker's statement: a read-only preview, safe while the desk runs. It prints a code.
3. Stop the desk (worker and API), then run the same line with `--confirm=<code>`. It takes the worker lease, writes a verified backup to `backups/` next to `desk.db`, records the fill through `store.record_fill_ex` and appends to `manual_fills.jsonl`.
4. Start IB Gateway, then the desk. Its first reconcile clears the lock if everything matches.

It refuses unless the newest full-coverage reconcile run names the order as unresolved and the desk counts exactly the missing quantity more than the broker. It also refuses while any other order is working. It imports no broker module and never touches the lock.

### Clean start and the practice account (`new_run.py`, `practice.py`)

`python -m event_desk.new_run --practice-hkd=10000 --size-multiplier=5` previews a clean start; `--yes` does it. Stop the worker and the API first and leave IB Gateway on.

- It takes the worker lease, reads the IBKR account (read-only) and refuses while shares are held, while the desk counts an order as open (`--gone-at-ibkr=<order ref>` after checking IBKR's order list), or without a HKD rate.
- `desk.db` and `paper_baseline.json` move to `data/desk/archive/<UTC time>/`; an error puts them back. The new database holds one `desk_control` row, `DESK_RUN`: start time, the archived run's order refs and the practice account.
- With `DESK_RUN` present, `migrate_legacy_files` imports nothing.
- Reconcile ignores a broker execution only when its ref belongs to the archived run AND it happened before the start. An archived order that fills later sets the lock as `UNKNOWN_DESK_EXECUTION`.
- `store.save_holdings_snapshot` converts every snapshot in place, so the worker, risk engine, AI, `daily_pnl` and screen share one account view. Rules: `RISK_POLICY.md` section 2E.
- To go back to the whole paper account, run the command without `--practice-hkd` (again a clean database). An archived database can be brought back with `restore`.

### Reports in DuckDB (`deskreports/`)

`deskreports\.venv\Scripts\python.exe deskreports\build.py` copies the desk's records into `data/desk/reports/desk.duckdb` (read-only on `desk.db`, safe while the desk runs) and prints a summary. `--db=<path>` reads an archived run. It has its own environment because the root `.venv` belongs to S3. SQLite stays the only database the desk trades from.

## 11. Known limits and unverified broker facts

Broker facts the code assumes but nobody has verified:

- **`Inactive` orders.** ib_async's `openTrades()` drops them, and reconcile and the lock-time SELL cap read only `reqAllOpenOrders` + `openTrades()` (never `ib.trades()`), so an `Inactive`
  broker order is not counted as working (Phase 3 section G withdrawn; same as Phase 2). A desk row the broker holds only as `Inactive` is ended by the normal not-listed rule. Whether IBKR
  can revive an `Inactive` order is not verified; if it can, an order the desk ended could still fill (the fill would then be recorded as a late fill). Accepted, documented risk.
- **Completed-order retention.** `reqCompletedOrders` is used to end old rows (overnight MOO SELLs, rows older than execution coverage). How long IBKR keeps completed orders, and whether a record always carries
  `orderRef` and `filledQuantity`, is not verified. A missing record leaves the row active and the run reports `UNRESOLVED_ACTIVE_ORDER`, which sets the lock. The stuck row's reservation stays until a human looks.
- **Execution-id correction suffix.** `XXXXXXXX.XXXXXXXX.NN.RR` is believed to be the shape of a corrected execution (higher `RR`). Not verified. An id of any other shape is its own execution; a real correction in a different
  shape would be counted twice and show up as a position mismatch.
- **Execution lookback.** `[reconcile] execution_lookback_minutes = 30` is an assumption about how far back one `reqExecutions` is complete. A row older than that coverage cannot be ended by "not listed".
- **Commission reports** arrive after the fill, and may not arrive. An `UNAVAILABLE` commission is shown as such, and the estimated net figure is an assumption.

Database facts:

- **SQLite 3.45.3 and the WAL-reset bug.** `sqlite_guard.wal_fix_status` reports `AFFECTED` for 3.7.0 to 3.51.2 except branch fixes 3.50.7+ and 3.44.6+. 3.45.3 is not on those branches, so it logs a warning at every open. The mitigation is
  operational: one writer process (the worker), the lease heartbeat sharing the store's connection, and `synchronous=FULL`. The API process is a second writer connection (migration on open, `migrate_legacy_files`, the three POSTs, snapshots on refresh),
  so the mitigation is partial. The code only warns; it does not refuse to run. A SQLite upgrade to a fixed version (3.51.3+, 3.50.7+ or 3.44.6+) would remove the warning and the risk, but nothing here performs or enforces it.
- **Backup of a migrating database** is taken inside the migration transaction from a separate read-only connection; it relies on WAL allowing a reader during a writer.

Behaviour that is by design but easy to misread:

- **No entry found.** The Phase 2 entry rule finds no entry when more than 20 (live) / 50 (backfill) newer order rows exist for the symbol, or when the position's own BUY ended `CANCELLED` / `EXPIRED` after a partial fill. Then the default stop applies and there is no `TIME_STOP` / `EOD_EXIT` for a LONG fund. Unchanged from Phase 2; a candidate for a later phase. Lots are not used to fill the gap.

- **Exits always go through the LLM, which may HOLD.** `POSITION_EXIT` creates a research run; if the model answers HOLD, no SELL is created. Phase 3 makes the monitor ask again (`HOLD_REASSESS`, `ESCALATED`, daily cap 6, max 3 holds before
  escalation), but nothing forces a sale. The kill switch, a drawdown halt, a daily cap, a missing quote or a risk rejection also prevent one. An escalated incident is visible in `/api/desk/exit-incidents`; no automatic action follows.
- **Unmonitored held symbols.** The monitor evaluates only held symbols that are in the configured universe (`exits._evaluate_positions`). A position in anything else (a manual buy in TWS, a symbol dropped from `desk.toml`) has no stop, trailing stop, take
  profit, time stop or EOD exit. It is listed in `unmonitored_positions` and nothing more.
- **Epochs close and incidents resolve only on a corroborated flat** (two flat snapshots in a row, or one fresh flat snapshot plus the fills of a `desk_fills` epoch netting to <= 0 with a SELL);
  until then an incident may still block a BUY of that symbol. Two separate position syncs that both time out would still pass (each snapshot is its own connection); residual risk.
- **A failed Gateway connect does not stop the worker.** The first reconcile at startup records `INCOMPLETE` and the loop begins; BUYs are refused anyway because a failed snapshot has source `unavailable` and `risk.evaluate_and_reserve` requires `ibkr_paper`, and the lock is set
  after the fifth incomplete run. Research and event handling continue.
- **Reconcile and cancels are lease-fenced by their callers.** `_reconcile_orders_unlocked` does not assert the lease itself (fills and status changes are written regardless); `_lease_ok_for_cancel` returns true when no lease checker is
  set. The worker and the `reconcile` CLI set one. A different caller of `PaperExecutor.reconcile_orders` without a checker would reconcile and cancel without a lease. `submit_order` is the opposite: no checker means refuse.
- **A desk SELL raised by hand in TWS.** While the lock is set, the lock-time SELL cap counts another desk SELL at the desk's remaining quantity and skips
  its broker copy (same `orderRef`), as in Phase 2; a quantity raised by hand in TWS is therefore not counted. Known limit, not fixed.
- **Manual TWS activity.** Orders placed by hand without a `desk:` reference are counted in reservations and in the lock-time SELL cap, but their fills are not recorded. For symbols the desk knows, the resulting position difference sets the lock.
- **Drawdown is judged on `NetLiquidation` of the latest stored snapshot** against a baseline file written once on first sight; deleting `paper_baseline.json` resets it. A non-USD base currency is converted by the exchange rate in
  `accountValues`; a missing rate blocks orders (`ibkr._extract_account_values`).
- **LLM tools can write** K-line watch rows (`set_kline_watch`, `cancel_kline_watch`, capped by `[watches] max_active`). A watch only enqueues a research event; it cannot trade.
- **Downtime backfill** (`backfill*.py`) is counterfactual: `source_mode = "backfill"`, it cannot be authorised, and `worker.send_backfill_closes_once` no longer creates broker orders; it only syncs statuses of legacy close orders.

## 12. Phase 4 wave 1: pure modules (items 4 and 5 wired, the rest not yet)

> **Wave 2 update:** items 1, 2, 3 and the corporate-action cap are now ENFORCED for BUY, the schema is v5 and `desk.toml` has the three sections active with the values set on 2026-12-19 (13.3; the meaning of the risk budget is pending user confirmation). Where this section says "not wired", "no schema change" or "to be added in wave 2" for those items, section 13 is current.

Wave 1 adds new modules and three advisory fixes. **Two items are wired and enforced: item 5 (the BUY quote must be LIVE, in `risk.py`) and item 4 (research callers pass `RESEARCH_FAILOVER`, in `worker.py` and `backfill.py`).** Items 1, 2, 3, 6 and 8 are not called from the order path; `store.py`, `exits.py`, `authz.py`, `agent.py` and `config/desk.toml` are unchanged. There is no schema change (`SCHEMA_VERSION` is still 3). Any limit described below for those items is code that exists and is tested; it is not a limit the desk enforces today. The `desk.toml` sections named here are to be added in wave 2; they are not in the file now.

### 12.1 Status of the eight Phase 4 items

| Item | Module(s) | Built in wave 1 | Wired / enforced today | What wave 2 still has to do |
|---|---|---|---|---|
| 1 Portfolio limits (gross, group, opposite direction) | `portfolio_limits.py`, `buy_caps.py` | Pure caps and refusals | No | Hook in `store.reserve_and_create_order`; add the config section; build held lines, prices and the correlation table as inputs; build the by-symbol reservation map for all symbols; recompute the reservation and the authorization from the final quantity; `reserved_buy_total` must be the exact sum of the by-symbol map the hook passes (the store's current 28-digit accumulation can differ), else every BUY is refused while partially filled reservations are open; the mixed test `[BUY raises, SELL]` is mandatory |
| 2 Risk-budget sizing | `risk_sizing.py`, `buy_caps.py` | `qty_by_risk`, the cap factory, the final-quantity risk record | No | Same hook; pass the intent's `stop_pct`; decide where `initial_risk_usd` is stored per order |
| 3 Cash check | `cash_check.py`, `buy_caps.py` | Cap from explicit cash tags | No | Feed `TotalCashValue` / `SettledCash` in USD; decide whether the tags may be added to `ibkr.SUMMARY_TAGS` without risk to a SELL |
| 4 LLM fallback chain | `llm.py`, `llm_health.py` | Opt-in research mode | Yes, for research only (three call sites pass `RESEARCH_FAILOVER`); the BUY reviewer is unchanged | Record the answering node in `agent.py` |
| 5 Delayed-bar gating | `data_freshness.py` | Enum and mappers, `Quote.freshness`, the BUY gate | Yes, for BUY (`QUOTE_NOT_LIVE` in `risk.py`) | Decide whether a single-venue Alpaca IEX quote counts as LIVE; other BUY-side uses of freshness, if any |
| 6 23/5 sessions and ADV | `sessions.py`, `liquidity.py` | Session rule, `trade_date_of`, `adv20_rth_usd`, an additive key set | No (advisory only; no caller passes `volume_basis`) | Declare the volume basis per bar; decide the trade-date roll; re-key `daily_pnl` first (12.5) |
| 7 COT window | `market_intel.py` | 365-day window, one query per commodity | Yes, advisory output only | None for the window; the start date of twice-weekly data is unverified (12.9) |
| 8 Corporate actions | `corporate_actions.py` | Table loader, `adjust_bars`, `adjust_position` | No | Add the table to `desk.toml`; choose where adjusted bars are read; rescale stops and held quantity under review |

Items 4 and 5 change behaviour as described in 12.4 and 12.7. Item 7 changes what the AI sees, and only the COT numbers shown to the AI in the research context (`agent.py`, `api.py`). Item 6 changes code on a live path but not its behaviour: error objects in `llm.py` now carry an HTTP status tag (type and text unchanged), and `liquidity.adv_view` returns the same keys unless `volume_basis` is passed.

### 12.2 BUY caps (`buy_caps.py`)

- `buy_caps.evaluate(view_kwargs, caps_fn, *, required=DEFAULT_REQUIRED)` is the single entry point. It never raises for a Python object a caller can pass. It returns a `Resolution` (`qty`, `binding`, `refusals`, `record`).
- Every limit is a `CapCandidate` with a `BindingConstraint`: `REQUESTED_SIZE_PCT`, `PROPOSED_QTY`, `AVAILABLE_FUNDS`, `SYMBOL_CAP` (the existing caps, passed in as `TxView.base_candidates`), `PORTFOLIO_GROSS`, `PORTFOLIO_GROUP`, `OPPOSITE_DIRECTION_CONFLICT`, `RISK_BUDGET`, `CASH` and `CORPORATE_ACTION_PENDING` (refusal only; `buy_caps.make_corporate_action_cap` builds it, and `max_qty=None` means nothing is pending).
- `qty` is the minimum over all limits. It can never exceed a base candidate. Any refusal makes `qty` 0. Refusals read `UPPER_SNAKE: text`.
- Required set: `DEFAULT_REQUIRED` = `PORTFOLIO_GROSS`, `PORTFOLIO_GROUP`, `RISK_BUDGET`, `CASH`, `CORPORATE_ACTION_PENDING`. A caller may add to it, never remove. A missing required candidate is `BUY_CAPS_INPUT_INVALID`, so a list cannot pass on the base caps alone. Exception for the record text only: a valid `OPPOSITE_DIRECTION_CONFLICT` refusal answers for `PORTFOLIO_GROSS` and `PORTFOLIO_GROUP`, and a valid `PORTFOLIO_GROSS` refusal for `PORTFOLIO_GROUP` (`REFUSAL_COVERS`; the portfolio module returns one refusal in those cases), so they are not also listed as missing; the refusal itself still makes the quantity 0. A no-limit or malformed candidate covers nothing.
- Whenever the final quantity is below 1 the refusal list ends with `BUY_CAPS_ZERO_QTY: <binding name or NONE>`, so it is never empty at quantity 0.
- `TxView.reserved_buy_by_symbol` must sum exactly to `reserved_buy_total`, else `BUY_CAPS_INPUT_INVALID`. In `portfolio_limits` the held book must agree with `view.held_qty` for the candidate symbol, else a refusal.
- `parse_dec_str` refuses a string longer than `MAX_DEC_STR_LEN` (200) before parsing.
- The binding constraint is named after the minimum. Ties go in `TIE_ORDER`: `CORPORATE_ACTION_PENDING`, `OPPOSITE_DIRECTION_CONFLICT`, `CASH`, `AVAILABLE_FUNDS`, `PORTFOLIO_GROSS`, `PORTFOLIO_GROUP`, `SYMBOL_CAP`, `RISK_BUDGET`, `PROPOSED_QTY`, `REQUESTED_SIZE_PCT`.
- `Resolution.record` is a flat dict of str keys and str or int values (`RECORD_VERSION` 2): `v`, `symbol`, the view inputs, `qty`, `binding`, `refusal_count`, and, when a `RISK_BUDGET` candidate exists, `risk.initial_risk_usd_order` and `risk.position_risk_usd` computed at the FINAL quantity and rounded up to the cent. Unusable risk detail records `INVALID` and refuses the BUY (`RISK_SIZING_INPUT_INVALID`).
- Arithmetic is exact: inputs are `Decimal` (a runtime float is refused; a parsed TOML float goes through `Decimal(str(x))`), and every fit test and floor uses `fractions.Fraction`. Shares round down. A value exactly at a limit passes.
- BUY-only by signature: no function takes an action, so none can be applied to a SELL.
- Planned hook: one call inside `store.reserve_and_create_order`, in the same `BEGIN IMMEDIATE` transaction that reads the reservations: `r = evaluate(...)`, then `qty = min(qty, r.qty)`, add `r.refusals` to the reject reasons, store `r.record`. Any error in the caps is a refusal of that BUY. It must never propagate out of the reservation and never reach a SELL in the same run. This hook does not exist yet.

### 12.3 The three cap modules and their config

No limit has a default in code and none has an on/off switch. A missing section, a missing key, an unknown key or an out-of-range value gives a `ConfigInvalid` and a refusal candidate, so the BUY is refused. Each module reads the already-parsed TOML dict through `load_config(cfg)`. This section gives the allowed ranges; the values set on 2026-12-19 are in 13.3.

- `portfolio_limits.py`, section `[portfolio_limits]` (all keys required): `max_gross_x` (0 < x <= 10), `max_group_gross_x` (0 < x <= 10), `corr_threshold` (0 < x <= 1, applied to |rho|), `corr_lookback_returns` (integer 20..252), `corr_min_returns` (integer 10..lookback), `unknown_leverage` (integer 1..5), plus the tables `[portfolio_limits.groups]` (`name = ["SYM", ...]`, static groups) and `[portfolio_limits.opposite_pairs]` (`name = ["A", "B"]`, exactly two distinct symbols). Both tables may be empty. Their symbols must be in the `[[etf]]` universe. Each `[[etf]]` row needs a non-empty `theme` (`Fund.theme`). Opposite pairs are DERIVED from the universe (same `theme`, opposite `side`); `opposite_pairs` can only add pairs, and an empty table never disables the derived ones. Refusal codes: `PORTFOLIO_CONFIG_INVALID`, `PORTFOLIO_INPUT_INVALID`, `PORTFOLIO_GROSS_LIMIT`, `PORTFOLIO_GROUP_LIMIT`, `OPPOSITE_DIRECTION_CONFLICT`, `PORTFOLIO_LIMITS_ERROR`.
  Gross is leverage-adjusted and uses |leverage|, so an inverse fund adds to gross. A held line with no usable close is priced from `avg_cost` (flag `PRICED_FROM_AVG_COST`), or from the largest usable price in the book (`PRICED_FROM_FALLBACK`); it is never dropped. A symbol outside `[[etf]]` uses `unknown_leverage`. Correlation is Spearman over pre-built daily returns; a pair with no usable value counts as grouped. The opposite-direction refusal looks at held quantity and active BUY reservations.
- `risk_sizing.py`, section `[risk_sizing]` (both keys required): `risk_budget_pct` (0 < x <= 5, percent of NLV) and `min_stop_pct` (0 < x <= 50). It budgets the whole position: `(held_qty + q) * sizing_price * max(stop_pct, min_stop_pct) / 100 <= nlv * risk_budget_pct / 100`. `q < 1` is `RISK_BUDGET_EXCEEDED`. Other codes: `RISK_SIZING_CONFIG_INVALID`, `RISK_SIZING_INPUT_INVALID`, `RISK_SIZING_ERROR`.
- `cash_check.py`, section `[cash_check]` (all keys required): `binding_tags` (non-empty list of distinct tags from `TotalCashValue`, `SettledCash`), `safety_buffer_pct` (0 <= x < 50), `commission_per_share` (0 <= x <= 1), `commission_min_per_order` (0 <= x <= 100). The caller passes the cash values as USD `Decimal`s. A configured tag that is absent is `CASH_INPUT_MISSING`. `SettledCash` is an allowed tag, but `ibkr.SUMMARY_TAGS` does not fetch it today, so configuring it refuses every BUY until wave 2 reads it separately. Room is `min(tag values) * (100 - buffer) / 100 - reserved BUY total`; `q < 1` is `CASH_INSUFFICIENT`. Other codes: `CASH_CONFIG_INVALID`, `CASH_CHECK_ERROR`. Wave 1 does not add `SettledCash` to `ibkr.SUMMARY_TAGS`.

### 12.4 LLM fallback chain (`llm.py`, `llm_health.py`)

- Default path unchanged. `llm.make_caller(cfg)` with no `failover_classes` (or `{QUOTA}`) keeps the `main` behaviour: fail over on quota or rate errors only, fail closed on everything else. It does not read `llm_health` state. `clear_cooldowns` now also calls `llm_health.reset`.
- Research mode (active): `make_caller(cfg, failover_classes=llm_health.RESEARCH_FAILOVER)` routes through `llm_health.run_chain`. Three call sites pass it: the per-event research caller and the backfill factory in `worker.py`, and the CLI factory in `backfill.py`. When every node fails, `LLMUnavailable` ends the research as FAILED and no order is created. The answering node is returned in the reply (`node`) but is not recorded in the research record yet; that needs `agent.py`. The set must contain `QUOTA` and only known classes, else `ValueError`.
- Error classes (`llm_health.classify`, from HTTP status or exception type first, provider text only to confirm a class): `QUOTA`, `TRANSIENT`, `AUTH`, `MODEL_MISSING`, `UNCONFIGURED`, `OTHER`. A node that fails with `AUTH`, `MODEL_MISSING` or `UNCONFIGURED` is skipped for 3600 s, `TRANSIENT` for 60 s, `QUOTA` for 300 s (the existing quota cool-down map). Each duration can be set in `[llm]` (`node_auth_disable_seconds`, `node_model_missing_disable_seconds`, `node_transient_skip_seconds`, `fallback_cooldown_seconds`); none is in `desk.toml` today.
- Total budget: 150 s per chain call (`chain_total_timeout_seconds`), checked before each attempt; each attempt's timeout is clipped to the time left; no attempt starts with less than `chain_min_attempt_seconds` (10 s) left.
- A node in cool-down is tried last, not never: `LLMUnavailable` (a `RuntimeError`) is raised only after every configured node was attempted or skipped as keyless, or when the budget is spent. A single-node chain always attempts. The reply carries `node` and `failover`, so the answering node can be named.
- Health state is keyed by (node, routed model) behind a `threading.Lock`. Logs and exception text name nodes and classes only.
- The BUY risk reviewer must never be given the wider set. `risk_review.py` calls `make_caller` without `failover_classes` and still fails closed (a non-quota error there ends in HOLD).
- Known limit: when research mode fails over on a non-quota error it calls nodes `main` would not have called, so the quota cool-down map can differ from `main`'s afterwards. The reviewer reads that shared map, so it may start on a different configured node than before. Each reviewer call still fails closed on its own node.

### 12.5 Sessions and ADV (`sessions.py`, `liquidity.py`)

- `Session` is `OVERNIGHT`, `PRE`, `RTH`, `POST` or `CLOSED`. `session_of(ts_utc, launch_utc=...)` uses New York wall time and `calendar.py` for holidays and half days; there is no second holiday table. Overnight (21:00 to 04:00) exists only when the next calendar day is an XNYS session, and only from `DEFAULT_LAUNCH_UTC` (2026-12-07 02:00 UTC, Sunday 2026-12-06 21:00 New York). Before it every function equals today's behaviour.
- `trade_date_of(ts_utc)` by default equals `trades.fill_session`: the first session whose regular close is at or after the instant, so an overnight or weekend instant belongs to the next trading day. `roll_et=dt.time(20, 0)` is an opt-in alternative (roll at 20:00 New York); whether to adopt it is a user decision and nothing uses it.
- `adv20_rth_usd(bars, volume_basis=..., as_of_date=...)` returns an `Adv20Result` and never guesses a number. It is unavailable with fewer than 20 consecutive XNYS sessions, a missing session, a stale series (more than one session behind), an unknown, mixed or `ALL_SESSIONS` volume basis, a duplicate date, or an invalid bar. The reason is one lower-case word, so `llm.known_ids` does not collect it.
- `liquidity.adv_view` and `liquidity_profile` take a keyword `volume_basis=None`. Only when it is passed do they add `adv_basis`, `adv20_rth_usd` and `adv20_rth_status`. Existing keys and values do not change. No caller passes it today.
- Wiring hazard: `store.py` writes `daily_pnl.trade_date` as the New York calendar date of the snapshot, and `trades.py` matches those rows against `fill_session` dates. An overnight fill on Sunday 22:00 belongs to Monday in `trade_date_of` and `fill_session` but a snapshot keyed by calendar date is filed under Sunday. Re-key `daily_pnl` before wiring `trade_date_of` into `store.py` or `trades.py`.

### 12.6 COT window (`market_intel.py`)

- The CFTC fetch now runs one query per commodity (limit 150 rows each), so one commodity cannot starve the other. The window is 365 calendar days with both ends inclusive (`COT_WINDOW_DAYS`), measured back from the latest report date. Rows are de-duplicated by report date.
- `percentile_52w` (name kept) uses one observation per ISO week of the window. It is `None` and `crowding_state` is `UNAVAILABLE` unless the window spans at least 330 days and holds at least 26 ISO weeks. `wow_change` uses the nearest report 7 to 14 days before the latest, else `None`. A partial result (one metal failed) is not cached, and the result carries an `errors` mapping of exception type names per metal. The two requests share one 15 s deadline (`COT_TOTAL_TIMEOUT_S`), as the old single request had. New keys: `window_days`, `rows_in_window`, `wow_base_date`, `duplicates_dropped`; `weeks_sampled` now counts ISO weeks used.

### 12.7 Data freshness (`data_freshness.py`)

- `Freshness` is `LIVE`, `FROZEN`, `DELAYED`, `HISTORICAL` or `UNKNOWN`, ordered best to worst. `combine` returns the worst; no argument or a non-`Freshness` argument gives `UNKNOWN`. `is_live_for_buy` is true only for `LIVE`.
- `from_ib_market_data_type(value)`: an exact `int` 1 is `LIVE`, 2 `FROZEN`, 3 and 4 `DELAYED`. Everything else, including `None`, a bool and a float, is `UNKNOWN`. It never raises.
- Callers must pass `getattr(ticker, "marketDataType", None)`. ib_async's class default for `Ticker.marketDataType` is 1, so a default of 1 would make a missing value look live. Enforced for BUY: `market_data.Quote.freshness` defaults to `UNKNOWN`; `ibkr.py` sets it from `marketDataType` (a missing attribute gives `UNKNOWN`) and `alpaca.py` sets `LIVE` on a successful quote. On the intraday / extended-hours limit path `risk.py` refuses a BUY with `QUOTE_NOT_LIVE` unless the quote is `LIVE`. SELL and exit marks are unchanged: `is_delayed` and `available` keep their meaning.
- Known limit: a real ib_async `Ticker` defaults `marketDataType` to 1, so an IB quote whose type callback never arrived still reads `LIVE`.
- Open decision: whether a single-venue Alpaca IEX quote should count as `LIVE`.

### 12.8 Corporate actions (`corporate_actions.py`)

- `load_actions(cfg)` reads an array of tables `[[corporate_actions]]` (`symbol`, `effective_date`, `new_shares`, `old_shares`, `kind` = `REVERSE_SPLIT` or `FORWARD_SPLIT`). Any bad row is collected into one `CorporateActionConfigError`. No row is active in `desk.toml`; the SOXS / TECS / TZA 1:10 reverse split of 2026-07-15 is the test case and a commented example (13.3).
- `adjust_bars(bars, actions, symbol=..., as_of=..., force_keys=())` returns a `BarAdjustment` with a NEW bar list. Each selected action lands in exactly one bucket: `applied`, `skipped_provider_adjusted`, `ambiguous` or `not_yet_effective`. Only a bar series classified RAW is adjusted.
- `classify_continuity` compares the one-day step across the effective date with a plausible range of 0.4 to 2.5 for a 3x fund. If the raw and adjusted ranges overlap (a factor of 6.25 or less) the action is always `AMBIGUOUS`. Only ratios above 6.25, such as 1:10, classify by themselves. An `AMBIGUOUS` action changes nothing unless a human names its key in `force_keys` (forcing twice double-adjusts).
- `adjust_position` floors the whole-share quantity and returns the exact `fractional_remainder`; it never invents shares.
- It is deliberately NOT hooked into `market_data.get_daily_bars`, because two exit SELL paths read that function and an adjustment error there could delay or shrink a SELL. No stored value is rewritten, no stop is rescaled and no lock is cleared.

### 12.9 Unverified facts

- Whether the IB Hong Kong paper account returns `SettledCash`, and in which currency each cash tag arrives.
- Whether a ticker always receives a market-data-type message, so that `marketDataType` is reliable when it is absent.
- The basis of the vendors' daily volume since 2026-12-07 (regular session only, or all 23 hours), and whether it differs by vendor.
- The date from which CFTC COT data is published twice weekly.
- Whether the night after a Monday holiday has an overnight session (the code treats it as OVERNIGHT; this is an open decision).
- Whether IBKR rescales average cost on the morning of a split.

## 13. Phase 4 wave 2: the BUY caps are enforced (`buy_caps_wiring.py`, schema v5)

### 13.1 Where and how

- `risk.evaluate_and_reserve`, BUY only: `buy_caps_wiring.build_hook(cfg, holdings_snapshot, market_data, decision, symbol, now_utc)` loads `[portfolio_limits]`, `[risk_sizing]`, `[cash_check]` and `[[corporate_actions]]`, reads the cash tags, builds the held lines, reads daily bars (candidate, universe, held STK symbols) and the correlation groups, and returns a `BuyCapsHook` or a list of refusals. A refusal list or any exception rejects that BUY before the store is called (`record_reject`). A SELL never builds a hook, and its `reserve_and_create_order` call has exactly the arguments it has on `main`.
- `store.reserve_and_create_order(..., buy_caps_hook=...)`, BUY branch, inside the existing `BEGIN IMMEDIATE`: after the existing quantity is computed and only when it is at least 1 with no earlier reason, `buy_caps_wiring.evaluate_in_tx` builds the `TxView` (by-symbol reservation map over all active BUY rows and unmanaged broker BUY orders, `reserved_buy_total` = the exact sum of that map, the existing caps as base candidates), runs `buy_caps.evaluate`, stores the record and returns `CapsOutcome(qty, refusals, binding)`. `qty = min(qty, caps.qty)`; refusals join the reject reasons. The reservation (`qty * sizing_price`) and the authorization are computed afterwards, from the final quantity. No new I/O runs in the transaction (bars and account values were read before it). `evaluate_in_tx` never raises (`BUY_CAPS_ERROR: <type>`).
- A store BUY call without a hook keeps the old behaviour; only `risk.py` calls the store for an order, and it always passes a hook for a BUY.

### 13.2 Inputs and their rules

- Reservation map: a DB BUY row contributes `reserved_notional * remaining_qty / quantity`; an unmanaged broker BUY its limit price, else its own last close, else the highest known price. Each amount is rounded UP to the cent, then summed, so the map sums exactly to the total (the store's 28-digit Decimal accumulation of non-terminating ratios is not used for the caps).
- Snapshot freshness (`BUY_SNAPSHOT_STALE`): the BUY is refused when any fill (`order_fills.fill_utc`, `orders.first_fill_utc`), or the end (`completed_utc`, `terminal_confirmed_utc`) of an order with a filled quantity, is at or after the snapshot's `taken_utc`, or when a time cannot be read. An order that ended unfilled does not make the snapshot stale.
- Cash: tags are used only when `currency_info.base_currency` is `USD`, or the tag has a native USD value with a positive FX rate; otherwise `CASH_CURRENCY_UNVERIFIED`. Limit: a per-currency (non-BASE) cash row is not read. `SettledCash` is still not fetched (`ibkr.SUMMARY_TAGS` unchanged), so configuring it refuses every BUY with `CASH_INPUT_MISSING`.
- Held lines: STK positions by symbol; other security types are keyed `SYMBOL:secType` and priced from average cost at `unknown_leverage`. A held close is used only if its bar is at most `HELD_CLOSE_MAX_AGE_DAYS` (10) calendar days old; otherwise the line is flagged stale and priced from average cost. A held symbol without bars is still counted.
- Correlation: the candidate needs `corr_min_returns` daily returns, else `PORTFOLIO_INPUT_INVALID`. Excluded symbols are not read.
- Stop for the risk budget: the decision's `stop_pct` (floored at `min_stop_pct`). Reads of a held position's stop or time rule elsewhere still go through `exits.effective_plan`.
- Corporate actions: an action is pending for the candidate symbol when its effective date is on or before today's New York date. There is no applied record yet, so a past row blocks that symbol until removed.

### 13.3 Record (`buy_cap_records`, v5) and config

- One row per BUY that reached `evaluate_in_tx` (approved or refused), keyed by `risk_id`; `store.get_buy_caps_record(order_ref=... | risk_id=...)` returns it with `record` decoded, or `None` ("not recorded") for older orders. The record is kept out of `risk_checks.account_snapshot`, so the SELL risk row and the BUY row's existing columns are unchanged.
- `config/desk.toml` has the three sections active between `# BEGIN PHASE4 BUY CAPS` and `# END PHASE4 BUY CAPS`, with the values set on 2026-12-19 (only the risk budget comes from the user's words, "my target is 1% per day"; the rest are the proposed values, not yet confirmed):
  - `[portfolio_limits]`: `max_gross_x = 1.5`, `max_group_gross_x = 1.0`, `corr_threshold = 0.8`, `corr_lookback_returns = 60`, `corr_min_returns = 40`, `unknown_leverage = 3`; `[portfolio_limits.groups]` `us_equity_bull = ["UPRO", "SOXL", "TECL", "TNA"]`; `[portfolio_limits.opposite_pairs]` empty (derived same-theme pairs still apply).
  - `[risk_sizing]`: `risk_budget_pct = 1.0` (planned loss to the stop of the whole position, per position), `min_stop_pct = 1.0`. Reading "1% per day" as a per-position limit is an assumption pending user confirmation. No code caps total risk or loss per day; a daily cap would need a new daily-aggregate BUY gate, and `[profitability] target_daily_risk_pct = 0.75` (advisory sizing suggestion in `analytics.py`, not a gate) is unchanged.
  - `[cash_check]`: `binding_tags = ["TotalCashValue"]`, `safety_buffer_pct = 0.5`, `commission_per_share = 0.005`, `commission_min_per_order = 1.0`.
  - With these numbers the risk budget alone allows a position of 100 / stop % of NLV, so the 25 % single-name cap (`[llm].max_position_pct`) binds first for stops up to 4 %; the 1.0 x group cap holds a lone 3x fund to 33.3 % of NLV.
- No `[[corporate_actions]]` row is active. `corporate_actions.load_actions` returns an empty list when the key is absent, so the file is valid without a row. The SOXS / TECS / TZA 1:10 rows of 2026-07-15 sit in a separate commented block (`BEGIN/END CORPORATE ACTIONS EXAMPLE`) and are examples only: their date is past, so uncommenting them would block every BUY of those symbols.
- A missing or invalid section still refuses every BUY; SELL is unaffected. The sections are not in `authz.DEFAULT_CONFIG_SECTIONS`, so the config hash does not change when they are added or edited (`test_new_sections_are_not_in_the_config_hash`).

### 13.4 Operations and known limits (review fix round)

- Rollback after the v5 migration: restore `backups/pre-migration-*` (`python -m event_desk restore`). Code from `main` before wave 2 refuses a `user_version` 5 database and does not open it at all, so it would send no order, SELL included.
- `build_hook` runs in `risk.py` before the store's duplicate-intent check, so a duplicate BUY with a missing or invalid section is labelled `*_CONFIG_INVALID`, not `REJECTED_DUPLICATE_INTENT`.
- The caps do not check the snapshot's wall-clock age; only `BUY_SNAPSHOT_STALE` (a fill after it) applies. The worker refreshes the snapshot right before it evaluates (`worker.py`, `max_age_seconds=0.0`), so a fill refuses only a BUY evaluated in the short window between that snapshot and the in-transaction check (not timed; no LLM call runs in it), or in the same whole second; the next BUY takes its own snapshot and is not blocked. On a read-only copy of the live DB, none of the 18 past live BUYs would have been refused (closest earlier fill: 17 s).
- Known limit: an account whose summary reports only BASE-currency rows is treated as USD by `ibkr._extract_account_values`. The real account's snapshots carry HKD native values with an FX rate, so they take the converted path.
- A store BUY without `buy_caps_hook` is refused with `BUY_CAPS_HOOK_MISSING` (only tests may pass `_test_only_skip_buy_caps=True`). If the authorization fails, or the run is a replay, after the caps passed, the `buy_cap_records` row is set to `final_qty` 0 (`refused_after_caps` in the record). If SQLite aborted the transaction inside the caps, the error is raised, not turned into a refusal.
- Research LLM chain: the time-exit model's same-provider retry gets only what is left of the primary node's allotment (chain clock); with less than `chain_min_attempt_seconds` left it is skipped and the first error goes to the chain.

### 13.5 Not done in wave 2

- `adjust_bars` is not hooked into `market_data.get_daily_bars`; `SettledCash` is not fetched; no `volume_basis` for RTH ADV; no split reconcile-unlock.
