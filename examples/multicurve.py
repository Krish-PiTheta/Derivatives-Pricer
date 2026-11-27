"""Multi-curve example: build USD/EUR/JPY/INR curves and price FX options off them.

    python examples/multicurve.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from derivpricer import (  # noqa: E402
    EuropeanOption, MultiCurveMarket, OptionType, ibor_forward, ibor_par_swap_rate, price,
)

mc = MultiCurveMarket.sample()          # or MultiCurveMarket.from_json("my_quotes.json")

print("Curves built:")
for label, curve in mc.all_curves().items():
    print(f"  {label:<36} 1y zero {curve.zero_rate(1.0) * 100:6.3f}%   5y zero {curve.zero_rate(5.0) * 100:6.3f}%")

# Dual-curve: EURIBOR 6M forwards on the projection curve, discounting on ESTR
eur_proj, eur_ois = mc.projection_curve("EURIBOR6M"), mc.ois_curve("EUR")
print(f"\nEURIBOR 6M forward 2y-2.5y : {float(ibor_forward(eur_proj, 2.0, 2.5)) * 100:.4f}%")
print(f"5y EUR swap vs EURIBOR 6M  : {ibor_par_swap_rate(eur_proj, eur_ois, 5, 1, 2) * 100:.4f}%")

# FX options: domestic and foreign curves chosen by collateral
for coll in ("USD", None):
    m = mc.with_collateral(coll).fx_market_data("USDINR", vol=0.05)
    res = price(EuropeanOption(1.0, 1_000_000, option_type=OptionType.CALL, strike=90.0), m)
    print(f"\nUSDINR 1y 90 call, collateral {coll or 'own OIS'}:")
    print(f"  INR curve: {mc.with_collateral(coll).discount_source('INR')}")
    print(f"  forward {m.forward(1.0):.4f}  price {res.price:.4f} INR per USD  premium {res.premium:,.0f} INR"
          f"  delta {res.greeks['delta']:.4f}")

# A cross: EURINR is triangulated through the USD-collateral curves
m = mc.fx_market_data("EURINR", vol=0.07)
print(f"\nEURINR spot {m.spot:.4f}, 1y forward {m.forward(1.0):.4f}")
