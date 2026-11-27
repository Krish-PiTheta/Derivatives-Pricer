# Derivatives Pricer

[![tests](https://github.com/Krish-PiTheta/Derivatives-Pricer/actions/workflows/tests.yml/badge.svg)](https://github.com/Krish-PiTheta/Derivatives-Pricer/actions/workflows/tests.yml)
![python](https://img.shields.io/badge/python-3.10%E2%80%933.13-blue)
[![license](https://img.shields.io/badge/license-MIT-green)](LICENSE)

A validated, multi-engine derivatives pricing workbench in Python for FX and equity options, with
OIS / multi-curve discounting under collateral (USD, EUR, JPY, INR) and a PySide6 desktop GUI.

Every engine is cross-checked against published benchmarks (Hull, Haug) and no-arbitrage
identities in 65 automated tests. Models, numerics and limitations are documented in
[docs/TECHNICAL.md](docs/TECHNICAL.md).

![Results: USDINR up-and-out call priced on the multi-curve set](docs/screenshots/results.png)

| Multi-curve builder | Price vs spot |
|---|---|
| ![Multi-curve builder](docs/screenshots/multicurve.png) | ![Chart](docs/screenshots/charts.png) |

> **Status:** Phase 1 (v0.2.0) of a six-phase [roadmap](docs/ROADMAP.md). A research and
> learning tool, not production software: no calendars/day counts yet, smile not in the
> dynamics, and the bundled market quotes are illustrative.

## Install and run

```bash
# Python 3.10+ recommended
python -m venv .venv
# Windows:  .venv\Scripts\activate      macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt

python main.py                 # launch the GUI
python -m pytest -q            # run the 65 benchmark tests
python examples/quickstart.py  # use the library from code
python examples/multicurve.py  # multi-curve build and FX options on it
```

On Linux or Windows (WSL/WSLg), `./launch_pricer.sh` starts the GUI; it uses `$PRICER_PYTHON`
if set. Add `--with-claude` to also open a Claude Code terminal in the project folder (WSL).

## What's in Phase 1

| Area | Coverage |
|---|---|
| Asset classes | Equity (dividend yield), FX (Garman-Kohlhagen: domestic and foreign curves) |
| Products | Forward; European and American call/put; cash-or-nothing and asset-or-nothing digitals; single barriers (DO/DI/UO/UI) with rebate |
| Engines | Analytic (Black-Scholes, Reiner-Rubinstein barriers); CRR binomial tree; Crank-Nicolson finite difference (Rannacher start, American, continuous barriers); Monte Carlo (antithetic, Brownian-bridge barriers, Longstaff-Schwartz American) |
| Market data | Flat, zero and discount curves with log-linear interpolation; deposit and swap bootstrapper; flat and grid vol surfaces |
| Multi-curve | USD (SOFR), EUR (€STR), JPY (TONA), INR (MIBOR) OIS discount curves; EURIBOR 6M and TIBOR 6M projection curves on OIS discounting; FX-implied (collateral) curves from EURUSD, USDJPY, USDINR forwards; cross pairs triangulated |
| Risk | Bump-and-revalue delta, gamma, vega, theta, rho, carry-rho for any engine |
| GUI | Trade entry, market inputs (flat, single curve or multi-curve), engine choice and settings, results per unit and total, engine comparison, charts (price/Greeks vs spot, vol, time), single-curve builder, multi-curve builder |

### Engine / product matrix

| | Analytic | Tree | FD | MC |
|---|:-:|:-:|:-:|:-:|
| Forward | ✓ | | | ✓ |
| European | ✓ | ✓ | ✓ | ✓ |
| American | | ✓ | ✓ | ✓ (LSM) |
| Digital | ✓ | | ✓ | ✓ |
| Barrier | ✓ | | ✓ | ✓ |

## Validation

`tests/test_pricing.py` checks against published values and no-arbitrage identities:

* Hull's Black-Scholes example (4.7594 / 0.8086) and American put (≈4.28)
* All ten Haug (2007) Table 4-13 barrier values, matched by analytic, FD and MC engines
* Put-call parity, in/out barrier parity, digital = call-spread limit, cash + asset digital = call
* Bump Greeks vs closed-form Greeks
* Bootstrapped curve reprices every input deposit and swap exactly
* Multi-curve: every OIS, fixing, FRA, IBOR swap and FX forward reprices exactly; dual-curve collapses to single-curve when quotes coincide; cross forwards triangulate; MC barrier vs analytic on multi-curve inputs
* FD and MC with non-flat curves and smile vs analytic

## Project layout

```
derivpricer/          pricing library (no GUI dependency)
  market/             curves, bootstrapping, multi-curve, vol surfaces, MarketData
    data/             sample multi-curve quotes (illustrative)
  products/           product definitions (payoffs as data)
  engines/            analytic, tree, FD, Monte Carlo
  risk/               Greeks
  pricing.py          engine registry and price() facade
gui/                  PySide6 application (multicurve_tab.py: Multi-Curve tab)
tests/                benchmark tests
examples/             scripted usage
docs/ROADMAP.md       phase plan
docs/TECHNICAL.md     technical documentation: models, numerics, conventions, validation, limitations
main.py               GUI entry point
```

## Multi-curve builder

`derivpricer/market/multicurve.py` builds, per currency:

| Curve | Instruments | Use |
|---|---|---|
| OIS discount curve (SOFR, €STR, TONA, MIBOR) | Overnight-index deposits, par OIS swaps | Discounting with same-currency collateral; equity discounting |
| Projection curve (EURIBOR 6M, TIBOR 6M) | Fixing, FRAs, par IBOR swaps, bootstrapped **with OIS discounting** | Index forwards for floating legs (caps, swaptions in Phase 2) |
| FX-implied curve (EUR, JPY, INR vs USD) | Outright FX forwards + USD SOFR curve | Discounting with USD collateral; holds the cross-currency basis |

`MultiCurveMarket.fx_market_data(pair, vol, collateral=...)` returns a `MarketData` whose
domestic (quote currency) and foreign (base currency) curves are picked by collateral:
with USD collateral, USDINR uses SOFR for USD and the forward-implied INR curve, so the
model forward matches the quoted FX forward exactly; with no collateral each currency uses
its own OIS. Every engine and the bump Greeks work on it unchanged.

Quotes live in a JSON file (rates in %, tenors in years). The bundled
`derivpricer/market/data/sample_multicurve_quotes.json` holds **illustrative numbers, not
live data**: load your own via the GUI (Multi-Curve tab → Load JSON) or
`MultiCurveMarket.from_json(path)`. In the GUI, build the curves, then set *Rates from* to
*Multi-curve* and pick the FX pair (or the currency for equity).

## Conventions and current limitations

* Expiries are year fractions. Real dates, calendars and day counts arrive with the rates phase (via QuantLib).
* Prices are per unit of notional. For FX the price is in domestic currency per unit of foreign currency; the GUI also shows pips and % of foreign notional.
* Vol is Black implied vol at the strike. Barrier pricing under smile (local or stochastic vol) is Phase 3.
* The single-curve builder uses annual fixed legs. The multi-curve builder supports OIS, IBOR projection and FX-implied curves, but without day counts, spot lags or payment calendars (Phase 2, QuantLib). Long-dated cross-currency basis swaps are not yet an input: the FX-implied curve extrapolates flat-forward past the last FX forward.
* Barriers are continuously monitored. Discrete monitoring (Broadie-Glasserman shift) is Phase 3.

## Adding a product or engine

1. Define a frozen dataclass in `derivpricer/products/` with a vectorised `payoff(S)`.
2. Add the class to `supported` of each engine that can price it (FD and MC usually work straight away through `payoff`).
3. Add it to `PRODUCTS` and `_build_product()` in `gui/main_window.py`.
4. Add a benchmark test.

## Licence and author

MIT licence (see [LICENSE](LICENSE)). Built by [Krish-PiTheta](https://github.com/Krish-PiTheta),
Pi-Theta Analytics & Consulting LLP, with AI assistance (Claude Code).
