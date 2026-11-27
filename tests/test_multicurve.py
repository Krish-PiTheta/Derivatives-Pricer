"""Multi-curve builder tests.  Run:  pytest -q"""
import numpy as np
import pytest

from derivpricer import (
    AnalyticEngine, MonteCarloEngine, EuropeanOption, BarrierOption, Forward, OptionType, BarrierType,
    Deposit, Swap, bootstrap_curve, MultiCurveMarket, OISSwap, IborFixing, FRA, IborSwap, FXForward,
    bootstrap_ois_curve, bootstrap_projection_curve, implied_curve_from_fx_forwards,
    ibor_forward, ibor_par_swap_rate, ois_par_rate, load_quotes, SAMPLE_QUOTES_PATH, price,
)

CALL = OptionType.CALL


@pytest.fixture(scope="module")
def quotes():
    return load_quotes(SAMPLE_QUOTES_PATH)


@pytest.fixture(scope="module")
def mc(quotes):
    return MultiCurveMarket.from_quotes(quotes)


def test_sample_builds_all_currencies(mc):
    assert set(mc.currencies) == {"USD", "EUR", "JPY", "INR"}
    assert {i for _, i in mc.indices()} == {"EURIBOR6M", "TIBOR6M"}
    assert set(mc.fx_implied) == {("EUR", "USD"), ("JPY", "USD"), ("INR", "USD")}


@pytest.mark.parametrize("ccy", ["USD", "EUR", "JPY", "INR"])
def test_ois_curves_reprice_inputs(mc, quotes, ccy):
    spec = quotes["currencies"][ccy]
    curve = mc.ois_curve(ccy)
    for r in spec["ois"]:
        T, rate = r["tenor"], r["rate"] / 100
        if r["type"] == "Deposit":
            assert float(curve.discount(T)) == pytest.approx(1 / (1 + rate * T), abs=1e-13)
        else:
            assert ois_par_rate(curve, T, r.get("fixed_freq", spec["ois_fixed_freq"])) == pytest.approx(rate, abs=1e-11)


@pytest.mark.parametrize("ccy,index", [("EUR", "EURIBOR6M"), ("JPY", "TIBOR6M")])
def test_projection_curves_reprice_inputs_with_ois_discounting(mc, quotes, ccy, index):
    ispec = quotes["currencies"][ccy]["indices"][index]
    proj, disc = mc.projection_curve(index), mc.ois_curve(ccy)
    for r in ispec["quotes"]:
        rate = r["rate"] / 100
        if r["type"] == "Fixing":
            got = float(ibor_forward(proj, 0, r["tenor"]))
        elif r["type"] == "FRA":
            got = float(ibor_forward(proj, r["start"], r["end"]))
        else:
            got = ibor_par_swap_rate(proj, disc, r["tenor"], ispec["fixed_freq"], ispec["float_freq"])
        assert got == pytest.approx(rate, abs=1e-11)


def test_projection_sits_above_ois_by_the_ibor_ois_spread(mc):
    # EURIBOR 6M forwards should exceed ESTR forwards (term credit/liquidity premium)
    t = np.linspace(0.5, 9.5, 19)
    euribor = ibor_forward(mc.projection_curve("EURIBOR6M"), t, t + 0.5)
    estr = ibor_forward(mc.ois_curve("EUR"), t, t + 0.5)
    assert np.all(euribor > estr)


def test_dual_curve_collapses_to_single_curve():
    # If the projection quotes equal the OIS quotes and the swap conventions
    # match, projection and discount curves coincide.
    disc = bootstrap_ois_curve([Deposit(0.5, 0.03), OISSwap(1, 0.031, 2), OISSwap(2, 0.032, 2), OISSwap(5, 0.035, 2)])
    proj_insts = [IborFixing(0.5, 0.03)] + [IborSwap(T, r, 2, 2) for T, r in [(1, 0.031), (2, 0.032), (5, 0.035)]]
    proj = bootstrap_projection_curve(proj_insts, disc)
    t = np.linspace(0.1, 5, 50)
    np.testing.assert_allclose(proj.discount(t), disc.discount(t), atol=1e-12)


def test_ois_bootstrap_matches_single_curve_bootstrap():
    insts = [Deposit(0.25, 0.04), OISSwap(2, 0.042), OISSwap(5, 0.045)]
    a = bootstrap_ois_curve(insts)
    b = bootstrap_curve([Deposit(0.25, 0.04), Swap(2, 0.042), Swap(5, 0.045)])
    np.testing.assert_allclose(a.discount([1, 3, 5]), b.discount([1, 3, 5]), atol=1e-15)


def test_fra_bootstrap():
    disc = bootstrap_ois_curve([OISSwap(1, 0.02), OISSwap(3, 0.025)])
    proj = bootstrap_projection_curve([IborFixing(0.5, 0.025), FRA(0.5, 1.0, 0.027), FRA(1.0, 1.5, 0.029)], disc)
    assert float(ibor_forward(proj, 1.0, 1.5)) == pytest.approx(0.029, abs=1e-13)


@pytest.mark.parametrize("pair", ["EURUSD", "USDJPY", "USDINR"])
def test_fx_implied_curves_reprice_forwards(mc, quotes, pair):
    for r in quotes["fx"][pair]["forwards"]:
        assert mc.fx_forward(pair, r["tenor"]) == pytest.approx(r["outright"], rel=1e-12)


def test_cross_forward_is_triangulated(mc):
    # EURINR via USD collateral curves = EURUSD fwd x USDINR fwd
    for T in (0.25, 1.0, 3.0):
        assert mc.fx_forward("EURINR", T) == pytest.approx(mc.fx_forward("EURUSD", T) * mc.fx_forward("USDINR", T), rel=1e-12)
    assert mc.fx_spot("EURINR") == pytest.approx(1.16 * 88.5)
    assert mc.fx_spot("INRUSD") == pytest.approx(1 / 88.5)


def test_implied_curve_known_side():
    usd = bootstrap_ois_curve([OISSwap(1, 0.04), OISSwap(2, 0.04)])
    S, T = 88.0, np.array([0.5, 1.0])
    inr_true = np.exp(-0.065 * T)
    F = S * usd.discount(T) / inr_true  # USDINR, USD is base
    inr = implied_curve_from_fx_forwards(S, [FXForward(t, f) for t, f in zip(T, F)], usd, "base")
    np.testing.assert_allclose(inr.discount(T), inr_true, rtol=1e-13)


def test_basis_shows_between_ois_and_implied(mc):
    # Sample data was generated with these continuous basis spreads
    for ccy, basis in [("EUR", -0.0010), ("JPY", -0.0030), ("INR", 0.0025)]:
        T = 2.0
        spread = mc.discount_curve(ccy).zero_rate(T) - mc.ois_curve(ccy).zero_rate(T)
        assert spread == pytest.approx(basis, abs=5e-6)


def test_collateral_switch(mc):
    own = mc.with_collateral(None)
    assert own.discount_source("INR") == "INR MIBOR OIS"
    assert "implied" in mc.discount_source("INR")
    assert own.discount_curve("INR") is mc.ois_curve("INR")
    # USD cash flows are discounted on SOFR either way
    assert mc.discount_curve("USD") is mc.ois_curve("USD")


def test_fx_option_on_multicurve_market(mc):
    m = mc.fx_market_data("USDINR", 0.05)
    assert m.forward(1.0) == pytest.approx(mc.fx_forward("USDINR", 1.0), rel=1e-13)
    eng = AnalyticEngine()
    K, T = 90.0, 1.0
    c = eng.price(EuropeanOption(T, option_type=CALL, strike=K), m)
    p = eng.price(EuropeanOption(T, option_type=OptionType.PUT, strike=K), m)
    fwd_value = (m.forward(T) - K) * float(m.df(T))
    assert c - p == pytest.approx(fwd_value, abs=1e-10)
    assert eng.price(Forward(T, strike=K), m) == pytest.approx(fwd_value, abs=1e-10)
    res = price(EuropeanOption(T, option_type=CALL, strike=K), m)
    assert set(res.greeks) >= {"delta", "rho", "carry_rho"}


def test_barrier_mc_vs_analytic_on_curves(mc):
    # Non-flat multi-curve inputs: MC (per-step forwards) vs analytic (term rates)
    m = mc.fx_market_data("EURUSD", 0.08)
    p = BarrierOption(1.0, option_type=CALL, strike=1.16, barrier_type=BarrierType.UP_AND_OUT, barrier=1.26)
    ref = AnalyticEngine().price(p, m)
    eng = MonteCarloEngine(n_paths=200_000, time_steps=100)
    assert eng.price(p, m) == pytest.approx(ref, abs=4 * eng.last_stderr + 2e-5)


def test_equity_discounting_on_ois(mc):
    from derivpricer import FlatCurve
    m = mc.equity_market_data("JPY", 30_000, FlatCurve(0.02), 0.2)
    assert m.discount_curve is mc.ois_curve("JPY")
