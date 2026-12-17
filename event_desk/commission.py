"""Commission classification, the commission estimate model and the three P&L figures (Phase 2).

Pure functions over plain values and rows: no database, no broker, no release_guard, no config reads (the caller
passes the [profitability] estimate values in). Money is Decimal.

ib_async creates every Fill with a blank CommissionReport (execId "", currency "", commission 0.0) and fills it in
only when the broker's report arrives. So a commission of 0.0 is a real zero only when the report carries an execId
and a currency; a blank report is UNKNOWN (UNAVAILABLE), never zero.

commission_status of a fill: REPORTED (the broker's value) or UNAVAILABLE (no usable broker value).
ESTIMATED is a property of a computed figure only; it is never stored on a fill.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation

REPORTED = "REPORTED"
UNAVAILABLE = "UNAVAILABLE"
ESTIMATED = "ESTIMATED"

FILL_STATUSES = (REPORTED, UNAVAILABLE)

# A single fill's commission above this is not believed (TWS UNSET_DOUBLE is 1.79e308). Callers may pass their own.
DEFAULT_MAX_COMMISSION = Decimal("10000")
DEFAULT_CURRENCY = "USD"

_ZERO = Decimal(0)


def to_decimal(value) -> Decimal | None:
    """A finite Decimal from a number or string, else None (None, blank, NaN, inf, garbage). Floats go through str."""
    if value is None or isinstance(value, bool):
        return None
    try:
        out = Decimal(value.strip()) if isinstance(value, str) else Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return out if out.is_finite() else None


def _valid_amount(value, max_commission: Decimal) -> Decimal | None:
    amount = to_decimal(value)
    if amount is None or amount < 0 or amount > max_commission:
        return None
    return amount


def classify_report(
    report_exec_id,
    commission,
    currency,
    *,
    fill_exec_id=None,
    expected_currency: str = DEFAULT_CURRENCY,
    max_commission: Decimal = DEFAULT_MAX_COMMISSION,
) -> tuple[str, Decimal | None]:
    """(status, amount) from the raw ib_async CommissionReport fields of one fill.

    REPORTED only when the report's execId is non-blank (and equals fill_exec_id when that is given), the currency is
    non-blank and equal to expected_currency, and the commission is finite, >= 0 and <= max_commission. Everything
    else, including the default blank report with commission 0.0, is (UNAVAILABLE, None)."""
    rid = "" if report_exec_id is None else str(report_exec_id).strip()
    if not rid:
        return UNAVAILABLE, None
    if fill_exec_id is not None and rid != str(fill_exec_id).strip():
        return UNAVAILABLE, None
    cur = "" if currency is None else str(currency).strip().upper()
    if not cur or cur != expected_currency.upper():
        return UNAVAILABLE, None
    amount = _valid_amount(commission, max_commission)
    if amount is None:
        return UNAVAILABLE, None
    return REPORTED, amount


def classify_stored(row: dict, *, max_commission: Decimal = DEFAULT_MAX_COMMISSION) -> tuple[str, Decimal | None]:
    """(status, amount) of a stored order_fills row.

    With a commission_status column: REPORTED with a valid amount stays REPORTED (a real 0 included); anything else
    (UNAVAILABLE, ESTIMATED, unknown text, REPORTED with a bad amount) is UNAVAILABLE.
    Without it (rows from before schema v2): the migration rule, REPORTED only for a valid non-zero amount."""
    status = row.get("commission_status")
    if status is not None and str(status).strip() != "":
        if str(status).strip().upper() != REPORTED:
            return UNAVAILABLE, None
        amount = _valid_amount(row.get("commission"), max_commission)
        return (REPORTED, amount) if amount is not None else (UNAVAILABLE, None)
    amount = _valid_amount(row.get("commission"), max_commission)
    if amount is None or amount == 0:
        return UNAVAILABLE, None
    return REPORTED, amount


@dataclass(frozen=True)
class EstimateModel:
    """ASSUMPTION, not a broker figure: per_share * shares with a per-order minimum (values from [profitability])."""

    per_share: Decimal
    per_order_min: Decimal

    def __post_init__(self) -> None:
        for name in ("per_share", "per_order_min"):
            val = getattr(self, name)
            if not isinstance(val, Decimal) or not val.is_finite() or val < 0:
                raise ValueError(f"EstimateModel.{name} must be a finite Decimal >= 0, got {val!r}")

    @classmethod
    def from_config(cls, per_share, per_order_min) -> EstimateModel:
        ps, mn = to_decimal(per_share), to_decimal(per_order_min)
        if ps is None or mn is None:
            raise ValueError("commission estimate config values must be numbers")
        return cls(ps, mn)

    def label(self) -> dict:
        return {
            "kind": "per_share_with_order_minimum",
            "per_share": str(self.per_share),
            "per_order_min": str(self.per_order_min),
            "assumption": True,
            # the per-order minimum is charged once per order across a ledger; an order whose fills fall in several
            # trades shares its estimate pro rata by unreported quantity (cents, remainder on its last fill), so the
            # ledger total equals the sum of the per-trade figures exactly
            "allocation": "per_order_once_pro_rata_by_quantity",
        }


def estimate_for_order(unavailable_qty: Decimal, reported_sum: Decimal, model: EstimateModel) -> Decimal:
    """Estimate for the UNAVAILABLE fills of one order: max(unavailable_qty * per_share, per_order_min - reported_sum),
    never below 0, and 0 when no quantity is unavailable. The order's total (reported + estimate) is therefore at least
    the minimum, and the minimum is never charged twice for one order."""
    if unavailable_qty <= 0:
        return _ZERO
    return max(unavailable_qty * model.per_share, model.per_order_min - reported_sum, _ZERO)


_CENT = Decimal("0.01")


def _fill_status(fill: dict, max_commission: Decimal) -> tuple[str, Decimal | None]:
    if "_commission_status" in fill:
        return fill["_commission_status"], fill.get("_commission_amount")
    return classify_stored(fill, max_commission=max_commission)


def allocate_order_estimates(
    fills: list[dict], model: EstimateModel | None, *, max_commission: Decimal = DEFAULT_MAX_COMMISSION
) -> list[Decimal | None]:
    """Per-fill share of its order's commission ESTIMATE, computed once per order over ALL the given fills (a whole
    ledger), so the per-order minimum is charged once per order even when the order's fills fall in several trades.
    Parallel to `fills`: None for a REPORTED fill (or with no model). An order's estimate is split over its
    UNAVAILABLE fills pro rata by quantity, rounded to cents, with the remainder on its last fill: the shares of one
    order add up to exactly estimate_for_order(...). Display only; still an assumption (ESTIMATED)."""
    out: list[Decimal | None] = [None] * len(fills)
    if model is None:
        return out
    per_order: dict[str, list] = {}  # key -> [unavailable qty, reported sum, [(index, qty)]]
    for i, fill in enumerate(fills):
        status, amount = _fill_status(fill, max_commission)
        slot = per_order.setdefault(str(fill.get("order_ref") or fill.get("fill_id")), [_ZERO, _ZERO, []])
        if status == REPORTED and amount is not None:
            slot[1] += amount
        else:
            q = fill_qty(fill)
            slot[0] += q
            slot[2].append((i, q))
    for unavailable, reported, members in per_order.values():
        if not members:
            continue
        est = estimate_for_order(unavailable, reported, model)
        given = _ZERO
        for n, (i, q) in enumerate(members):
            if n == len(members) - 1:
                share = est - given
            elif unavailable > 0:
                share = (est * q / unavailable).quantize(_CENT, rounding=ROUND_HALF_EVEN)
            else:
                share = _ZERO
            out[i] = share
            given += share
    return out


def fill_qty(fill: dict) -> Decimal:
    q = to_decimal(fill.get("filled_qty"))
    return q if q is not None else _ZERO


def pnl_figures(
    gross: Decimal | None,
    fills: list[dict],
    model: EstimateModel | None,
    *,
    max_commission: Decimal = DEFAULT_MAX_COMMISSION,
) -> dict:
    """The three P&L figures for one set of fills (one trade, or one total).

    Each fill's commission comes from classify_stored, or from a precomputed `_commission_status` /
    `_commission_amount` pair (a fill whose quantity was shrunk keeps its classification; see ledger.py).
    gross_trading_pnl: prices only (None when the trade has no defined P&L, e.g. a sell exceeding the position).
    observed_net_trading_pnl: gross - REPORTED commissions; None when any fill is UNAVAILABLE.
    estimated_net_trading_pnl: gross - (REPORTED + estimate for UNAVAILABLE fills, grouped by order_ref);
    None without a model when any fill is UNAVAILABLE. A fill carrying `_estimate_share` (allocate_order_estimates,
    done once over a whole ledger) uses that share instead, so an order's minimum is never charged once per trade.
    commission_status: REPORTED when every fill is REPORTED, else UNAVAILABLE (the observed figure's status).
    estimated_commission_status: REPORTED, ESTIMATED (an estimate was used) or UNAVAILABLE (no model)."""
    reported = _ZERO
    per_order: dict[str, list[Decimal]] = {}  # order_ref -> [unavailable qty, reported sum]
    shared = _ZERO  # pre-allocated estimate shares (allocate_order_estimates)
    unavailable_fills = 0
    for fill in fills:
        status, amount = _fill_status(fill, max_commission)
        slot = per_order.setdefault(str(fill.get("order_ref") or fill.get("fill_id")), [_ZERO, _ZERO])
        if status == REPORTED and amount is not None:
            reported += amount
            slot[1] += amount
        else:
            unavailable_fills += 1
            if fill.get("_estimate_share") is not None:
                shared += fill["_estimate_share"]
            else:
                slot[0] += fill_qty(fill)
    estimate: Decimal | None = _ZERO
    if unavailable_fills:
        if model is None:
            estimate = None
        else:
            estimate = shared + sum((estimate_for_order(u, r, model) for u, r in per_order.values()), _ZERO)
    observed_status = UNAVAILABLE if unavailable_fills else REPORTED
    if unavailable_fills == 0:
        est_status = REPORTED
    elif model is None:
        est_status = UNAVAILABLE
    else:
        est_status = ESTIMATED
    observed_net = None if gross is None or unavailable_fills else gross - reported
    estimated_net = None if gross is None or estimate is None else gross - reported - estimate
    return {
        "gross_trading_pnl": gross,
        "observed_net_trading_pnl": observed_net,
        "estimated_net_trading_pnl": estimated_net,
        "commission_status": observed_status,
        "estimated_commission_status": est_status,
        "reported_commission": reported,
        "estimated_commission": estimate if unavailable_fills else _ZERO,
        "unavailable_fill_count": unavailable_fills,
        "fill_count": len(fills),
    }


def sum_figures(parts: list[dict]) -> dict:
    """Total of several pnl_figures results. A None in any part makes that total None (never treated as zero);
    commission statuses take the worst part (UNAVAILABLE > ESTIMATED > REPORTED)."""
    rank = {REPORTED: 0, ESTIMATED: 1, UNAVAILABLE: 2}

    def total(key: str) -> Decimal | None:
        acc = _ZERO
        for p in parts:
            if p[key] is None:
                return None
            acc += p[key]
        return acc

    def worst(key: str) -> str:
        return max((p[key] for p in parts), key=lambda s: rank[s], default=REPORTED)

    est = total("estimated_commission")
    return {
        "gross_trading_pnl": total("gross_trading_pnl"),
        "observed_net_trading_pnl": total("observed_net_trading_pnl"),
        "estimated_net_trading_pnl": total("estimated_net_trading_pnl"),
        "commission_status": worst("commission_status"),
        "estimated_commission_status": worst("estimated_commission_status"),
        "reported_commission": total("reported_commission"),
        "estimated_commission": est,
        "unavailable_fill_count": sum(p["unavailable_fill_count"] for p in parts),
        "fill_count": sum(p["fill_count"] for p in parts),
    }
