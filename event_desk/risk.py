"""Independent risk control and execution policy engine.

Strictly separated from AI agent / LLM modules. Evaluates every AI proposal against:
- replay / execution mode / configured DU paper account / read-only Gateway check
- kill switch (`STOP_ORDERS`) and 30% drawdown stop (`paper_baseline.json`)
- market session rules:
  * Intraday RTH news -> fresh, tight-spread live quote -> marketable LMT/DAY (never MOO, never yesterday's close)
  * Pre/after-hours/closed news -> deferred to RTH re-validation (unless extended_hours_enabled)
  * Off-hours BUY (any trigger, post-close K-line alert included) -> deferred to RTH re-validation, LMT/DAY only
  * KLINE_ALERT (direct or via REVALIDATE_RTH): the only valid session is the first XNYS trading session after the
    alert's payload bar_date (exchange calendar: holidays and half-days included). A BUY whose next RTH open is later
    than that session is EXPIRED instead of deferred; bar_date missing, unparseable or later than now -> EXPIRED
    (a BUY evaluated in RTH is accepted only on that session; any other day is EXPIRED)
  * Off-hours SELL -> next valid XNYS trading day MKT/OPG (NEXT_SESSION_MOO) before cutoff & TTL for triggers
    POSITION_EXIT, KLINE_ALERT and any other trigger not listed below; NEWS / REVALIDATE_RTH / MTF_SETUP / KLINE_WATCH
    SELLs are deferred to RTH (or EXTENDED_LMT when extended_hours_enabled)
- atomic reservation of buying power (AvailableFunds, total cap 100%, per-symbol cap 25% of NLV) and sellable shares
- RECONCILIATION_REQUIRED (Phase 2 lock in desk_control): every BUY is REJECTED; a SELL is sized exactly as without
  the lock: broker-reported position less the other active SELLs of the symbol. The desk position implied by the
  recorded fills is NOT part of the cap (a fill the desk never recorded must not block a stop-loss for shares the
  account really holds), so an exit is never blocked by the lock and can never oversell the account (the submit
  gate in ibkr.py re-checks the same cap against a fresh broker read right before the order is sent)
- Phase 3 (BUY only; a SELL is never affected by any of these):
  * a BUY whose stop_pct, holding_days or size_pct is missing, None, bool, non-numeric, NaN, infinite or <= 0
    (holding_days must also be >= 1 as an integer) is REJECTED before any deferral; nothing is reserved
  * a BUY is REJECTED before any deferral while a non-RESOLVED exit incident exists for the symbol's current open
    epoch (ibkr.exit_incident_buy_refusal; an unreadable incident table refuses)
  * a BUY evaluated inside [regular close - execution.new_position_cutoff_minutes, regular close) is REJECTED, never
    deferred, whatever its policy (REVALIDATE_RTH included); a calendar that cannot answer refuses
    (ibkr.new_position_cutoff_refusal). The submit gate re-checks the incident and the cutoff right before the order is sent
  * every intent (BUY and SELL) carries the symbol's epoch token (store.current_epoch_token) as position_epoch; a BUY
    whose token cannot be read is REJECTED, a SELL falls back to the pre-v3 label (legacy_position_epoch)
"""

from __future__ import annotations

import datetime as dt
from decimal import ROUND_DOWN, ROUND_UP, Decimal
from pathlib import Path

from event_desk import authz, buy_caps_wiring, calendar, data_freshness, exits, ibkr, llm, practice, release_guard, settings
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService

TICK = Decimal("0.01")

# Defaults of the [intraday] keys the INTRADAY_LMT policy reads (also used by the worker's §5.13 backfill close).
INTRADAY_MAX_SPREAD_BPS = 50  # BUY
# SELL (fix C, 2026-12-20): every desk SELL reduces a long, and its limit (bid less the collar) is only a floor, so a
# wider single-venue (IEX) quote does not make it sell worse; above this cap the quote is treated as broken
INTRADAY_SELL_MAX_SPREAD_BPS = 150
INTRADAY_MAX_QUOTE_AGE_S = 15
INTRADAY_LIMIT_SLIPPAGE_BPS = 25
INTRADAY_CANCEL_AFTER_S = 90

# Structured codes of some rejections: a risk check dict in the output carries "reject_code" (and an English
# "reject_detail") next to its unchanged Chinese "reasons"; neither is persisted (the risk_checks table has no column for
# them). The worker maps only the retryable ones to a SELL re-review marker (event_desk/exit_incident.py).
REJECT_SPREAD_TOO_WIDE = "SPREAD_TOO_WIDE"
REJECT_QUOTE_STALE = "QUOTE_STALE"
REJECT_QUOTE_UNAVAILABLE = "QUOTE_UNAVAILABLE"
REJECT_QUOTE_NOT_LIVE = "QUOTE_NOT_LIVE"
REJECT_PROPOSAL_EXPIRED = "PROPOSAL_TTL_EXPIRED"
REJECT_SELL_REVIEW_SESSION_CLOSED = "SELL_REVIEW_SESSION_CLOSED"


def _dec(val) -> Decimal:
    return Decimal(str(val))


RECONCILIATION_BUY_REASON = "RECONCILIATION_REQUIRED: 對帳未通過，暫停新買單 (new BUY refused until a clean reconcile run)"


def _reconciliation_lock_set(store: store_mod.DeskStore) -> bool:
    """RECONCILIATION_REQUIRED from desk_control; an unreadable lock counts as set (fail closed)."""
    try:
        return bool(store.reconciliation_required())
    except Exception:
        return True


BUY_PARAM_FIELDS = ("size_pct", "holding_days", "stop_pct")


def buy_param_problems(decision: dict) -> list[str]:
    """Phase 3 section D, the risk-side re-check of llm.validate: the BUY fields that are missing, None, bool,
    non-numeric, NaN, infinite or <= 0 (holding_days also when it truncates to an integer below 1). Never raises."""
    bad: list[str] = []
    for name in BUY_PARAM_FIELDS:
        raw = decision.get(name) if isinstance(decision, dict) else None
        try:
            if raw is None or isinstance(raw, bool):
                raise ValueError(name)
            val = Decimal(str(raw).strip())
            if not val.is_finite() or val <= 0 or (name == "holding_days" and int(val) < 1):
                raise ValueError(name)
        except (ArithmeticError, ValueError, TypeError):
            bad.append(name)
    return bad


def legacy_position_epoch(store: store_mod.DeskStore, sym: str, holdings_snapshot: dict, now_utc: dt.datetime) -> str:
    """The pre-v3 SELL label (entry order_ref, else "epoch:{SYM}:{snapshot time}"). Used only when the v3 epoch token
    cannot be read, so a SELL intent always carries a non-empty position_epoch (an exit is never refused for it)."""
    try:
        entry_info = exits._latest_entry_for_symbol(store, sym)
    except Exception:
        entry_info = None
    if entry_info and entry_info.get("order_ref"):
        return str(entry_info["order_ref"])
    return f"epoch:{sym}:{holdings_snapshot.get('taken_utc') or now_utc.date().isoformat()}"


def _limit_price(action: str, bid: Decimal, ask: Decimal, slippage_bps: int) -> Decimal:
    factor = Decimal(slippage_bps) / Decimal(10000)
    if action == "BUY":
        return (ask * (Decimal(1) + factor)).quantize(TICK, rounding=ROUND_UP)
    return max(TICK, (bid * (Decimal(1) - factor)).quantize(TICK, rounding=ROUND_DOWN))


REVALIDATION_ORIGIN_TIME_KEYS = ("original_published_utc", "original_received_utc", "published_utc", "received_utc")


def _revalidation_origin_type(event: dict) -> str:
    """True origin of a trigger; a REVALIDATE_RTH keeps the origin recorded at its first deferral ("" if unknown)."""
    trigger_type = str(event.get("event_type") or "")
    if trigger_type != "REVALIDATE_RTH":
        return trigger_type
    payload = event.get("payload") or {}
    return str(payload.get("original_event_type") or ("NEWS" if payload.get("news_id") else ""))


def _revalidation_payload(event: dict) -> dict:
    """Payload for a DEFER_TO_RTH re-queue. Origin type, origin times and the first scheduled RTH time are set once
    and never overwritten, so they survive any number of re-deferrals."""
    payload = dict(event.get("payload") or {})
    origin = _revalidation_origin_type(event)
    if origin and not payload.get("original_event_type"):
        payload["original_event_type"] = origin
    if not payload.get("original_published_utc") and event.get("published_utc"):
        payload["original_published_utc"] = event.get("published_utc")
    if not payload.get("original_received_utc") and event.get("received_utc"):
        payload["original_received_utc"] = event.get("received_utc")
    if not payload.get("first_scheduled_rth_utc") and payload.get("scheduled_rth_utc"):
        payload["first_scheduled_rth_utc"] = payload.get("scheduled_rth_utc")
    return payload


KLINE_ALERT_ORIGIN = "KLINE_ALERT"


def kline_alert_valid_session(event: dict, now_utc: dt.datetime) -> tuple[dt.date | None, str | None]:
    """(session, None) with the ONLY XNYS session a KLINE_ALERT (direct or REVALIDATE_RTH) may trade in: the first
    trading session after payload.bar_date (exchange calendar, holidays and half-days included). Fail closed:
    (None, reason) when bar_date is missing, unparseable or later than now's NY date."""
    raw = (event.get("payload") or {}).get("bar_date")
    if not raw or not isinstance(raw, str):
        return None, "K 線警示缺少 bar_date，無法確認有效交易日，視為過期"
    try:
        bar_d = dt.datetime.strptime(raw.strip(), "%Y-%m-%d").date()
    except ValueError:
        return None, f"K 線警示 bar_date 無法解析 ({raw[:20]})，視為過期"
    now_ny = now_utc.astimezone(settings.NY).date()
    if bar_d > now_ny:
        return None, f"K 線警示 bar_date {bar_d.isoformat()} 晚於現在 (紐約 {now_ny.isoformat()})，視為過期"
    try:
        session = calendar.next_trading_day(bar_d, inclusive=False)
    except Exception as exc:  # calendar out of range etc. -> fail closed
        return None, f"K 線警示 bar_date {bar_d.isoformat()} 無法換算交易日 ({type(exc).__name__})，視為過期"
    return session, None


def _is_kline_alert_revalidation(event: dict) -> bool:
    return str(event.get("event_type") or "") == "REVALIDATE_RTH" and _revalidation_origin_type(event) == KLINE_ALERT_ORIGIN


def revalidation_expiry_reason(event: dict, now_utc: dt.datetime, max_age_h: int) -> str | None:
    """Fail-closed freshness gate for a REVALIDATE_RTH event (any origin, BUY or SELL). None means fresh.

    1. Age (HEAD rule kept as is): now - (event.published_utc or event.received_utc) > max_age_h -> expired.
       The same limit also applies from the oldest origin time stored in the payload, so a re-deferral can never
       reset the clock. NEWS origins (explicit or payload.news_id) must carry an origin time.
       Exception, origin KLINE_ALERT only: no age limit (a post-close daily K-line alert is always ~16.5 h old at
       the next open); instead rule 2 is strict (see below).
    2. Scheduled day: NY date of now > NY date of the earliest scheduled_rth_utc / first_scheduled_rth_utc -> expired.
       Origin KLINE_ALERT: NY date of now must EQUAL that date, and now must not be before that scheduled time.
    3. Origin KLINE_ALERT only: NY date of now must also equal the first trading session after payload.bar_date
       (kline_alert_valid_session); bar_date missing, unparseable or in the future -> expired.
    Any timestamp needed by a check that is missing or unparseable -> expired."""
    payload = event.get("payload") or {}
    origin = _revalidation_origin_type(event)
    head_raw = event.get("published_utc") or event.get("received_utc")
    if not head_raw:
        return "重驗事件缺少 published_utc / received_utc，無法檢查時效，視為過期"
    raws = [head_raw] + [payload.get(k) for k in REVALIDATION_ORIGIN_TIME_KEYS if payload.get(k)]
    if origin == "NEWS" and not any(payload.get(k) for k in REVALIDATION_ORIGIN_TIME_KEYS):
        return "重驗事件缺少原始新聞時間，無法檢查新聞時效，視為過期"
    try:
        anchor = min(settings.parse_utc(r) for r in raws)
    except (TypeError, ValueError):
        return "重驗事件時間戳無法解析，視為過期"
    kline_alert = origin == KLINE_ALERT_ORIGIN
    age_h = (now_utc - anchor).total_seconds() / 3600.0
    if not kline_alert and age_h > max_age_h:
        label = "新聞" if origin == "NEWS" else f"{origin or '未知來源'} 訊號"
        return f"{label}距開盤已逾 {age_h:.1f} 小時 (上限 {max_age_h}h)"
    sched_raws = [payload.get(k) for k in ("scheduled_rth_utc", "first_scheduled_rth_utc") if payload.get(k)]
    if not sched_raws:
        return "重驗事件缺少 scheduled_rth_utc，無法檢查目標交易日，視為過期"
    try:
        sched_first = min(settings.parse_utc(r) for r in sched_raws)
    except (TypeError, ValueError):
        return "重驗事件 scheduled_rth_utc 無法解析，視為過期"
    sched_ny = sched_first.astimezone(settings.NY).date()
    now_ny = now_utc.astimezone(settings.NY).date()
    if now_ny > sched_ny:
        return "排程重驗已跨過目標交易日，訊號已過期"
    if kline_alert and (now_ny != sched_ny or now_utc < sched_first):
        return "K 線警示重驗早於排程時間，不得送單，視為過期"
    if kline_alert:
        session, bar_reason = kline_alert_valid_session(event, now_utc)
        if bar_reason is not None:
            return bar_reason
        if now_ny != session:
            bar_d = str((event.get("payload") or {}).get("bar_date"))
            return f"K 線警示 (K 線日 {bar_d}) 只可於其後第一個交易日 {session} 送單，現為 {now_ny}，視為過期"
    return None


def sell_review_session_refusal(event: dict, session_name: str, now_utc: dt.datetime) -> str | None:
    """A POSITION_EXIT event driven by a SELL re-review marker (payload sell_review_retry) may produce a SELL only in the
    RTH of the marker's own NY session; outside it the SELL is refused (never sent as NEXT_SESSION_MOO). None otherwise."""
    payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
    if payload.get("sell_review_retry") is not True:
        return None
    marker = payload.get("sell_review_pending") if isinstance(payload.get("sell_review_pending"), dict) else {}
    today = now_utc.astimezone(settings.NY).date().isoformat()
    session = marker.get("sell_review_session")
    if session_name == "RTH" and session == today:
        return None
    return (
        f"出場重審 (sell_review_retry) 只可於標記當日 ({session}) 正常交易時段送單；"
        f"現為 {session_name} (紐約 {today})，不送單，亦不轉為開盤單"
    )


def evaluate_and_reserve(
    *,
    research_run: dict,
    event: dict,
    proposals: list[dict],
    holdings_snapshot: dict,
    market_data: MarketDataService,
    store: store_mod.DeskStore,
    cfg: dict,
    now_utc: dt.datetime,
    is_replay: bool = False,
    source_mode: str = authz.SOURCE_LIVE,
    kill_switch_path: Path | None = None,
    baseline_path: Path | None = None,
) -> dict:
    """Evaluate proposals independently of AI and atomically create PENDING_SEND orders when approved."""
    exec_cfg = cfg.get("execution", {})
    intraday_cfg = cfg.get("intraday", {})
    llm_cfg = cfg.get("llm", {})

    port = int(exec_cfg.get("port", ibkr.PAPER_PORT))
    mode = str(exec_cfg.get("mode", "log_only"))
    expected_acct = settings.configured_paper_account(cfg)
    max_symbol_pct = int(llm_cfg.get("max_position_pct", 25))
    max_total_pct = int(llm.MAX_TOTAL_BUY_PCT)
    max_drawdown_pct = int(exec_cfg.get("max_drawdown_pct", 30))

    max_spread_bps = Decimal(str(intraday_cfg.get("max_spread_bps", INTRADAY_MAX_SPREAD_BPS)))
    sell_max_spread_bps = Decimal(str(intraday_cfg.get("sell_max_spread_bps", INTRADAY_SELL_MAX_SPREAD_BPS)))
    max_quote_age = int(intraday_cfg.get("max_quote_age_seconds", INTRADAY_MAX_QUOTE_AGE_S))
    proposal_ttl = int(intraday_cfg.get("proposal_ttl_seconds", 60))
    slippage_bps = int(intraday_cfg.get("limit_slippage_bps", INTRADAY_LIMIT_SLIPPAGE_BPS))
    cancel_after_s = int(intraday_cfg.get("cancel_after_seconds", INTRADAY_CANCEL_AFTER_S))
    reval_delay_s = int(intraday_cfg.get("revalidate_delay_seconds", 60))
    pre_post_max_age_h = int(intraday_cfg.get("pre_post_max_news_age_hours", 16))
    extended_hours = bool(exec_cfg.get("extended_hours_enabled", False))
    moo_cutoff_min = int(exec_cfg.get("moo_cutoff_minutes_before_open", 5))
    moo_ttl_h = int(exec_cfg.get("moo_proposal_ttl_hours", 18))

    kill_path = kill_switch_path or ibkr.KILL_SWITCH
    research_id = research_run["research_id"]
    event_id = event["event_id"]
    root_event_id = str((event.get("payload") or {}).get("parent_event_id") or event_id)
    trigger_type = event["event_type"]  # NEWS | KLINE_ALERT | REVALIDATE_RTH

    sess = calendar.session_info(now_utc, moo_cutoff_minutes=moo_cutoff_min)
    session_name = sess["session"]

    results = {"risk_checks": [], "orders": [], "intents": [], "intents_by_ref": {}, "deferred": False}
    cfg_hash = authz.compute_config_hash(cfg)
    snapshot_id = str(holdings_snapshot.get("snapshot_id") or f"snap:{holdings_snapshot.get('taken_utc') or now_utc.isoformat()}")
    if is_replay:
        effective_source = "replay"
    elif str(event.get("source") or "") == store_mod.BACKFILL_TRIGGER_SOURCE:
        effective_source = "backfill"
    elif mode != "paper_submit":
        effective_source = "log_only"
    else:
        effective_source = str(source_mode or "")

    def record_reject(
        sym: str, act: str, policy: str, status: str, reasons: list[str], quote_snap=None, acct_snap=None, *, code=None, detail=None
    ) -> None:
        rk = {
            "risk_id": store_mod.new_id("risk"),
            "research_id": research_id,
            "event_id": event_id,
            "intent_key": f"{root_event_id}:{sym}:{act}",
            "symbol": sym,
            "action": act,
            "execution_policy": policy,
            "checked_utc": now_utc,
            "approved": False,
            "decision_status": status,
            "reasons": reasons,
            "planned_qty": 0,
            "ref_price": None,
            "limit_price": None,
            "reserved_notional": "0",
            "reserved_sell_qty": 0,
            "quote_snapshot": quote_snap,
            "account_snapshot": acct_snap,
            "expires_utc": None,
        }
        store.record_risk_check(rk)
        if code is not None:  # output only (not persisted); added after the row is written
            rk["reject_code"] = code
            rk["reject_detail"] = detail or code
        results["risk_checks"].append(rk)

    if research_run["status"] != "OK":
        return results

    universe = {e.symbol for e in cfg.get("etfs") or []}

    for d in proposals:
        sym = str(d.get("symbol") or "").upper()
        act = str(d.get("action") or "").upper()
        if act == "HOLD":
            rk = {
                "risk_id": store_mod.new_id("risk"),
                "research_id": research_id,
                "event_id": event_id,
                "intent_key": f"{root_event_id}:{sym}:HOLD",
                "symbol": sym,
                "action": "HOLD",
                "execution_policy": "NONE",
                "checked_utc": now_utc,
                "approved": False,
                "decision_status": "HOLD_NO_ORDER",
                "reasons": [d.get("rationale") or "AI 決策為 HOLD，不送單"],
                "planned_qty": 0,
                "ref_price": None,
                "limit_price": None,
                "reserved_notional": "0",
                "reserved_sell_qty": 0,
                "quote_snapshot": None,
                "account_snapshot": None,
                "expires_utc": None,
            }
            store.record_risk_check(rk)
            results["risk_checks"].append(rk)
            continue

        # Determine policy first
        if release_guard.is_excluded(sym):
            record_reject(
                sym,
                act,
                "NONE",
                "REJECTED",
                [f"{sym} 受釋出日規則排除，禁止交易"],
            )
            continue

        if act == "BUY":
            # Off-hours BUY NEVER uses uncapped MKT/OPG (MOO); defer to RTH re-validation with live quote + LMT.
            if session_name == "RTH":
                policy = "INTRADAY_LMT"
            elif extended_hours and trigger_type in ("NEWS", "REVALIDATE_RTH", "MTF_SETUP", "KLINE_WATCH", "SCHEDULED_REVIEW"):
                policy = "EXTENDED_LMT"
            else:
                policy = "DEFER_TO_RTH"
        elif trigger_type in ("NEWS", "REVALIDATE_RTH", "MTF_SETUP", "KLINE_WATCH", "SCHEDULED_REVIEW"):
            if session_name == "RTH":
                policy = "INTRADAY_LMT"
            elif extended_hours:
                policy = "EXTENDED_LMT"
            else:
                policy = "DEFER_TO_RTH"
        elif trigger_type == "POSITION_EXIT":
            policy = "INTRADAY_LMT" if session_name == "RTH" else "NEXT_SESSION_MOO"
        elif trigger_type == "KLINE_ALERT":
            policy = "INTRADAY_LMT" if session_name == "RTH" else "NEXT_SESSION_MOO"
        else:
            policy = "INTRADAY_LMT" if session_name == "RTH" else "NEXT_SESSION_MOO"

        if act == "SELL" and trigger_type == "POSITION_EXIT":
            # a SELL re-review decision consumed outside its session's RTH (session-close race) never becomes an order
            sr_msg = sell_review_session_refusal(event, session_name, now_utc)
            if sr_msg is not None:
                sr_detail = "SELL re-review outside its RTH session"
                record_reject(sym, act, policy, "EXPIRED", [sr_msg], code=REJECT_SELL_REVIEW_SESSION_CLOSED, detail=sr_detail)
                continue

        if act != "SELL" and _reconciliation_lock_set(store):
            # RECONCILIATION_REQUIRED: every BUY is refused here, before any deferral (none is queued for later)
            record_reject(sym, act, policy, "REJECTED", [RECONCILIATION_BUY_REASON])
            continue

        if act == "BUY":
            # Phase 3 D: fail closed on missing / non-positive BUY parameters (before any deferral; nothing reserved)
            bad_params = buy_param_problems(d)
            if bad_params:
                record_reject(
                    sym,
                    act,
                    policy,
                    "REJECTED",
                    [f"BUY_PARAMS_INVALID: BUY 需要正數 {', '.join(bad_params)} (缺少、非數值、零或負數)，拒絕"],
                )
                continue
            # Phase 3 B: no same-direction BUY while an exit incident of the current position epoch is open
            incident_msg = ibkr.exit_incident_buy_refusal(store, sym)
            if incident_msg is not None:
                record_reject(sym, act, policy, "REJECTED", [incident_msg])
                continue

        if policy != "INTRADAY_LMT" and _is_kline_alert_revalidation(event):
            # A KLINE_ALERT revalidation is valid only in RTH on its first scheduled day: never deferred a second
            # time and never sent as an extended-hours order.
            record_reject(
                sym,
                act,
                policy,
                "EXPIRED",
                [f"K 線警示重驗於 {session_name} 處理，不得再次延後或於延長時段送單，視為過期"],
            )
            continue

        if policy == "DEFER_TO_RTH" and trigger_type == KLINE_ALERT_ORIGIN:
            # A KLINE_ALERT may only be deferred to the first trading session after its bar_date. An alert first
            # evaluated later (worker down, research retried, manual redo) is EXPIRED here, never deferred.
            kl_session, kl_reason = kline_alert_valid_session(event, now_utc)
            if kl_reason is None and str(sess["next_rth_date"]) != kl_session.isoformat():
                kl_reason = (
                    f"K 線警示 (K 線日 {(event.get('payload') or {}).get('bar_date')}) 只可於 {kl_session} 送單，"
                    f"下一個開盤日為 {sess['next_rth_date']}，不延後，視為過期"
                )
            if kl_reason is not None:
                record_reject(sym, act, policy, "EXPIRED", [kl_reason])
                continue

        if act == "BUY" and policy == "INTRADAY_LMT" and trigger_type == KLINE_ALERT_ORIGIN:
            # Same bar_date rule for an alert first evaluated during RTH (stale PENDING alert, retried research, manual
            # redo). The scanner only emits bars of a session closed >= 1 h ago (worker.scan_kline_alerts_once ->
            # settings.latest_closed_session), so a legitimate in-RTH alert always carries an EARLIER session's bar and
            # today's NY date must be the first session after it. bar_date == today is never legitimate in RTH.
            kl_session, kl_reason = kline_alert_valid_session(event, now_utc)
            if kl_reason is None and kl_session != now_utc.astimezone(settings.NY).date():
                kl_reason = (
                    f"K 線警示 (K 線日 {(event.get('payload') or {}).get('bar_date')}) 只可於 {kl_session} 送單，"
                    f"現為 {now_utc.astimezone(settings.NY).date()}，視為過期"
                )
            if kl_reason is not None:
                record_reject(sym, act, policy, "EXPIRED", [kl_reason])
                continue

        if act == "BUY":
            # Phase 3 E: no new position in the last new_position_cutoff_minutes of the session; REJECTED, never deferred
            cutoff_msg = ibkr.new_position_cutoff_refusal(cfg, now_utc)
            if cutoff_msg is not None:
                record_reject(sym, act, policy, "REJECTED", [cutoff_msg])
                continue

        if policy == "DEFER_TO_RTH":
            next_open = settings.parse_utc(sess["next_rth_open_utc"])
            sched = next_open + dt.timedelta(seconds=reval_delay_s)
            store.enqueue_revalidation_event(
                parent_event_id=root_event_id,
                parent_research_id=research_id,
                symbols=event.get("symbols") or [sym],
                scheduled_utc=sched,
                original_payload=_revalidation_payload(event),
                now_utc=now_utc,
                replay_mode=is_replay,
            )
            record_reject(
                sym,
                act,
                policy,
                "DEFERRED",
                [f"目前為 {session_name} 且預設不做延長時段交易；已排程於 {sess['next_rth_open_utc']} 後重新驗證"],
            )
            results["deferred"] = True
            continue

        non_verify_tools = {"get_holdings", "set_kline_watch", "cancel_kline_watch", "list_kline_watches"}
        valid_tool_calls = [
            tc
            for tc in (research_run.get("tool_calls") or [])
            if str(tc.get("status") or "").upper() == "OK" and str(tc.get("tool_name") or "") not in non_verify_tools
        ]
        if bool(llm_cfg.get("require_tool_before_trade", False)) and len(valid_tool_calls) == 0:
            record_reject(
                sym,
                act,
                policy,
                "REJECTED",
                ["防幻覺保護：AI 未取得有效研究工具回傳結果 (非 get_holdings/watch 且 status=OK 為 0 次) 即提案買賣，禁止裸猜下單"],
            )
            continue

        if is_replay:
            record_reject(sym, act, policy, "REJECTED", ["歷史回放模式 (is_replay=True) 禁止送單"])
            continue
        if effective_source != authz.SOURCE_LIVE:
            record_reject(
                sym,
                act,
                policy,
                "REJECTED",
                [f"來源模式 source_mode={effective_source!r} 禁止取得下單授權"],
            )
            continue
        if mode != "paper_submit":
            record_reject(sym, act, policy, "REJECTED", [f"execution.mode={mode}，非 paper_submit"])
            continue
        if kill_path.exists():
            record_reject(sym, act, policy, "REJECTED", [f"停止開關已啟動 ({kill_path.name})"])
            continue
        lock_set = _reconciliation_lock_set(store)
        if lock_set and act != "SELL":  # second check: the lock may have been set while this proposal was evaluated
            record_reject(sym, act, policy, "REJECTED", [RECONCILIATION_BUY_REASON])
            continue
        if port != ibkr.PAPER_PORT:
            record_reject(sym, act, policy, "REJECTED", [f"拒絕非 paper port {port}"])
            continue
        if holdings_snapshot.get("source") != "ibkr_paper":
            note = holdings_snapshot.get("connection_note") or holdings_snapshot.get("source")
            record_reject(sym, act, policy, "REJECTED", [f"無 IBKR paper 帳戶連線 ({note})"])
            continue
        if holdings_snapshot.get("readonly_only"):
            record_reject(sym, act, policy, "REJECTED", ["缺少具送單權限的 paper 連線（Gateway 唯讀模式）"])
            continue
        if not expected_acct or not expected_acct.startswith("DU"):
            record_reject(sym, act, policy, "REJECTED", ["未設定合法 DU 開頭 paper 帳號 (DESK_PAPER_ACCOUNT / execution.paper_account)"])
            continue
        exact_acct = holdings_snapshot.get("account_exact")
        if exact_acct and exact_acct != expected_acct:
            record_reject(sym, act, policy, "REJECTED", [f"連線帳號 {holdings_snapshot.get('account')} 與設定帳號 {ibkr.mask(expected_acct)} 不符"])
            continue

        vals = holdings_snapshot.get("values") or {}
        try:
            nlv = _dec(vals["NetLiquidation"])
            avail = _dec(vals["AvailableFunds"])
        except (KeyError, ArithmeticError):
            record_reject(sym, act, policy, "REJECTED", ["帳戶摘要缺少 NetLiquidation 或 AvailableFunds"])
            continue

        if nlv <= 0:
            record_reject(sym, act, policy, "REJECTED", [f"NetLiquidation ({nlv}) <= 0"])
            continue

        try:
            ibkr.check_drawdown(holdings_snapshot, max_drawdown_pct, path=baseline_path)
        except ibkr.BrokerError as exc:
            record_reject(sym, act, policy, "REJECTED", [str(exc)])
            continue

        if act == "BUY" and sym not in universe:
            record_reject(sym, act, policy, "REJECTED", [f"{sym} 不在核准的 ETF 觀察池清單內"])
            continue

        unconverted = practice.refusal(store, holdings_snapshot) if act == "BUY" else None
        if unconverted:
            record_reject(sym, act, policy, "REJECTED", [unconverted])
            continue

        acct_snap = {
            "account": holdings_snapshot.get("account"),
            "NetLiquidation": str(nlv),
            "AvailableFunds": str(avail),
            "taken_utc": holdings_snapshot.get("taken_utc"),
        }

        # Policy-specific quote / timing / order type checks
        quote_snap = None
        quote_id: str | None = None
        cancel_after_utc: dt.datetime | None = None
        target_session_date: str | None = None
        expires_utc: dt.datetime | None = None

        if policy in ("INTRADAY_LMT", "EXTENDED_LMT"):
            # Re-check freshness for deferred RTH revalidations
            if trigger_type == "REVALIDATE_RTH":
                expiry = revalidation_expiry_reason(event, now_utc, pre_post_max_age_h)
                if expiry is not None:
                    record_reject(sym, act, policy, "EXPIRED", [expiry], acct_snap=acct_snap)
                    continue

            decided_at = settings.parse_utc(research_run.get("completed_utc") or research_run["started_utc"])
            prop_age = (now_utc - decided_at).total_seconds()
            if prop_age > proposal_ttl:
                record_reject(
                    sym,
                    act,
                    policy,
                    "EXPIRED",
                    [f"盤中提案已過期 ({prop_age:.0f}s > {proposal_ttl}s)"],
                    acct_snap=acct_snap,
                    code=REJECT_PROPOSAL_EXPIRED,
                    detail=f"proposal expired ({prop_age:.0f}s > {proposal_ttl}s)",
                )
                continue

            q = market_data.get_quote(sym, now_utc, is_replay=is_replay)
            quote_snap = q.to_dict()
            if not q.available or q.is_delayed or q.bid is None or q.ask is None or q.quote_utc is None:
                record_reject(
                    sym,
                    act,
                    policy,
                    "REJECTED",
                    [q.unavailable_reason or "無有效即時報價，禁止送單（不以昨收代替）"],
                    quote_snap=quote_snap,
                    acct_snap=acct_snap,
                    code=REJECT_QUOTE_UNAVAILABLE,
                    detail="no live quote",
                )
                continue
            # Phase 4 item 5: a BUY needs a LIVE-tagged quote (FROZEN / DELAYED / UNKNOWN / untagged refused). BUY only:
            # SELL keeps exactly the checks above.
            q_fresh = getattr(q, "freshness", None)
            if act == "BUY" and not data_freshness.is_live_for_buy(q_fresh):
                fresh_txt = getattr(q_fresh, "value", None) or "UNKNOWN"
                record_reject(
                    sym,
                    act,
                    policy,
                    "REJECTED",
                    [f"QUOTE_NOT_LIVE: BUY 需要 LIVE 即時報價，{getattr(q, 'source', '?')} 報價為 {fresh_txt}，拒絕（不以延遲/凍結報價代替）"],
                    quote_snap=quote_snap,
                    acct_snap=acct_snap,
                    code=REJECT_QUOTE_NOT_LIVE,
                    detail=f"quote not live ({fresh_txt})",
                )
                continue

            q_age = (now_utc - q.quote_utc).total_seconds()
            if q_age > max_quote_age:
                record_reject(
                    sym,
                    act,
                    policy,
                    "REJECTED",
                    [f"報價已過期 ({q_age:.1f}s > {max_quote_age}s)，禁止送單"],
                    quote_snap=quote_snap,
                    acct_snap=acct_snap,
                    code=REJECT_QUOTE_STALE,
                    detail=f"quote stale ({q_age:.1f}s > {max_quote_age}s)",
                )
                continue

            sp_bps = q.spread_bps()
            spread_cap = sell_max_spread_bps if act == "SELL" else max_spread_bps  # fix C; anything else: the BUY cap
            if sp_bps is None or sp_bps > spread_cap:
                sp_txt = sp_bps.quantize(Decimal("0.01")) if sp_bps is not None else "N/A"
                record_reject(
                    sym,
                    act,
                    policy,
                    "REJECTED",
                    [f"買賣價差過大 ({sp_txt} bps > {spread_cap} bps)"],
                    quote_snap=quote_snap,
                    acct_snap=acct_snap,
                    code=REJECT_SPREAD_TOO_WIDE,
                    detail=f"spread {sp_txt} bps > {spread_cap} bps",
                )
                continue

            ref_price = q.ask if act == "BUY" else q.bid
            limit_price = _limit_price(act, q.bid, q.ask, slippage_bps)
            sizing_price = limit_price
            order_type = "LMT"
            tif = "DAY"
            quote_id = f"qt:{sym}:{q.source}:{q.quote_utc.isoformat()}"
            cancel_after_utc = now_utc + dt.timedelta(seconds=cancel_after_s)
            expires_utc = decided_at + dt.timedelta(seconds=proposal_ttl)

        else:  # NEXT_SESSION_MOO (SELL only)
            if act == "BUY":
                record_reject(sym, act, policy, "REJECTED", ["禁止無價格上限買進 MKT/OPG (MOO)"], acct_snap=acct_snap)
                continue
            decided_at = settings.parse_utc(research_run.get("completed_utc") or research_run["started_utc"])
            if (now_utc - decided_at).total_seconds() > moo_ttl_h * 3600:
                record_reject(sym, act, policy, "EXPIRED", [f"OPG 提案超過有效期 {moo_ttl_h}h"], acct_snap=acct_snap)
                continue
            target_session_date = sess["next_moo_session_date"]
            cutoff_dt = calendar.moo_cutoff_utc(dt.date.fromisoformat(target_session_date), moo_cutoff_min)
            if now_utc > cutoff_dt:
                record_reject(sym, act, policy, "EXPIRED", [f"已逾 {target_session_date} OPG 截止時間 {cutoff_dt.isoformat()}"], acct_snap=acct_snap)
                continue

            bars = market_data.get_daily_bars(sym, as_of_date=now_utc.astimezone(settings.NY).date())
            if not bars or bars[-1].c <= 0:
                record_reject(sym, act, policy, "REJECTED", [f"{sym} 缺少日線收盤價，無法計算 OPG 股數"], acct_snap=acct_snap)
                continue
            ref_price = bars[-1].c
            limit_price = None
            sizing_price = ref_price
            order_type = "MKT"
            tif = "OPG"
            expires_utc = cutoff_dt

        ttl_seconds = (expires_utc - now_utc).total_seconds() if expires_utc is not None else 0.0
        if ttl_seconds <= 0:
            record_reject(sym, act, policy, "EXPIRED", ["授權有效期間已屆滿"], quote_snap=quote_snap, acct_snap=acct_snap)
            continue

        # Phase 3 C: the symbol's epoch token at issue, for BUY and SELL (the submit gate compares it again)
        pos_epoch: str | None
        try:
            pos_epoch = str(store.current_epoch_token(sym) or "") or None
        except Exception:
            pos_epoch = None
        if pos_epoch is None:
            if act == "BUY":
                record_reject(sym, act, policy, "REJECTED", ["持倉期 (position epoch) 無法讀取，買單拒絕 (fail closed)"], quote_snap, acct_snap)
                continue
            pos_epoch = legacy_position_epoch(store, sym, holdings_snapshot, now_utc)

        held_qty = Decimal("0")
        for p in holdings_snapshot.get("positions") or []:
            if p.get("symbol") == sym and p.get("sec_type", "STK") == "STK":
                held_qty = _dec(p.get("quantity") or 0)
                break
        lock_note: list[str] = []
        if lock_set and act == "SELL":
            # informational only: the cap is the broker position less other active SELLs, as without the lock
            # (exits are never blocked by the lock; the desk-implied position is not part of the cap)
            lock_note = [f"RECONCILIATION_REQUIRED: SELL capped at broker position {held_qty} less other active sells"]

        buy_caps_hook = None  # a SELL never has one (the store call below is then exactly main's)
        if act == "BUY":
            # Phase 4 wave 2: BUY caps inputs, built BEFORE the reservation transaction; any problem refuses THIS BUY only
            try:
                built = buy_caps_wiring.build_hook(
                    cfg=cfg, holdings_snapshot=holdings_snapshot, market_data=market_data, decision=d, symbol=sym, now_utc=now_utc
                )
            except Exception as exc:
                built = [f"BUY_CAPS_ERROR: {type(exc).__name__} while building the BUY caps inputs"]
            if not isinstance(built, buy_caps_wiring.BuyCapsHook):
                reasons = [str(x) for x in built] if isinstance(built, list) and built else ["BUY_CAPS_ERROR: no BUY caps inputs"]
                record_reject(sym, act, policy, "REJECTED", reasons, quote_snap, acct_snap)
                continue
            buy_caps_hook = built

        intent_key = f"{root_event_id}:{sym}:{act}"
        order_ref = f"desk:{research_id}:{sym}:{act}"
        risk_row = {
            "risk_id": store_mod.new_id("risk"),
            "research_id": research_id,
            "event_id": event_id,
            "intent_key": intent_key,
            "symbol": sym,
            "action": act,
            "execution_policy": policy,
            "checked_utc": now_utc,
            "reasons": lock_note,
            "ref_price": str(ref_price),
            "limit_price": str(limit_price) if limit_price is not None else None,
            "quote_snapshot": quote_snap,
            "account_snapshot": acct_snap,
            "expires_utc": expires_utc,
        }

        run_record = None
        if act == "BUY":
            try:
                run_record = store.get_desk_run()
            except Exception:  # noqa: BLE001 - refuses this BUY when a limit is set; a SELL in the same run must go on
                run_record = "<unreadable>"

        def _buy_cost_check(final_qty: int, price: Decimal, _run=run_record) -> str | None:
            return practice.cost_refusal(_run, cfg, final_qty, price)

        def _issue_auth(
            final_qty: int,
            _reserved_notional: Decimal,
            risk_res: dict,
            *,
            _order_ref=order_ref,
            _intent_key=intent_key,
            _sym=sym,
            _act=act,
            _order_type=order_type,
            _tif=tif,
            _limit_price=limit_price,
            _pos_epoch=pos_epoch,
            _quote_id=quote_id,
            _ttl_seconds=ttl_seconds,
        ) -> authz.AuthorizedTradeIntent:
            return authz.issue(
                order_ref=_order_ref,
                intent_key=_intent_key,
                symbol=_sym,
                action=_act,
                quantity=final_qty,
                order_type=_order_type,
                tif=_tif,
                limit_price=_limit_price,
                source_mode=effective_source,
                config_hash=cfg_hash,
                position_epoch=_pos_epoch,
                snapshot_id=snapshot_id,
                quote_id=_quote_id,
                risk_check_id=str(risk_res["risk_id"]),
                now_utc=now_utc,
                ttl_seconds=_ttl_seconds,
            )

        res = store.reserve_and_create_order(
            risk_row=risk_row,
            intent_key=intent_key,
            order_ref=order_ref,
            account_masked=str(holdings_snapshot.get("account") or ibkr.mask(expected_acct)),
            port=port,
            symbol=sym,
            action=act,
            order_type=order_type,
            tif=tif,
            sizing_price=sizing_price,
            decision_ref_price=ref_price,
            limit_price=limit_price,
            nlv=nlv,
            available_funds=avail,
            held_qty=held_qty,
            broker_open_orders=holdings_snapshot.get("open_orders") or [],
            requested_size_pct=_dec(d.get("size_pct") or 0),
            proposed_qty=int(d["proposed_qty"]) if d.get("proposed_qty") else None,
            max_symbol_pct=max_symbol_pct,
            max_total_buy_pct=max_total_pct,
            now_utc=now_utc,
            cancel_after_utc=cancel_after_utc,
            target_session_date=target_session_date,
            is_replay=is_replay,
            source_mode=effective_source,
            issue_auth_fn=_issue_auth,
            # BUY only: a SELL call is main's
            **({"buy_caps_hook": buy_caps_hook, "buy_cost_check": _buy_cost_check} if buy_caps_hook is not None else {}),
        )
        results["risk_checks"].append(res["risk"])
        if res["approved"] and res["order"] is not None:
            results["orders"].append(res["order"])
            if res.get("intent") is not None:
                results["intents"].append(res["intent"])
                results["intents_by_ref"][res["order"]["order_ref"]] = res["intent"]

    return results
