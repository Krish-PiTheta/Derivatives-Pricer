"""Indian market tests: calendars, NSE expiries, dated INR curves, NSE option pricing."""
import datetime as dt
import json
import warnings

import pytest

from derivpricer import AnalyticEngine, EuropeanOption, MarketData, OptionType
from derivpricer.dates import (
    BusinessDayConvention as BDC, Calendar, CalendarCoverageWarning, DayCount, add_tenor, schedule,
    year_fraction,
)
from derivpricer.india import (
    IndiaConventions, IndiaMarket, SAMPLE_INR_QUOTES, expiries, find_expiry, price_nse_option,
)
from derivpricer.market.dated import DatedDeposit, dated_ois_par_rate

D = dt.date
CONV = IndiaConventions.load()
NSE = CONV.calendar("NSE_FO")


@pytest.fixture(scope="module")
def market():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", CalendarCoverageWarning)
        return IndiaMarket.sample()


# ----------------------------------------------------------------- dates
def test_calendar_and_adjustments():
    assert not NSE.is_business_day(D(2026, 3, 3))          # Holi (Tue)
    assert not NSE.is_business_day(D(2026, 11, 28))        # Saturday
    assert NSE.adjust(D(2026, 3, 3), BDC.FOLLOWING) == D(2026, 3, 4)
    assert NSE.adjust(D(2026, 3, 3), BDC.PRECEDING) == D(2026, 3, 2)
    # modified following stays in the month: Sat 31-Oct-2026 -> Fri 30-Oct
    assert NSE.adjust(D(2026, 10, 31), BDC.MODIFIED_FOLLOWING) == D(2026, 10, 30)
    assert NSE.advance(D(2026, 11, 27), 1) == D(2026, 11, 30)    # Fri -> Mon
    assert NSE.advance(D(2026, 11, 23), 1) == D(2026, 11, 25)    # skips Guru Nanak Jayanti
    assert NSE.business_days_between(D(2026, 11, 20), D(2026, 11, 27)) == 4


def test_currency_calendar_includes_extra_closures():
    cd = CONV.calendar("NSE_CD")
    assert not cd.is_business_day(D(2026, 4, 1))           # bank closing: CD closed
    assert NSE.is_business_day(D(2026, 4, 1))              # equity F&O open
    assert not cd.is_business_day(D(2026, 3, 3))           # inherits F&O holidays


def test_coverage_warning_outside_holiday_years():
    with pytest.warns(CalendarCoverageWarning):
        Calendar("X", {"2026-01-26": "R"}, years=[2026]).is_business_day(D(2027, 1, 26))


def test_tenors_daycounts_schedule():
    assert add_tenor(D(2026, 1, 31), "1M") == D(2026, 2, 28)
    assert add_tenor(D(2026, 11, 27), "ON") == D(2026, 11, 28)
    assert year_fraction(D(2026, 1, 1), D(2027, 1, 1), DayCount.ACT_365F) == pytest.approx(1.0)
    assert year_fraction(D(2026, 1, 1), D(2026, 7, 1), DayCount.ACT_360) == pytest.approx(181 / 360)
    assert year_fraction(D(2026, 1, 31), D(2026, 7, 31), DayCount.THIRTY_360) == pytest.approx(0.5)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", CalendarCoverageWarning)
        per = schedule(D(2026, 12, 1), D(2028, 12, 1), 6, NSE)
    assert len(per) == 4 and per[0][0] == D(2026, 12, 1) and per[-1][1] == D(2028, 12, 1)


# ----------------------------------------------------------------- NSE expiries
def test_nifty_weekly_expiry_moves_to_monday_on_tuesday_holiday():
    ex = {e.date: e for e in expiries("NIFTY", "2026-02-25", 2)}
    assert D(2026, 3, 2) in ex and "Holi" in ex[D(2026, 3, 2)].note
    assert ex[D(2026, 3, 2)].kind == "weekly"
    assert D(2026, 3, 3) not in ex


def test_monthly_expiry_last_tuesday_with_holiday():
    ex = {e.date: e for e in expiries("NIFTY", "2026-03-01", 1)}
    assert ex[D(2026, 3, 30)].kind == "monthly"               # 31-Mar is Mahavir Jayanti
    assert ex[D(2026, 3, 30)].settlement_date == D(2026, 4, 1)  # T+1 business day
    bank = [e.date for e in expiries("BANKNIFTY", "2026-01-01", 12)]
    assert all(e.weekday() in (0, 1) for e in bank) and len(bank) == 12
    assert D(2026, 11, 23) in bank                              # 24-Nov Guru Nanak Jayanti


def test_banknifty_has_no_weeklies():
    assert all(e.kind == "monthly" for e in expiries("BANKNIFTY", "2026-06-01", 3))


def test_usdinr_expiry_rules():
    ex = expiries("USDINR", "2026-11-27", 2)
    monthly = [e for e in ex if e.kind == "monthly"]
    dec = monthly[0]
    assert dec.settlement_date == D(2026, 12, 31)          # last business day
    assert dec.date == D(2026, 12, 29)                     # two business days earlier
    weekly = {e.date for e in ex if e.kind == "weekly"}
    assert D(2026, 12, 24) in weekly                       # Fri 25-Dec Christmas -> Thu
    assert all(d.isocalendar()[:2] != dec.date.isocalendar()[:2] for d in weekly)


def test_find_expiry_rejects_non_expiry():
    with pytest.raises(ValueError):
        find_expiry("NIFTY", "2026-12-02")


# ----------------------------------------------------------------- dated curves
def test_dated_curves_reprice_all_quotes(market):
    val = market.valuation
    for key, curve in (("MIBOR_OIS", market.inr_ois), ("SOFR_OIS", market.usd_ois)):
        quotes = {q["tenor"]: q["rate"] / 100 for q in market.quotes[key]}
        for inst in market.instruments[key]:
            if isinstance(inst, DatedDeposit):
                p0 = curve.discount((inst.start - val).days / 365)
                p1 = curve.discount((inst.end - val).days / 365)
                got = (p0 / p1 - 1) / year_fraction(inst.start, inst.end, inst.day_count)
            else:
                got = dated_ois_par_rate(curve, val, inst)
            assert float(got) == pytest.approx(quotes[inst.label], abs=1e-11), (key, inst.label)


def test_mibor_ois_payment_frequency(market):
    by = {i.label: i for i in market.instruments["MIBOR_OIS"]}
    assert len(by["6M"].periods) == 1 and len(by["1Y"].periods) == 1   # pay at maturity up to 1Y
    assert len(by["2Y"].periods) == 4                                    # semi-annual beyond
    assert by["3M"].start == D(2026, 11, 30)                             # T+1 spot from Fri 27-Nov


def test_usdinr_forwards_repriced(market):
    S = market.quotes["USDINR"]["spot"]
    for f, q in zip(market.instruments["USDINR_FWD"], market.quotes["USDINR"]["forwards"]):
        assert market.usdinr_forward(f.settle) == pytest.approx(S + q["points"] / 100, rel=1e-12)
    assert market.spot_date == D(2026, 12, 1)                            # T+2 from Fri 27-Nov


def test_inr_basis_visible_between_ois_and_implied(market):
    spread = float(market.inr_usd.zero_rate(1.0) - market.inr_ois.zero_rate(1.0))
    assert spread == pytest.approx(0.0025, abs=3e-4)                     # sample built with +25 bp


# ----------------------------------------------------------------- pricing
def test_nifty_option_time_and_lot_scaling(market):
    val = dt.datetime(2026, 11, 27, 15, 30)
    r = price_nse_option("NIFTY", "2026-12-01", 24000, "Call", spot=24100, vol=0.13, lots=2,
                         market=market, valuation=val)
    assert r.days_to_expiry == pytest.approx(4.0)
    assert r.lot_size == 65 and r.units == 130
    assert r.premium == pytest.approx(r.price_unit * 130)
    assert r.greeks_lot()["delta"] == pytest.approx(r.greeks_unit["delta"] * 65)
    assert r.premium_settlement_date == D(2026, 11, 30)
    assert r.expiry.settlement_date == D(2026, 12, 2)
    # settlement factor: payoff paid T+1 after expiry, premium paid T+1 after trade
    md = market.index_market_data(24100, 0.012, 0.13)
    raw = AnalyticEngine().price(EuropeanOption(r.T, option_type=OptionType.CALL, strike=24000), md)
    assert r.price_unit == pytest.approx(raw * r.settlement_factor)
    assert abs(r.settlement_factor - 1) < 1e-3


def test_intraday_on_expiry_day():
    r = price_nse_option("NIFTY", "2026-12-01", 24000, "Put", spot=24100, vol=0.13, rate=0.055,
                         valuation=dt.datetime(2026, 12, 1, 12, 30))
    assert r.days_to_expiry == pytest.approx(3 / 24)
    with pytest.raises(ValueError, match="expired"):
        price_nse_option("NIFTY", "2026-12-01", 24000, "Put", spot=24100, vol=0.13, rate=0.055,
                         valuation=dt.datetime(2026, 12, 1, 15, 45))


def test_usdinr_option_put_call_parity(market):
    val = dt.datetime(2026, 11, 27, 15, 0)
    exp = [e for e in expiries("USDINR", val.date(), 2) if e.kind == "monthly"][0]
    c = price_nse_option("USDINR", exp.date, 89.0, "Call", spot=88.5, vol=0.04, market=market, valuation=val, greeks=False)
    p = price_nse_option("USDINR", exp.date, 89.0, "Put", spot=88.5, vol=0.04, market=market, valuation=val, greeks=False)
    md = market.usdinr_market_data(0.04, spot=88.5)
    fwd_pv = (md.forward(c.T) - 89.0) * float(md.df(c.T))
    assert (c.price_unit - p.price_unit) / c.settlement_factor == pytest.approx(fwd_pv, abs=1e-10)
    assert c.lot_size == 1000 and "USD collateral" in c.rates_source


def test_flat_rate_mode_matches_marketdata():
    val = dt.datetime(2026, 11, 27, 15, 30)
    r = price_nse_option("BANKNIFTY", "2026-12-29", 52000, "Call", spot=51800, vol=0.15, rate=0.06,
                         dividend_yield=0.008, valuation=val, greeks=False)
    md = MarketData.flat(51800, 0.06, 0.008, 0.15)
    raw = AnalyticEngine().price(EuropeanOption(r.T, option_type=OptionType.CALL, strike=52000), md)
    assert r.price_unit == pytest.approx(raw * r.settlement_factor)


def test_sample_quotes_file_is_valid_json():
    with open(SAMPLE_INR_QUOTES, encoding="utf-8") as fh:
        q = json.load(fh)
    assert {"MIBOR_OIS", "SOFR_OIS", "USDINR", "valuation_date"} <= set(q)
