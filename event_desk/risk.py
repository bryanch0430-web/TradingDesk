"""Independent risk control and execution policy engine.

Strictly separated from AI agent / LLM modules. Evaluates every AI proposal against:
- replay / execution mode / configured DU paper account / read-only Gateway check
- kill switch (`STOP_ORDERS`) and 30% drawdown stop (`paper_baseline.json`)
- market session rules:
  * Intraday RTH news -> fresh, tight-spread live quote -> marketable LMT/DAY (never MOO, never yesterday's close)
  * Pre/after-hours/closed news -> deferred to RTH re-validation (unless extended_hours_enabled)
  * Post-close K-line alert -> next valid XNYS trading day MKT/OPG before cutoff & TTL
- atomic reservation of buying power (AvailableFunds, total cap 100%, per-symbol cap 25% of NLV) and sellable shares
"""

from __future__ import annotations

import datetime as dt
from decimal import ROUND_DOWN, ROUND_UP, Decimal
from pathlib import Path

from event_desk import calendar, ibkr, llm, release_guard, settings
from event_desk import store as store_mod
from event_desk.market_data import MarketDataService

TICK = Decimal("0.01")

# Defaults of the [intraday] keys the INTRADAY_LMT policy reads (also used by the worker's §5.13 backfill close).
INTRADAY_MAX_SPREAD_BPS = 50
INTRADAY_MAX_QUOTE_AGE_S = 15
INTRADAY_LIMIT_SLIPPAGE_BPS = 25
INTRADAY_CANCEL_AFTER_S = 90


def _dec(val) -> Decimal:
    return Decimal(str(val))


def _limit_price(action: str, bid: Decimal, ask: Decimal, slippage_bps: int) -> Decimal:
    factor = Decimal(slippage_bps) / Decimal(10000)
    if action == "BUY":
        return (ask * (Decimal(1) + factor)).quantize(TICK, rounding=ROUND_UP)
    return max(TICK, (bid * (Decimal(1) - factor)).quantize(TICK, rounding=ROUND_DOWN))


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

    results = {"risk_checks": [], "orders": [], "deferred": False}

    def record_reject(sym: str, act: str, policy: str, status: str, reasons: list[str], quote_snap=None, acct_snap=None) -> None:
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

        if trigger_type in ("NEWS", "REVALIDATE_RTH", "MTF_SETUP", "KLINE_WATCH"):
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
            policy = "NEXT_SESSION_MOO"

        if policy == "DEFER_TO_RTH":
            next_open = settings.parse_utc(sess["next_rth_open_utc"])
            sched = next_open + dt.timedelta(seconds=reval_delay_s)
            store.enqueue_revalidation_event(
                parent_event_id=root_event_id,
                parent_research_id=research_id,
                symbols=event.get("symbols") or [sym],
                scheduled_utc=sched,
                original_payload=event.get("payload") or {},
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
        if mode != "paper_submit":
            record_reject(sym, act, policy, "REJECTED", [f"execution.mode={mode}，非 paper_submit"])
            continue
        if kill_path.exists():
            record_reject(sym, act, policy, "REJECTED", [f"停止開關已啟動 ({kill_path.name})"])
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

        acct_snap = {
            "account": holdings_snapshot.get("account"),
            "NetLiquidation": str(nlv),
            "AvailableFunds": str(avail),
            "taken_utc": holdings_snapshot.get("taken_utc"),
        }

        # Policy-specific quote / timing / order type checks
        quote_snap = None
        cancel_after_utc: dt.datetime | None = None
        target_session_date: str | None = None
        expires_utc: dt.datetime | None = None

        if policy in ("INTRADAY_LMT", "EXTENDED_LMT"):
            # Re-check news freshness for revalidated pre/after-hours news
            if trigger_type == "REVALIDATE_RTH":
                pub_raw = event.get("published_utc") or event.get("received_utc")
                if pub_raw:
                    age_h = (now_utc - settings.parse_utc(pub_raw)).total_seconds() / 3600.0
                    if age_h > pre_post_max_age_h:
                        msg = f"新聞距開盤已逾 {age_h:.1f} 小時 (上限 {pre_post_max_age_h}h)"
                        record_reject(sym, act, policy, "EXPIRED", [msg], acct_snap=acct_snap)
                        continue

            decided_at = settings.parse_utc(research_run.get("completed_utc") or research_run["started_utc"])
            prop_age = (now_utc - decided_at).total_seconds()
            if prop_age > proposal_ttl:
                record_reject(sym, act, policy, "EXPIRED", [f"盤中提案已過期 ({prop_age:.0f}s > {proposal_ttl}s)"], acct_snap=acct_snap)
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
                )
                continue

            sp_bps = q.spread_bps()
            if sp_bps is None or sp_bps > max_spread_bps:
                record_reject(
                    sym,
                    act,
                    policy,
                    "REJECTED",
                    [f"買賣價差過大 ({sp_bps.quantize(Decimal('0.01')) if sp_bps is not None else 'N/A'} bps > {max_spread_bps} bps)"],
                    quote_snap=quote_snap,
                    acct_snap=acct_snap,
                )
                continue

            ref_price = q.ask if act == "BUY" else q.bid
            limit_price = _limit_price(act, q.bid, q.ask, slippage_bps)
            sizing_price = limit_price
            order_type = "LMT"
            tif = "DAY"
            cancel_after_utc = now_utc + dt.timedelta(seconds=cancel_after_s)
            expires_utc = decided_at + dt.timedelta(seconds=proposal_ttl)

        else:  # NEXT_SESSION_MOO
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

        held_qty = Decimal("0")
        for p in holdings_snapshot.get("positions") or []:
            if p.get("symbol") == sym and p.get("sec_type", "STK") == "STK":
                held_qty = _dec(p.get("quantity") or 0)
                break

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
            "reasons": [],
            "ref_price": str(ref_price),
            "limit_price": str(limit_price) if limit_price is not None else None,
            "quote_snapshot": quote_snap,
            "account_snapshot": acct_snap,
            "expires_utc": expires_utc,
        }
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
        )
        results["risk_checks"].append(res["risk"])
        if res["approved"] and res["order"] is not None:
            results["orders"].append(res["order"])

    return results
