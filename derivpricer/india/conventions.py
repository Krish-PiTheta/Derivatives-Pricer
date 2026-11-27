"""Loader for the Indian market configuration (calendars, contract specs, conventions)."""
from __future__ import annotations

import json
from pathlib import Path

from ..dates import Calendar
from ..market.dated import FXForwardConvention, OISConvention

DEFAULT_CONFIG = Path(__file__).with_name("data") / "india_market.json"


class IndiaConventions:
    """Holds ``india_market.json``. Load a different file to change holidays or contract specs."""

    def __init__(self, data: dict, path: Path | None = None):
        self.data = data
        self.path = path
        self._calendars: dict[str, Calendar] = {}

    @classmethod
    def load(cls, path=None) -> "IndiaConventions":
        p = Path(path) if path else DEFAULT_CONFIG
        with open(p, encoding="utf-8") as fh:
            return cls(json.load(fh), p)

    # ------------------------------------------------------------ calendars
    def calendar(self, name: str) -> Calendar:
        if name not in self._calendars:
            spec = self.data["calendars"][name]
            hol = {}
            if spec.get("base"):
                hol.update(self.calendar(spec["base"]).holidays)
            hol.update(spec.get("holidays", {}))
            self._calendars[name] = Calendar(name, hol, years=spec.get("years", []),
                                             description=spec.get("description", ""))
        return self._calendars[name]

    def joint_calendar(self, names) -> Calendar:
        cals = [self.calendar(n) for n in names]
        out = cals[0]
        for c in cals[1:]:
            out = out.join(c, "+".join(names))
        return out

    # ------------------------------------------------------------ contracts
    def index_names(self):
        return [k for k in self.data["index_options"] if not k.startswith("_")]

    def currency_names(self):
        return [k for k in self.data["currency_options"] if not k.startswith("_")]

    def contracts(self):
        return self.index_names() + self.currency_names()

    def is_currency(self, underlying: str) -> bool:
        return underlying.upper() in self.data["currency_options"]

    def spec(self, underlying: str) -> dict:
        u = underlying.upper()
        for group in ("index_options", "currency_options"):
            if u in self.data[group]:
                return dict(self.data[group][u], name=u, kind="currency" if group == "currency_options" else "index")
        raise KeyError(f"No NSE contract specification for {underlying!r}; known: {self.contracts()}")

    # ------------------------------------------------------------ rates
    def ois_convention(self, name: str = "MIBOR_OIS") -> OISConvention:
        return OISConvention.from_dict(self.data["rates"][name])

    def ois_calendar(self, name: str = "MIBOR_OIS") -> Calendar:
        return self.calendar(self.data["rates"][name]["calendar"])

    def fx_convention(self, name: str = "USDINR_FX") -> FXForwardConvention:
        return FXForwardConvention.from_dict(self.data["rates"][name])

    def fx_calendar(self, name: str = "USDINR_FX") -> Calendar:
        return self.joint_calendar(self.data["rates"][name]["calendars"])

    @property
    def market_hours(self) -> dict:
        return self.data.get("market_hours", {"open": "09:15", "close": "15:30"})
