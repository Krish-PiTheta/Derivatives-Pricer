"""Benchmark and consistency tests.  Run:  pytest -q"""
import math

import numpy as np
import pytest

from derivpricer import (
    AnalyticEngine, BinomialTreeEngine, FiniteDifferenceEngine, MonteCarloEngine,
    MarketData, EuropeanOption, AmericanOption, DigitalOption, BarrierOption, Forward,
    OptionType, BarrierType, DigitalType, Deposit, Swap, bootstrap_curve, par_swap_rate,
    DiscountCurve, FlatCurve, GridVolSurface, price, black_scholes_greeks,
)

CALL, PUT = OptionType.CALL, OptionType.PUT


# ----------------------------------------------------------------- vanillas
def test_black_scholes_hull_example():
    # Hull, Options Futures & Other Derivatives: S=42 K=40 r=10% vol=20% T=0.5
    m = MarketData.flat(42, 0.10, 0.0, 0.20)
    eng = AnalyticEngine()
    assert eng.price(EuropeanOption(0.5, option_type=CALL, strike=40), m) == pytest.approx(4.7594, abs=1e-4)
    assert eng.price(EuropeanOption(0.5, option_type=PUT, strike=40), m) == pytest.approx(0.8086, abs=1e-4)


def test_garman_kohlhagen_put_call_parity():
    m = MarketData.flat(83.25, 0.065, 0.045, 0.06, asset_class="FX")
    eng = AnalyticEngine()
    T, K = 0.75, 84.0
    c = eng.price(EuropeanOption(T, option_type=CALL, strike=K), m)
    p = eng.price(EuropeanOption(T, option_type=PUT, strike=K), m)
    fwd = eng.price(Forward(T, strike=K), m)
    assert c - p == pytest.approx(fwd, abs=1e-10)


@pytest.mark.parametrize("engine", [BinomialTreeEngine(), FiniteDifferenceEngine(), MonteCarloEngine()])
@pytest.mark.parametrize("opt", [CALL, PUT])
def test_numerical_engines_match_analytic(engine, opt):
    m = MarketData.flat(100, 0.05, 0.02, 0.25)
    prod = EuropeanOption(1.0, option_type=opt, strike=105)
    ref = AnalyticEngine().price(prod, m)
    val = engine.price(prod, m)
    tol = 4 * engine.last_stderr if isinstance(engine, MonteCarloEngine) else 2e-3
    assert val == pytest.approx(ref, abs=tol)


def test_american_put_hull_reference():
    # Hull: S=50 K=50 r=10% vol=40% T=5 months; accurate value ~4.28
    m = MarketData.flat(50, 0.10, 0.0, 0.40)
    a = AmericanOption(5 / 12, option_type=PUT, strike=50)
    tree = BinomialTreeEngine(2000).price(a, m)
    assert tree == pytest.approx(4.2838, abs=3e-3)
    assert FiniteDifferenceEngine().price(a, m) == pytest.approx(tree, abs=5e-3)
    mc = MonteCarloEngine()
    assert mc.price(a, m) == pytest.approx(tree, abs=0.03)


def test_american_call_no_dividend_equals_european():
    m = MarketData.flat(100, 0.05, 0.0, 0.3)
    a = AmericanOption(1.0, option_type=CALL, strike=100)
    e = EuropeanOption(1.0, option_type=CALL, strike=100)
    assert BinomialTreeEngine().price(a, m) == pytest.approx(AnalyticEngine().price(e, m), abs=2e-3)


# ----------------------------------------------------------------- digitals
def test_digital_replication_by_call_spread():
    m = MarketData.flat(100, 0.04, 0.01, 0.2)
    eng = AnalyticEngine()
    eps = 1e-3
    c1 = eng.price(EuropeanOption(1, option_type=CALL, strike=100 - eps), m)
    c2 = eng.price(EuropeanOption(1, option_type=CALL, strike=100 + eps), m)
    dig = eng.price(DigitalOption(1, option_type=CALL, strike=100), m)
    assert dig == pytest.approx((c1 - c2) / (2 * eps), abs=1e-5)


def test_cash_plus_asset_digital_equals_call():
    m = MarketData.flat(100, 0.04, 0.01, 0.2)
    eng = AnalyticEngine()
    aon = eng.price(DigitalOption(1, option_type=CALL, strike=95, digital_type=DigitalType.ASSET_OR_NOTHING), m)
    con = eng.price(DigitalOption(1, option_type=CALL, strike=95, payout=95), m)
    call = eng.price(EuropeanOption(1, option_type=CALL, strike=95), m)
    assert aon - con == pytest.approx(call, abs=1e-10)


@pytest.mark.parametrize("engine", [FiniteDifferenceEngine(), MonteCarloEngine()])
def test_digital_numerical(engine):
    m = MarketData.flat(100, 0.04, 0.01, 0.2)
    d = DigitalOption(1, option_type=PUT, strike=102)
    ref = AnalyticEngine().price(d, m)
    val = engine.price(d, m)
    tol = 4 * engine.last_stderr if isinstance(engine, MonteCarloEngine) else 2e-3
    assert val == pytest.approx(ref, abs=max(tol, 2e-3))


# ----------------------------------------------------------------- barriers
# Haug (2007), "The Complete Guide to Option Pricing Formulas", Table 4-13:
# S=100, rebate=3, T=0.5, r=8%, b=4% (q=4%), vol=25%
HAUG = [
    (BarrierType.DOWN_AND_OUT, CALL, 90, 95, 9.0246),
    (BarrierType.DOWN_AND_OUT, CALL, 100, 95, 6.7924),
    (BarrierType.DOWN_AND_OUT, CALL, 110, 95, 4.8759),
    (BarrierType.DOWN_AND_IN, CALL, 90, 95, 7.7627),
    (BarrierType.UP_AND_OUT, CALL, 90, 105, 2.6789),
    (BarrierType.UP_AND_IN, CALL, 90, 105, 14.1112),
    (BarrierType.DOWN_AND_OUT, PUT, 90, 95, 2.2798),
    (BarrierType.UP_AND_OUT, PUT, 110, 105, 7.5187),
    (BarrierType.DOWN_AND_IN, PUT, 100, 95, 6.5677),
    (BarrierType.UP_AND_IN, PUT, 100, 105, 3.3721),
]
HAUG_MKT = MarketData.flat(100, 0.08, 0.04, 0.25)


@pytest.mark.parametrize("bt,ot,K,H,ref", HAUG)
def test_barrier_haug_table_analytic(bt, ot, K, H, ref):
    p = BarrierOption(0.5, option_type=ot, strike=K, barrier_type=bt, barrier=H, rebate=3)
    assert AnalyticEngine().price(p, HAUG_MKT) == pytest.approx(ref, abs=1e-4)


@pytest.mark.parametrize("bt,ot,K,H,ref", HAUG)
def test_barrier_haug_table_fd(bt, ot, K, H, ref):
    p = BarrierOption(0.5, option_type=ot, strike=K, barrier_type=bt, barrier=H, rebate=3)
    assert FiniteDifferenceEngine().price(p, HAUG_MKT) == pytest.approx(ref, abs=2e-3)


@pytest.mark.parametrize("bt,ot,K,H,ref", HAUG[::3])
def test_barrier_haug_table_mc(bt, ot, K, H, ref):
    p = BarrierOption(0.5, option_type=ot, strike=K, barrier_type=bt, barrier=H, rebate=3)
    mc = MonteCarloEngine(n_paths=200_000)
    v = mc.price(p, HAUG_MKT)
    assert v == pytest.approx(ref, abs=4 * mc.last_stderr + 0.01)


def test_in_out_parity_no_rebate():
    m = MarketData.flat(100, 0.05, 0.02, 0.3)
    eng = AnalyticEngine()
    for down, H in ((True, 85), (False, 120)):
        bo = BarrierType.DOWN_AND_OUT if down else BarrierType.UP_AND_OUT
        bi = BarrierType.DOWN_AND_IN if down else BarrierType.UP_AND_IN
        for ot in (CALL, PUT):
            out = eng.price(BarrierOption(1, option_type=ot, strike=100, barrier_type=bo, barrier=H), m)
            inn = eng.price(BarrierOption(1, option_type=ot, strike=100, barrier_type=bi, barrier=H), m)
            van = eng.price(EuropeanOption(1, option_type=ot, strike=100), m)
            assert out + inn == pytest.approx(van, abs=1e-10)


def test_breached_barrier():
    m = MarketData.flat(80, 0.05, 0.0, 0.2)
    ko = BarrierOption(1, option_type=CALL, strike=100, barrier_type=BarrierType.DOWN_AND_OUT, barrier=85, rebate=2)
    ki = BarrierOption(1, option_type=CALL, strike=100, barrier_type=BarrierType.DOWN_AND_IN, barrier=85)
    assert AnalyticEngine().price(ko, m) == 2
    assert AnalyticEngine().price(ki, m) == pytest.approx(
        AnalyticEngine().price(EuropeanOption(1, option_type=CALL, strike=100), m))


# ----------------------------------------------------------------- greeks
def test_bump_greeks_match_analytic():
    S, K, T, r, q, v = 100, 100, 1.0, 0.05, 0.02, 0.2
    m = MarketData.flat(S, r, q, v)
    res = price(EuropeanOption(T, option_type=CALL, strike=K), m, "Analytic (Black-Scholes)")
    ref = black_scholes_greeks(S, K, T, r, q, v, 1)
    assert res.greeks["delta"] == pytest.approx(ref["delta"], rel=5e-4)  # O(h^2) with 1% bump
    assert res.greeks["gamma"] == pytest.approx(ref["gamma"], rel=1e-3)
    assert res.greeks["vega"] == pytest.approx(ref["vega"] * 0.01, rel=1e-3)
    assert res.greeks["rho"] == pytest.approx(ref["rho"] * 0.01, rel=1e-4)
    assert res.greeks["theta"] == pytest.approx(ref["theta"] / 365, rel=2e-2)


# ----------------------------------------------------------------- curves
def test_bootstrap_reprices_instruments():
    insts = [Deposit(0.25, 0.05), Deposit(0.5, 0.052), Deposit(1, 0.053),
             Swap(2, 0.054), Swap(5, 0.056), Swap(10, 0.058)]
    curve = bootstrap_curve(insts)
    assert float(curve.discount(0.5)) == pytest.approx(1 / (1 + 0.052 * 0.5), abs=1e-12)
    for s in insts[3:]:
        assert par_swap_rate(curve, s.tenor) == pytest.approx(s.rate, abs=1e-10)


def test_term_structure_consistency_fd_mc_vs_analytic():
    # Non-flat curve: analytic uses T-equivalent rates, numerical engines use
    # forward rates per step; for European payoffs these must agree.
    dom = DiscountCurve([0.5, 1, 2], np.exp(-np.array([0.03, 0.045, 0.05]) * np.array([0.5, 1, 2])))
    m = MarketData(spot=100, discount_curve=dom, carry_curve=FlatCurve(0.01),
                   vol_surface=GridVolSurface([80, 100, 120], [0.5, 2], [[0.25, 0.2, 0.22], [0.24, 0.2, 0.21]]))
    p = EuropeanOption(1.5, option_type=CALL, strike=100)
    ref = AnalyticEngine().price(p, m)
    assert FiniteDifferenceEngine().price(p, m) == pytest.approx(ref, abs=2e-3)
    mc = MonteCarloEngine()
    assert mc.price(p, m) == pytest.approx(ref, abs=4 * mc.last_stderr)


def test_vol_surface_interpolation():
    s = GridVolSurface([90, 110], [1, 2], [[0.2, 0.3], [0.2, 0.3]])
    assert s.vol(100, 1.5) == pytest.approx(0.25)
    assert s.vol(50, 1.0) == pytest.approx(0.2)
