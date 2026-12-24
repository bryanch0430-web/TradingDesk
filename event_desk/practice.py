"""Practice account: the desk trades as if the paper account held a small amount (HK$10,000), user decision 2026-12-22.

IBKR's paper account is not reset. The desk's database holds one DESK_RUN record (written by `python -m event_desk
new-run`, which also starts that database empty). While it carries a practice account, every holdings snapshot is converted
as it is saved, so sizing, caps, the drawdown stop, the AI and the screen all see the practice figures:

    cash = start + sells - buys - fees                (the desk's own recorded fills)
    NLV  = cash + the broker's value of the positions (corrected to the quantities the recorded fills imply)

The start is fixed in USD at the FX rate of the start, so a later HKD move is not a profit. Interest on the broker's idle
cash is left out. A fee the broker has not reported is estimated, never zero. The broker's own figures stay under
snapshot["practice"]["broker_values"].

BUY sizes are the AI's size_pct x size_multiplier, capped at the per-fund limit: at 3% (USD 38) most funds cost more than
the whole position. Every existing cap still applies after that. SELLs are not changed.

There is no switch in desk.toml: a database either is a practice run or is not, so a setting cannot disagree with its fills.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from decimal import Decimal

from . import commission, ledger

RUN_KEY = "DESK_RUN"
MAX_SIZE_MULTIPLIER = Decimal(10)
UNCONVERTED_REASON = "練習帳戶：帳戶快照未換算成練習資金，拒絕買進 (PRACTICE_SNAPSHOT_UNCONVERTED)"
_CENT = Decimal("0.01")
COST_SIZES = (1, 2, 3, 5)  # size_pct values the AI is shown the commission for
REVIEW_SIZES = (1, 2, 5, 10, 15, 25)  # real size_pct, multiplier included
_ZERO = Decimal(0)
MAX_FEE_PCT = Decimal(1)  # IBKR's fixed plan caps an order's fee at 1% of its value (the desk paid 0.90 on 89.74)


def _positive(name: str, value, most: Decimal | None = None) -> Decimal:
    out = commission.to_decimal(value)
    if out is None or out <= 0 or (most is not None and out > most):
        raise ValueError(f"{name} must be a number > 0{f' and <= {most}' if most is not None else ''}, got {value!r}")
    return out


def new_run(
    *,
    started_utc: dt.datetime,
    archived_db: str,
    prior_order_refs: list[str],
    start_hkd=None,
    fx_hkd_per_usd=None,
    size_multiplier=Decimal(1),
    fee_per_share=Decimal("0.005"),
    fee_per_order_min=Decimal(1),
) -> dict:
    """The DESK_RUN record. start_hkd None = a clean database without a practice account."""
    if started_utc.tzinfo is None:
        raise ValueError("started_utc must be timezone-aware")
    run: dict = {
        "started_utc": started_utc.astimezone(dt.timezone.utc).isoformat(timespec="seconds"),
        "archived_db": str(archived_db),
        "prior_order_refs": sorted({str(r) for r in prior_order_refs}),
        "practice": None,
    }
    if start_hkd is not None:
        hkd, fx = _positive("start_hkd", start_hkd), _positive("fx_hkd_per_usd", fx_hkd_per_usd)
        model = commission.EstimateModel.from_config(fee_per_share, fee_per_order_min)
        run["practice"] = {
            "start_hkd": str(hkd),
            "start_usd": str((hkd / fx).quantize(_CENT)),
            "fx_hkd_per_usd": str(fx),
            "size_multiplier": str(_positive("size_multiplier", size_multiplier, MAX_SIZE_MULTIPLIER)),
            "fee_per_share": str(model.per_share),
            "fee_per_order_min": str(model.per_order_min),
        }
    return run


def account_of(run) -> dict | None:
    """The practice account of a DESK_RUN record, or None. Raises ValueError on a record that cannot be read."""
    if run is None:
        return None
    if not isinstance(run, Mapping) or "practice" not in run:
        raise ValueError("DESK_RUN record is unreadable")
    acct = run["practice"]
    if acct is None:
        return None
    try:
        for key in ("start_hkd", "start_usd", "fx_hkd_per_usd"):
            _positive(key, acct[key])
        _positive("size_multiplier", acct["size_multiplier"], MAX_SIZE_MULTIPLIER)
        commission.EstimateModel.from_config(acct["fee_per_share"], acct["fee_per_order_min"])
    except (KeyError, TypeError) as exc:
        raise ValueError(f"DESK_RUN practice account is unreadable: {exc!r}") from exc
    return dict(acct)


def _position_value(fills: list[dict], values: Mapping, positions: list[dict]) -> Decimal:
    """Value of the shares the recorded fills imply. The broker's gross value is used for what both sides hold; a
    difference (a fill one side has not shown yet, or shares the desk never bought) is taken out at the last price known."""
    price: dict[str, Decimal] = {}
    held: dict[str, Decimal] = {}
    for f in fills:
        sym = str(f["symbol"]).upper()
        held[sym] = held.get(sym, _ZERO) + (f["filled_qty"] if f["action"] == "BUY" else -f["filled_qty"])
        price[sym] = Decimal(str(f["fill_price"]))
    at_broker: dict[str, Decimal] = {}
    for p in positions:
        sym = str(p.get("symbol") or "").upper()
        at_broker[sym] = at_broker.get(sym, _ZERO) + (commission.to_decimal(p.get("quantity")) or _ZERO)
        price.setdefault(sym, commission.to_decimal(p.get("avg_cost")) or _ZERO)
    gross = commission.to_decimal(values.get("GrossPositionValue"))
    if gross is None:
        gross, at_broker = _ZERO, {}
    return gross + sum(((held.get(s, _ZERO) - at_broker.get(s, _ZERO)) * price[s] for s in {*held, *at_broker}), _ZERO)


def figures(acct: Mapping, raw_fills: list[dict], values: Mapping, positions: list[dict]) -> dict:
    """Practice cash, position value, NLV and fees in USD (Decimal, cents)."""
    fills, _excluded = ledger.latest_revisions(raw_fills)
    fills.sort(key=lambda f: (str(f.get("fill_utc") or ""), int(f.get("rowid") or 0)))
    model = commission.EstimateModel.from_config(acct["fee_per_share"], acct["fee_per_order_min"])
    fees = commission.pnl_figures(None, fills, model)
    fee_total = fees["reported_commission"] + (fees["estimated_commission"] or _ZERO)
    traded = sum((Decimal(str(f["fill_price"])) * f["filled_qty"] * (1 if f["action"] == "SELL" else -1) for f in fills), _ZERO)
    cash = Decimal(acct["start_usd"]) + traded - fee_total
    held_value = _position_value(fills, values, positions)
    return {
        "cash": cash.quantize(_CENT),
        "position_value": held_value.quantize(_CENT),
        "nlv": (cash + held_value).quantize(_CENT),
        "fees": fee_total.quantize(_CENT),
        "fees_estimated": fees["unavailable_fill_count"] > 0,
    }


def apply(store, snap: dict) -> None:
    """Convert a snapshot in place (the caller keeps using the same dict). No practice run: nothing changes. An
    unreadable run record removes the values, so nothing can be sized on the broker's big account."""
    broker = (snap.get("practice") or {}).get("broker_values") or snap.get("values") or {}
    if snap.get("source") != "ibkr_paper" or "NetLiquidation" not in broker:
        return
    try:
        acct = account_of(store.get_desk_run())
    except ValueError as exc:
        snap["values"] = {}
        snap["connection_note"] = f"練習帳戶紀錄無法讀取，已停用帳戶數值 ({exc})"
        return
    if acct is None:
        return
    fig = figures(acct, store.list_fills_raw(), broker, snap.get("positions") or [])
    broker_avail = commission.to_decimal(broker.get("AvailableFunds")) or _ZERO
    spendable = max(_ZERO, min(fig["cash"], broker_avail))
    values = {
        "NetLiquidation": fig["nlv"],
        "TotalCashValue": fig["cash"],
        "AvailableFunds": spendable,
        "BuyingPower": spendable,
        "GrossPositionValue": fig["position_value"],
    }
    fx = Decimal(acct["fx_hkd_per_usd"])
    snap["values"] = values
    snap["currency_info"] = {
        "base_currency": "HKD",
        "fx_base_per_usd": str(fx),
        "native_values": {k: str((v * fx).quantize(_CENT)) for k, v in values.items()},
    }
    snap["practice"] = {
        "broker_values": dict(broker),
        "fees_usd": str(fig["fees"]),
        "fees_estimated": fig["fees_estimated"],
    }


def refusal(store, snap: Mapping) -> str | None:
    """Why a BUY may not use this snapshot (a practice run whose snapshot was not converted), else None."""
    try:
        acct = account_of(store.get_desk_run())
    except ValueError:
        return UNCONVERTED_REASON
    return UNCONVERTED_REASON if acct is not None and not snap.get("practice") else None


def scale_buys(clean: dict, run, max_pct: int) -> dict:
    """The validated AI answer with each BUY's size_pct x size_multiplier, at most max_pct; the AI's own number is kept as
    ai_size_pct. Returns `clean` itself when there is no practice account, or its record is damaged (refusal() then
    refuses the BUY, and an exit review must still finish)."""
    try:
        acct = account_of(run)
    except ValueError:
        return clean
    if acct is None:
        return clean
    out = []
    for d in clean.get("decisions") or []:
        size = commission.to_decimal(d.get("size_pct"))
        if d.get("action") == "BUY" and size is not None and size > 0:
            d = {**d, "ai_size_pct": d["size_pct"], "size_pct": float(min(Decimal(max_pct), size * Decimal(acct["size_multiplier"])))}
        out.append(d)
    return {**clean, "decisions": out}


def _fee_model(acct: Mapping | None, cfg: Mapping) -> commission.EstimateModel:
    fee = acct or {
        "fee_per_share": cfg["profitability"]["commission_estimate_per_share"],
        "fee_per_order_min": cfg["profitability"]["commission_estimate_per_order_min"],
    }
    return commission.EstimateModel.from_config(fee["fee_per_share"], fee["fee_per_order_min"])


def _round_trip_pct(model: commission.EstimateModel, position: Decimal) -> str:
    """The least commission of buying and later selling, as a % of the position. For what the AIs are shown only:
    cost_refusal and the P&L estimates leave the 1% cap out, which overstates the fee of an order below USD 100."""
    return str((2 * min(model.per_order_min / position * 100, MAX_FEE_PCT)).quantize(_CENT))


def max_cost_pct(cfg: Mapping) -> Decimal | None:
    """[trigger_policy] max_round_trip_commission_pct, or None when it is not set (no limit). Raises ValueError when it is
    set to something unusable."""
    raw = (cfg.get("trigger_policy") or {}).get("max_round_trip_commission_pct")
    return None if raw is None else _positive("max_round_trip_commission_pct", raw)


def cost_refusal(run, cfg: Mapping, qty: int, price: Decimal) -> str | None:
    """Why a BUY of qty shares is too small for its commission (buy + later sell), else None. BUY only. An unreadable limit
    or fee refuses the BUY."""
    try:
        limit = max_cost_pct(cfg)
        if limit is None:
            return None
        model = _fee_model(account_of(run), cfg)
        pct = 2 * max(model.per_order_min, model.per_share * qty) / (_positive("price", price) * qty) * 100
    except Exception as exc:  # noqa: BLE001 - runs inside the reservation of a run that may also hold a SELL: never raise
        return f"BUY_COST_UNKNOWN: 無法計算來回手續費，拒絕買進 ({type(exc).__name__})"
    if pct <= limit:
        return None
    return f"BUY_COST_TOO_HIGH: 來回手續費約為部位的 {pct.quantize(_CENT)}%，上限 {limit}% ({qty} 股)"


def trading_costs(nlv, run, cfg: Mapping, max_pct: int) -> dict | None:
    """What buying and later selling costs in commission, as a % of the money in the position, for the size_pct the AI
    answers (the multiplier of a practice account is already in it). "At least": a cheap fund with many shares pays per
    share, and whole shares make the position a little smaller. None when it cannot be worked out, never zero."""
    try:
        acct = account_of(run)
        model = _fee_model(acct, cfg)
        limit = max_cost_pct(cfg)
        base = _positive("nlv", nlv)
    except (KeyError, TypeError, ValueError):
        return None
    multiplier = Decimal(acct["size_multiplier"]) if acct else Decimal(1)
    pct = {}
    for size in COST_SIZES:
        position = base * min(Decimal(max_pct), size * multiplier) / 100
        pct[f"size_pct={size}"] = _round_trip_pct(model, position)  # a bare "1" was read as 1 day
    return {
        "round_trip_commission_pct": pct,
        "commission_usd_per_order_at_least": str(model.per_order_min.quantize(_CENT)),
        "commission_usd_per_share": str(model.per_share),
        "not_included": "spread and slippage",
        **({"buy_refused_above_pct": str(limit)} if limit is not None else {}),
    }


def review_sizing(nlv, run, cfg: Mapping) -> dict | None:
    """What the risk reviewer needs to judge a BUY's real size: the owner's multiplier (practice account only) and the
    round-trip commission at each real size. None when it cannot be worked out: the review then runs without it."""
    try:
        acct = account_of(run)
        model = _fee_model(acct, cfg)
        base = _positive("nlv", nlv)
        pct = {str(s): _round_trip_pct(model, base * s / 100) for s in REVIEW_SIZES}
    except Exception:  # noqa: BLE001 - runs in every AI run, also one that holds a SELL: never raise
        return None
    return {
        **({"owner_size_multiplier": acct["size_multiplier"]} if acct else {}),
        "round_trip_commission_pct_by_size_pct": pct,
    }


def as_the_ai_sized(decisions: list) -> list:
    """Stored decisions as the AI is shown them: its own size_pct, not the multiplied one, so it does not copy a
    multiplied size that would then be multiplied again."""
    out = []
    for d in decisions:
        if isinstance(d, Mapping) and "ai_size_pct" in d:
            d = {**d, "size_pct": d["ai_size_pct"]}
            del d["ai_size_pct"]
            if isinstance(d.get("risk_review"), Mapping):
                d["risk_review"] = {k: v for k, v in d["risk_review"].items() if k not in ("original_size_pct", "size_pct")}
        out.append(d)
    return out


def is_archived_execution(run, order_ref: str, executed_utc: dt.datetime | None) -> bool:
    """True for a trade of the archived run made before this run started. An archived order that fills later is not one:
    it changes the account now, so it must still lock the desk. An unknown time counts as later."""
    if not isinstance(run, Mapping) or executed_utc is None or executed_utc.tzinfo is None:
        return False
    if order_ref not in (run.get("prior_order_refs") or []):
        return False
    return executed_utc < dt.datetime.fromisoformat(run["started_utc"])


def overview(store, snap: Mapping) -> dict | None:
    """The practice account for the screen, or None."""
    try:
        run = store.get_desk_run()
        acct = account_of(run)
    except ValueError:
        return None
    info = snap.get("practice")
    if acct is None or not info:
        return None
    fx, nlv = Decimal(acct["fx_hkd_per_usd"]), Decimal(str(snap["values"]["NetLiquidation"]))
    pnl = nlv - Decimal(acct["start_usd"])
    return {
        "started_utc": run["started_utc"],
        "start_hkd": acct["start_hkd"],
        "size_multiplier": acct["size_multiplier"],
        "nlv_hkd": str((nlv * fx).quantize(_CENT)),
        "pnl_hkd": str((pnl * fx).quantize(_CENT)),
        "pnl_pct": str((pnl / Decimal(acct["start_usd"]) * 100).quantize(_CENT)),
        "fees_usd": info["fees_usd"],
        "fees_hkd": str((Decimal(info["fees_usd"]) * fx).quantize(_CENT)),
        "fees_estimated": bool(info.get("fees_estimated")),
        "broker_nlv_usd": str(info["broker_values"].get("NetLiquidation")),
    }
