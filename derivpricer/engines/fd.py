"""Crank-Nicolson finite-difference engine in log-spot.

* Time-dependent deterministic rates and carry taken from the curves
  (instantaneous forwards per time step).
* Rannacher start-up (implicit half-steps) to damp payoff discontinuities.
* Cell-averaged initial condition for digital/kinked payoffs.
* American exercise by projection.
* Barriers handled by placing a grid boundary on the barrier (continuous
  monitoring). Knock-ins via in/out parity.
"""
from __future__ import annotations

import math

import numpy as np
from scipy.interpolate import CubicSpline
from scipy.linalg import solve_banded

from ..products import EuropeanOption, AmericanOption, DigitalOption, BarrierOption
from .base import PricingEngine


class FiniteDifferenceEngine(PricingEngine):
    name = "Finite Difference (Crank-Nicolson)"
    supported = (EuropeanOption, AmericanOption, DigitalOption, BarrierOption)

    def __init__(self, space_steps: int = 400, time_steps: int = 400, n_std: float = 5.0,
                 rannacher_steps: int = 2):
        self.M = int(space_steps)
        self.N = int(time_steps)
        self.n_std = float(n_std)
        self.rannacher = int(rannacher_steps)

    # ------------------------------------------------------------------ core
    def _solve(self, market, T, sigma, payoff, x_lo, x_hi, lo_bc, hi_bc, american=False):
        """Generic backward solve.

        lo_bc / hi_bc: callables (t_calendar, S) -> boundary value.
        Returns (x grid, values at t=0).
        """
        M, N = self.M, self.N
        x = np.linspace(x_lo, x_hi, M + 1)
        dx = x[1] - x[0]
        S = np.exp(x)

        # cell-averaged payoff
        offs = (np.arange(16) + 0.5) / 16 - 0.5
        V = payoff(np.exp(x[:, None] + offs[None, :] * dx)).mean(axis=1)
        V[0] = lo_bc(T, S[0])
        V[-1] = hi_bc(T, S[-1])
        intrinsic = payoff(S) if american else None

        # time grid (calendar times, descending): Rannacher half steps first
        t_nodes = list(np.linspace(T, 0.0, N + 1))
        if self.rannacher > 0 and N > self.rannacher:
            fine = np.linspace(T, t_nodes[self.rannacher], 2 * self.rannacher + 1)
            t_nodes = list(fine) + t_nodes[self.rannacher + 1:]
            n_implicit = 2 * self.rannacher
        else:
            n_implicit = 0

        a = 0.5 * sigma * sigma
        disc_c, carry_c = market.discount_curve, market.carry_curve
        n_int = M - 1
        for k in range(len(t_nodes) - 1):
            t_hi, t_lo = t_nodes[k], t_nodes[k + 1]
            dt = t_hi - t_lo
            r = float(disc_c.forward_rate(t_lo, t_hi))
            q = float(carry_c.forward_rate(t_lo, t_hi))
            b = r - q - a
            lo = a / dx ** 2 - b / (2 * dx)
            di = -2 * a / dx ** 2 - r
            up = a / dx ** 2 + b / (2 * dx)
            theta = 1.0 if k < n_implicit else 0.5

            # explicit part
            rhs = V[1:-1] + (1 - theta) * dt * (lo * V[:-2] + di * V[1:-1] + up * V[2:])
            # new boundaries
            v_lo, v_hi = lo_bc(t_lo, S[0]), hi_bc(t_lo, S[-1])
            rhs[0] += theta * dt * lo * v_lo
            rhs[-1] += theta * dt * up * v_hi

            ab = np.zeros((3, n_int))
            ab[0, 1:] = -theta * dt * up
            ab[1, :] = 1 - theta * dt * di
            ab[2, :-1] = -theta * dt * lo
            V_int = solve_banded((1, 1), ab, rhs)
            V = np.concatenate([[v_lo], V_int, [v_hi]])
            if american:
                V = np.maximum(V, intrinsic)
        return x, V

    def _far_bc(self, market, T, payoff, american):
        """Asymptotic boundary: discounted payoff at the forward."""
        dfr, dfq = market.discount_curve, market.carry_curve

        def bc(t, S):
            P_r = float(dfr.discount(T) / dfr.discount(t))
            P_q = float(dfq.discount(T) / dfq.discount(t))
            val = P_r * float(payoff(np.array([S * P_q / P_r]))[0])
            if american:
                val = max(val, float(payoff(np.array([S]))[0]))
            return val
        return bc

    def _grid_bounds(self, market, T, sigma, K):
        x0 = math.log(market.spot)
        width = self.n_std * sigma * math.sqrt(T) + abs(market.r(T) - market.q(T)) * T
        lo = min(x0, math.log(K)) - width
        hi = max(x0, math.log(K)) + width
        return lo, hi

    def _value_at_spot(self, x, V, spot):
        return float(CubicSpline(x, V)(math.log(spot)))

    # ------------------------------------------------------------- products
    def _vanilla_like(self, product, market, american=False):
        T = product.expiry
        sigma = market.vol(product.strike, T)
        lo, hi = self._grid_bounds(market, T, sigma, product.strike)
        bc = self._far_bc(market, T, product.payoff, american)
        x, V = self._solve(market, T, sigma, product.payoff, lo, hi, bc, bc, american)
        return self._value_at_spot(x, V, market.spot)

    def _knock_out(self, product, market, payoff, rebate):
        """KO value with rebate paid at hit, payoff conditional on survival."""
        T = product.expiry
        sigma = market.vol(product.strike, T)
        H = product.barrier
        lo, hi = self._grid_bounds(market, T, sigma, product.strike)
        far = self._far_bc(market, T, payoff, False)
        at_barrier = lambda t, S: rebate  # noqa: E731
        if product.barrier_type.is_down:
            x, V = self._solve(market, T, sigma, payoff, math.log(H), max(hi, math.log(H) + 0.5),
                               at_barrier, far)
        else:
            x, V = self._solve(market, T, sigma, payoff, min(lo, math.log(H) - 0.5), math.log(H),
                               far, at_barrier)
        return self._value_at_spot(x, V, market.spot)

    def _price(self, product, market):
        if isinstance(product, BarrierOption):
            if product.is_breached(market.spot):
                if product.barrier_type.is_knock_out:
                    return product.rebate
                return self._vanilla_like(product.vanilla(), market)
            if product.barrier_type.is_knock_out:
                return self._knock_out(product, market, product.payoff, product.rebate)
            # knock-in = vanilla - KO(no rebate) + rebate * PV(survival indicator)
            vanilla = self._vanilla_like(product.vanilla(), market)
            ko = self._knock_out(product, market, product.payoff, 0.0)
            surv = 0.0
            if product.rebate:
                surv = self._knock_out(product, market, lambda S: np.ones_like(S), 0.0)
            return vanilla - ko + product.rebate * surv

        return self._vanilla_like(product, market, american=product.early_exercise)
