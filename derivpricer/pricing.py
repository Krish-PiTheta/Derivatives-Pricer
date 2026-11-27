"""High-level pricing facade and engine registry."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from .engines import (
    PricingEngine, AnalyticEngine, BinomialTreeEngine, FiniteDifferenceEngine, MonteCarloEngine,
)
from .market import MarketData
from .products import Product
from .risk import compute_greeks

#: Engine factories, in order of preference (fastest / most accurate first)
ENGINE_REGISTRY = {
    AnalyticEngine.name: AnalyticEngine,
    BinomialTreeEngine.name: BinomialTreeEngine,
    FiniteDifferenceEngine.name: FiniteDifferenceEngine,
    MonteCarloEngine.name: MonteCarloEngine,
}


def available_engines(product: Product) -> list[str]:
    """Names of engines able to price the product, preferred first."""
    return [name for name, cls in ENGINE_REGISTRY.items() if type(product) in cls.supported]


def make_engine(name: str, **settings) -> PricingEngine:
    cls = ENGINE_REGISTRY[name]
    import inspect
    params = inspect.signature(cls.__init__).parameters
    kwargs = {k: v for k, v in settings.items() if k in params}
    return cls(**kwargs)


@dataclass
class PricingResult:
    product: Product
    engine: str
    price: float                      # per unit notional
    notional: float
    greeks: dict = field(default_factory=dict)  # per unit notional
    stderr: float | None = None
    elapsed: float = 0.0

    @property
    def premium(self) -> float:
        return self.price * self.notional

    def greeks_total(self) -> dict:
        return {k: v * self.notional for k, v in self.greeks.items()}


def price(product: Product, market: MarketData, engine: PricingEngine | str | None = None,
          greeks: bool = True, **engine_settings) -> PricingResult:
    """Price a product. ``engine`` may be an engine instance, a registry name or None (best available)."""
    if engine is None:
        names = available_engines(product)
        if not names:
            raise ValueError(f"No engine supports {type(product).__name__}")
        engine = names[0]
    if isinstance(engine, str):
        engine = make_engine(engine, **engine_settings)

    t0 = time.perf_counter()
    pv = engine.price(product, market)
    stderr = getattr(engine, "last_stderr", None)
    g = compute_greeks(product, market, engine, base_price=pv) if greeks else {}
    elapsed = time.perf_counter() - t0
    return PricingResult(product=product, engine=engine.name, price=pv, notional=product.notional,
                         greeks=g, stderr=stderr, elapsed=elapsed)
