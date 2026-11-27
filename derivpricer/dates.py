"""Dates, business-day calendars, tenors, day counts and schedules.

Currency-agnostic building blocks for dated (rather than year-fraction)
pricing. Market-specific holiday data and conventions live in configuration
files (see ``derivpricer/india``).
"""
from __future__ import annotations

import calendar as _cal
import datetime as dt
import re
import warnings
from enum import Enum

Date = dt.date

WEEKDAYS = {"MON": 0, "TUE": 1, "WED": 2, "THU": 3, "FRI": 4, "SAT": 5, "SUN": 6}


class CalendarCoverageWarning(UserWarning):
    """A date falls outside the years for which a calendar has holiday data."""

    def __init__(self, calendar: str = "", year: int = 0):
        super().__init__(f"Calendar {calendar} has no holiday data for {year}; only weekends are excluded")
        self.calendar, self.year = calendar, year


def summarise_coverage(caught) -> list[str]:
    """Collapse recorded CalendarCoverageWarnings into one line per calendar."""
    by_cal: dict[str, set] = {}
    for w in caught:
        m = getattr(w, "message", w)
        if isinstance(m, CalendarCoverageWarning):
            by_cal.setdefault(m.calendar, set()).add(m.year)
    out = []
    for name, yrs in sorted(by_cal.items()):
        ys = sorted(yrs)
        span = str(ys[0]) if len(ys) == 1 else f"{ys[0]}–{ys[-1]}"
        out.append(f"{name}: no holiday data for {span} (weekends only); add these years to the calendar file")
    return out


def to_date(x) -> Date:
    if isinstance(x, dt.datetime):
        return x.date()
    if isinstance(x, dt.date):
        return x
    return dt.date.fromisoformat(str(x))


class BusinessDayConvention(str, Enum):
    UNADJUSTED = "unadjusted"
    FOLLOWING = "following"
    MODIFIED_FOLLOWING = "modified_following"
    PRECEDING = "preceding"
    MODIFIED_PRECEDING = "modified_preceding"


class DayCount(str, Enum):
    ACT_365F = "ACT/365F"
    ACT_360 = "ACT/360"
    ACT_364 = "ACT/364"
    THIRTY_360 = "30/360"


# ======================================================================= calendar
class Calendar:
    """Weekend days plus a set of holidays.

    ``years`` lists the years for which the holiday list is complete. Dates
    outside them are treated as weekends-only and trigger a
    :class:`CalendarCoverageWarning` (once per calendar and year).
    """

    def __init__(self, name: str, holidays=None, weekend=(5, 6), years=None, description: str = ""):
        self.name = name
        self.holidays: dict[Date, str] = {to_date(d): n for d, n in (holidays or {}).items()}
        self.weekend = frozenset(weekend)
        self.years = frozenset(years) if years is not None else frozenset(d.year for d in self.holidays)
        self.description = description
        self._warned: set[int] = set()

    # -------------------------------------------------------------- queries
    def covers(self, d) -> bool:
        return to_date(d).year in self.years

    def _check(self, d: Date):
        if self.years and d.year not in self.years and d.year not in self._warned:
            self._warned.add(d.year)
            warnings.warn(CalendarCoverageWarning(self.name, d.year), stacklevel=3)

    def is_holiday(self, d) -> bool:
        return to_date(d) in self.holidays

    def holiday_name(self, d) -> str | None:
        return self.holidays.get(to_date(d))

    def is_business_day(self, d) -> bool:
        d = to_date(d)
        self._check(d)
        return d.weekday() not in self.weekend and d not in self.holidays

    def holidays_between(self, start, end):
        start, end = to_date(start), to_date(end)
        return sorted((d, n) for d, n in self.holidays.items() if start <= d <= end)

    # -------------------------------------------------------------- moves
    def adjust(self, d, convention=BusinessDayConvention.FOLLOWING) -> Date:
        d = to_date(d)
        conv = BusinessDayConvention(convention)
        if conv is BusinessDayConvention.UNADJUSTED or self.is_business_day(d):
            return d
        if conv in (BusinessDayConvention.FOLLOWING, BusinessDayConvention.MODIFIED_FOLLOWING):
            out = self._roll(d, +1)
            if conv is BusinessDayConvention.MODIFIED_FOLLOWING and out.month != d.month:
                out = self._roll(d, -1)
            return out
        out = self._roll(d, -1)
        if conv is BusinessDayConvention.MODIFIED_PRECEDING and out.month != d.month:
            out = self._roll(d, +1)
        return out

    def _roll(self, d: Date, step: int) -> Date:
        while not self.is_business_day(d):
            d += dt.timedelta(days=step)
        return d

    def advance(self, d, n: int) -> Date:
        """Move ``n`` business days (n may be negative). n=0 rolls forward to a business day."""
        d = to_date(d)
        if n == 0:
            return self._roll(d, +1)
        step = 1 if n > 0 else -1
        for _ in range(abs(n)):
            d += dt.timedelta(days=step)
            d = self._roll(d, step)
        return d

    def business_days_between(self, start, end) -> int:
        """Business days in (start, end]."""
        start, end = to_date(start), to_date(end)
        n, d = 0, start
        while d < end:
            d += dt.timedelta(days=1)
            n += self.is_business_day(d)
        return n

    def last_business_day_of_month(self, year: int, month: int) -> Date:
        return self._roll(Date(year, month, _cal.monthrange(year, month)[1]), -1)

    def join(self, other: "Calendar", name: str | None = None) -> "Calendar":
        """Union calendar: a holiday in either is a holiday in both."""
        hol = dict(self.holidays)
        hol.update(other.holidays)
        years = (self.years & other.years) if (self.years and other.years) else (self.years or other.years)
        return Calendar(name or f"{self.name}+{other.name}", hol, self.weekend | other.weekend, years)

    def __repr__(self):
        yrs = ",".join(str(y) for y in sorted(self.years)) or "none"
        return f"Calendar({self.name}, {len(self.holidays)} holidays, years {yrs})"


WEEKENDS_ONLY = Calendar("WEEKENDS", years=())


# ======================================================================= tenors
_TENOR = re.compile(r"^\s*(\d+)\s*([DWMY])\s*$", re.IGNORECASE)


def parse_tenor(tenor: str):
    """'3M' -> (3, 'M'). 'ON'/'O/N' -> (1, 'D'); 'TN' -> (2, 'D')."""
    t = tenor.strip().upper().replace("/", "")
    if t == "ON":
        return 1, "D"
    if t == "TN":
        return 2, "D"
    m = _TENOR.match(t)
    if not m:
        raise ValueError(f"Bad tenor {tenor!r}; use e.g. 1D, 2W, 3M, 5Y, ON")
    return int(m.group(1)), m.group(2).upper()


def add_months(d: Date, months: int, end_of_month: bool = False) -> Date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    last = _cal.monthrange(y, m)[1]
    day = last if (end_of_month and d.day == _cal.monthrange(d.year, d.month)[1]) else min(d.day, last)
    return Date(y, m, day)


def add_tenor(d, tenor: str, end_of_month: bool = False) -> Date:
    """Calendar-unadjusted date ``tenor`` after ``d``."""
    d = to_date(d)
    n, unit = parse_tenor(tenor)
    if unit == "D":
        return d + dt.timedelta(days=n)
    if unit == "W":
        return d + dt.timedelta(weeks=n)
    if unit == "M":
        return add_months(d, n, end_of_month)
    return add_months(d, 12 * n, end_of_month)


def tenor_in_years(tenor: str) -> float:
    n, unit = parse_tenor(tenor)
    return {"D": n / 365.0, "W": 7 * n / 365.0, "M": n / 12.0, "Y": float(n)}[unit]


# ======================================================================= day counts
def year_fraction(d1, d2, day_count=DayCount.ACT_365F) -> float:
    d1, d2 = to_date(d1), to_date(d2)
    dc = DayCount(day_count)
    days = (d2 - d1).days
    if dc is DayCount.ACT_365F:
        return days / 365.0
    if dc is DayCount.ACT_360:
        return days / 360.0
    if dc is DayCount.ACT_364:
        return days / 364.0
    # 30/360 (bond basis)
    D1, D2 = min(d1.day, 30), d2.day
    if D1 == 30 and D2 == 31:
        D2 = 30
    return ((d2.year - d1.year) * 360 + (d2.month - d1.month) * 30 + (D2 - D1)) / 360.0


def time_from(valuation, d) -> float:
    """Curve time (ACT/365F) from the valuation date: the library's time axis for dated curves."""
    return year_fraction(valuation, d, DayCount.ACT_365F)


# ======================================================================= schedules
def schedule(start, end, freq_months: int | None, cal: Calendar,
             convention=BusinessDayConvention.MODIFIED_FOLLOWING, end_of_month: bool = False):
    """Accrual periods [(accrual_start, accrual_end), ...] from ``start`` to ``end``.

    Generated backward from ``end`` (short front stub). ``freq_months=None``
    gives a single period. Period ends are business-day adjusted; ``end`` is
    expected to be adjusted already.
    """
    start, end = to_date(start), to_date(end)
    if end <= start:
        raise ValueError("schedule end must be after start")
    if not freq_months:
        return [(start, end)]
    unadj = [end]
    k = 1
    while True:
        d = add_months(end, -freq_months * k, end_of_month)
        if d <= start + dt.timedelta(days=7):   # avoid a tiny stub: merge into the first period
            break
        unadj.append(d)
        k += 1
    dates = [start] + [cal.adjust(d, convention) for d in reversed(unadj[1:])] + [end]
    return list(zip(dates[:-1], dates[1:]))


__all__ = [
    "Date", "WEEKDAYS", "CalendarCoverageWarning", "summarise_coverage", "to_date", "BusinessDayConvention", "DayCount",
    "Calendar", "WEEKENDS_ONLY", "parse_tenor", "add_months", "add_tenor", "tenor_in_years",
    "year_fraction", "time_from", "schedule",
]
