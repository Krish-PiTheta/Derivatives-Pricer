"""Yield / discount curves.

All times are year fractions from the valuation date. Continuous compounding
is used for zero rates unless stated otherwise.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

import numpy as np

_EPS_T = 1e-8


class YieldCurve(ABC):
    """Abstract discount curve."""

    @abstractmethod
    def discount(self, t):
        """Discount factor P(0, t). Accepts float or numpy array."""

    def zero_rate(self, t):
        """Continuously compounded zero rate to time t."""
        t = np.maximum(np.asarray(t, dtype=float), _EPS_T)
        return -np.log(self.discount(t)) / t

    def forward_rate(self, t1, t2):
        """Continuously compounded forward rate between t1 and t2."""
        t1 = np.asarray(t1, dtype=float)
        t2 = np.asarray(t2, dtype=float)
        dt = np.maximum(t2 - t1, _EPS_T)
        return np.log(self.discount(t1) / self.discount(t2)) / dt

    def shifted(self, shift: float) -> "YieldCurve":
        """Return a parallel-shifted copy (shift in absolute rate, e.g. 0.0001 = 1bp)."""
        return ShiftedCurve(self, shift)


class FlatCurve(YieldCurve):
    """Flat continuously compounded curve."""

    def __init__(self, rate: float):
        self.rate = float(rate)

    def discount(self, t):
        return np.exp(-self.rate * np.asarray(t, dtype=float))

    def __repr__(self):
        return f"FlatCurve({self.rate:.6f})"


class DiscountCurve(YieldCurve):
    """Curve defined by discount-factor nodes with log-linear interpolation
    (piecewise-constant instantaneous forwards). Flat-forward extrapolation."""

    def __init__(self, times, discount_factors):
        times = np.asarray(times, dtype=float)
        dfs = np.asarray(discount_factors, dtype=float)
        if times.shape != dfs.shape:
            raise ValueError("times and discount_factors must have the same length")
        if np.any(np.diff(times) <= 0):
            raise ValueError("times must be strictly increasing")
        if np.any(dfs <= 0):
            raise ValueError("discount factors must be positive")
        if times[0] > 0:
            times = np.concatenate([[0.0], times])
            dfs = np.concatenate([[1.0], dfs])
        self.times = times
        self.log_dfs = np.log(dfs)

    def discount(self, t):
        t = np.asarray(t, dtype=float)
        log_df = np.interp(t, self.times, self.log_dfs)
        # flat-forward extrapolation beyond last node
        if len(self.times) > 1:
            last_fwd = -(self.log_dfs[-1] - self.log_dfs[-2]) / (self.times[-1] - self.times[-2])
            beyond = t > self.times[-1]
            log_df = np.where(beyond, self.log_dfs[-1] - last_fwd * (t - self.times[-1]), log_df)
        return np.exp(log_df)

    @property
    def nodes(self):
        return self.times.copy(), np.exp(self.log_dfs)

    def __repr__(self):
        return f"DiscountCurve({len(self.times)} nodes, up to {self.times[-1]:.2f}y)"


class ZeroCurve(DiscountCurve):
    """Curve built from continuously compounded zero rates at pillar times."""

    def __init__(self, times, zero_rates):
        times = np.asarray(times, dtype=float)
        zero_rates = np.asarray(zero_rates, dtype=float)
        super().__init__(times, np.exp(-zero_rates * times))


class ShiftedCurve(YieldCurve):
    """Parallel shift of another curve (used for rho / DV01 bumps)."""

    def __init__(self, base: YieldCurve, shift: float):
        self.base = base
        self.shift = float(shift)

    def discount(self, t):
        t = np.asarray(t, dtype=float)
        return self.base.discount(t) * np.exp(-self.shift * t)
