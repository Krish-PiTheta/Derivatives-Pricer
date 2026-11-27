"""Closed-form engines under Black-Scholes / Garman-Kohlhagen.

Term structures are collapsed to their T-equivalent constants:
r = zero rate to expiry, q = carry zero rate to expiry, sigma = implied vol
at (strike, expiry).
"""
from __future__ import annotations

import math

import numpy as np
from scipy.stats import norm

from ..products import (
    Forward, EuropeanOption, DigitalOption, BarrierOption,
    OptionType, BarrierType, DigitalType,
)
from .base import PricingEngine

N = norm.cdf


def black_scholes(S, K, T, r, q, sigma, phi):
    """Generalised Black-Scholes price (phi=+1 call, -1 put)."""
    if T <= 0:
        return max(phi * (S - K), 0.0)
    sqT = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / sqT
    d2 = d1 - sqT
    return phi * (S * math.exp(-q * T) * N(phi * d1) - K * math.exp(-r * T) * N(phi * d2))


def black_scholes_greeks(S, K, T, r, q, sigma, phi):
    """Analytic Greeks: delta, gamma, vega (per 1.00 vol), theta (per year), rho (per 1.00 rate)."""
    sqT = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / sqT
    d2 = d1 - sqT
    dq, dr = math.exp(-q * T), math.exp(-r * T)
    pdf = norm.pdf(d1)
    delta = phi * dq * N(phi * d1)
    gamma = dq * pdf / (S * sqT)
    vega = S * dq * pdf * math.sqrt(T)
    theta = (-S * dq * pdf * sigma / (2 * math.sqrt(T))
             - phi * r * K * dr * N(phi * d2) + phi * q * S * dq * N(phi * d1))
    rho = phi * K * T * dr * N(phi * d2)
    return dict(delta=delta, gamma=gamma, vega=vega, theta=theta, rho=rho)


def digital_price(S, K, T, r, q, sigma, phi, cash=True, payout=1.0):
    sqT = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / sqT
    d2 = d1 - sqT
    if cash:
        return payout * math.exp(-r * T) * N(phi * d2)
    return S * math.exp(-q * T) * N(phi * d1)


def barrier_price(S, X, H, rebate, T, r, q, sigma, option_type: OptionType, barrier_type: BarrierType):
    """Reiner-Rubinstein (1991) closed form, as in Haug (2007) ch. 4.17.1."""
    b = r - q
    phi = option_type.phi
    down = barrier_type.is_down
    eta = 1 if down else -1

    # Barrier already breached at inception
    breached = S <= H if down else S >= H
    if breached:
        if barrier_type.is_knock_out:
            return rebate
        return black_scholes(S, X, T, r, q, sigma, phi)

    v = sigma
    sqT = v * math.sqrt(T)
    mu = (b - v * v / 2) / (v * v)
    lam = math.sqrt(mu * mu + 2 * r / (v * v))
    x1 = math.log(S / X) / sqT + (1 + mu) * sqT
    x2 = math.log(S / H) / sqT + (1 + mu) * sqT
    y1 = math.log(H * H / (S * X)) / sqT + (1 + mu) * sqT
    y2 = math.log(H / S) / sqT + (1 + mu) * sqT
    z = math.log(H / S) / sqT + lam * sqT

    carry = math.exp((b - r) * T)
    disc = math.exp(-r * T)
    hs = H / S

    A = phi * S * carry * N(phi * x1) - phi * X * disc * N(phi * x1 - phi * sqT)
    B = phi * S * carry * N(phi * x2) - phi * X * disc * N(phi * x2 - phi * sqT)
    C = (phi * S * carry * hs ** (2 * (mu + 1)) * N(eta * y1)
         - phi * X * disc * hs ** (2 * mu) * N(eta * y1 - eta * sqT))
    D = (phi * S * carry * hs ** (2 * (mu + 1)) * N(eta * y2)
         - phi * X * disc * hs ** (2 * mu) * N(eta * y2 - eta * sqT))
    E = rebate * disc * (N(eta * x2 - eta * sqT) - hs ** (2 * mu) * N(eta * y2 - eta * sqT))
    F = rebate * (hs ** (mu + lam) * N(eta * z) + hs ** (mu - lam) * N(eta * z - 2 * eta * lam * sqT))

    call = option_type is OptionType.CALL
    above = X > H
    bt = barrier_type
    if bt is BarrierType.DOWN_AND_IN:
        if call:
            return C + E if above else A - B + D + E
        return B - C + D + E if above else A + E
    if bt is BarrierType.UP_AND_IN:
        if call:
            return A + E if above else B - C + D + E
        return A - B + D + E if above else C + E
    if bt is BarrierType.DOWN_AND_OUT:
        if call:
            return A - C + F if above else B - D + F
        return A - B + C - D + F if above else F
    if bt is BarrierType.UP_AND_OUT:
        if call:
            return F if above else A - B + C - D + F
        return B - D + F if above else A - C + F
    raise ValueError(bt)


class AnalyticEngine(PricingEngine):
    name = "Analytic (Black-Scholes)"
    supported = (Forward, EuropeanOption, DigitalOption, BarrierOption)

    def _price(self, product, market):
        T = product.expiry
        S = market.spot
        r, q = market.r(T), market.q(T)

        if isinstance(product, Forward):
            return S * math.exp(-q * T) - product.strike * math.exp(-r * T)

        sigma = market.vol(product.strike, T)

        if type(product) is EuropeanOption:
            return black_scholes(S, product.strike, T, r, q, sigma, product.option_type.phi)

        if isinstance(product, DigitalOption):
            return digital_price(S, product.strike, T, r, q, sigma, product.option_type.phi,
                                 cash=product.digital_type is DigitalType.CASH_OR_NOTHING,
                                 payout=product.payout)

        if isinstance(product, BarrierOption):
            return barrier_price(S, product.strike, product.barrier, product.rebate, T, r, q, sigma,
                                 product.option_type, product.barrier_type)

        raise NotImplementedError(type(product))
