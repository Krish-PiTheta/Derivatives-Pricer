"""Monte Carlo engine under GBM with deterministic term-structure drift.

* Antithetic variates, fixed seed (common random numbers for stable Greeks).
* Continuous barrier monitoring via the Brownian-bridge crossing probability
  (exact for GBM between monitoring dates), with rebate timing.
* American options via Longstaff-Schwartz least-squares regression.
* ``last_stderr`` holds the standard error of the most recent price.
"""
from __future__ import annotations

import math

import numpy as np

from ..products import (
    Forward, EuropeanOption, AmericanOption, DigitalOption, BarrierOption,
)
from .base import PricingEngine


class MonteCarloEngine(PricingEngine):
    name = "Monte Carlo"
    supported = (Forward, EuropeanOption, AmericanOption, DigitalOption, BarrierOption)

    def __init__(self, n_paths: int = 100_000, time_steps: int = 100, seed: int = 42,
                 lsm_steps: int = 50, lsm_degree: int = 3):
        self.n_paths = int(n_paths)
        self.time_steps = int(time_steps)
        self.seed = int(seed)
        self.lsm_steps = int(lsm_steps)
        self.lsm_degree = int(lsm_degree)
        self.last_stderr = float("nan")

    # ------------------------------------------------------------ helpers
    def _rng(self):
        return np.random.default_rng(self.seed)

    def _normals(self, rng):
        half = (self.n_paths + 1) // 2
        z = rng.standard_normal(half)
        return np.concatenate([z, -z])[: self.n_paths]

    def _drifts(self, market, times, sigma):
        t0, t1 = times[:-1], times[1:]
        r = market.discount_curve.forward_rate(t0, t1)
        q = market.carry_curve.forward_rate(t0, t1)
        return (r - q - 0.5 * sigma * sigma) * (t1 - t0)

    def _finish(self, samples):
        samples = np.asarray(samples)
        # pair antithetic samples for a correct standard error
        half = self.n_paths // 2
        if half > 0 and len(samples) >= 2 * half:
            paired = 0.5 * (samples[:half] + samples[half:2 * half])
            self.last_stderr = float(paired.std(ddof=1) / math.sqrt(half))
        else:
            self.last_stderr = float(samples.std(ddof=1) / math.sqrt(len(samples)))
        return float(samples.mean())

    # ------------------------------------------------------------ products
    def _european(self, product, market):
        T = product.expiry
        strike = getattr(product, "strike", market.spot)
        sigma = market.vol(strike, T)
        rng = self._rng()
        z = self._normals(rng)
        drift = self._drifts(market, np.array([0.0, T]), sigma)[0]
        ST = market.spot * np.exp(drift + sigma * math.sqrt(T) * z)
        return self._finish(float(market.df(T)) * product.payoff(ST))

    def _barrier(self, product, market):
        T = product.expiry
        if product.is_breached(market.spot):
            if product.barrier_type.is_knock_out:
                self.last_stderr = 0.0
                return product.rebate
            return self._european(product.vanilla(), market)

        sigma = market.vol(product.strike, T)
        n = self.time_steps
        times = np.linspace(0.0, T, n + 1)
        drifts = self._drifts(market, times, sigma)
        dfs = market.df(times)
        h = math.log(product.barrier)
        down = product.barrier_type.is_down
        rng = self._rng()

        x = np.full(self.n_paths, math.log(market.spot))
        surv = np.ones(self.n_paths)
        rebate_pv = np.zeros(self.n_paths)
        for i in range(n):
            dt = times[i + 1] - times[i]
            x_new = x + drifts[i] + sigma * math.sqrt(dt) * self._normals(rng)
            if down:
                a, b = x - h, x_new - h
            else:
                a, b = h - x, h - x_new
            crossed = (a <= 0) | (b <= 0)
            p_hit = np.where(crossed, 1.0,
                             np.exp(-2.0 * np.maximum(a, 0) * np.maximum(b, 0) / (sigma * sigma * dt)))
            first_hit = surv * p_hit
            rebate_pv += first_hit * dfs[i + 1]
            surv = surv * (1.0 - p_hit)
            x = x_new

        payoff = product.payoff(np.exp(x))
        if product.barrier_type.is_knock_out:
            samples = dfs[-1] * payoff * surv + product.rebate * rebate_pv
        else:
            samples = dfs[-1] * (payoff * (1.0 - surv) + product.rebate * surv)
        return self._finish(samples)

    def _american(self, product, market):
        """Longstaff-Schwartz with polynomial basis in S/K."""
        T, K = product.expiry, product.strike
        sigma = market.vol(K, T)
        n = self.lsm_steps
        times = np.linspace(0.0, T, n + 1)
        drifts = self._drifts(market, times, sigma)
        dfs = market.df(times)
        rng = self._rng()

        X = np.empty((n + 1, self.n_paths))
        X[0] = math.log(market.spot)
        for i in range(n):
            dt = times[i + 1] - times[i]
            X[i + 1] = X[i] + drifts[i] + sigma * math.sqrt(dt) * self._normals(rng)
        S = np.exp(X)

        cash = product.payoff(S[-1])
        ex_time = np.full(self.n_paths, n)
        for i in range(n - 1, 0, -1):
            exercise = product.payoff(S[i])
            itm = exercise > 0
            if itm.sum() <= self.lsm_degree + 1:
                continue
            # continuation value discounted to time i
            disc = dfs[ex_time[itm]] / dfs[i]
            y = cash[itm] * disc
            xs = S[i, itm] / K
            basis = np.vander(xs, self.lsm_degree + 1)
            coef, *_ = np.linalg.lstsq(basis, y, rcond=None)
            cont = basis @ coef
            ex_now = exercise[itm] > cont
            idx = np.where(itm)[0][ex_now]
            cash[idx] = exercise[idx]
            ex_time[idx] = i

        samples = cash * dfs[ex_time]
        value = self._finish(samples)
        # never worth less than immediate exercise
        return max(value, float(product.payoff(np.array([market.spot]))[0]))

    def _price(self, product, market):
        if isinstance(product, BarrierOption):
            return self._barrier(product, market)
        if isinstance(product, AmericanOption):
            return self._american(product, market)
        return self._european(product, market)
