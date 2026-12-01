**Pi-Theta Analytics & Consulting LLP**

# Derivatives Pricer: Technical Documentation

Version 0.3.0 (Phase 1 Foundation, multi-curve builder, Indian market conventions) · 27 November 2026

This document describes the models, numerical methods, conventions, validation and known
limitations of the `derivpricer` library and its GUI. It is written for quants, model
validators and developers who need to understand or extend the pricer. Usage instructions
are in the [README](../README.md) and the phase plan is in the [Roadmap](ROADMAP.md).

---

## Contents

1. [Architecture](#1-architecture)
2. [Conventions](#2-conventions)
3. [Market data](#3-market-data)
4. [Curve construction](#4-curve-construction)
5. [Products](#5-products)
6. [Pricing engines](#6-pricing-engines)
7. [Greeks](#7-greeks)
8. [Pricing facade and engine selection](#8-pricing-facade-and-engine-selection)
9. [Validation](#9-validation)
10. [Known limitations and model risk](#10-known-limitations-and-model-risk)
11. [Extending the library](#11-extending-the-library)
12. [References](#12-references)
13. [Indian market: NSE and CCIL conventions](#13-indian-market-nse-and-ccil-conventions)

---

## 1. Architecture

The library separates **what is traded** (products), **what the market looks like**
(market data) and **how it is valued** (engines). Every engine prices any product it
supports against any `MarketData`, and the risk module computes Greeks for any of those
combinations by revaluation.

```
          quotes (JSON / dict)                   GUI (PySide6)
                  │                                    │
                  ▼                                    ▼
 ┌─────────────────────────────┐        ┌──────────────────────────┐
 │ market/                     │        │ pricing.price()          │
 │  curves.py    YieldCurve…   │        │  engine registry         │
 │  bootstrap.py single curve  │──────▶│  engine selection        │
 │  multicurve.py OIS/IBOR/FX  │ Market │  + risk.compute_greeks   │
 │  vol.py       VolSurface…   │  Data  └────────────┬─────────────┘
 │  market_data.py MarketData  │                     │
 └─────────────────────────────┘                     ▼
 ┌─────────────────────────────┐        ┌──────────────────────────┐
 │ products/options.py         │──────▶│ engines/                 │
 │  Forward, European,         │Product │  analytic.py  closed form│
 │  American, Digital, Barrier │        │  tree.py      CRR        │
 └─────────────────────────────┘        │  fd.py        Crank-Nic. │
                                        │  mc.py        Monte Carlo│
                                        └──────────────────────────┘
```

| Package | Responsibility | GUI dependency |
|---|---|---|
| `derivpricer/market` | Curves, bootstrapping, multi-curve, vol surfaces, `MarketData` | None |
| `derivpricer/products` | Immutable product definitions with vectorised payoffs | None |
| `derivpricer/engines` | Valuation methods | None |
| `derivpricer/risk` | Bump-and-revalue Greeks | None |
| `derivpricer/pricing.py` | Engine registry and the `price()` facade | None |
| `derivpricer/gui` | PySide6 desktop application; background pricing via `QThreadPool` | PySide6, matplotlib |

Design rules:

* **Immutability.** Products and `MarketData` are frozen dataclasses. Bumps return new
  objects (`with_spot`, `bump_vol`, `bump_rate`, `bump_carry`), so revaluation never
  mutates shared state and is safe across threads.
* **Payoffs as data.** Each product exposes `payoff(S)`, vectorised over NumPy arrays.
  Numerical engines (FD, MC) price any product through its payoff, so a new European-style
  product usually works in FD and MC without engine changes.
* **No GUI in the library.** The core `derivpricer` packages import only NumPy and SciPy and
  can run in batch jobs, notebooks or services. The GUI lives in the `derivpricer.gui`
  subpackage, which is never imported by the core and needs the `[gui]` extra.

---

## 2. Conventions

| Item | Convention |
|---|---|
| Time | Year fractions from the valuation date. No calendars, day counts or spot lags in Phase 1. |
| Zero rates | Continuously compounded: $P(0,t) = e^{-z(t)\,t}$. |
| Deposit / fixing quotes | Simple rates: $P(0,T) = 1/(1 + rT)$. |
| Price units | Per unit of notional. `PricingResult.premium = price × notional`. |
| FX quotes | `BASEQUOTE` = quote-currency units per 1 base unit (USDINR 88.50 = INR per USD). Domestic = quote currency, foreign = base currency. FX option prices are in domestic currency per unit of foreign notional. |
| Volatility | Black (lognormal) implied vol, read at (strike, expiry). |
| Barrier monitoring | Continuous. |
| Rebates | Knock-out: paid **at hit**. Knock-in: paid **at expiry** if never knocked in (Haug convention). |

---

## 3. Market data

### 3.1 Yield curves (`market/curves.py`)

All curves implement `discount(t)` and derive from it:

$$z(t) = -\frac{\ln P(0,t)}{t}, \qquad f(t_1,t_2) = \frac{\ln P(0,t_1) - \ln P(0,t_2)}{t_2 - t_1}$$

where $f$ is the continuously compounded forward rate used by the FD and MC engines.

| Class | Definition |
|---|---|
| `FlatCurve(r)` | $P(0,t) = e^{-rt}$ |
| `DiscountCurve(times, dfs)` | Nodes $(t_i, P_i)$ with **log-linear interpolation** of discount factors, i.e. piecewise-constant instantaneous forwards. A node $(0, 1)$ is added if missing. **Flat-forward extrapolation** past the last node using the last segment's forward. |
| `ZeroCurve(times, zeros)` | `DiscountCurve` built from continuously compounded zero rates. |
| `ShiftedCurve(base, s)` | Parallel shift of the zero curve: $P_s(0,t) = P(0,t)\,e^{-st}$. Used for rho bumps. |

Log-linear interpolation is local and arbitrage-free (positive forwards whenever the
discount factors decrease). It also produces **step-shaped forward curves**, which is why
the Multi-Curve tab's forward plot shows steps. Smoother schemes (monotone convex,
tension splines) are a Phase 2 item.

### 3.2 Volatility surfaces (`market/vol.py`)

| Class | Definition |
|---|---|
| `FlatVol(σ)` | Constant. |
| `GridVolSurface(strikes, expiries, vols)` | Linear in strike on each expiry slice; **linear in total variance** $w = \sigma^2 T$ across expiries; flat extrapolation in strike and in vol beyond the last expiry. |
| `ShiftedVol(base, s)` | Parallel shift, floored at $10^{-6}$. Used for vega. |

Linear total-variance interpolation avoids calendar arbitrage between slices when the
slices are themselves arbitrage-free; the grid itself is not checked for butterfly
arbitrage.

### 3.3 `MarketData` (`market/market_data.py`)

One underlying's market: `spot`, `discount_curve` (domestic / risk-free), `carry_curve`
(dividend yield for equity, foreign curve for FX), `vol_surface`, `asset_class`, `name`.

$$F(0,T) = S_0\,\frac{P_{carry}(0,T)}{P_{disc}(0,T)}$$

For FX this is covered interest parity (Garman-Kohlhagen); for equity it is the dividend-
yield forward.

---

## 4. Curve construction

### 4.1 Single-curve bootstrap (`market/bootstrap.py`)

Used by the **Curve Builder** tab. One curve is used for both projection and discounting
(pre-2008 style). Instruments are sorted by tenor and each adds one pillar:

* **Deposit** $(T, r)$: $P(0,T) = 1/(1 + rT)$.
* **Par swap** $(T, c, m)$, fixed frequency $m$: solve for $P(0,T)$ with Brent's method
  (tolerance $10^{-14}$) so that

$$c \sum_{i} \tau_i P(0,t_i) = 1 - P(0,T)$$

Earlier pillars are fixed; intermediate payment dates are interpolated log-linearly on
the curve being built. The result reprices every input exactly (tested to $10^{-10}$).

### 4.2 Multi-curve framework (`market/multicurve.py`)

Since 2008 a single curve cannot both discount collateralised cash flows and project
term-index (IBOR) fixings: OIS rates, IBOR rates and FX-implied rates differ by credit,
liquidity and cross-currency basis spreads. The builder therefore constructs three kinds of
curve.

#### (a) OIS discount curves

One per currency, from overnight-index deposits and par OIS swaps:

| Currency | Overnight index | Default fixed-leg frequency (sample) |
|---|---|---|
| USD | SOFR | Annual |
| EUR | €STR | Annual |
| JPY | TONA | Annual |
| INR | MIBOR | Semi-annual |

The floating leg of a par OIS (daily compounded overnight rate) is worth
$P(0,t_s) - P(0,T)$ on its own curve, so the OIS curve is bootstrapped with the same
equation as §4.1 (`bootstrap_ois_curve`).

#### (b) IBOR projection curves (dual-curve bootstrap)

For a term index (EURIBOR 6M, TIBOR 6M) a separate **projection curve** $P^{p}$ is built.
It is stored as pseudo discount factors; only ratios are meaningful:

$$L(t_s,t_e) = \frac{1}{t_e - t_s}\left(\frac{P^{p}(t_s)}{P^{p}(t_e)} - 1\right)$$

Instruments, each solved for the pillar at its end date with Brent's method on
$\ln P^{p}$ (tolerance $10^{-15}$), while **discounting on the currency's OIS curve**
$P^{d}$:

| Instrument | Repricing condition |
|---|---|
| `IborFixing(T, r)` | $L(0,T) = r$ |
| `FRA(s, e, r)` | $L(s,e) = r$ |
| `IborSwap(T, c, m_{fix}, m_{flt})` | $c\sum_i \tau_i P^{d}(t_i) = \sum_j \tau_j\,L(t_{j-1},t_j)\,P^{d}(t_j)$ |

Par rates are available as `ibor_par_swap_rate(proj, disc, T, m_fix, m_flt)`; OIS par
rates as `ois_par_rate`. If the IBOR quotes equal the OIS quotes and the conventions
match, the projection curve collapses to the OIS curve (tested).

#### (c) FX-implied (collateral) curves

A cash flow in currency $X$ collateralised in currency $C$ is discounted on the curve
implied by the FX forward market and $C$'s OIS curve. For pair BASE/QUOTE,

$$F(0,T) = S_0\,\frac{P_{base}(0,T)}{P_{quote}(0,T)}$$

so with the collateral curve known:

* collateral is the quote currency (EURUSD, USD collateral): $P_{EUR}^{USD}(T) = \dfrac{F(T)}{S_0}\,P_{USD}^{OIS}(T)$
* collateral is the base currency (USDINR, USD collateral): $P_{INR}^{USD}(T) = \dfrac{S_0}{F(T)}\,P_{USD}^{OIS}(T)$

Pillars are placed at the forward tenors with log-linear interpolation, so every quoted
forward is repriced exactly. The spread of the implied zero curve over the currency's own
OIS curve is the **cross-currency basis** (in the sample data: EUR about −10 bp, JPY about
−30 bp, INR about +25 bp).

#### (d) Curve selection: `MultiCurveMarket`

`MultiCurveMarket.from_quotes(dict)` builds, in order: every OIS curve, every projection
curve on its OIS curve, then every FX-implied curve against the collateral currency's OIS
curve. Curve selection:

| Request | Collateral = currency, or none | Foreign collateral |
|---|---|---|
| `discount_curve(ccy, coll)` | OIS curve of `ccy` | FX-implied curve `(ccy, coll)` if built, otherwise OIS (reported by `discount_source`) |

`fx_market_data(pair, vol, collateral)` returns a `MarketData` with
`discount_curve` = quote-currency curve and `carry_curve` = base-currency curve under
that collateral. With USD collateral:

* The model forward equals the quoted FX forward exactly at every pillar.
* Cross pairs (EURINR, EURJPY, JPYINR) are triangulated: both legs use USD-collateral
  curves, so $F_{EURINR} = F_{EURUSD}\times F_{USDINR}$ exactly (tested). Cross spots are
  derived through USD when not quoted.

`equity_market_data(ccy, …)` discounts on the currency's OIS curve.

#### (e) Quote file format

JSON; rates in percent, tenors in years. Schema:

```
{ "collateral": "USD" | null,
  "currencies": { "<CCY>": { "ois_index": str, "ois_fixed_freq": int,
                             "ois": [ {"type": "Deposit"|"OIS", "tenor": y, "rate": %, ["fixed_freq": int]} ],
                             "indices": { "<INDEX>": { "fixed_freq": int, "float_freq": int,
                                         "quotes": [ {"type": "Fixing", "tenor", "rate"},
                                                     {"type": "FRA", "start", "end", "rate"},
                                                     {"type": "Swap", "tenor", "rate"} ] } } } },
  "fx": { "<BASEQUOTE>": { "spot": float, "forwards": [ {"tenor": y, "outright": float} ] } } }
```

The bundled `market/data/sample_multicurve_quotes.json` is **illustrative, not market
data**. Its FX forwards were generated from the sample OIS curves plus the basis spreads
above, so the sample set is internally consistent.

---

## 5. Products

All products are frozen dataclasses (`products/options.py`) with `expiry` (years),
`notional` and a vectorised `payoff(S)` per unit notional.

| Product | Payoff at expiry | Notes |
|---|---|---|
| `Forward(K)` | $S_T - K$ | |
| `EuropeanOption(φ, K)` | $\max(\varphi(S_T - K), 0)$ | $\varphi = +1$ call, $-1$ put |
| `AmericanOption(φ, K)` | Same, exercisable any time | `early_exercise = True` |
| `DigitalOption` cash-or-nothing | $Q\,\mathbf 1\{\varphi(S_T-K) > 0\}$ | `payout` $Q$ |
| `DigitalOption` asset-or-nothing | $S_T\,\mathbf 1\{\varphi(S_T-K) > 0\}$ | |
| `BarrierOption(φ, K, type, H, R)` | Vanilla payoff if alive; rebate $R$ otherwise | Types DO, DI, UO, UI; continuous monitoring |

`BarrierOption.is_breached(S)` treats $S \le H$ (down) or $S \ge H$ (up) as hit. If the
barrier is already breached at valuation, every engine returns the rebate (knock-out) or
the vanilla price (knock-in).

---

## 6. Pricing engines

### 6.0 Engine / product matrix

| | Analytic | Binomial tree | Finite difference | Monte Carlo |
|---|:-:|:-:|:-:|:-:|
| Forward | ✓ | | | ✓ |
| European | ✓ | ✓ | ✓ | ✓ |
| American | | ✓ | ✓ | ✓ (LSM) |
| Digital | ✓ | | ✓ | ✓ |
| Barrier | ✓ | | ✓ | ✓ |

All engines assume **geometric Brownian motion** for the underlying under the domestic
risk-neutral measure, with deterministic rates and carry:

$$\frac{dS_t}{S_t} = \big(r(t) - q(t)\big)\,dt + \sigma\,dW_t$$

The volatility $\sigma$ is the implied vol at **(strike, expiry)**: a single number per
trade. The smile is used to choose that number but does not change the dynamics (no local
or stochastic vol until Phase 3).

How each engine treats term structures:

| Engine | Rates and carry |
|---|---|
| Analytic, Tree | Collapsed to the **T-equivalent zero rates** $r = z_{disc}(T)$, $q = z_{carry}(T)$ |
| FD, MC | **Instantaneous forwards** per time step from the curves |

For European payoffs the two treatments are identical (the forward and discount factor to
$T$ are the same). For path-dependent payoffs (barriers, American) they differ slightly
when curves are not flat; FD and MC are the more faithful in that case.

### 6.1 Analytic engine (`engines/analytic.py`)

**Forward.** $V = S e^{-qT} - K e^{-rT}$.

**European (generalised Black-Scholes / Garman-Kohlhagen).**

$$V = \varphi\left[S e^{-qT} N(\varphi d_1) - K e^{-rT} N(\varphi d_2)\right],\quad
d_{1,2} = \frac{\ln(S/K) + (r - q \pm \tfrac12\sigma^2)T}{\sigma\sqrt T}$$

**Digitals.** Cash-or-nothing $Q e^{-rT} N(\varphi d_2)$; asset-or-nothing
$S e^{-qT} N(\varphi d_1)$.

**Barriers.** Reiner-Rubinstein (1991) closed forms in Haug's (2007, §4.17.1) A-F notation,
with cost of carry $b = r - q$, $\mu = (b - \sigma^2/2)/\sigma^2$,
$\lambda = \sqrt{\mu^2 + 2r/\sigma^2}$, and $\eta = +1$ (down) / $-1$ (up). The terms
A, B, C, D combine into the 16 barrier/type/strike-vs-barrier cases; E is the knock-in
rebate paid at expiry and F the knock-out rebate paid at hit.

`black_scholes_greeks` gives closed-form delta, gamma, vega, theta and rho. It is used
only to validate the bump Greeks; the engine itself reports bump Greeks like every other
engine.

*Accuracy:* exact up to floating point. *Speed:* under 1 ms.

### 6.2 Binomial tree (`engines/tree.py`)

Cox-Ross-Rubinstein lattice with $u = e^{\sigma\sqrt{\Delta t}}$, $d = 1/u$,
$p = \dfrac{e^{(r-q)\Delta t} - d}{u - d}$. Backward induction with
$V = e^{-r\Delta t}[pV_u + (1-p)V_d]$ and, for American options,
$V = \max(V, \text{intrinsic})$ at every node.

* **Odd/even smoothing:** the price is the average of the $N$- and $(N{+}1)$-step trees,
  which removes most of CRR's oscillation in $N$.
* **Stability:** raises an error if $p \notin (0,1)$ (too few steps for the carry and vol).
* Parameter: `steps` (default 1,000).

*Accuracy:* about $5\times10^{-4}$ on a 1-year European at 1,000 steps (see §9.3).

### 6.3 Finite-difference engine (`engines/fd.py`)

Solves the Black-Scholes PDE in log-spot $x = \ln S$, backward in time:

$$\frac{\partial V}{\partial t} + \tfrac12\sigma^2 V_{xx} + \big(r(t) - q(t) - \tfrac12\sigma^2\big) V_x - r(t)\,V = 0$$

| Feature | Implementation |
|---|---|
| Grid | Uniform in $x$, `space_steps` $M$ (default 400) intervals. Bounds: $\min/\max(\ln S_0, \ln K) \mp \big(n_\sigma\sigma\sqrt T + \lvert r - q\rvert T\big)$, $n_\sigma = 5$. |
| Time stepping | Crank-Nicolson ($\theta = \tfrac12$), `time_steps` $N$ (default 400; the GUI sets $N = M$). Rates and carry per step are the curves' forward rates over that step. |
| Rannacher start | The first 2 steps are replaced by 4 fully implicit half-steps, damping the oscillations CN produces from kinked or discontinuous payoffs. |
| Initial condition | Payoff **cell-averaged** over 16 sub-points per cell, so digitals and strikes off-grid converge smoothly. |
| Linear solve | Tridiagonal system via `scipy.linalg.solve_banded` each step. |
| Far boundaries | Dirichlet: discounted payoff evaluated at the forward, $V(t,S) = \frac{P_r(T)}{P_r(t)}\,\text{payoff}\big(S\,\tfrac{P_q(T)/P_q(t)}{P_r(T)/P_r(t)}\big)$ (and $\ge$ intrinsic for American). |
| American | Projection: $V \leftarrow \max(V, \text{intrinsic})$ after each step. |
| Barriers | The grid edge is placed **on the barrier** with Dirichlet value = rebate (rebate at hit), giving exact continuous monitoring. Knock-ins via parity: $V_{in} = V_{vanilla} - V_{out}^{R=0} + R \cdot V_{survival}$, where $V_{survival}$ prices the indicator of survival to expiry. |
| Read-out | Cubic spline through the grid values at $\ln S_0$. |

*Accuracy:* $10^{-4}$ on Europeans and barriers and about $2\times10^{-3}$ on American puts
at default settings (see §9.3).
The grid bounds depend on spot, so a spot bump moves the grid slightly; the spline
read-out keeps delta and gamma smooth at default settings.

### 6.4 Monte Carlo engine (`engines/mc.py`)

Exact GBM discretisation in log-space with per-step forward drifts:

$$\ln S_{t_{i+1}} = \ln S_{t_i} + \Big(f_r(t_i,t_{i+1}) - f_q(t_i,t_{i+1}) - \tfrac12\sigma^2\Big)\Delta t_i + \sigma\sqrt{\Delta t_i}\,Z_i$$

| Feature | Implementation |
|---|---|
| Random numbers | NumPy `default_rng(seed)`, fixed seed (default 42). Bumped revaluations reuse the same normals (**common random numbers**), so MC Greeks are stable. |
| Variance reduction | Antithetic variates ($Z$, $-Z$). The standard error is computed on antithetic **pair averages**, so it is not understated. |
| European / digital / forward | Single step to $T$ (exact for GBM). |
| Barriers | `time_steps` (default 100) steps, with the **Brownian-bridge** crossing probability between steps: $p_{hit} = \exp\!\big(-2\,a\,b/(\sigma^2\Delta t)\big)$, with $a, b$ the log-distances to the barrier at the two ends. Survival probability is carried along each path (a conditional, not a sampled, crossing), which removes the discrete-monitoring bias for GBM. Knock-out rebates are discounted from the step in which the hit probability accrues; knock-in rebates are paid at expiry. |
| American | **Longstaff-Schwartz**: `lsm_steps` (default 50) exercise dates; regression on in-the-money paths of discounted realised cash flows against a cubic polynomial in $S/K$; the value is floored at immediate exercise. |
| Output | `last_stderr` holds the standard error of the last price. |

Notes on the LSM estimator: the regression and the valuation use the same paths, which
gives a small upward (foresight) bias; the finite basis and the discrete exercise grid
give a downward bias. In the benchmark (§9.3) the net error is $-0.004$ against a standard
error of $0.017$.

*Accuracy:* statistical, $\approx \sigma_{payoff}/\sqrt{n}$; 100,000 paths give about
0.04 on a 1-year at-the-money European with spot 100.

---

## 7. Greeks

`risk/greeks.py` computes Greeks by **bump and revalue** with the same engine, so every
engine/product pair has consistent Greeks. All values are per unit notional; the GUI also
shows them multiplied by notional.

| Greek | Bump | Formula | Units |
|---|---|---|---|
| Delta | Spot ±1% relative | $(V_+ - V_-)/(2h)$ | per unit of spot |
| Gamma | Same | $(V_+ - 2V_0 + V_-)/h^2$ | per unit of spot² |
| Vega | Vol ±1 point (parallel) | $(V_+ - V_-)/2$ | per 1 vol point |
| Theta | Expiry shortened by 1 calendar day | $V(T - 1/365) - V(T)$ | per day; `NaN` within 1.5 days of expiry |
| Rho | Domestic curve ±1 bp (parallel zero shift) | $\frac{V_+ - V_-}{2\cdot 10^{-4}} \times 0.01$ | per +1% domestic rate |
| Carry rho | Carry curve ±1 bp | same | per +1% dividend yield / foreign rate |

One price call yields 10 revaluations. The central differences are $O(h^2)$; against
closed form they agree to $5\times10^{-4}$ relative (delta), $10^{-3}$ (gamma, vega),
$10^{-4}$ (rho) and $2\times10^{-2}$ (theta).

**Theta convention.** Theta shortens the trade's expiry while keeping today's curves and
vol, i.e. "the same trade one day closer to expiry in an unchanged market". It is not a
full roll-down of the curves.

**Rho in the multi-curve set-up.** Rho and carry rho shift the **already built** domestic
and foreign discount curves in parallel. They do not re-bootstrap from bumped quotes, so
for an FX option under USD collateral, "rho" moves the FX-implied INR curve, not the
MIBOR OIS quotes. Par-instrument (bucketed) sensitivities are a Phase 2 item.

---

## 8. Pricing facade and engine selection

```python
from derivpricer import price
res = price(product, market, engine=None | "Monte Carlo" | engine_instance, greeks=True, **settings)
res.price, res.premium, res.greeks, res.greeks_total(), res.stderr, res.elapsed
```

* `ENGINE_REGISTRY` lists the engines in order of preference: Analytic, Tree, FD, MC.
  With `engine=None` the first engine that supports the product is used.
* `available_engines(product)` lists the supporting engines by exact type match.
* `make_engine(name, **settings)` passes only the keyword arguments each engine's
  constructor accepts (`steps`, `space_steps`, `time_steps`, `n_paths`, `seed`, …).
* The GUI runs pricing, engine comparison and charts on a worker thread so the window stays
  responsive.

---

## 9. Validation

The test suite (`python -m pytest -q`, 83 tests; the 18 Indian-market tests are described in §13.7) checks published benchmarks,
no-arbitrage identities and cross-engine agreement.

### 9.1 Published benchmarks

| Test | Reference | Engines | Tolerance |
|---|---|---|---|
| Black-Scholes, S=42 K=40 r=10% σ=20% T=0.5 | Hull: call 4.7594, put 0.8086 | Analytic | $10^{-4}$ |
| American put, S=K=50 r=10% σ=40% T=5/12 | Hull: ≈ 4.28 | Tree (2,000 steps), FD, MC | $3\times10^{-3}$ / $5\times10^{-3}$ / 0.03 |
| Barriers: all 10 cases of Haug (2007) Table 4-13 (S=100, T=0.5, r=8%, q=4%, σ=25%, rebate 3) | Haug | Analytic, FD (all 10), MC (4 cases) | $10^{-4}$ / $2\times10^{-3}$ / $4\,\text{se} + 0.01$ |

### 9.2 Identities and consistency

* Put-call parity (Garman-Kohlhagen): $C - P = $ forward value, to $10^{-10}$.
* In/out barrier parity with no rebate: $V_{in} + V_{out} = V_{vanilla}$, to $10^{-10}$.
* Digital = limit of a call spread; asset-or-nothing − cash-or-nothing(K) = call.
* American call without dividends = European call.
* Breached-barrier handling.
* Tree, FD and MC match analytic for Europeans; FD and MC match analytic for digitals.
* Non-flat curves and a vol grid: FD and MC match analytic for a European.
* Bump Greeks match closed-form Greeks.
* Single-curve bootstrap reprices every deposit and swap.
* **Multi-curve:** every OIS, fixing, FRA, IBOR swap and FX forward in the sample set
  reprices to $10^{-11}$ to $10^{-12}$; dual curve collapses to single curve; IBOR forwards
  exceed OIS forwards; cross forwards triangulate; basis spreads are recovered; collateral
  switch selects the right curve; FX option parity on multi-curve `MarketData`; MC vs
  analytic for an up-and-out EURUSD call on multi-curve inputs.

### 9.3 Accuracy and speed at default settings

S=100, r=5%, q=2%, σ=25%, T=1. American reference: CRR with 20,000 steps (8.565256).
Timings are single-threaded on the development machine (WSL2), price only.

| Trade | Engine | Price | Error vs reference | MC std. error | Time |
|---|---|---:|---:|---:|---:|
| European call K=105 | Analytic | 8.94118 | — | | <1 ms |
| | Tree (1,000) | 8.94175 | +0.00057 | | 8 ms |
| | FD (400×400) | 8.94130 | +0.00013 | | 37 ms |
| | MC (100k) | 8.96482 | +0.02364 | 0.04228 | 7 ms |
| American put K=100 | Tree (1,000) | 8.56574 | +0.00049 | | 41 ms |
| | FD (400×400) | 8.56383 | −0.00143 | | 41 ms |
| | MC LSM (100k, 50 dates) | 8.56160 | −0.00366 | 0.01668 | 668 ms |
| Cash digital call K=100 | Analytic | 0.47372 | — | | <1 ms |
| | FD | 0.47372 | 0.00000 | | 35 ms |
| | MC | 0.47355 | −0.00017 | 0.00014 | 2 ms |
| Down-and-out call K=100 H=90 | Analytic | 8.13881 | — | | 1 ms |
| | FD | 8.13878 | −0.00003 | | 30 ms |
| | MC (100k, 100 steps) | 8.19028 | +0.05147 | 0.04632 | 357 ms |

Price plus all Greeks (11 valuations): FD barrier ≈ 0.3 s, MC barrier ≈ 3.6 s.

---

## 10. Known limitations and model risk

| Area | Limitation | Impact | Planned |
|---|---|---|---|
| Dates | Real dates, calendars and day counts for the Indian market (§13); other currencies still use year fractions | Small errors in discount factors and accruals outside INR; US holidays not populated | Phase 2 |
| Volatility dynamics | Single implied vol at (K, T) in GBM; smile not in the dynamics | Barriers, digitals and Americans are mispriced when the smile is pronounced (vanna/volga effects absent) | Phase 3 (local vol, Heston, SLV, vanna-volga) |
| Term structure in Analytic/Tree | T-equivalent constant rates | For barriers and Americans on steep curves, use FD or MC | — |
| Barrier monitoring | Continuous only | Discretely monitored barriers (daily fixings) are mispriced; Broadie-Glasserman shift not applied | Phase 3 |
| Curve interpolation | Log-linear discount factors | Step-shaped forwards; fine for discounting, crude for forward-sensitive products | Phase 2 |
| FX-implied curves | Built from outright forwards only; no cross-currency basis swaps | Flat-forward extrapolation past the last FX forward (5Y INR, 10Y EUR/JPY in the sample) | Phase 2 |
| Rates risk | Parallel zero-curve bumps on built curves | No bucketed / par-instrument DV01, no re-bootstrap; rho under collateral moves the implied curve, not OIS quotes | Phase 2 |
| Credit, funding | No CVA/DVA/FVA; collateral discounting only | Uncollateralised trades are not adjusted | Phase 5 |
| MC | Fixed seed; LSM in-sample regression | Results reproducible but a single seed's sampling error is fixed; slight LSM foresight bias | — |
| Sample data | Illustrative quotes | Not for valuation of real trades | Replace with market data |

---

## 11. Extending the library

**New product**

1. Add a frozen dataclass deriving from `Product` in `products/` with a vectorised
   `payoff(S)`, a `label` and any `validate()` checks.
2. Add it to `supported` in each engine that can price it. FD and MC usually price new
   European-style payoffs through `payoff` unchanged.
3. Add it to `PRODUCTS` and `_build_product()` in `derivpricer/gui/main_window.py`.
4. Add a benchmark test against a published value or an identity.

**New engine**

1. Subclass `PricingEngine`, set `name` and `supported`, implement `_price(product, market)`.
   Set `last_stderr` if the engine is statistical.
2. Register it in `ENGINE_REGISTRY` in `pricing.py` (order = preference).
3. Cross-check it against an existing engine in the tests.

**New currency or index**

Add it to the quotes JSON: a new block under `currencies` (OIS quotes and optional
`indices`), and an FX pair against the collateral currency under `fx` if FX-implied
discounting is needed. No code change is required.

---

## 12. References

* Black, F. and Scholes, M. (1973). The Pricing of Options and Corporate Liabilities. *Journal of Political Economy* 81(3).
* Garman, M. and Kohlhagen, S. (1983). Foreign Currency Option Values. *Journal of International Money and Finance* 2(3).
* Cox, J., Ross, S. and Rubinstein, M. (1979). Option Pricing: A Simplified Approach. *Journal of Financial Economics* 7(3).
* Reiner, E. and Rubinstein, M. (1991). Breaking Down the Barriers. *Risk* 4(8).
* Haug, E. G. (2007). *The Complete Guide to Option Pricing Formulas*, 2nd ed. McGraw-Hill.
* Hull, J. C. *Options, Futures, and Other Derivatives*. Pearson.
* Crank, J. and Nicolson, P. (1947). A Practical Method for Numerical Evaluation of Solutions of Partial Differential Equations of the Heat-Conduction Type.
* Rannacher, R. (1984). Finite Element Solution of Diffusion Problems with Irregular Data. *Numerische Mathematik* 43.
* Longstaff, F. and Schwartz, E. (2001). Valuing American Options by Simulation: A Simple Least-Squares Approach. *Review of Financial Studies* 14(1).
* Glasserman, P. (2003). *Monte Carlo Methods in Financial Engineering*. Springer.
* Ametrano, F. and Bianchetti, M. (2013). Everything You Always Wanted to Know About Multiple Interest Rate Curve Bootstrapping but Were Afraid to Ask. SSRN.
* Fujii, M., Shimada, Y. and Takahashi, A. (2010). A Note on Construction of Multiple Swap Curves with and without Collateral. *FSA Research Review* 6.
* Piterbarg, V. (2010). Funding Beyond Discounting: Collateral Agreements and Derivatives Pricing. *Risk* 23(2).

---

## 13. Indian market: NSE and CCIL conventions

`derivpricer/dates.py` adds real dates; `derivpricer/india/` adds Indian calendars, NSE
contracts, CCIL/FIMMDA rate conventions and an INR curve set. Everything market-specific is
in **`derivpricer/india/data/india_market.json`**, with a source note per section. Holidays,
lot sizes and conventions change: verify against current NSE, CCIL, FIMMDA and RBI circulars
and update the file every year.

### 13.1 Dates and calendars (`dates.py`)

| Item | Implementation |
|---|---|
| `Calendar` | Weekends plus named holidays; `years` lists the years whose holiday list is complete. Outside them only weekends are excluded and a `CalendarCoverageWarning` is raised (summarised by `summarise_coverage`). |
| Business-day conventions | Unadjusted, following, modified following, preceding, modified preceding |
| Day counts | ACT/365F, ACT/360, ACT/364, 30/360 (bond basis) |
| Tenors | `ON`, `TN`, `nD`, `nW`, `nM`, `nY`; month arithmetic clamps to month end |
| Schedules | Generated backward from maturity (short front stub; stubs under 7 days merged) |
| Curve time axis | ACT/365F years from the valuation date, so dated curves plug into every engine |

Calendars in the configuration:

| Calendar | Contents |
|---|---|
| `NSE_FO` | NSE equity / F&O trading holidays (2026: 16 weekday holidays incl. the 15-Jan Maharashtra municipal election) |
| `NSE_CD` | `NSE_FO` plus currency-segment closures (bank holidays) |
| `INR_SETTLEMENT` | Mumbai settlement for OIS / FX; proxied by `NSE_CD` |
| `USD_SETTLEMENT` | Weekends only (not populated) |

### 13.2 NSE option contracts (`india/nse.py`)

| | Index options (NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY) | USDINR options |
|---|---|---|
| Style / settlement | European, cash-settled | European, cash-settled in INR at the RBI reference rate |
| Weekly expiry | NIFTY only: every Tuesday | Friday; not listed in the monthly expiry's week |
| Monthly expiry | Last Tuesday of the month | Last trading day = 2 business days before the last business day of the month |
| Holiday rule | Move to the **previous** trading day | Same |
| Final settlement | Expiry + 1 business day | Expiry + 2 business days (= last business day for monthlies) |
| Premium settlement | Trade + 1 business day | Trade + 1 business day |
| Expiry time (for T) | 15:30 | 12:30 |
| Lot size (config) | 65 / 30 / 60 / 120 | USD 1,000 |

The Tuesday expiry follows SEBI's rule effective 1 September 2025. In 2026 six exchange holidays
fall on a Tuesday, so the affected NIFTY weeklies and monthlies expire on Monday (tested).

### 13.3 Time to expiry

$T$ is ACT/365 calendar time from the valuation **date-time** to the expiry date at the
contract's expiry time. Options can therefore be valued intraday, including on expiry day
(at 12:30 on expiry day a NIFTY option has $T = 3/24$ days). Valuing after the expiry time
raises an error.

### 13.4 Settlement-timing adjustment

Engines return the value of a payoff paid at expiry, funded today. NSE premium settles
T+1 and the payoff settles after expiry, so the reported price is

$$V_{reported} = V_{engine}\cdot\frac{P(0,t_{settle})}{P(0,T)}\cdot\frac{1}{P(0,t_{premium})}$$

on the INR discount curve in use. It is a few basis points of the premium (about 1.0003 for a
weekly NIFTY option) and is shown in the GUI.

### 13.5 INR curves on real dates (`market/dated.py`, `india/curves.py`)

| Curve | Instruments | Conventions (configurable) |
|---|---|---|
| MIBOR OIS | `ON` fixing (deposit to next business day), par OIS 1M–10Y | ACT/365F, spot T+1, modified following, `INR_SETTLEMENT`; single payment up to 1Y, semi-annual beyond (FIMMDA) |
| SOFR OIS | `ON`, par OIS | ACT/360, spot T+2, annual |
| INR implied (USD collateral) | USDINR spot + forward points (paise) or outrights | Spot T+2 on the joint INR/USD calendar; forward value dates modified following from spot |

The OIS bootstrap solves one pillar per instrument at its end date (Brent, log-linear discount
factors), with $c\sum_i \tau_i P(t_i) = P(t_s) - P(t_e)$ and accruals in the instrument's day
count. A start date after the last pillar (T+2 spot after a 1-day fixing) is interpolated
inside the new segment.

The FX-implied INR curve uses forwards between the spot date and each value date:

$$P^{USD}_{INR}(T) = P^{OIS}_{INR}(t_s)\;\frac{S}{F(T)}\;\frac{P_{USD}(T)}{P_{USD}(t_s)}$$

Discounting choice:

| Trade | INR discount curve |
|---|---|
| NSE index options (exchange-cleared, INR) | MIBOR OIS |
| USDINR options, USD collateral (default) | FX-implied INR curve; the model forward matches the quoted forward |
| USDINR options, INR collateral | MIBOR OIS |

`IndiaMarket.to_multicurve()` exposes the same curves to the generic multi-curve tooling.

### 13.6 GUI: India (NSE) tab

Valuation date-time, contract, expiry (from the calendar, holiday moves marked `*`), call/put,
strike, lots; spot, vol, dividend yield; rates from dated quotes (sample or **Load quotes JSON**)
or flat. Results per unit, per lot and total, with time to expiry, premium and final settlement
dates, the settlement factor and the curves used. The lower table lists upcoming expiries and
the calendar's holidays.

### 13.7 Validation (`tests/test_india.py`, 18 tests)

* Calendar rolls, modified following at month end, business-day counting, currency-segment
  extra closures, coverage warning.
* Tenors (month-end clamp, `ON`), ACT/365F, ACT/360, 30/360, semi-annual schedule.
* NIFTY weekly moves to Monday 2-Mar-2026 (Holi); March monthly moves to Monday 30-Mar
  (Mahavir Jayanti) with settlement 1-Apr; BANKNIFTY monthly-only, November moved to 23-Nov.
* USDINR: December last trading day 29-Dec, settlement 31-Dec; Christmas weekly moves to 24-Dec;
  no weekly in the monthly week.
* Every MIBOR and SOFR OIS quote reprices to $10^{-11}$; MIBOR payment frequency and T+1 spot;
  every USDINR forward reprices to $10^{-12}$; T+2 FX spot date; the 25 bp sample basis is recovered.
* NIFTY time to expiry (4.000 days), lot scaling, settlement factor; intraday on expiry day and
  the expired-option error; USDINR put-call parity on the implied curve; flat-rate mode.

### 13.8 India-specific limitations

* Holiday data covers 2026 only; later dates use weekends only (warned). Add 2027 when NSE
  publishes it.
* Mumbai settlement holidays are proxied by the NSE currency segment; US holidays are absent.
* MIBOR OIS spot lag T+1 and the RBI (not FBIL) reference rate are defaults to be confirmed.
* Index options use a flat dividend yield; NSE stock options, futures basis, MMIFOR, government
  securities and T-bills (CCIL securities settlement) are not covered yet.
* Lot sizes change by circular: keep the configuration file current.
