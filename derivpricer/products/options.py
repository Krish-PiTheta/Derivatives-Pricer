"""Single-underlying products.

Every product exposes ``expiry`` (years), ``notional`` and a vectorised
``payoff(S)`` giving the terminal payoff per unit notional. Engines use the
payoff for numerical methods; analytic engines use the product fields.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum

import numpy as np


class OptionType(str, Enum):
    CALL = "Call"
    PUT = "Put"

    @property
    def phi(self) -> int:
        return 1 if self is OptionType.CALL else -1


class BarrierType(str, Enum):
    DOWN_AND_OUT = "Down-and-Out"
    DOWN_AND_IN = "Down-and-In"
    UP_AND_OUT = "Up-and-Out"
    UP_AND_IN = "Up-and-In"

    @property
    def is_down(self) -> bool:
        return self in (BarrierType.DOWN_AND_OUT, BarrierType.DOWN_AND_IN)

    @property
    def is_knock_out(self) -> bool:
        return self in (BarrierType.DOWN_AND_OUT, BarrierType.UP_AND_OUT)


class DigitalType(str, Enum):
    CASH_OR_NOTHING = "Cash-or-Nothing"
    ASSET_OR_NOTHING = "Asset-or-Nothing"


@dataclass(frozen=True)
class Product:
    expiry: float
    notional: float = 1.0

    #: True if the holder may exercise before expiry
    early_exercise = False

    def payoff(self, S):  # pragma: no cover - abstract
        raise NotImplementedError

    def with_expiry(self, expiry: float):
        return replace(self, expiry=float(expiry))

    @property
    def label(self) -> str:
        return type(self).__name__

    def validate(self):
        if self.expiry <= 0:
            raise ValueError("Expiry must be positive")


@dataclass(frozen=True)
class Forward(Product):
    strike: float = 100.0

    def payoff(self, S):
        return np.asarray(S, dtype=float) - self.strike

    @property
    def label(self):
        return f"Forward K={self.strike:g} T={self.expiry:g}"


@dataclass(frozen=True)
class EuropeanOption(Product):
    option_type: OptionType = OptionType.CALL
    strike: float = 100.0

    def payoff(self, S):
        S = np.asarray(S, dtype=float)
        return np.maximum(self.option_type.phi * (S - self.strike), 0.0)

    @property
    def label(self):
        return f"European {self.option_type.value} K={self.strike:g} T={self.expiry:g}"


@dataclass(frozen=True)
class AmericanOption(EuropeanOption):
    early_exercise = True

    @property
    def label(self):
        return f"American {self.option_type.value} K={self.strike:g} T={self.expiry:g}"


@dataclass(frozen=True)
class DigitalOption(Product):
    option_type: OptionType = OptionType.CALL
    strike: float = 100.0
    digital_type: DigitalType = DigitalType.CASH_OR_NOTHING
    payout: float = 1.0  # cash amount for cash-or-nothing

    def payoff(self, S):
        S = np.asarray(S, dtype=float)
        itm = (S > self.strike) if self.option_type is OptionType.CALL else (S < self.strike)
        if self.digital_type is DigitalType.CASH_OR_NOTHING:
            return np.where(itm, self.payout, 0.0)
        return np.where(itm, S, 0.0)

    @property
    def label(self):
        return f"Digital {self.digital_type.value} {self.option_type.value} K={self.strike:g} T={self.expiry:g}"


@dataclass(frozen=True)
class BarrierOption(Product):
    """Continuously monitored single barrier option.

    Rebate convention (Haug / Reiner-Rubinstein):
      * knock-out: rebate paid immediately when the barrier is hit
      * knock-in : rebate paid at expiry if the barrier was never hit
    """

    option_type: OptionType = OptionType.CALL
    strike: float = 100.0
    barrier_type: BarrierType = BarrierType.DOWN_AND_OUT
    barrier: float = 90.0
    rebate: float = 0.0

    def payoff(self, S):
        """Vanilla payoff conditional on the barrier state being 'alive'."""
        S = np.asarray(S, dtype=float)
        return np.maximum(self.option_type.phi * (S - self.strike), 0.0)

    def is_breached(self, S) -> bool:
        return (S <= self.barrier) if self.barrier_type.is_down else (S >= self.barrier)

    def vanilla(self) -> EuropeanOption:
        return EuropeanOption(expiry=self.expiry, notional=self.notional,
                              option_type=self.option_type, strike=self.strike)

    def validate(self):
        super().validate()
        if self.barrier <= 0:
            raise ValueError("Barrier must be positive")

    @property
    def label(self):
        return (f"{self.barrier_type.value} {self.option_type.value} K={self.strike:g} "
                f"H={self.barrier:g} T={self.expiry:g}")
