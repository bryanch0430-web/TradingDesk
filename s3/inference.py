"""Primary test (Appendix A primary_test_and_multiplicity_rule; B round-4 21-line formula).

Implements exactly:
  n_m, S_m per signal month (zero months kept); N = sum n_m; mu_hat = sum S_m / N
  u_m = S_m - mu_hat*n_m
  H = floor(4*(M/100)^(2/9)); b = max(1, floor(M^(1/3)+0.5))
  V = [sum u_m^2 + 2*sum_{l=1..H}(1-l/(H+1))*sum_{m=l+1..M} u_m*u_{m-l}] / N^2 ; SE = sqrt(V)
  K = ceil(M/b); alpha = 0.05/3; B = 9999; seed = 20261114
  a_j ~ iid Uniform{1..M}, j=1..K   (RNG: numpy Generator(PCG64(seed)); for each replicate
                                      draw a_1..a_K in order with integers(1, M+1))
  index(j,k) = 1 + ((a_j-1+k) mod M), k=0..b-1
  sample* = first M pairs (S_index, n_index), block order j then offset k
  T* = (mu*-mu_hat)/SE*  (N*, mu*, u*, V*, SE* recomputed per replicate; HAC on the concatenated
                          sequence with ordinary non-circular lags)
  q(p) = sorted_valid_T*[ceil(p*B_valid)] (1-based); q_low = q(alpha/2); q_high = q(1-alpha/2)
  L = mu_hat - q_high*SE; U = mu_hat - q_low*SE
  decision = PASS_ECONOMIC_CLAIM if L>0 else BELOW_ECONOMIC_HURDLE if U<0 else INCONCLUSIVE
Abstain (INFERENCE_UNAVAILABLE): original N=0, V non-finite or V<=0, N<10 (A's
inference_unavailable_conditions), or >= 100 degenerate replicates. <= 99 degenerate: quantiles
use valid replicates only, no redraws. L==0 or U==0 -> INCONCLUSIVE.

Not implemented here (status [待修訂], pending A's revision): B's rule that triggered-but-unsettled
events at the settlement deadline forbid PASS/BELOW. The outer-calibration gate is applied by the
caller, not here.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from numpy.random import PCG64, Generator

ALPHA = 0.05 / 3
B_DEFAULT = 9999
SEED_DEFAULT = 20261114
MAX_DEGENERATE = 99
MIN_N = 10

PASS = "PASS_ECONOMIC_CLAIM"
BELOW = "BELOW_ECONOMIC_HURDLE"
INCONCLUSIVE = "INCONCLUSIVE"
UNAVAILABLE = "INFERENCE_UNAVAILABLE"


def hac_lag(M: int) -> int:
    return math.floor(4 * (M / 100) ** (2 / 9))


def block_len(M: int) -> int:
    return max(1, math.floor(M ** (1 / 3) + 0.5))


def hac_variance(S: np.ndarray, n: np.ndarray, H: int) -> tuple[float, float]:
    """Return (mu_hat, V) for one sequence; V = nan if N == 0."""
    N = n.sum()
    if N == 0:
        return float("nan"), float("nan")
    mu = S.sum() / N
    u = S - mu * n
    acc = float(np.dot(u, u))
    for lag in range(1, H + 1):
        acc += 2.0 * (1.0 - lag / (H + 1)) * float(np.dot(u[lag:], u[:-lag]))
    return float(mu), acc / float(N) ** 2


def _hac_variance_batch(S: np.ndarray, n: np.ndarray, H: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorised over rows. Returns (N*, mu*, V*)."""
    N = n.sum(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        mu = S.sum(axis=1) / N
        u = S - mu[:, None] * n
        acc = np.einsum("ij,ij->i", u, u)
        for lag in range(1, H + 1):
            acc = acc + 2.0 * (1.0 - lag / (H + 1)) * np.einsum("ij,ij->i", u[:, lag:], u[:, :-lag])
        V = acc / N.astype(float) ** 2
    return N, mu, V


def draw_starts(rng: Generator, B: int, K: int, M: int) -> np.ndarray:
    """a_j draws, shape (B, K). Equivalent to sequential scalar integers(1, M+1) calls
    (asserted in tests for the locked numpy version)."""
    return rng.integers(1, M + 1, size=(B, K))


def resample_indices(a: np.ndarray, b: int, M: int) -> np.ndarray:
    """Zero-based month indices, shape (B, M)."""
    k = np.arange(b)
    idx1 = 1 + ((a[:, :, None] - 1 + k[None, None, :]) % M)  # (B, K, b), one-based
    return idx1.reshape(a.shape[0], -1)[:, :M] - 1


@dataclass
class TestResult:
    decision: str
    reason: str
    M: int
    N: int
    mu_hat: float | None = None
    SE: float | None = None
    L: float | None = None
    U: float | None = None
    q_low: float | None = None
    q_high: float | None = None
    B_valid: int | None = None
    n_degenerate: int | None = None
    H: int | None = None
    b: int | None = None
    K: int | None = None


def primary_test(
    S_m, n_m, B: int = B_DEFAULT, seed: int = SEED_DEFAULT, alpha: float = ALPHA, min_n: int = MIN_N
) -> TestResult:
    S = np.asarray(S_m, dtype=float)
    n = np.asarray(n_m, dtype=np.int64)
    if S.shape != n.shape or S.ndim != 1:
        raise ValueError("S_m and n_m must be 1-D and the same length")
    M = len(S)
    N = int(n.sum())
    H, b = hac_lag(M), block_len(M)
    K = math.ceil(M / b)
    base = dict(M=M, N=N, H=H, b=b, K=K)
    if N == 0:
        return TestResult(UNAVAILABLE, "N=0", **base)
    if N < min_n:
        return TestResult(UNAVAILABLE, f"N={N} < {min_n}", **base)
    mu, V = hac_variance(S, n, H)
    if not np.isfinite(V) or V <= 0:
        return TestResult(UNAVAILABLE, "original V non-finite or <= 0", mu_hat=mu, **base)
    SE = math.sqrt(V)
    rng = Generator(PCG64(seed))
    a = draw_starts(rng, B, K, M)
    idx = resample_indices(a, b, M)
    Nst, must, Vst = _hac_variance_batch(S[idx], n[idx], H)
    valid = (Nst > 0) & np.isfinite(Vst) & (Vst > 0)
    n_deg = int((~valid).sum())
    if n_deg > MAX_DEGENERATE:
        return TestResult(
            UNAVAILABLE,
            f"{n_deg} degenerate replicates (>= 100)",
            mu_hat=mu,
            SE=SE,
            n_degenerate=n_deg,
            **base,
        )
    T = np.sort((must[valid] - mu) / np.sqrt(Vst[valid]))
    Bv = len(T)

    def q(p: float) -> float:
        return float(T[math.ceil(p * Bv) - 1])

    q_low, q_high = q(alpha / 2), q(1 - alpha / 2)
    L = mu - q_high * SE
    U = mu - q_low * SE
    decision = PASS if L > 0 else BELOW if U < 0 else INCONCLUSIVE
    return TestResult(
        decision,
        "ok",
        mu_hat=mu,
        SE=SE,
        L=L,
        U=U,
        q_low=q_low,
        q_high=q_high,
        B_valid=Bv,
        n_degenerate=n_deg,
        **base,
    )
