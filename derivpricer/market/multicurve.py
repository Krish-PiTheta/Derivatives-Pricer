"""Multi-curve framework: OIS discounting, IBOR projection and FX-implied curves.

For each currency the builder produces:

* an **OIS discount curve** bootstrapped from overnight-index deposits and OIS
  swaps (USD SOFR, EUR €STR, JPY TONA, INR MIBOR);
* zero or more **projection curves** for term indices (e.g. EURIBOR 6M,
  TIBOR 6M), bootstrapped from fixings, FRAs and IBOR swaps *with the OIS curve
  used for discounting* (the post-2008 dual-curve set-up);
* **FX-implied (collateral) discount curves**: with USD collateral, a cash flow
  in EUR, JPY or INR is discounted on the curve implied by the FX forward
  market against USD SOFR, not on its own OIS curve. The gap between the two is
  the cross-currency basis.

``MultiCurveMarket`` holds all of this and hands out ``MarketData`` objects
with the right domestic and foreign curves for a given FX pair and collateral,
so every existing engine (analytic, tree, FD, MC) and the bump Greeks work
unchanged.

Phase 1 conventions still apply: times are year fractions, spot lag and
day-count differences are ignored. Real dates, calendars and day counts arrive
with the rates phase (QuantLib).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy.optimize import brentq

from .bootstrap import Deposit, Swap, bootstrap_curve
from .curves import DiscountCurve, YieldCurve
from .market_data import AssetClass, MarketData
from .vol import FlatVol, VolSurface

SAMPLE_QUOTES_PATH = Path(__file__).with_name("data") / "sample_multicurve_quotes.json"


# ============================================================== instruments
@dataclass(frozen=True)
class OISSwap:
    """Par OIS swap: fixed leg vs compounded overnight rate."""
    tenor: float
    rate: float
    fixed_freq: int = 1

    @property
    def pillar(self):
        return self.tenor


@dataclass(frozen=True)
class IborFixing:
    """Term-index fixing (spot-starting deposit at the index rate)."""
    tenor: float
    rate: float

    @property
    def pillar(self):
        return self.tenor


@dataclass(frozen=True)
class FRA:
    """Forward rate agreement on the index from ``start`` to ``end``."""
    start: float
    end: float
    rate: float

    @property
    def pillar(self):
        return self.end

    @property
    def tenor(self):
        return self.end


@dataclass(frozen=True)
class IborSwap:
    """Par swap: fixed leg vs the term index, discounted on the OIS curve."""
    tenor: float
    rate: float
    fixed_freq: int = 1
    float_freq: int = 2

    @property
    def pillar(self):
        return self.tenor


@dataclass(frozen=True)
class FXForward:
    """Outright FX forward (quote-currency units per 1 base-currency unit)."""
    tenor: float
    outright: float


# ============================================================== helpers
def _schedule(T: float, freq: int):
    """Payment times and accruals for a leg with ``freq`` payments a year."""
    n = max(int(round(T * freq)), 1)
    pay = np.arange(1, n + 1) / freq
    if abs(pay[-1] - T) > 1e-9:
        pay = np.append(pay[pay < T - 1e-9], T)
    acc = np.diff(np.concatenate([[0.0], pay]))
    return pay, acc


def ibor_forward(projection: YieldCurve, start, end):
    """Simple forward rate of the index between ``start`` and ``end``."""
    start = np.asarray(start, dtype=float)
    end = np.asarray(end, dtype=float)
    return (projection.discount(start) / projection.discount(end) - 1.0) / (end - start)


def ois_par_rate(discount: YieldCurve, tenor: float, fixed_freq: int = 1) -> float:
    pay, acc = _schedule(tenor, fixed_freq)
    annuity = np.sum(acc * discount.discount(pay))
    return float((1.0 - discount.discount(tenor)) / annuity)


def ibor_par_swap_rate(projection: YieldCurve, discount: YieldCurve, tenor: float,
                       fixed_freq: int = 1, float_freq: int = 2) -> float:
    """Par rate of a fixed-vs-IBOR swap: projection on one curve, discounting on another."""
    fpay, facc = _schedule(tenor, fixed_freq)
    annuity = np.sum(facc * discount.discount(fpay))
    lpay, lacc = _schedule(tenor, float_freq)
    lstart = lpay - lacc
    fwd = ibor_forward(projection, lstart, lpay)
    float_pv = np.sum(lacc * fwd * discount.discount(lpay))
    return float(float_pv / annuity)


# ============================================================== bootstrappers
def bootstrap_ois_curve(instruments) -> DiscountCurve:
    """OIS discount curve from deposits and par OIS swaps.

    A par OIS's floating leg is worth ``1 - P(T)`` on its own curve, so the
    bootstrap is the same as the single-curve one.
    """
    converted = []
    for inst in instruments:
        if isinstance(inst, OISSwap):
            converted.append(Swap(inst.tenor, inst.rate, inst.fixed_freq))
        elif isinstance(inst, (Deposit, Swap)):
            converted.append(inst)
        else:
            raise TypeError(f"Unsupported OIS instrument {inst!r}")
    return bootstrap_curve(converted)


def _projection_residual(inst, proj: YieldCurve, disc: YieldCurve) -> float:
    if isinstance(inst, IborFixing):
        return float(ibor_forward(proj, 0.0, inst.tenor)) - inst.rate
    if isinstance(inst, FRA):
        return float(ibor_forward(proj, inst.start, inst.end)) - inst.rate
    if isinstance(inst, IborSwap):
        return ibor_par_swap_rate(proj, disc, inst.tenor, inst.fixed_freq, inst.float_freq) - inst.rate
    raise TypeError(f"Unsupported projection instrument {inst!r}")


def bootstrap_projection_curve(instruments, discount_curve: YieldCurve) -> DiscountCurve:
    """Projection (forwarding) curve for a term index, given an OIS discount curve.

    The curve is stored as pseudo discount factors with log-linear
    interpolation; only ratios of them (forward rates) are meaningful.
    """
    instruments = sorted(instruments, key=lambda x: x.pillar)
    times, dfs = [0.0], [1.0]
    for inst in instruments:
        T = float(inst.pillar)
        if T <= times[-1] + 1e-12:
            raise ValueError(f"Duplicate or non-increasing pillar {T}")
        if isinstance(inst, FRA) and inst.start >= inst.end:
            raise ValueError("FRA start must be before its end")

        def f(log_df):
            curve = DiscountCurve(times + [T], dfs + [float(np.exp(log_df))])
            return _projection_residual(inst, curve, discount_curve)

        # bracket in log-DF: rates between roughly -10% and +100%
        log_df = brentq(f, -1.0 * T - 1.0, 0.10 * T + 0.05, xtol=1e-15)
        times.append(T)
        dfs.append(float(np.exp(log_df)))
    return DiscountCurve(times, dfs)


def implied_curve_from_fx_forwards(spot: float, forwards, known_curve: YieldCurve,
                                   known_side: str) -> DiscountCurve:
    """Discount curve of one currency implied by FX forwards and the other currency's curve.

    The pair is BASE/QUOTE with ``F(T) = S * P_base(T) / P_quote(T)``.

    * ``known_side="quote"`` (e.g. EURUSD, USD known): returns the base (EUR) curve.
    * ``known_side="base"``  (e.g. USDINR, USD known): returns the quote (INR) curve.
    """
    fwds = sorted(forwards, key=lambda x: x.tenor)
    T = np.array([f.tenor for f in fwds], dtype=float)
    F = np.array([f.outright for f in fwds], dtype=float)
    if np.any(F <= 0) or spot <= 0:
        raise ValueError("spot and forwards must be positive")
    P = known_curve.discount(T)
    if known_side == "quote":
        dfs = F / spot * P
    elif known_side == "base":
        dfs = spot / F * P
    else:
        raise ValueError("known_side must be 'base' or 'quote'")
    return DiscountCurve(T, dfs)


# ============================================================== market container
@dataclass
class CurrencyCurves:
    currency: str
    ois_index: str
    discount: DiscountCurve
    projections: dict = field(default_factory=dict)   # index name -> DiscountCurve
    conventions: dict = field(default_factory=dict)   # index name -> {fixed_freq, float_freq}


def split_pair(pair: str):
    pair = pair.replace("/", "").upper()
    if len(pair) != 6:
        raise ValueError(f"FX pair must look like EURUSD, got {pair!r}")
    return pair[:3], pair[3:]


class MultiCurveMarket:
    """All curves for a set of currencies, plus FX spots and collateral-implied curves."""

    def __init__(self, currencies: dict, fx_spots: dict | None = None,
                 fx_implied: dict | None = None, collateral: str | None = "USD",
                 quotes: dict | None = None):
        self.currencies: dict[str, CurrencyCurves] = currencies
        self.fx_spots: dict[str, float] = dict(fx_spots or {})
        self.fx_implied: dict[tuple, DiscountCurve] = dict(fx_implied or {})  # (ccy, collateral) -> curve
        self.collateral = collateral
        self.quotes = quotes

    # ---------------------------------------------------------------- curves
    def ois_curve(self, ccy: str) -> DiscountCurve:
        return self._ccy(ccy).discount

    def projection_curve(self, index: str) -> DiscountCurve:
        for cc in self.currencies.values():
            if index in cc.projections:
                return cc.projections[index]
        raise KeyError(f"No projection curve for index {index!r}")

    def indices(self):
        return [(c, i) for c, cc in self.currencies.items() for i in cc.projections]

    def discount_curve(self, ccy: str, collateral: str | None = "default") -> YieldCurve:
        """Curve for discounting ``ccy`` cash flows under the given collateral.

        Same-currency (or no) collateral: the OIS curve. Foreign collateral:
        the FX-implied curve if one was built, otherwise the OIS curve.
        """
        return self._discount_with_source(ccy, collateral)[0]

    def discount_source(self, ccy: str, collateral: str | None = "default") -> str:
        return self._discount_with_source(ccy, collateral)[1]

    def _discount_with_source(self, ccy, collateral):
        ccy = ccy.upper()
        coll = self.collateral if collateral == "default" else collateral
        cc = self._ccy(ccy)
        if coll is None or coll == ccy:
            return cc.discount, f"{ccy} {cc.ois_index} OIS"
        curve = self.fx_implied.get((ccy, coll))
        if curve is not None:
            return curve, f"{ccy} implied from FX forwards ({coll} collateral)"
        return cc.discount, f"{ccy} {cc.ois_index} OIS (no {coll}-collateral basis curve)"

    def _ccy(self, ccy):
        try:
            return self.currencies[ccy.upper()]
        except KeyError:
            raise KeyError(f"No curves for currency {ccy!r}") from None

    # ---------------------------------------------------------------- FX
    def fx_spot(self, pair: str) -> float:
        """Spot for a pair: quoted directly, inverted, or crossed through the collateral currency/USD."""
        base, quote = split_pair(pair)
        if base + quote in self.fx_spots:
            return self.fx_spots[base + quote]
        if quote + base in self.fx_spots:
            return 1.0 / self.fx_spots[quote + base]
        for via in dict.fromkeys([self.collateral or "USD", "USD"]):
            if via in (base, quote):
                continue
            try:
                return self.fx_spot(base + via) * self.fx_spot(via + quote)
            except KeyError:
                continue
        raise KeyError(f"No spot for {pair}")

    def available_pairs(self):
        ccys = list(self.currencies)
        out = []
        for i, a in enumerate(ccys):
            for b in ccys[i + 1:]:
                for p in (a + b, b + a):
                    if p in self.fx_spots:
                        out.append(p)
                        break
                else:
                    try:
                        self.fx_spot(a + b)
                        out.append(a + b)
                    except KeyError:
                        pass
        return out

    def fx_forward(self, pair: str, T, collateral: str | None = "default", spot: float | None = None):
        base, quote = split_pair(pair)
        S = self.fx_spot(pair) if spot is None else spot
        return S * self.discount_curve(base, collateral).discount(T) / self.discount_curve(quote, collateral).discount(T)

    # ---------------------------------------------------------------- MarketData
    def fx_market_data(self, pair: str, vol: VolSurface | float, spot: float | None = None,
                       collateral: str | None = "default") -> MarketData:
        """Garman-Kohlhagen market: domestic = quote currency, foreign = base currency."""
        base, quote = split_pair(pair)
        vs = FlatVol(vol) if isinstance(vol, (int, float)) else vol
        return MarketData(spot=float(self.fx_spot(pair) if spot is None else spot),
                          discount_curve=self.discount_curve(quote, collateral),
                          carry_curve=self.discount_curve(base, collateral),
                          vol_surface=vs, asset_class=AssetClass.FX, name=base + quote)

    def equity_market_data(self, ccy: str, spot: float, dividend_curve: YieldCurve,
                           vol: VolSurface | float, name: str = "") -> MarketData:
        """Equity market discounted on the currency's own OIS curve."""
        vs = FlatVol(vol) if isinstance(vol, (int, float)) else vol
        return MarketData(spot=float(spot), discount_curve=self.ois_curve(ccy), carry_curve=dividend_curve,
                          vol_surface=vs, asset_class=AssetClass.EQUITY, name=name or ccy)

    def with_collateral(self, collateral: str | None) -> "MultiCurveMarket":
        return MultiCurveMarket(self.currencies, self.fx_spots, self.fx_implied, collateral, self.quotes)

    def all_curves(self):
        """Label -> curve for every curve built (for display)."""
        out = {}
        for c, cc in self.currencies.items():
            out[f"{c} {cc.ois_index} OIS"] = cc.discount
            for i, crv in cc.projections.items():
                out[f"{c} {i} projection"] = crv
        for (c, coll), crv in self.fx_implied.items():
            out[f"{c} implied ({coll} collateral)"] = crv
        return out

    # ---------------------------------------------------------------- building
    @classmethod
    def from_quotes(cls, quotes: dict) -> "MultiCurveMarket":
        """Build every curve from a quotes dictionary (see the sample JSON for the format).

        Rates are in percent. Order: OIS curves, then projection curves on
        their currency's OIS, then FX-implied curves against the collateral
        currency's OIS.
        """
        collateral = quotes.get("collateral", "USD") or None
        currencies = {}
        for ccy, spec in quotes["currencies"].items():
            ccy = ccy.upper()
            freq = int(spec.get("ois_fixed_freq", 1))
            ois_insts = [_parse_ois_row(r, freq) for r in spec["ois"]]
            try:
                disc = bootstrap_ois_curve(ois_insts)
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"{ccy} OIS curve: {exc}") from exc
            projections, conventions = {}, {}
            for index, ispec in spec.get("indices", {}).items():
                ff, lf = int(ispec.get("fixed_freq", 1)), int(ispec.get("float_freq", 2))
                insts = [_parse_ibor_row(r, ff, lf) for r in ispec["quotes"]]
                try:
                    projections[index] = bootstrap_projection_curve(insts, disc)
                except Exception as exc:  # noqa: BLE001
                    raise ValueError(f"{ccy} {index} projection curve: {exc}") from exc
                conventions[index] = dict(fixed_freq=ff, float_freq=lf)
            currencies[ccy] = CurrencyCurves(ccy, spec.get("ois_index", "OIS"), disc, projections, conventions)

        fx_spots, implied = {}, {}
        for pair, fspec in quotes.get("fx", {}).items():
            base, quote = split_pair(pair)
            fx_spots[base + quote] = float(fspec["spot"])
            fwds = [FXForward(float(r["tenor"]), float(r["outright"])) for r in fspec.get("forwards", [])]
            if not fwds or collateral is None or collateral not in (base, quote):
                continue
            other = quote if base == collateral else base
            if collateral not in currencies:
                raise ValueError(f"Collateral currency {collateral} has no OIS curve")
            known_side = "base" if base == collateral else "quote"
            try:
                implied[(other, collateral)] = implied_curve_from_fx_forwards(
                    fx_spots[base + quote], fwds, currencies[collateral].discount, known_side)
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"{pair} FX-implied curve: {exc}") from exc
        return cls(currencies, fx_spots, implied, collateral, quotes)

    @classmethod
    def from_json(cls, path) -> "MultiCurveMarket":
        return cls.from_quotes(load_quotes(path))

    @classmethod
    def sample(cls) -> "MultiCurveMarket":
        return cls.from_quotes(load_quotes(SAMPLE_QUOTES_PATH))


def _parse_ois_row(r: dict, default_freq: int):
    t = r["type"].lower()
    if t == "deposit":
        return Deposit(float(r["tenor"]), float(r["rate"]) / 100)
    if t in ("ois", "swap"):
        return OISSwap(float(r["tenor"]), float(r["rate"]) / 100, int(r.get("fixed_freq", default_freq)))
    raise ValueError(f"Unknown OIS instrument type {r['type']!r}")


def _parse_ibor_row(r: dict, fixed_freq: int, float_freq: int):
    t = r["type"].lower()
    rate = float(r["rate"]) / 100
    if t == "fixing":
        return IborFixing(float(r["tenor"]), rate)
    if t == "fra":
        return FRA(float(r["start"]), float(r["end"]), rate)
    if t == "swap":
        return IborSwap(float(r["tenor"]), rate, int(r.get("fixed_freq", fixed_freq)),
                        int(r.get("float_freq", float_freq)))
    raise ValueError(f"Unknown IBOR instrument type {r['type']!r}")


def load_quotes(path) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def save_quotes(quotes: dict, path) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(quotes, fh, indent=2)


__all__ = [
    "OISSwap", "IborFixing", "FRA", "IborSwap", "FXForward",
    "bootstrap_ois_curve", "bootstrap_projection_curve", "implied_curve_from_fx_forwards",
    "ibor_forward", "ibor_par_swap_rate", "ois_par_rate",
    "CurrencyCurves", "MultiCurveMarket", "split_pair", "load_quotes", "save_quotes",
    "SAMPLE_QUOTES_PATH",
]
