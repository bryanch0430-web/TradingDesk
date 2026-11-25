import math

import numpy as np
import pandas as pd
import pytest
from numpy.random import PCG64, Generator

from s3 import costs, inference, monthly

BPS = 1e-4


def _tiered_example():
    # Appendix A worked example: Tiered, USD 0.35 per order, extra fees excluded ("未計交易所費").
    return costs.CommissionSchedule(
        plan="TIERED",
        entity="EXAMPLE",
        base_per_order=0.35,
        exchange_per_order=0.0,
        clearing_per_order=0.0,
        pass_through_per_order=0.0,
        sec_fee_rate=0.0,
        finra_taf_per_share=0.0,
        version="appendixA-example",
    )


def test_appendix_a_moc_example():
    row = costs.shadow_ledger_row(
        direction=1, exit_type="MOC", P_entry=700.0, P_exit_ref=703.5, schedule=_tiered_example()
    )
    assert round(row.G / BPS, 1) == 50.0
    assert round(row.C / BPS, 1) == 10.0
    assert round(row.R / BPS, 1) == 40.0
    assert round(row.X / BPS, 1) == 30.0
    costs.check_identity(row)


def test_appendix_a_stop_example():
    K = costs.stop_price(700.0, 1, 0.01)
    assert K == pytest.approx(693.0)
    row = costs.shadow_ledger_row(
        direction=1,
        exit_type="STOP",
        P_entry=700.0,
        P_exit_ref=K,
        schedule=_tiered_example(),
        stop_slippage=5 * BPS,
    )
    assert round(row.G / BPS, 1) == -100.0
    assert round(row.C / BPS, 1) == 15.0
    assert round(row.R / BPS, 1) == -115.0
    assert round(row.X / BPS, 1) == -130.0
    costs.check_identity(row)


def test_fixed_plan_round_trip_bps_matches_planning_note():
    fixed = costs.CommissionSchedule(
        plan="FIXED",
        entity="EXAMPLE",
        base_per_order=1.00,
        exchange_per_order=0,
        clearing_per_order=0,
        pass_through_per_order=0,
        sec_fee_rate=0,
        finra_taf_per_share=0,
        version="t",
    )
    assert costs.dev_commission_rt_bps(fixed, 700.0) / BPS == pytest.approx(28.571, abs=1e-3)


def test_sell_fees_only_on_sell_leg_and_short_direction():
    sch = costs.CommissionSchedule(
        plan="TIERED",
        entity="E",
        base_per_order=0.35,
        exchange_per_order=0.0,
        clearing_per_order=0.0,
        pass_through_per_order=0.0,
        sec_fee_rate=costs.SPEC_SEC_FEE_RATE,
        finra_taf_per_share=0.0,
        version="t",
    )
    assert sch.order_fee("BUY", 700) == pytest.approx(0.35)
    assert sch.order_fee("SELL", 700) == pytest.approx(0.35 + 0.0000206 * 700)
    short = costs.shadow_ledger_row(
        direction=-1, exit_type="MOC", P_entry=700.0, P_exit_ref=696.5, schedule=sch
    )
    assert short.commission_entry > short.commission_exit  # short entry is the sell leg
    assert round(short.G / BPS, 1) == 50.0
    costs.check_identity(short)


def test_ssr_policy_zero_and_missing_inputs():
    z = costs.shadow_ledger_row(
        direction=-1, exit_type="SSR_POLICY_ZERO", P_entry=700, P_exit_ref=700, schedule=None
    )
    assert z.G == z.C == z.X == 0.0
    with pytest.raises(ValueError):
        costs.shadow_ledger_row(
            direction=1, exit_type="STOP", P_entry=700, P_exit_ref=693, schedule=_tiered_example()
        )  # no stop_slippage
    with pytest.raises(TypeError):
        costs.CommissionSchedule(plan="TIERED", entity="E", base_per_order=0.35)  # no silent defaults


def test_dev_cost_model_separate():
    m = costs.DevCostModelH0(stop_slippage=6 * BPS, commission_rt_bps=10 * BPS)
    assert m.cost("MOC") / BPS == pytest.approx(19.0)
    assert m.cost("STOP") / BPS == pytest.approx(23.0)


def test_monthly_aggregate_keeps_zero_months_and_conserves():
    months = monthly.month_index("2027-01", "2027-06")
    dates = pd.Series(pd.to_datetime(["2027-01-13", "2027-01-15", "2027-04-10"]))
    X = pd.Series([0.003, -0.013, 0.001])
    t = monthly.monthly_aggregate(dates, X, months)
    assert len(t) == 6 and t["n_m"].tolist() == [2, 0, 0, 1, 0, 0]
    assert t["S_m"].sum() == pytest.approx(X.sum(), abs=1e-15)
    with pytest.raises(ValueError):
        monthly.monthly_aggregate(dates, pd.Series([0.1, np.nan, 0.2]), months)
    with pytest.raises(AssertionError):
        monthly.check_conservation(t, N=4, sum_X=None, months=months)


def test_monthly_counts_only():
    months = monthly.month_index("2027-01", "2027-03")
    n = monthly.monthly_counts(pd.Series(pd.to_datetime(["2027-03-01"])), months)
    assert n.tolist() == [0, 0, 1]


def test_constants_for_M36():
    assert inference.hac_lag(36) == 3
    assert inference.block_len(36) == 3
    assert math.ceil(36 / 3) == 12


def test_vectorised_draws_equal_sequential_scalar_draws():
    M, K, B = 36, 12, 200
    g1 = Generator(PCG64(20261114))
    seq = np.array([[g1.integers(1, M + 1) for _ in range(K)] for _ in range(B)])
    g2 = Generator(PCG64(20261114))
    assert np.array_equal(seq, inference.draw_starts(g2, B, K, M))


def test_resample_indices_circular_blocks():
    a = np.array([[36, 1]])  # one replicate, K=2, b=3, M=4 -> take first 4
    idx = inference.resample_indices(a, b=3, M=4)
    # a=36 with M=4: 1 + ((35 + k) mod 4) -> 4,1,2 ; a=1 -> 1,2,3 ; first 4 -> 4,1,2,1 (one-based)
    assert idx.tolist() == [[3, 0, 1, 0]]


def test_hac_variance_matches_manual():
    S = np.array([1.0, -2.0, 0.5, 0.0, 3.0])
    n = np.array([1, 2, 1, 0, 2])
    mu, V = inference.hac_variance(S, n, H=1)
    N = n.sum()
    u = S - (S.sum() / N) * n
    manual = (np.sum(u**2) + 2 * 0.5 * np.sum(u[1:] * u[:-1])) / N**2
    assert mu == pytest.approx(S.sum() / N) and V == pytest.approx(manual)


def _synthetic(mu, M=36, lam=0.9, sd=0.012, seed=1):
    rng = np.random.default_rng(seed)
    n = rng.poisson(lam, M)
    S = np.array([rng.normal(mu, sd, k).sum() for k in n])
    return S, n


def test_primary_test_decisions_on_synthetic_data():
    S, n = _synthetic(0.05)  # huge positive mean -> PASS
    assert inference.primary_test(S, n).decision == inference.PASS
    S, n = _synthetic(-0.05)
    assert inference.primary_test(S, n).decision == inference.BELOW
    S, n = _synthetic(0.0)
    r = inference.primary_test(S, n)
    assert r.decision in (inference.INCONCLUSIVE, inference.PASS, inference.BELOW)
    assert r.L < r.U and r.B_valid + r.n_degenerate == 9999


def test_primary_test_abstains():
    assert inference.primary_test(np.zeros(36), np.zeros(36, int)).decision == inference.UNAVAILABLE
    n = np.zeros(36, int)
    n[:5] = 1
    assert inference.primary_test(np.full(36, 0.0), n).reason.startswith("N=5")
    # constant X per event -> u = 0 exactly (0.5 is exactly representable) -> V = 0 -> abstain.
    # Note: with non-representable constants V can be a tiny positive float; the spec rule is
    # literal "V <= 0", so no tolerance is added (flagged in the stage-1 report).
    n = np.ones(36, int)
    assert inference.primary_test(np.full(36, 0.5), n).decision == inference.UNAVAILABLE


def test_primary_test_deterministic():
    S, n = _synthetic(0.001, seed=7)
    r1, r2 = inference.primary_test(S, n), inference.primary_test(S, n)
    assert (r1.L, r1.U) == (r2.L, r2.U)
