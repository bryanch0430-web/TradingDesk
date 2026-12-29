"""Every number of the preregistration that a neighbour or a test may change, and the three periods."""

from dataclasses import dataclass, replace

import numpy as np

SEED = 20261228
ONE_DAY = np.timedelta64(1, "D")
FIRST_DATA_DAY = np.datetime64("2004-01-01")
HARD_LIMIT = np.datetime64("2020-12-31")
DISCOVERY_LIMIT = np.datetime64("2014-12-31")
FIRST_ITEM_202 = np.datetime64("2004-08-23")  # filings before it are Item 12: no events
WORDS = {
    "fill": ("open", "close"),
    "plan": ("fixed", "tiered"),
    "spread": ("main", "second"),
    "earnings": ("up", "not_up", "unreadable", "any"),
}


@dataclass(frozen=True)
class Settings:
    """One run of the rule. The defaults are H1."""

    hold: int = 20  # sessions from entry to exit
    percentile: float = 0.90  # of the EARs of the previous calendar quarter
    fill: str = "open"  # 'open' or 'close', entry and exit alike
    slots: int = 100
    cost_mult: float = 1.0  # commission, fees and spread together
    plan: str = "fixed"  # or 'tiered'
    delay: int = 0  # extra sessions between R + 1 and the entry
    position_usd: int = 1280  # whole dollars
    min_pool: int = 200  # events needed for a threshold
    min_price: float = 5.0
    min_dollar_volume: float = 10e6
    window: int = 60  # sessions of the volume rule, the last one is b
    min_traded: int = 55
    quiet_days: int = 45  # calendar days without another Item 2.02 filing
    unknown_loss: bool = True  # False: series ending for no known reason end at the last price
    spread: str = "main"  # or 'second': the dearer table for 2018-2020 (reading 18)
    # controls of section 9 only
    earnings: str = "up"  # or 'not_up', 'unreadable', 'any'
    shift: int = 0  # sessions by which b and R are moved into the past

    def __post_init__(self) -> None:
        for name, words in WORDS.items():
            if getattr(self, name) not in words:
                raise ValueError(f"unknown {name}: {getattr(self, name)}")
        if (
            min(self.hold, self.slots, self.position_usd) < 1
            or min(self.delay, self.cost_mult, self.shift) < 0
        ):
            raise ValueError(
                "hold, slots and position must be positive; delay, cost_mult, shift not negative"
            )
        if self.shift and self.earnings != "any":
            # releases were fetched by the true reaction, so any wish about earnings would pick by it
            raise ValueError("moved events cannot have an earnings condition")
        if not 0 < self.percentile < 1:
            raise ValueError("percentile must lie between 0 and 1")

    @property
    def capital(self) -> float:
        """Fixed capital: every slot filled once."""
        return float(self.slots * self.position_usd)


def neighbours(main: Settings) -> dict[str, Settings]:
    """Section 6. They are settings of the same program and are never promoted."""
    return {
        "N1_hold10": replace(main, hold=10),
        "N2_hold40": replace(main, hold=40, slots=2 * main.slots),
        "N3_top_fifth": replace(main, percentile=0.80, slots=2 * main.slots),
        "N4_close_to_close": replace(main, fill="close"),
    }


@dataclass(frozen=True)
class Period:
    """`load_from` leaves room for the 60 sessions before the quarter that gives the first threshold."""

    name: str
    load_from: np.datetime64
    first_base: np.datetime64  # b of a counted trade is on or after this day
    limit: np.datetime64  # last session of the period; no row after it is ever loaded


DISCOVERY = Period("discovery", FIRST_DATA_DAY, np.datetime64("2005-01-03"), DISCOVERY_LIMIT)
VALIDATION = Period("validation", np.datetime64("2014-01-01"), np.datetime64("2015-01-02"), HARD_LIMIT)
