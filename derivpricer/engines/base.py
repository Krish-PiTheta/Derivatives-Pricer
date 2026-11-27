"""Pricing engine interface."""
from __future__ import annotations

from abc import ABC, abstractmethod

from ..market import MarketData
from ..products import Product


class PricingEngine(ABC):
    """An engine prices a product (per unit notional) given market data."""

    name: str = "Engine"
    #: product classes this engine can handle (exact type match)
    supported: tuple = ()

    def supports(self, product: Product) -> bool:
        return type(product) in self.supported

    def price(self, product: Product, market: MarketData) -> float:
        if not self.supports(product):
            raise NotImplementedError(f"{self.name} does not support {type(product).__name__}")
        product.validate()
        return float(self._price(product, market))

    @abstractmethod
    def _price(self, product: Product, market: MarketData) -> float:
        ...

    def __repr__(self):
        return self.name
