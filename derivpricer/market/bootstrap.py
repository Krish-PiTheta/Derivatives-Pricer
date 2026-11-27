"""Single-curve bootstrapper from deposits and par swaps.

Phase 1 uses year-fraction tenors and a single curve for projection and
discounting. Multi-curve (OIS discounting + IBOR/RFR projection) with real
calendars and day counts arrives with the rates phase.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import brentq

from .curves import DiscountCurve


@dataclass(frozen=True)
class Deposit:
    tenor: float  # years
    rate: float   # simple rate, e.g. 0.05

    def kind(self):
        return "Deposit"


@dataclass(frozen=True)
class Swap:
    tenor: float          # years
    rate: float           # par fixed rate
    fixed_freq: int = 1   # payments per year

    def kind(self):
        return "Swap"


def bootstrap_curve(instruments) -> DiscountCurve:
    """Bootstrap a DiscountCurve (log-linear DF interpolation).

    Instruments are sorted by tenor; each one adds a pillar whose discount
    factor reprices it exactly.
    """
    instruments = sorted(instruments, key=lambda x: x.tenor)
    times = [0.0]
    dfs = [1.0]

    for inst in instruments:
        T = float(inst.tenor)
        if T <= times[-1]:
            raise ValueError(f"Duplicate or non-increasing tenor {T}")

        if isinstance(inst, Deposit):
            df_T = 1.0 / (1.0 + inst.rate * T)
        elif isinstance(inst, Swap):
            freq = inst.fixed_freq
            n = int(round(T * freq))
            pay_times = np.arange(1, n + 1) / freq
            if abs(pay_times[-1] - T) > 1e-9:
                pay_times = np.append(pay_times[pay_times < T - 1e-9], T)
            accruals = np.diff(np.concatenate([[0.0], pay_times]))

            def par_error(df_last):
                curve = DiscountCurve(times + [T], dfs + [df_last])
                annuity = np.sum(accruals * curve.discount(pay_times))
                return inst.rate * annuity - (1.0 - df_last)

            df_T = brentq(par_error, 1e-6, 1.5, xtol=1e-14)
        else:
            raise TypeError(f"Unsupported instrument {inst!r}")

        times.append(T)
        dfs.append(df_T)

    return DiscountCurve(times, dfs)


def par_swap_rate(curve, tenor: float, fixed_freq: int = 1) -> float:
    """Par swap rate implied by a curve (single-curve)."""
    n = int(round(tenor * fixed_freq))
    pay_times = np.arange(1, n + 1) / fixed_freq
    accruals = np.diff(np.concatenate([[0.0], pay_times]))
    annuity = np.sum(accruals * curve.discount(pay_times))
    return float((1.0 - curve.discount(tenor)) / annuity)
