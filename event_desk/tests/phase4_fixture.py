"""Phase 4 wave 2 shared TEST fixture: BUY caps config loose enough that no pre-wave-2 test quantity changes.

`conftest.py` wraps `settings.load` so every test that loads the real desk.toml (where the sections are only a commented
template, so every BUY is refused in production until the user fills them) gets these sections when they are absent.
A test that needs the production state uses `REAL_SETTINGS_LOAD` or deletes the sections.

Loose means: gross and group up to 10x NLV, correlation never groups two funds unless |rho| == 1 (an unknown pair is
still grouped), unknown leverage 1, a 5 % risk budget with a 0.01 % stop floor, cash with no buffer and no commission.
Derived opposite pairs (same [[etf]] theme, opposite side) cannot be switched off by config.
"""

from __future__ import annotations

import copy

from event_desk import settings

REAL_SETTINGS_LOAD = settings.load  # captured at import (collection time), before conftest patches it

LOOSE_SECTIONS = {
    "portfolio_limits": {
        "max_gross_x": 10,
        "max_group_gross_x": 10,
        "corr_threshold": 1,
        "corr_lookback_returns": 252,
        "corr_min_returns": 10,
        "unknown_leverage": 1,
        "groups": {},
        "opposite_pairs": {},
    },
    "risk_sizing": {"risk_budget_pct": 5, "min_stop_pct": 0.01},
    "cash_check": {
        "binding_tags": ["TotalCashValue"],
        "safety_buffer_pct": 0,
        "commission_per_share": 0,
        "commission_min_per_order": 0,
    },
}

USD_CURRENCY_INFO = {"base_currency": "USD", "fx_base_per_usd": "1", "native_values": {}}


def add_loose_buy_caps(cfg: dict) -> dict:
    """Add each missing section (in place; existing sections are kept as they are). Returns cfg."""
    for name, sec in LOOSE_SECTIONS.items():
        cfg.setdefault(name, copy.deepcopy(sec))
    return cfg


def loading_with_loose_buy_caps(real_load):
    def _load(*a, **k):
        return add_loose_buy_caps(real_load(*a, **k))

    _load.real_load = real_load  # type: ignore[attr-defined]
    return _load
