"""NSE option contracts: expiry calendars, settlement dates and pricing on real dates.

* Index options (NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY): European, cash-settled.
  Weekly expiry on the configured weekday (Tuesday since 1 Sep 2025, NIFTY
  only); monthly expiry on the last such weekday of the month. A holiday moves
  the expiry to the previous trading day.
* USDINR options: European, cash-settled in INR at the RBI reference rate.
  Weekly expiry on Friday; monthly final settlement on the last business day
  of the month with the last trading day two business days earlier. Weeklies
  are not listed in the week of the monthly expiry.

Time to expiry is ACT/365 in calendar time from the valuation date-time to the
expiry date at the contract's expiry time (15:30 for index options, 12:30 for
USDINR), so options can be valued intraday, including on expiry day.
"""
from __future__ import annotations

import calendar as _cal
import datetime as dt
import warnings
from dataclasses import dataclass, field

from ..dates import WEEKDAYS, CalendarCoverageWarning, summarise_coverage, to_date
from ..market import FlatCurve, FlatVol, MarketData, AssetClass
from ..products import EuropeanOption, OptionType
from ..pricing import available_engines, make_engine, price as _price
from .conventions import IndiaConventions

DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


@dataclass(frozen=True)
class Expiry:
    underlying: str
    date: dt.date                 # last trading day
    kind: str                     # "weekly" | "monthly"
    settlement_date: dt.date      # final settlement
    note: str = ""                # e.g. "moved from Tue 03-Mar-2026 (Holi)"

    @property
    def label(self) -> str:
        s = f"{self.date:%a %d-%b-%Y} ({self.kind})"
        return s + ("  *" if self.note else "")


def _last_weekday(year, month, weekday):
    last = dt.date(year, month, _cal.monthrange(year, month)[1])
    return last - dt.timedelta(days=(last.weekday() - weekday) % 7)


def _months(start: dt.date, n: int):
    y, m = start.year, start.month
    for _ in range(n):
        yield y, m
        m += 1
        if m > 12:
            y, m = y + 1, 1


def expiries(underlying: str, from_date, months_ahead: int = 4, conventions: IndiaConventions | None = None,
             include_weekly: bool = True):
    """Upcoming expiries (on or after ``from_date``) for an NSE option contract."""
    conv = conventions or IndiaConventions.load()
    spec = conv.spec(underlying)
    cal = conv.calendar(spec["calendar"])
    start = to_date(from_date)
    lag = int(spec.get("final_settlement_lag", 1))
    out: dict[dt.date, Expiry] = {}

    def add(raw: dt.date, kind: str, settle: dt.date | None = None):
        d = cal.adjust(raw, "preceding")
        if d < start:
            return
        note = ""
        if d != raw:
            note = f"moved from {raw:%a %d-%b-%Y} ({cal.holiday_name(raw) or 'non-trading day'})"
        s = settle or cal.advance(d, lag)
        if d not in out or kind == "monthly":
            out[d] = Expiry(spec["name"], d, kind, s, note)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", CalendarCoverageWarning)
        if spec["kind"] == "index":
            wd = WEEKDAYS[spec.get("expiry_weekday", "TUE")]
            monthly = {(y, m): _last_weekday(y, m, wd) for y, m in _months(start, months_ahead + 1)}
            for (y, m), d in monthly.items():
                if spec.get("monthly", True):
                    add(d, "monthly")
            if spec.get("weekly") and include_weekly:
                d = start + dt.timedelta(days=(wd - start.weekday()) % 7)
                end = max(monthly.values())
                while d <= end:
                    if d not in monthly.values():
                        add(d, "weekly")
                    d += dt.timedelta(days=7)
        else:
            offset = int(spec.get("monthly_last_trading_offset", 2))
            monthly_ltd = []
            for y, m in _months(start, months_ahead + 1):
                settle = cal.last_business_day_of_month(y, m)
                ltd = cal.advance(settle, -offset)
                monthly_ltd.append(ltd)
                if spec.get("monthly", True) and ltd >= start:
                    out[ltd] = Expiry(spec["name"], ltd, "monthly", settle)
            if spec.get("weekly") and include_weekly:
                wd = WEEKDAYS[spec.get("weekly_expiry_weekday", "FRI")]
                d = start + dt.timedelta(days=(wd - start.weekday()) % 7)
                end = max(monthly_ltd)
                while d <= end:
                    if not any(d.isocalendar()[:2] == x.isocalendar()[:2] for x in monthly_ltd):
                        add(d, "weekly")
                    d += dt.timedelta(days=7)

    horizon = start + dt.timedelta(days=31 * months_ahead)
    return [e for e in sorted(out.values(), key=lambda e: e.date) if e.date <= horizon]


def find_expiry(underlying: str, expiry_date, conventions: IndiaConventions | None = None) -> Expiry:
    d = to_date(expiry_date)
    for e in expiries(underlying, d, 2, conventions):
        if e.date == d:
            return e
    raise ValueError(f"{d} is not an expiry date for {underlying}")


def _expiry_datetime(spec: dict, d: dt.date) -> dt.datetime:
    hh, mm = (int(x) for x in spec.get("expiry_time", "15:30").split(":"))
    return dt.datetime.combine(d, dt.time(hh, mm))


def year_fraction_to_expiry(valuation: dt.datetime, spec: dict, expiry_date: dt.date) -> float:
    secs = (_expiry_datetime(spec, expiry_date) - valuation).total_seconds()
    return secs / (365.0 * 86400.0)


# ======================================================================= pricing
@dataclass
class NSEOptionResult:
    underlying: str
    option_type: OptionType
    strike: float
    expiry: Expiry
    lots: int
    lot_size: float
    valuation: dt.datetime
    T: float
    engine: str
    price_unit: float              # premium per unit of underlying (INR)
    greeks_unit: dict
    settlement_factor: float
    premium_settlement_date: dt.date
    rates_source: str
    stderr: float | None = None
    warnings: list = field(default_factory=list)

    @property
    def units(self) -> float:
        return self.lots * self.lot_size

    @property
    def price_lot(self) -> float:
        return self.price_unit * self.lot_size

    @property
    def premium(self) -> float:
        return self.price_unit * self.units

    def greeks_lot(self) -> dict:
        return {k: v * self.lot_size for k, v in self.greeks_unit.items()}

    def greeks_total(self) -> dict:
        return {k: v * self.units for k, v in self.greeks_unit.items()}

    @property
    def days_to_expiry(self) -> float:
        return self.T * 365.0


def price_nse_option(underlying: str, expiry_date, strike: float, option_type, spot: float, vol: float,
                     valuation=None, lots: int = 1, market=None, rate: float | None = None,
                     dividend_yield: float | None = None, usd_rate: float | None = None,
                     collateral: str | None = "USD", engine=None, greeks: bool = True,
                     conventions: IndiaConventions | None = None, **engine_settings) -> NSEOptionResult:
    """Price an NSE option on real dates.

    Rates: pass ``market`` (an :class:`IndiaMarket`, built from dated MIBOR OIS
    and USDINR forward quotes) or flat ``rate`` (INR, decimal) and, for USDINR,
    ``usd_rate``. ``dividend_yield`` applies to index options (decimal; defaults
    to the contract's configured yield). ``vol`` is a decimal (0.13 = 13%).
    """
    conv = conventions or IndiaConventions.load()
    spec = conv.spec(underlying)
    ot = OptionType(option_type) if not isinstance(option_type, OptionType) else option_type
    val = valuation or dt.datetime.now()
    if isinstance(val, dt.date) and not isinstance(val, dt.datetime):
        val = dt.datetime.combine(val, dt.time(15, 30))
    msgs = []

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", CalendarCoverageWarning)
        exp = find_expiry(underlying, expiry_date, conv)
        T = year_fraction_to_expiry(val, spec, exp.date)
        if T <= 0:
            raise ValueError(f"{underlying} {exp.date} has expired at {spec.get('expiry_time', '15:30')} "
                             f"on that day (valuation {val:%d-%b-%Y %H:%M})")
        prem_settle = conv.calendar(spec["calendar"]).advance(val.date(), int(spec.get("premium_settlement_lag", 1)))
    msgs += summarise_coverage(caught)

    # ---- market data
    if spec["kind"] == "currency":
        if market is not None:
            md = market.usdinr_market_data(vol, spot=spot, collateral=collateral)
            src = f"INR: {market.discount_source('INR', collateral)}; USD: {market.discount_source('USD', collateral)}"
        else:
            r, rf = (rate if rate is not None else 0.055), (usd_rate if usd_rate is not None else 0.04)
            md = MarketData(spot=spot, discount_curve=FlatCurve(r), carry_curve=FlatCurve(rf),
                            vol_surface=FlatVol(vol), asset_class=AssetClass.FX, name=spec["name"])
            src = f"flat INR {r:.2%}, USD {rf:.2%}"
    else:
        q = dividend_yield if dividend_yield is not None else float(spec.get("default_dividend_yield", 0.0)) / 100
        if market is not None:
            md = market.index_market_data(spot, q, vol, name=spec["name"])
            src = f"INR: {market.discount_source('INR', 'INR')}; dividend yield {q:.2%}"
        else:
            r = rate if rate is not None else 0.055
            md = MarketData(spot=spot, discount_curve=FlatCurve(r), carry_curve=FlatCurve(q),
                            vol_surface=FlatVol(vol), asset_class=AssetClass.EQUITY, name=spec["name"])
            src = f"flat INR {r:.2%}; dividend yield {q:.2%}"

    # ---- settlement timing: payoff paid at final settlement, premium paid at T+lag
    disc = md.discount_curve
    t_set = max((exp.settlement_date - val.date()).days / 365.0, T)
    t_prem = max((prem_settle - val.date()).days / 365.0, 0.0)
    factor = float(disc.discount(t_set) / disc.discount(T) / disc.discount(t_prem))

    product = EuropeanOption(T, 1.0, option_type=ot, strike=float(strike))
    if engine is None:
        engine = available_engines(product)[0]
    eng = make_engine(engine, **engine_settings) if isinstance(engine, str) else engine
    res = _price(product, md, eng, greeks=greeks)
    g = {k: v * factor for k, v in res.greeks.items()}

    return NSEOptionResult(spec["name"], ot, float(strike), exp, int(lots), float(spec["lot_size"]), val, T,
                           res.engine, res.price * factor, g, factor, prem_settle, src,
                           None if res.stderr is None else res.stderr * factor, msgs)


__all__ = ["Expiry", "expiries", "find_expiry", "year_fraction_to_expiry", "NSEOptionResult", "price_nse_option"]
