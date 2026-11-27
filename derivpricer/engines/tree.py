"""Cox-Ross-Rubinstein binomial tree (European and American vanillas)."""
from __future__ import annotations

import math

import numpy as np

from ..products import EuropeanOption, AmericanOption
from .base import PricingEngine


def crr_price(S, K, T, r, q, sigma, phi, steps, american):
    dt = T / steps
    u = math.exp(sigma * math.sqrt(dt))
    d = 1.0 / u
    disc = math.exp(-r * dt)
    p = (math.exp((r - q) * dt) - d) / (u - d)
    if not 0.0 < p < 1.0:
        raise ValueError("Tree is unstable for these inputs; increase the number of steps")

    j = np.arange(steps + 1)
    ST = S * u ** (steps - 2 * j)
    V = np.maximum(phi * (ST - K), 0.0)
    for n in range(steps - 1, -1, -1):
        V = disc * (p * V[:-1] + (1 - p) * V[1:])
        if american:
            Sn = S * u ** (n - 2 * np.arange(n + 1))
            V = np.maximum(V, phi * (Sn - K))
    return float(V[0])


class BinomialTreeEngine(PricingEngine):
    """CRR tree. Averages N and N+1 steps to damp odd/even oscillation."""

    name = "Binomial Tree (CRR)"
    supported = (EuropeanOption, AmericanOption)

    def __init__(self, steps: int = 1000):
        self.steps = int(steps)

    def _price(self, product, market):
        T = product.expiry
        r, q = market.r(T), market.q(T)
        sigma = market.vol(product.strike, T)
        args = (market.spot, product.strike, T, r, q, sigma, product.option_type.phi)
        american = product.early_exercise
        return 0.5 * (crr_price(*args, self.steps, american) + crr_price(*args, self.steps + 1, american))
