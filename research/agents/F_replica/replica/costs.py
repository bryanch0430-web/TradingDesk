"""What one order costs (section 4; section 12a, readings 8, 17, 18 and 32). `auction` = an order of N4,
otherwise the costs of the first minutes after the opening bell."""
from dataclasses import dataclass

import numpy as np

FIXED = (0.005, 1.00)              # commission per share, minimum
TIERED = (0.0035, 0.35)
MAX_SHARE_OF_TRADE = 0.01
AUDIT_PER_SHARE = 0.000003         # both sides, both plans
SEC_PER_DOLLAR = 20.60e-6          # sales only
TAF_PER_SHARE, TAF_MAX = 0.000195, 9.79
EXCHANGE_OPEN, EXCHANGE_AUCTION = 0.0030, 0.0016      # Tiered only, per share
CLEARING_PER_SHARE, CLEARING_MAX = 0.0002, 0.005      # Tiered only; at most this share of the trade
PASS_THROUGH = 0.000175 + 0.000563                    # Tiered only, share of the commission really paid
HALF_CENT = 0.005


def fees(shares: np.ndarray, price: np.ndarray, sale: bool, plan: str, auction: np.ndarray) -> np.ndarray:
    """Commission and fees in USD for one side. The 1% ceiling beats the minimum."""
    value = shares * price
    rate, minimum = {'fixed': FIXED, 'tiered': TIERED}[plan]
    out = np.minimum(np.maximum(rate * shares, minimum), MAX_SHARE_OF_TRADE * value)
    if plan == 'tiered':
        out = out * (1 + PASS_THROUGH) + shares * np.where(auction, EXCHANGE_AUCTION, EXCHANGE_OPEN) \
            + np.minimum(shares * CLEARING_PER_SHARE, CLEARING_MAX * value)
    out = out + shares * AUDIT_PER_SHARE
    if sale:
        out = out + value * SEC_PER_DOLLAR + np.minimum(shares * TAF_PER_SHARE, TAF_MAX)
    return out


@dataclass(frozen=True)
class SpreadTable:
    """(model, year) -> 4 rows: natural logs of volume, base and the two surcharges (open, auction)."""
    grid: dict[tuple[str, int], np.ndarray]

    def half_spread(self, model: str, year: np.ndarray, dv: np.ndarray, price: np.ndarray,
                    auction: np.ndarray) -> np.ndarray:
        """Basis points of one side. Each figure is interpolated by itself, straight in the logs; outside the
        grid the end value holds. A year that is not in the table stops the run: a cost is never guessed."""
        out, x = np.empty(len(dv)), np.log(dv)
        for y in np.unique(year):
            if (model, int(y)) not in self.grid:
                raise ValueError(f'the spread table has no rows for model {model!r} in {y}')
            g, k = self.grid[model, int(y)], year == y
            base, at_open, at_auction = (np.exp(np.interp(x[k], g[0], v)) for v in g[1:])
            out[k] = np.maximum(base, HALF_CENT / price[k] * 1e4) + np.where(auction[k], at_auction, at_open)
        return out
