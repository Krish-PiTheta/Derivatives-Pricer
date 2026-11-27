"""Using the pricing library without the GUI:  python examples/quickstart.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from derivpricer import (  # noqa: E402
    MarketData, EuropeanOption, AmericanOption, BarrierOption, DigitalOption,
    OptionType, BarrierType, Deposit, Swap, bootstrap_curve, FlatCurve, FlatVol, AssetClass,
    price, available_engines,
)

# --- Equity: 1y up-and-out call -------------------------------------------
eq = MarketData.flat(spot=100, r=0.065, q=0.015, sigma=0.20)
uoc = BarrierOption(expiry=1.0, notional=1_000_000, option_type=OptionType.CALL, strike=100,
                    barrier_type=BarrierType.UP_AND_OUT, barrier=125)
print(uoc.label)
for eng in available_engines(uoc):
    r = price(uoc, eq, eng, greeks=False)
    print(f"  {eng:<38s} {r.price:10.6f}")

# --- FX: USDINR American put with a bootstrapped INR curve ----------------
inr = bootstrap_curve([Deposit(0.25, 0.065), Deposit(1.0, 0.067), Swap(2, 0.0655), Swap(5, 0.0645)])
fx = MarketData(spot=83.25, discount_curve=inr, carry_curve=FlatCurve(0.045),
                vol_surface=FlatVol(0.05), asset_class=AssetClass.FX, name="USDINR")
put = AmericanOption(expiry=0.5, notional=10_000_000, option_type=OptionType.PUT, strike=84)
res = price(put, fx, "Binomial Tree (CRR)")
print(f"\n{put.label}: {res.price:.6f} INR per USD, premium {res.premium:,.0f} INR")
for k, v in res.greeks.items():
    print(f"  {k:<10s} {v: .6f}")

# --- Digital ----------------------------------------------------------------
dig = DigitalOption(expiry=0.25, option_type=OptionType.CALL, strike=105, payout=1.0)
print(f"\n{dig.label}: {price(dig, eq, greeks=False).price:.6f}")
