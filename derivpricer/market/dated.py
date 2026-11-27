"""Dated curve construction: OIS curves and FX-implied curves on real dates.

Instruments carry real dates (trade, spot, payment) generated from a
business-day calendar and market conventions; accruals use the instrument's
day count. Curves are returned on the library's time axis: ACT/365F years
from the valuation date, so they plug straight into ``MarketData`` and every
engine.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import brentq

from ..dates import (
    BusinessDayConvention, Calendar, DayCount, add_tenor, parse_tenor, schedule, time_from,
    to_date, year_fraction,
)
from .curves import DiscountCurve, YieldCurve


# ======================================================================= conventions
@dataclass(frozen=True)
class OISConvention:
    """Market conventions for an overnight-index swap."""
    index: str
    day_count: DayCount = DayCount.ACT_365F
    spot_lag: int = 1                      # business days from trade to start
    business_day: BusinessDayConvention = BusinessDayConvention.MODIFIED_FOLLOWING
    short_max_years: float = 1.0           # tenors up to this pay once, at maturity
    long_freq_months: int = 6              # payment frequency beyond it
    end_of_month: bool = False

    @classmethod
    def from_dict(cls, d: dict) -> "OISConvention":
        return cls(index=d.get("index", "OIS"), day_count=DayCount(d.get("day_count", "ACT/365F")),
                   spot_lag=int(d.get("spot_lag", 1)),
                   business_day=BusinessDayConvention(d.get("business_day", "modified_following")),
                   short_max_years=float(d.get("short_max_years", 1.0)),
                   long_freq_months=int(d.get("long_freq_months", 6)),
                   end_of_month=bool(d.get("end_of_month", False)))


@dataclass(frozen=True)
class FXForwardConvention:
    spot_lag: int = 2
    business_day: BusinessDayConvention = BusinessDayConvention.MODIFIED_FOLLOWING
    points_divisor: float = 100.0          # quote-currency units per forward point (USDINR: paise)

    @classmethod
    def from_dict(cls, d: dict) -> "FXForwardConvention":
        return cls(spot_lag=int(d.get("spot_lag", 2)),
                   business_day=BusinessDayConvention(d.get("business_day", "modified_following")),
                   points_divisor=float(d.get("points_divisor", 100.0)))


# ======================================================================= instruments
@dataclass(frozen=True)
class DatedDeposit:
    """Simple-rate deposit / overnight fixing from ``start`` to ``end``."""
    start: object
    end: object
    rate: float
    day_count: DayCount = DayCount.ACT_365F
    label: str = ""

    def pillar_date(self):
        return self.end


@dataclass(frozen=True)
class DatedOIS:
    """Par OIS with explicit accrual periods (payment on each period end)."""
    periods: tuple            # ((start, end), ...)
    rate: float
    day_count: DayCount = DayCount.ACT_365F
    label: str = ""

    @property
    def start(self):
        return self.periods[0][0]

    @property
    def end(self):
        return self.periods[-1][1]

    def pillar_date(self):
        return self.end


def ois_instruments(valuation, quotes, conv: OISConvention, cal: Calendar):
    """Build dated OIS instruments from quotes [{"tenor": "3M", "rate": 5.45}, ...] (rates in %).

    "ON" (overnight) is a deposit from the valuation date to the next business
    day. Other tenors start at spot (valuation + spot_lag business days).
    """
    val = to_date(valuation)
    spot = cal.advance(val, conv.spot_lag) if conv.spot_lag else cal.adjust(val, "following")
    out = []
    for q in quotes:
        tenor, rate = q["tenor"].upper(), float(q["rate"]) / 100.0
        if tenor in ("ON", "O/N"):
            out.append(DatedDeposit(val, cal.advance(val, 1), rate, conv.day_count, "ON"))
            continue
        end = cal.adjust(add_tenor(spot, tenor, conv.end_of_month), conv.business_day)
        n, unit = parse_tenor(tenor)
        years = {"D": n / 365, "W": 7 * n / 365, "M": n / 12, "Y": n}[unit]
        freq = None if years <= conv.short_max_years + 1e-9 else conv.long_freq_months
        periods = tuple(schedule(spot, end, freq, cal, conv.business_day, conv.end_of_month))
        out.append(DatedOIS(periods, rate, conv.day_count, tenor))
    return out


# ======================================================================= bootstrap
def _residual(inst, curve: YieldCurve, val) -> float:
    if isinstance(inst, DatedDeposit):
        tau = year_fraction(inst.start, inst.end, inst.day_count)
        p0 = float(curve.discount(time_from(val, inst.start)))
        p1 = float(curve.discount(time_from(val, inst.end)))
        return (p0 / p1 - 1.0) / tau - inst.rate
    if isinstance(inst, DatedOIS):
        annuity = sum(year_fraction(s, e, inst.day_count) * float(curve.discount(time_from(val, e)))
                      for s, e in inst.periods)
        float_leg = float(curve.discount(time_from(val, inst.start)) - curve.discount(time_from(val, inst.end)))
        return inst.rate * annuity - float_leg
    raise TypeError(f"Unsupported dated instrument {inst!r}")


def bootstrap_dated_curve(valuation, instruments) -> DiscountCurve:
    """Sequential bootstrap: one pillar per instrument at its end date, log-linear DFs."""
    val = to_date(valuation)
    insts = sorted(instruments, key=lambda i: to_date(i.pillar_date()))
    times, dfs = [0.0], [1.0]
    for inst in insts:
        T = time_from(val, inst.pillar_date())
        if T <= times[-1] + 1e-12:
            raise ValueError(f"Instrument {getattr(inst, 'label', inst)} ends on or before an earlier pillar")
        # A start date beyond the last pillar (e.g. T+2 spot after a 1-day ON fixing) is
        # interpolated log-linearly inside the new segment, which the root-finder handles.

        def f(log_df):
            return _residual(inst, DiscountCurve(times + [T], dfs + [float(np.exp(log_df))]), val)

        log_df = brentq(f, -1.0 * T - 1.0, 0.10 * T + 0.05, xtol=1e-15)
        times.append(T)
        dfs.append(float(np.exp(log_df)))
    return DiscountCurve(times, dfs)


def dated_ois_par_rate(curve: YieldCurve, valuation, inst: DatedOIS) -> float:
    val = to_date(valuation)
    annuity = sum(year_fraction(s, e, inst.day_count) * float(curve.discount(time_from(val, e)))
                  for s, e in inst.periods)
    return float(curve.discount(time_from(val, inst.start)) - curve.discount(time_from(val, inst.end))) / annuity


# ======================================================================= FX-implied curve
@dataclass(frozen=True)
class DatedFXForward:
    tenor: str
    settle: object      # forward value date
    outright: float


def fx_forward_instruments(valuation, spot: float, quotes, conv: FXForwardConvention, cal: Calendar):
    """Dated forwards from quotes [{"tenor": "1M", "outright": 88.9} | {"tenor": "1M", "points": 41.7}].

    Returns (spot_date, [DatedFXForward]). ``points`` are added to spot after
    dividing by ``conv.points_divisor``.
    """
    val = to_date(valuation)
    spot_date = cal.advance(val, conv.spot_lag)
    out = []
    for q in quotes:
        if "outright" in q:
            F = float(q["outright"])
        elif "points" in q:
            F = spot + float(q["points"]) / conv.points_divisor
        else:
            raise ValueError(f"FX forward quote needs 'outright' or 'points': {q}")
        settle = cal.adjust(add_tenor(spot_date, q["tenor"]), conv.business_day)
        out.append(DatedFXForward(q["tenor"].upper(), settle, F))
    return spot_date, out


def implied_curve_from_dated_forwards(valuation, spot: float, spot_date, forwards, known_curve: YieldCurve,
                                      unknown_short_curve: YieldCurve, known_side: str) -> DiscountCurve:
    """Discount curve of the unknown currency implied by dated FX forwards.

    Pair BASE/QUOTE with forwards between the spot date and each value date:
    ``F(T) = S * [P_base(T)/P_base(t_s)] / [P_quote(T)/P_quote(t_s)]``.
    The unknown curve's discount factor to the spot date is taken from
    ``unknown_short_curve`` (its OIS curve); beyond that, everything comes
    from the forwards.
    """
    val = to_date(valuation)
    ts = time_from(val, spot_date)
    Pk_s = float(known_curve.discount(ts))
    Pu_s = float(unknown_short_curve.discount(ts))
    times, dfs = [ts], [Pu_s]
    for f in sorted(forwards, key=lambda x: to_date(x.settle)):
        T = time_from(val, f.settle)
        Pk_T = float(known_curve.discount(T))
        if known_side == "base":      # e.g. USDINR, USD known -> INR = quote
            P = Pu_s * (spot / f.outright) * (Pk_T / Pk_s)
        elif known_side == "quote":   # e.g. EURUSD, USD known -> EUR = base
            P = Pu_s * (f.outright / spot) * (Pk_T / Pk_s)
        else:
            raise ValueError("known_side must be 'base' or 'quote'")
        times.append(T)
        dfs.append(P)
    return DiscountCurve(times, dfs)


__all__ = [
    "OISConvention", "FXForwardConvention", "DatedDeposit", "DatedOIS", "DatedFXForward",
    "ois_instruments", "bootstrap_dated_curve", "dated_ois_par_rate",
    "fx_forward_instruments", "implied_curve_from_dated_forwards",
]
