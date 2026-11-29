"""Definition parameters (PATTERNS_SPEC.md v0.5 section 9.1).

They live in ``patterns/config/definitions/<preset>.yaml`` and are read through the read-only config
gate. Decimal values must be quoted strings in the YAML file; floats are refused.
INTERPRETATION: the spec does not name the preset file; step 4 uses ``v1`` (definition_version "v1").
"""

from __future__ import annotations

import datetime as dt
import hashlib
from dataclasses import dataclass
from decimal import Decimal

import yaml

from patterns_core import jsonio, paths
from patterns_core.numeric import to_decimal

DEFAULT_PRESET = "v1"


@dataclass(frozen=True)
class Definitions:
    version: str
    base_min_bars: int
    base_max_bars: int
    max_base_depth_pct: Decimal
    near_pivot_pct: Decimal
    stop_lookback_bars: int
    breakout_vol_mult: Decimal
    outcome_horizon_bars: int
    swing_k: int


DEFAULTS = Definitions(
    version="v1",
    base_min_bars=25,
    base_max_bars=65,
    max_base_depth_pct=Decimal("0.15"),
    near_pivot_pct=Decimal("0.03"),
    stop_lookback_bars=10,
    breakout_vol_mult=Decimal("1.4"),
    outcome_horizon_bars=40,
    swing_k=5,
)

_INT_FIELDS = ("base_min_bars", "base_max_bars", "stop_lookback_bars", "outcome_horizon_bars", "swing_k")
_DECIMAL_FIELDS = ("max_base_depth_pct", "near_pivot_pct", "breakout_vol_mult")


def parse(data: dict) -> Definitions:
    values: dict = {"version": str(data["definition_version"])}
    for name in _INT_FIELDS:
        v = data[name]
        if not isinstance(v, int) or isinstance(v, bool):
            raise TypeError(f"{name} must be an integer")
        values[name] = v
    for name in _DECIMAL_FIELDS:
        v = data[name]
        if not isinstance(v, str):
            raise TypeError(f"{name} must be a quoted decimal string, not {type(v).__name__}")
        values[name] = to_decimal(v)
    extra = set(data) - set(_INT_FIELDS) - set(_DECIMAL_FIELDS) - {"definition_version"}
    if extra:
        raise ValueError(f"unknown definition parameters: {sorted(extra)}")
    return Definitions(**values)


def load(preset: str = DEFAULT_PRESET) -> Definitions:
    text = paths.read_config_text(paths.config_path("definitions", f"{preset}.yaml"))
    return parse(yaml.safe_load(text))


# --- freeze (section 9.1: the file hash goes to logs/patterns/definition_freeze.jsonl) ----------------


class FreezeMismatch(RuntimeError):
    """The preset file no longer matches its frozen hash."""


def freeze_path():
    return paths.logs_path("definition_freeze.jsonl")


def file_sha256(preset: str = DEFAULT_PRESET) -> str:
    data = paths.read_config_bytes(paths.config_path("definitions", f"{preset}.yaml"))
    return hashlib.sha256(data).hexdigest()


def frozen(preset: str = DEFAULT_PRESET) -> dict | None:
    """The freeze record of a preset, or None when it was never frozen."""
    records = [r for r in jsonio.read_lines(freeze_path()) if r.get("definition_version") == preset]
    return records[0] if records else None


def freeze(preset: str, now, spec_version: str) -> dict:
    """Write the freeze record once. Freezing again with the same file returns the existing record;
    a changed file raises FreezeMismatch (a change needs a new preset and definition_version)."""
    load(preset)  # the file must parse with the strict rules before it is frozen
    digest = file_sha256(preset)
    existing = frozen(preset)
    if existing is not None:
        if existing["sha256"] != digest:
            raise FreezeMismatch(f"definitions/{preset}.yaml changed after it was frozen")
        return existing
    record = {
        "definition_version": preset,
        "file": f"patterns/config/definitions/{preset}.yaml",
        "sha256": digest,
        "frozen_utc": now.astimezone(dt.UTC).isoformat(),
        "spec_version": spec_version,
    }
    jsonio.append(freeze_path(), record)
    return record
