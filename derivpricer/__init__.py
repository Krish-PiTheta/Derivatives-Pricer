"""derivpricer - a modular derivatives pricing library.

Phase 1: market data (curves, bootstrapping, multi-curve, vol surfaces), FX & equity
forwards, European/American, digital and barrier options, with analytic,
binomial tree, finite-difference and Monte Carlo engines and bump Greeks.
"""
from .market import *  # noqa: F401,F403
from .products import *  # noqa: F401,F403
from .engines import *  # noqa: F401,F403
from .pricing import price, available_engines, make_engine, PricingResult, ENGINE_REGISTRY  # noqa: F401

__version__ = "0.3.1"
