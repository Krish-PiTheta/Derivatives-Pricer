"""Bump-and-revalue Greeks, valid for any engine/product combination.

Conventions (per unit notional):
  delta      dV/dS
  gamma      d2V/dS2
  vega       change for +1 vol point (0.01)
  theta      change for one calendar day passing (1/365 year)
  rho        change for +1% domestic rate (central difference on 1bp, x100)
  carry_rho  change for +1% dividend yield / foreign rate
"""
from __future__ import annotations

from dataclasses import dataclass

from ..engines import PricingEngine
from ..market import MarketData
from ..products import Product


@dataclass
class BumpSizes:
    spot_rel: float = 0.01
    vol_abs: float = 0.01
    rate_abs: float = 0.0001
    theta_days: float = 1.0


def compute_greeks(product: Product, market: MarketData, engine: PricingEngine,
                   base_price: float | None = None, bumps: BumpSizes | None = None) -> dict:
    b = bumps or BumpSizes()
    pv = engine.price if base_price is None else None
    V0 = base_price if base_price is not None else engine.price(product, market)
    S = market.spot
    hS = S * b.spot_rel

    up = engine.price(product, market.with_spot(S + hS))
    dn = engine.price(product, market.with_spot(S - hS))
    delta = (up - dn) / (2 * hS)
    gamma = (up - 2 * V0 + dn) / (hS * hS)

    vega = (engine.price(product, market.bump_vol(b.vol_abs))
            - engine.price(product, market.bump_vol(-b.vol_abs))) / 2

    rho = (engine.price(product, market.bump_rate(b.rate_abs))
           - engine.price(product, market.bump_rate(-b.rate_abs))) / (2 * b.rate_abs) * 0.01
    carry_rho = (engine.price(product, market.bump_carry(b.rate_abs))
                 - engine.price(product, market.bump_carry(-b.rate_abs))) / (2 * b.rate_abs) * 0.01

    dt = b.theta_days / 365.0
    if product.expiry > dt * 1.5:
        theta = engine.price(product.with_expiry(product.expiry - dt), market) - V0
    else:
        theta = float("nan")

    del pv
    return dict(delta=delta, gamma=gamma, vega=vega, theta=theta, rho=rho, carry_rho=carry_rho)
