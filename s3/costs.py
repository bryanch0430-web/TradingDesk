"""Item 4: per-trade cost ledger (Appendix A cost_components_and_sources, reconciliation_identity).

Single convention: G is computed from reference prices; ALL execution costs sit in C only.
  C_i = entry_slip + exit_slip + commission_rt_i / D_i,  D_i = shares * P_entry
    shadow: entry_slip = 0; exit_slip = 0 for MOC, = stop_slippage for STOP exit
  X_i = G_i - 2*C_i ; R_i = G_i - C_i ; identity X_i = R_i - C_i
  SSR policy day (down signal): G = C = X = 0, counts as one event.

Commission schedules (B round 5): per opening entity and plan, buy and sell legs computed
separately; sell-side regulatory fees only on the sell leg (long exit / short entry).
Only USD 1.00 (Fixed) and USD 0.35 (Tiered base) and SEC rate 0.0000206 are written in the spec;
every other fee component has NO default and must be supplied (status [待用家]).

Development (H0) cost model is a separate function (B: keep it apart from forward per-trade fees):
  entry 7 bps, MOC 2 bps, stop exit = stop_slippage (C2), commission bps fixed for the whole period
  = 1-share round-trip commission on the freeze day / P_ref (freeze-day official close).
"""

from __future__ import annotations

from dataclasses import dataclass

BPS = 1e-4
SPEC_FIXED_PER_ORDER = 1.00
SPEC_TIERED_BASE_PER_ORDER = 0.35
SPEC_SEC_FEE_RATE = 0.0000206


@dataclass(frozen=True, kw_only=True)
class CommissionSchedule:
    """All amounts in USD for one order of `shares` shares. No defaults on purpose."""

    plan: str  # "FIXED" or "TIERED"
    entity: str  # IBKR opening entity, e.g. "IBLLC-US" (to be confirmed by user)
    base_per_order: float  # 1.00 fixed / 0.35 tiered (spec)
    exchange_per_order: float  # tiered only; 0 for fixed if included
    clearing_per_order: float
    pass_through_per_order: float
    sec_fee_rate: float  # x sell notional, sell leg only
    finra_taf_per_share: float  # sell leg only
    version: str  # fee-table version label; hashed when frozen

    def __post_init__(self) -> None:
        if self.plan not in ("FIXED", "TIERED"):
            raise ValueError("plan must be FIXED or TIERED")
        for k in (
            "base_per_order",
            "exchange_per_order",
            "clearing_per_order",
            "pass_through_per_order",
            "sec_fee_rate",
            "finra_taf_per_share",
        ):
            if getattr(self, k) < 0:
                raise ValueError(f"{k} must be >= 0")

    def order_fee(self, side: str, price: float, shares: int = 1) -> float:
        if side not in ("BUY", "SELL"):
            raise ValueError("side must be BUY or SELL")
        fee = (
            self.base_per_order
            + self.exchange_per_order
            + self.clearing_per_order
            + self.pass_through_per_order
        )
        if side == "SELL":
            fee += self.sec_fee_rate * price * shares + self.finra_taf_per_share * shares
        return fee


@dataclass(frozen=True)
class LedgerRow:
    direction: int
    exit_type: str
    P_entry: float
    P_exit_ref: float
    D: float
    G: float
    commission_entry: float
    commission_exit: float
    entry_slip: float
    exit_slip: float
    C: float
    R: float
    X: float


def shadow_ledger_row(
    *,
    direction: int,
    exit_type: str,
    P_entry: float,
    P_exit_ref: float,
    schedule: CommissionSchedule | None,
    stop_slippage: float | None = None,
    shares: int = 1,
) -> LedgerRow:
    """Forward/shadow per-trade ledger. exit_type in {"MOC", "STOP", "SSR_POLICY_ZERO"}.
    Prices in USD, returns as fractions (multiply by 1e4 for bps)."""
    if exit_type == "SSR_POLICY_ZERO":
        return LedgerRow(
            direction, exit_type, P_entry, P_exit_ref, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
        )
    if direction not in (1, -1):
        raise ValueError("direction must be +1 or -1")
    if shares != 1:
        raise ValueError("spec unit_size is 1 share")
    if schedule is None:
        raise ValueError("commission schedule required")
    D = shares * P_entry
    G = direction * (P_exit_ref - P_entry) / P_entry
    entry_side, exit_side = ("BUY", "SELL") if direction == 1 else ("SELL", "BUY")
    c_in = schedule.order_fee(entry_side, P_entry, shares)
    c_out = schedule.order_fee(exit_side, P_exit_ref, shares)
    entry_slip = 0.0
    if exit_type == "MOC":
        exit_slip = 0.0
    elif exit_type == "STOP":
        if stop_slippage is None:
            raise ValueError("stop exit needs calibrated stop_slippage (C2)")
        exit_slip = stop_slippage
    else:
        raise ValueError(f"unknown exit_type {exit_type}")
    C = entry_slip + exit_slip + (c_in + c_out) / D
    R = G - C
    X = G - 2 * C
    return LedgerRow(
        direction, exit_type, P_entry, P_exit_ref, D, G, c_in, c_out, entry_slip, exit_slip, C, R, X
    )


def check_identity(row: LedgerRow, tol: float = 1e-12) -> None:
    if abs(row.X - (row.R - row.C)) > tol or abs(row.X - (row.G - 2 * row.C)) > tol:
        raise AssertionError("reconciliation identity X = R - C = G - 2C violated")


def stop_price(P_entry: float, direction: int, sigma_oc: float) -> float:
    """K = P_entry * (1 - dir * sigma_oc)."""
    return P_entry * (1 - direction * sigma_oc)


@dataclass(frozen=True, kw_only=True)
class DevCostModelH0:
    entry_slip: float = 7 * BPS  # spec dev_cost_model_H0
    moc_slip: float = 2 * BPS
    stop_slippage: float  # from C2 (not yet calibrated: user said do not run C2 yet)
    commission_rt_bps: float  # freeze-day 1-share round trip / P_ref, fixed for the period
    label: str = "H0 daily-bar approximation"

    def cost(self, exit_type: str) -> float:
        if exit_type == "MOC":
            return self.entry_slip + self.moc_slip + self.commission_rt_bps
        if exit_type == "STOP":
            return self.entry_slip + self.stop_slippage + self.commission_rt_bps
        if exit_type == "SSR_POLICY_ZERO":
            return 0.0
        raise ValueError(exit_type)


def dev_commission_rt_bps(schedule: CommissionSchedule, P_ref: float) -> float:
    """1-share round-trip commission at the freeze day divided by P_ref (as a fraction)."""
    rt = schedule.order_fee("BUY", P_ref) + schedule.order_fee("SELL", P_ref)
    return rt / P_ref
