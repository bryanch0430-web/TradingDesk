"""Operating settings (PATTERNS_SPEC.md v0.7 section 9.3), read-only from patterns/config/patterns.yaml.

* ``ops_version`` = ``ops-`` + the first 12 hex digits of the file's SHA-256, so every change to the file
  gives a new version. INTERPRETATION: the spec does not say how the version is formed.
* Only ``universe_preset``, ``enabled_patterns`` and ``max_risk_pct`` are defined in step 6. The
  frequency limit and the report location are left out until their values are decided; reports always
  go to data/patterns/reports/.
* ``max_risk_pct`` never moves a stop and is never written to an event (section 7): it only marks
  report rows.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from decimal import Decimal

import yaml

from patterns_core import paths
from patterns_core.events import Pattern
from patterns_core.universe import PRESETS, UniversePreset

FILE = "patterns.yaml"
KEYS = frozenset({"universe_preset", "enabled_patterns", "max_risk_pct"})


@dataclass(frozen=True)
class Ops:
    version: str
    universe: UniversePreset
    enabled_patterns: frozenset[Pattern]
    max_risk_pct: Decimal


def parse(text: str) -> Ops:
    data = yaml.safe_load(text)
    if not isinstance(data, dict) or set(data) != KEYS:
        raise ValueError(f"{FILE} must have exactly these keys: {sorted(KEYS)}")
    if data["universe_preset"] not in PRESETS:
        raise ValueError(f"unknown universe_preset {data['universe_preset']!r}")
    if not isinstance(data["max_risk_pct"], str):
        raise ValueError("max_risk_pct must be a quoted decimal string")
    max_risk = Decimal(data["max_risk_pct"])
    if not Decimal(0) < max_risk < Decimal(1):
        raise ValueError("max_risk_pct must be between 0 and 1")
    patterns = frozenset(Pattern(p) for p in data["enabled_patterns"])
    if not patterns:
        raise ValueError("enabled_patterns is empty")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return Ops(f"ops-{digest[:12]}", PRESETS[data["universe_preset"]], patterns, max_risk)


def load() -> Ops:
    return parse(paths.read_config_text(paths.config_path(FILE)))
