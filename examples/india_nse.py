"""Indian market example: NSE expiry calendar, INR curves on real dates, NSE option pricing.

    python examples/india_nse.py
"""
import datetime as dt
import os
import sys
import warnings

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from derivpricer.dates import CalendarCoverageWarning  # noqa: E402
from derivpricer.india import IndiaMarket, expiries, price_nse_option  # noqa: E402

warnings.simplefilter("ignore", CalendarCoverageWarning)   # sample curves run past 2026 holiday data
valuation = dt.datetime(2026, 11, 27, 15, 30)

print("NIFTY expiries (holiday moves marked):")
for e in expiries("NIFTY", "2026-02-20", 2):
    print(f"  {e.date:%a %d-%b-%Y}  {e.kind:<8} settles {e.settlement_date:%d-%b}  {e.note}")

mkt = IndiaMarket.sample(valuation.date())            # or IndiaMarket.from_json("my_inr_quotes.json")
print(f"\nCurves at {mkt.valuation}: MIBOR OIS 1Y {float(mkt.inr_ois.zero_rate(1)):.3%}, "
      f"INR implied (USD collateral) 1Y {float(mkt.inr_usd.zero_rate(1)):.3%}, SOFR 1Y {float(mkt.usd_ois.zero_rate(1)):.3%}")

exp = expiries("NIFTY", valuation.date())[0]
r = price_nse_option("NIFTY", exp.date, 26000, "Call", spot=26000, vol=0.12, lots=2, market=mkt, valuation=valuation)
print(f"\nNIFTY {exp.date:%d-%b} 26000 CE x2 lots: {r.price_unit:.2f}/unit, {r.price_lot:,.2f}/lot, "
      f"premium {r.premium:,.2f} INR; delta {r.greeks_total()['delta']:.1f} units; {r.days_to_expiry:.2f} days")

usd = [e for e in expiries("USDINR", valuation.date()) if e.kind == "monthly"][0]
u = price_nse_option("USDINR", usd.date, 89.0, "Call", spot=88.5, vol=0.04, lots=10, market=mkt, valuation=valuation)
print(f"USDINR {usd.date:%d-%b} 89.00 CE x10 lots: {u.price_unit:.4f}/USD, premium {u.premium:,.2f} INR "
      f"(final settlement {usd.settlement_date:%d-%b} at the RBI reference rate)")
