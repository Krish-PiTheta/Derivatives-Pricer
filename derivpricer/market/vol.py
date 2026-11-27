"""Implied volatility surfaces."""
from __future__ import annotations

from abc import ABC, abstractmethod

import numpy as np


class VolSurface(ABC):
    """Black implied volatility as a function of strike and expiry (years)."""

    @abstractmethod
    def vol(self, strike: float, expiry: float) -> float:
        ...

    def shifted(self, shift: float) -> "VolSurface":
        """Parallel shift in absolute vol (0.01 = 1 vol point)."""
        return ShiftedVol(self, shift)


class FlatVol(VolSurface):
    def __init__(self, sigma: float):
        if sigma <= 0:
            raise ValueError("volatility must be positive")
        self.sigma = float(sigma)

    def vol(self, strike, expiry):
        return self.sigma

    def __repr__(self):
        return f"FlatVol({self.sigma:.4f})"


class GridVolSurface(VolSurface):
    """Vol grid on (expiry x strike).

    Interpolation: linear in strike on each expiry slice, linear in total
    variance (sigma^2 * T) across expiries. Flat extrapolation in strike,
    flat vol extrapolation in expiry.
    """

    def __init__(self, strikes, expiries, vols):
        self.strikes = np.asarray(strikes, dtype=float)
        self.expiries = np.asarray(expiries, dtype=float)
        self.vols = np.asarray(vols, dtype=float)
        if self.vols.shape != (len(self.expiries), len(self.strikes)):
            raise ValueError("vols must have shape (len(expiries), len(strikes))")
        if np.any(self.vols <= 0):
            raise ValueError("vols must be positive")

    def _slice_vol(self, i, strike):
        return float(np.interp(strike, self.strikes, self.vols[i]))

    def vol(self, strike, expiry):
        T = self.expiries
        if expiry <= T[0]:
            return self._slice_vol(0, strike)
        if expiry >= T[-1]:
            return self._slice_vol(-1, strike)
        j = int(np.searchsorted(T, expiry))
        t0, t1 = T[j - 1], T[j]
        v0, v1 = self._slice_vol(j - 1, strike), self._slice_vol(j, strike)
        w0, w1 = v0 * v0 * t0, v1 * v1 * t1
        w = w0 + (w1 - w0) * (expiry - t0) / (t1 - t0)
        return float(np.sqrt(max(w, 1e-12) / expiry))


class ShiftedVol(VolSurface):
    def __init__(self, base: VolSurface, shift: float):
        self.base = base
        self.shift = float(shift)

    def vol(self, strike, expiry):
        return max(self.base.vol(strike, expiry) + self.shift, 1e-6)
