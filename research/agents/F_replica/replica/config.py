"""Every number of the preregistration in one place. Section numbers refer to the specification."""
from dataclasses import dataclass, replace

import numpy as np

FIRST_CLOSED_DAY = np.datetime64('2021-01-01')
EVENT_FROM = np.datetime64('2004-08-23')
EVENT_TO = np.datetime64('2020-12-31')
QUIET_DAYS = 45            # section 3, first news only (calendar days)
WINDOW, MIN_TRADED = 60, 55
MIN_CLOSE, MIN_DOLLAR_VOLUME = 5.0, 10e6
MIN_THRESHOLD_EVENTS = 200
HAIRCUT_NASDAQ, HAIRCUT_OTHER = 0.55, 0.30
MISSING_NOT_ENDED = frozenset({'GOOGL'})      # section 12a, reading 27: a gap in the data, no delisting
LAGS = (10, 21, 63)
MAIN_LAG = 21
BLOCK, DRAWS, SEED = 63, 10_000, 20261228
CONTROL_DRAWS = 1000
HKD = 7.80
BANNED = frozenset(('QQQ QQQQ TQQQ SQQQ QLD QID PSQ QQQM ONEQ NDX QQQE QQEW QTEC QQXT QQQX QYLD '
                    'QQQA QQQJ QQQN NUSI').split())


class ClosedHoldoutError(RuntimeError):
    """Raised when anything dated 2021-01-01 or later is offered."""


@dataclass(frozen=True)
class Setting:
    name: str = 'main'
    hold: int = 20
    quantile: float = 0.90
    slots: int = 100
    capital: float = 128_000.0
    position: float = 1280.0
    at_close: bool = False
    delay: int = 0
    plan: str = 'fixed'
    cost_mult: float = 1.0
    group: str = 'up'      # up, not_up, unreadable, any
    spread: str = 'main'   # section 12a, reading 18: main or second


@dataclass(frozen=True)
class Period:
    name: str
    first_base: np.datetime64
    last_exit: np.datetime64
    min_t: float


PERIODS = {
    'discovery': Period('discovery', np.datetime64('2005-01-03'), np.datetime64('2014-12-31'), 2.0),
    'validation': Period('validation', np.datetime64('2015-01-02'), np.datetime64('2020-12-31'), 1.0),
}
MAIN = Setting()
NEIGHBOURS = (
    replace(MAIN, name='N1_hold10', hold=10),
    replace(MAIN, name='N2_hold40', hold=40, slots=200, capital=256_000.0),
    replace(MAIN, name='N3_top_fifth', quantile=0.80, slots=200, capital=256_000.0),
    replace(MAIN, name='N4_close_to_close', at_close=True),
)
