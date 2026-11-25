"""Universe membership on day t (PATTERNS_SPEC.md v0.5 sections 3.6 and 4).

The type whitelist (CS, ADRC, OS, NYRS, GDR) is applied by the data layer before anything is stored
(step 5); here the exclusion list is checked a second time, together with the inclusion rule, the
price floor and the 50-bar average dollar volume.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from decimal import Decimal

import yaml

from patterns_core import paths, sessions
from patterns_core.bars import Bar
from patterns_core.numeric import in_context, q_price

INCLUSION_DAYS = 252  # section 3.6: every one of the last 252 trading days must have a bar
ADV_BARS = 50


@dataclass(frozen=True)
class UniversePreset:
    name: str
    min_price: Decimal
    min_adv_usd: Decimal


PRESETS = {
    "universe_v1_pilot": UniversePreset("universe_v1_pilot", Decimal(10), Decimal(100_000_000)),
    "universe_v2": UniversePreset("universe_v2", Decimal(10), Decimal(20_000_000)),
}


def load_exclusion_list() -> frozenset[str]:
    text = paths.read_config_text(paths.config_path("exclusion_list.yaml"))
    return frozenset(yaml.safe_load(text)["symbols"])


def has_full_history(bar_dates: Collection[dt.date], t: dt.date) -> bool:
    """Section 3.6: the last 252 trading days up to t all have a bar."""
    days = sessions.last_n(t, INCLUSION_DAYS)
    return len(days) == INCLUSION_DAYS and all(d in bar_dates for d in days)


@in_context
def adv50_usd(raw_bars: Sequence[Bar]) -> Decimal | None:
    """Mean of unadjusted close x unadjusted volume over the last 50 bars (incl. t).
    INTERPRETATION: quantized like a price (0.0001); the spec gives no quantum for dollar amounts."""
    if len(raw_bars) < ADV_BARS:
        return None
    last = raw_bars[-ADV_BARS:]
    return q_price(sum((b.close * b.volume for b in last), Decimal(0)) / ADV_BARS)


@dataclass(frozen=True)
class Membership:
    member: bool
    adv50_usd: Decimal | None


def membership(
    symbol: str,
    raw_bars: Sequence[Bar],
    bar_dates: Collection[dt.date],
    t: dt.date,
    preset: UniversePreset,
    exclusion: Collection[str],
) -> Membership:
    """raw_bars: unadjusted bars dated <= t, the last one dated t."""
    adv = adv50_usd(raw_bars)
    if symbol in exclusion or not raw_bars or raw_bars[-1].date != t:
        return Membership(False, adv)
    ok = (
        has_full_history(bar_dates, t)
        and q_price(raw_bars[-1].close) >= preset.min_price
        and adv is not None
        and adv >= preset.min_adv_usd
    )
    return Membership(ok, adv)
