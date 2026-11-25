"""Item 7 prep: outer Monte Carlo calibration FRAMEWORK only (Appendix A outer_calibration_spec).

Not a formal run. B round 5 requires A to revise the scenarios (S-a..S-e), the two-tailed
acceptance criteria, interval-availability and coverage criteria before any run. Therefore:
  * no acceptance gate is applied here (report-only metrics);
  * the only built-in data generator is TIMING_ONLY (used to estimate run time), it is NOT one of
    the calibration scenarios and its parameters are placeholders.
Fixed by spec: outer seed 20261115, outer reps 10,000 per scenario, inner B = 9,999, M = 36.
Open (flagged): whether each outer replicate's inner bootstrap uses the fixed spec seed 20261114
(the literal fixed algorithm) or a derived seed -> parameter `inner_seed_mode`.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
from numpy.random import PCG64, Generator

from s3 import inference

OUTER_SEED = 20261115
OUTER_REPS = 10_000
M_CONFIRM = 36

Scenario = Callable[[Generator, int], tuple[np.ndarray, np.ndarray]]


def timing_only_poisson_normal(lam: float, sd: float) -> Scenario:
    """Placeholder generator for timing only: n_m ~ Poisson(lam), X ~ N(0, sd). TIMING_ONLY."""

    def gen(rng: Generator, M: int) -> tuple[np.ndarray, np.ndarray]:
        n = rng.poisson(lam, M)
        tot = int(n.sum())
        x = rng.normal(0.0, sd, tot)
        S = np.zeros(M)
        np.add.at(S, np.repeat(np.arange(M), n), x)
        return S, n

    return gen


def wilson(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    if n == 0:
        return float("nan"), float("nan")
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return c - h, c + h


@dataclass
class OuterReport:
    scenario: str
    n_outer: int
    B: int
    M: int
    inner_seed_mode: str
    counts: dict = field(default_factory=dict)
    rates: dict = field(default_factory=dict)
    wilson95: dict = field(default_factory=dict)
    seconds: float = 0.0
    note: str = "report-only; acceptance criteria pending A revision (B round 5)"


def run_outer(
    scenario: Scenario,
    name: str,
    n_outer: int,
    M: int = M_CONFIRM,
    B: int = inference.B_DEFAULT,
    outer_seed: int = OUTER_SEED,
    inner_seed_mode: str = "FIXED_SPEC_SEED",
    true_mean: float = 0.0,
) -> OuterReport:
    if inner_seed_mode not in ("FIXED_SPEC_SEED", "DERIVED"):
        raise ValueError(inner_seed_mode)
    rng = Generator(PCG64(outer_seed))
    c = {"PASS": 0, "BELOW": 0, "INCONCLUSIVE": 0, "UNAVAILABLE": 0, "covered": 0}
    t0 = time.perf_counter()
    for r in range(n_outer):
        S, n = scenario(rng, M)
        seed = inference.SEED_DEFAULT if inner_seed_mode == "FIXED_SPEC_SEED" else outer_seed * 100_003 + r
        res = inference.primary_test(S, n, B=B, seed=seed)
        key = {
            inference.PASS: "PASS",
            inference.BELOW: "BELOW",
            inference.INCONCLUSIVE: "INCONCLUSIVE",
            inference.UNAVAILABLE: "UNAVAILABLE",
        }[res.decision]
        c[key] += 1
        if res.L is not None and res.L <= true_mean <= res.U:
            c["covered"] += 1
    secs = time.perf_counter() - t0
    avail = n_outer - c["UNAVAILABLE"]
    rates = {
        "pass_false_rate": c["PASS"] / n_outer,
        "below_false_rate": c["BELOW"] / n_outer,
        "interval_available": avail / n_outer,
        "conditional_coverage": c["covered"] / avail if avail else float("nan"),
    }
    w = {
        "pass_false_rate": wilson(c["PASS"], n_outer),
        "below_false_rate": wilson(c["BELOW"], n_outer),
        "interval_available": wilson(avail, n_outer),
        "conditional_coverage": wilson(c["covered"], avail),
    }
    return OuterReport(name, n_outer, B, M, inner_seed_mode, c, rates, w, secs)
