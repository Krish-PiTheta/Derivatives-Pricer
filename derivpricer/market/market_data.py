"""Market environment for a single underlying (equity or FX pair)."""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum

import numpy as np

from .curves import YieldCurve, FlatCurve
from .vol import VolSurface, FlatVol


class AssetClass(str, Enum):
    EQUITY = "Equity"
    FX = "FX"
    COMMODITY = "Commodity"


@dataclass(frozen=True)
class MarketData:
    """Everything needed to price a single-underlying option.

    Equity:  ``carry_curve`` is the dividend (yield) curve.
    FX:      ``spot`` is domestic units per 1 foreign unit (e.g. USDINR = 83.2,
             domestic = INR), ``discount_curve`` is the domestic curve and
             ``carry_curve`` is the foreign curve (Garman-Kohlhagen).
    """

    spot: float
    discount_curve: YieldCurve
    carry_curve: YieldCurve
    vol_surface: VolSurface
    asset_class: AssetClass = AssetClass.EQUITY
    name: str = ""

    # --- convenience -------------------------------------------------------
    def r(self, T: float) -> float:
        return float(self.discount_curve.zero_rate(T))

    def q(self, T: float) -> float:
        return float(self.carry_curve.zero_rate(T))

    def df(self, T):
        return self.discount_curve.discount(T)

    def forward(self, T):
        return self.spot * self.carry_curve.discount(T) / self.discount_curve.discount(T)

    def vol(self, strike: float, T: float) -> float:
        return float(self.vol_surface.vol(strike, T))

    # --- bumping (used by risk engine) -------------------------------------
    def with_spot(self, spot: float) -> "MarketData":
        return replace(self, spot=float(spot))

    def bump_vol(self, shift: float) -> "MarketData":
        return replace(self, vol_surface=self.vol_surface.shifted(shift))

    def bump_rate(self, shift: float) -> "MarketData":
        return replace(self, discount_curve=self.discount_curve.shifted(shift))

    def bump_carry(self, shift: float) -> "MarketData":
        return replace(self, carry_curve=self.carry_curve.shifted(shift))

    @staticmethod
    def flat(spot, r, q, sigma, asset_class=AssetClass.EQUITY, name="") -> "MarketData":
        """Quick constructor with flat curves and flat vol."""
        return MarketData(spot=float(spot), discount_curve=FlatCurve(r), carry_curve=FlatCurve(q),
                          vol_surface=FlatVol(sigma), asset_class=AssetClass(asset_class), name=name)
