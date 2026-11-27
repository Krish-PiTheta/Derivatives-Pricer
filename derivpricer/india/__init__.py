"""Indian market support: NSE/CCIL calendars, NSE option contracts, INR curves on real dates.

Quick start::

    from derivpricer.india import IndiaConventions, IndiaMarket, expiries, price_nse_option
    exps = expiries("NIFTY", "2026-11-27")
    mkt = IndiaMarket.sample()
    res = price_nse_option("NIFTY", exps[0].date, 24000, "Call", spot=24100, vol=0.13, lots=2, market=mkt)
    print(res.premium, res.greeks_total())

Holidays, lot sizes and conventions live in ``data/india_market.json``:
verify them against current NSE / CCIL / FIMMDA circulars.
"""
from .conventions import IndiaConventions, DEFAULT_CONFIG
from .curves import IndiaMarket, SAMPLE_INR_QUOTES
from .nse import Expiry, NSEOptionResult, expiries, find_expiry, price_nse_option, year_fraction_to_expiry

__all__ = [
    "IndiaConventions", "DEFAULT_CONFIG", "IndiaMarket", "SAMPLE_INR_QUOTES", "Expiry", "NSEOptionResult",
    "expiries", "find_expiry", "price_nse_option", "year_fraction_to_expiry",
]
