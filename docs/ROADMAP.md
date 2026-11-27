# Roadmap

| Phase | Scope | Status |
|---|---|---|
| 1. Foundation | Market data, curve bootstrapping, product/model/engine framework, Greeks, GUI; FX and equity forwards, vanillas, digitals, barriers. Added in v0.2.0: multi-curve builder (USD/EUR/JPY/INR OIS, EURIBOR/TIBOR projection, FX-implied collateral curves). Added in v0.3.0: Indian market: NSE/CCIL calendars, NSE index and USDINR option expiries and settlement, dated MIBOR OIS and USDINR-implied INR curves | **Delivered (v0.3.0)** |
| 2. Rates and fixed income | Dates/calendars/day counts for all currencies (INR done in v0.3.0); Indian G-secs, T-bills, MMIFOR and CCIL securities settlement; cross-currency basis swaps; FRAs, IRS, OIS swaps, caps/floors (Black/Bachelier), European swaptions (SABR), fixed/floating/callable bonds, bond analytics (YTM, duration, convexity, DV01, KRD) | Next |
| 3. Path-dependent exotics and smile | Local vol (Dupire), Heston (COS/FFT and MC), SLV; double/discrete barriers, one-touch/no-touch, Asians, lookbacks, cliquets, variance swaps, quantos; FX TARFs and accumulators; vol surface builder (FX delta quotes, SVI) | |
| 4. Structured products | Payoff scripting language; autocallables (Phoenix, snowball), reverse convertibles, worst-of/basket options, range accruals, CMS and CMS-spread options, Bermudan swaptions (Hull-White, LMM) | |
| 5. Hybrids and xVA | Multi-asset correlated MC: equity-rates, FX-rates hybrids, PRDCs, convertible bonds; CVA/DVA basics | |
| 6. ML / AI | Neural-network surrogate pricers, NN calibration (Heston/SABR), deep hedging, AAD Greeks | |
