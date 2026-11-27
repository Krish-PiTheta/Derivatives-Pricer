"""INR curve set on real dates: MIBOR OIS, SOFR OIS and the USDINR forward-implied INR curve."""
from __future__ import annotations

import datetime as dt
import json
import warnings
from pathlib import Path

from ..dates import CalendarCoverageWarning, summarise_coverage, time_from, to_date
from ..market import FlatVol, MarketData, AssetClass, FlatCurve
from ..market.dated import (
    bootstrap_dated_curve, fx_forward_instruments, implied_curve_from_dated_forwards, ois_instruments,
)
from ..market.multicurve import CurrencyCurves, MultiCurveMarket
from .conventions import IndiaConventions

SAMPLE_INR_QUOTES = Path(__file__).with_name("data") / "sample_inr_quotes.json"


class IndiaMarket:
    """INR and USD discount curves on real dates, built with CCIL/FIMMDA conventions.

    * ``inr_ois``: MIBOR OIS (INR collateral / exchange-traded INR discounting)
    * ``usd_ois``: SOFR OIS
    * ``inr_usd``: INR curve implied from USDINR forwards and SOFR (USD collateral)
    """

    def __init__(self, valuation, inr_ois, usd_ois, inr_usd, usdinr_spot, spot_date, instruments, quotes,
                 warnings_=()):
        self.valuation = to_date(valuation)
        self.inr_ois = inr_ois
        self.usd_ois = usd_ois
        self.inr_usd = inr_usd
        self.usdinr_spot = float(usdinr_spot)
        self.spot_date = spot_date
        self.instruments = instruments      # {"MIBOR_OIS": [...], "SOFR_OIS": [...], "USDINR_FWD": [...]}
        self.quotes = quotes
        self.warnings = list(warnings_)

    # ------------------------------------------------------------------ build
    @classmethod
    def from_quotes(cls, quotes: dict, valuation=None, conventions: IndiaConventions | None = None) -> "IndiaMarket":
        """Build from a quotes dict (see ``data/sample_inr_quotes.json``). Rates in %.

        ``valuation`` defaults to the file's ``valuation_date``; quotes are
        treated as observed on that date.
        """
        conv = conventions or IndiaConventions.load()
        val = to_date(valuation or quotes["valuation_date"])
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", CalendarCoverageWarning)
            inr_insts = ois_instruments(val, quotes["MIBOR_OIS"], conv.ois_convention("MIBOR_OIS"),
                                        conv.ois_calendar("MIBOR_OIS"))
            usd_insts = ois_instruments(val, quotes["SOFR_OIS"], conv.ois_convention("SOFR_OIS"),
                                        conv.ois_calendar("SOFR_OIS"))
            try:
                inr_ois = bootstrap_dated_curve(val, inr_insts)
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"MIBOR OIS curve: {exc}") from exc
            try:
                usd_ois = bootstrap_dated_curve(val, usd_insts)
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"SOFR OIS curve: {exc}") from exc
            fx = quotes.get("USDINR", {})
            inr_usd, spot_date, fwd = None, None, []
            if fx.get("forwards"):
                spot_date, fwd = fx_forward_instruments(val, float(fx["spot"]), fx["forwards"],
                                                        conv.fx_convention(), conv.fx_calendar())
                inr_usd = implied_curve_from_dated_forwards(val, float(fx["spot"]), spot_date, fwd,
                                                            usd_ois, inr_ois, known_side="base")
        msgs = summarise_coverage(caught)
        return cls(val, inr_ois, usd_ois, inr_usd, fx.get("spot", float("nan")), spot_date,
                   {"MIBOR_OIS": inr_insts, "SOFR_OIS": usd_insts, "USDINR_FWD": fwd}, quotes, msgs)

    @classmethod
    def sample(cls, valuation=None) -> "IndiaMarket":
        with open(SAMPLE_INR_QUOTES, encoding="utf-8") as fh:
            return cls.from_quotes(json.load(fh), valuation)

    @classmethod
    def from_json(cls, path, valuation=None) -> "IndiaMarket":
        with open(path, encoding="utf-8") as fh:
            return cls.from_quotes(json.load(fh), valuation)

    # ------------------------------------------------------------------ curves
    def discount_curve(self, ccy: str, collateral: str | None = "USD"):
        return self._disc(ccy, collateral)[0]

    def discount_source(self, ccy: str, collateral: str | None = "USD") -> str:
        return self._disc(ccy, collateral)[1]

    def _disc(self, ccy, collateral):
        ccy = ccy.upper()
        if ccy == "USD":
            return self.usd_ois, "SOFR OIS"
        if ccy != "INR":
            raise KeyError(ccy)
        if collateral == "USD" and self.inr_usd is not None:
            return self.inr_usd, "implied from USDINR forwards (USD collateral)"
        return self.inr_ois, "MIBOR OIS"

    def usdinr_forward(self, value_date, collateral: str | None = "USD", spot: float | None = None) -> float:
        """Outright USDINR forward for a value date (from the spot date)."""
        S = self.usdinr_spot if spot is None else spot
        T, ts = time_from(self.valuation, value_date), time_from(self.valuation, self.spot_date)
        inr, usd = self.discount_curve("INR", collateral), self.usd_ois
        return S * float(usd.discount(T) / usd.discount(ts)) / float(inr.discount(T) / inr.discount(ts))

    # ------------------------------------------------------------------ MarketData
    def usdinr_market_data(self, vol, spot: float | None = None, collateral: str | None = "USD") -> MarketData:
        vs = FlatVol(vol) if isinstance(vol, (int, float)) else vol
        return MarketData(spot=float(self.usdinr_spot if spot is None else spot),
                          discount_curve=self.discount_curve("INR", collateral), carry_curve=self.usd_ois,
                          vol_surface=vs, asset_class=AssetClass.FX, name="USDINR")

    def index_market_data(self, spot: float, dividend_yield: float, vol, name: str = "") -> MarketData:
        """Index options are exchange-cleared in INR: discount on MIBOR OIS, flat dividend yield."""
        vs = FlatVol(vol) if isinstance(vol, (int, float)) else vol
        return MarketData(spot=float(spot), discount_curve=self.inr_ois, carry_curve=FlatCurve(dividend_yield),
                          vol_surface=vs, asset_class=AssetClass.EQUITY, name=name)

    def to_multicurve(self) -> MultiCurveMarket:
        """Expose the dated curves as a MultiCurveMarket (USD collateral) for the GUI's multi-curve mode."""
        cur = {"USD": CurrencyCurves("USD", "SOFR", self.usd_ois),
               "INR": CurrencyCurves("INR", "MIBOR", self.inr_ois)}
        implied = {("INR", "USD"): self.inr_usd} if self.inr_usd is not None else {}
        return MultiCurveMarket(cur, {"USDINR": self.usdinr_spot}, implied, "USD")

    def __repr__(self):
        return f"IndiaMarket({self.valuation}, USDINR {self.usdinr_spot})"


__all__ = ["IndiaMarket", "SAMPLE_INR_QUOTES"]
