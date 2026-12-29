"""Everything the study knows about prices, delistings and costs, cut at one last session."""
from dataclasses import dataclass

import numpy as np

from .bars import Bars
from .costs import SpreadTable
from .sessions import Sessions

NEVER = 1 << 30


@dataclass(frozen=True)
class Market:
    sess: Sessions
    bars: Bars
    end: int               # last session whose prices are loaded
    sids: np.ndarray       # security numbers, position = code used everywhere else
    spy: int
    common: np.ndarray     # per code: common stock on NYSE, AMEX or Nasdaq
    cik: np.ndarray        # per code, -1 if unknown
    last_day: np.ndarray   # per code: session of the last trade, NEVER if still listed
    haircut: np.ndarray    # per code: loss when the series ends (0 for a takeover)
    sic2: np.ndarray       # per code, -1 if unknown
    spread: SpreadTable
    rf: np.ndarray         # per session, one day's interest, from the previous close of ^IRX
    no_reason: np.ndarray | None = None        # per code: series ended without a known reason
