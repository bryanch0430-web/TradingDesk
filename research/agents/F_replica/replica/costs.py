"""IBKR Hong Kong fees of December 2026 and the half-spread table.

V_costs/REPORT.md confirms the rates but prints only round trips. The rates below give all 24 figures of its
fee table (section 3) to the cent; tests/test_costs.py repeats that check.
"""
from dataclasses import dataclass

import numpy as np

FIXED = (0.005, 1.00)              # per share, minimum
TIERED = (0.0035, 0.35)
MAX_SHARE_OF_TRADE = 0.01
SEC_PER_DOLLAR = 20.60e-6          # sales only
TAF_PER_SHARE, TAF_MAX = 0.000195, 9.79
CLEARING_PER_SHARE = 0.00020       # Tiered only
EXCHANGE_PER_SHARE = 0.0015        # Tiered only; Nasdaq auction rate (dearer than NYSE), used for all
PASS_THROUGH = 0.000175 + 0.00056  # Tiered only, share of the commission


def fees(shares: np.ndarray, price: np.ndarray, sale: bool, plan: str) -> np.ndarray:
    """Commission and fees in USD for one side. The 1% ceiling beats the minimum."""
    value = shares * price
    rate, minimum = {'fixed': FIXED, 'tiered': TIERED}[plan]
    out = np.minimum(np.maximum(rate * shares, minimum), MAX_SHARE_OF_TRADE * value)
    if plan == 'tiered':
        out = out * (1 + PASS_THROUGH) + shares * (CLEARING_PER_SHARE + EXCHANGE_PER_SHARE)
    if sale:
        out = out + value * SEC_PER_DOLLAR + np.minimum(shares * TAF_PER_SHARE, TAF_MAX)
    return out


@dataclass(frozen=True)
class SpreadTable:
    """Rows: [day_from, day_to] x [dv_from, dv_to) -> basis points per side."""
    day_from: np.ndarray
    day_to: np.ndarray
    dv_from: np.ndarray
    dv_to: np.ndarray
    bps: np.ndarray

    def lookup(self, dv: np.ndarray, day: np.ndarray) -> np.ndarray:
        """Exactly one row must fit, otherwise the run stops: a cost is never guessed."""
        out, hits = np.zeros(len(dv)), np.zeros(len(dv), np.int64)
        rows = zip(self.day_from, self.day_to, self.dv_from, self.dv_to, self.bps, strict=True)
        for a, z, lo, hi, x in rows:
            m = (day >= a) & (day <= z) & (dv >= lo) & (dv < hi)
            out[m] = x
            hits += m
        if np.any(hits != 1):
            i = int(np.flatnonzero(hits != 1)[0])
            raise ValueError(f'half-spread table gives {hits[i]} rows for volume {dv[i]:.0f} on {day[i]}')
        return out
