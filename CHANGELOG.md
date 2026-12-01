# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.3.1] - 2026-12-01

First release on PyPI. No changes to pricing behaviour.

### Changed
- The GUI moved from the top-level `gui` package to the `derivpricer.gui` subpackage, so it
  ships inside the `derivpricer` distribution. The `derivpricer-gui` entry point now
  points at `derivpricer.gui.app:main`; `main.py` and `launch_pricer.sh` launch it from
  there. The window icon is bundled as package data.
- The repository moved to
  [pi-theta-analytics-consulting/Derivatives-Pricer](https://github.com/pi-theta-analytics-consulting/Derivatives-Pricer);
  project URLs and README badges updated.
- README image and file links are absolute so they render on PyPI.
- README status note updated: calendars and day counts exist for INR since 0.3.0.

### Added
- `publish.yml` GitHub Actions workflow: builds with `python -m build` and uploads to PyPI
  via trusted publishing when a GitHub release is published.
- This changelog.

## [0.3.0] - 2026-11-27

### Added
- `derivpricer.dates`: business-day calendars with coverage warnings, roll conventions,
  tenors, ACT/365F, ACT/360, ACT/364 and 30/360 day counts, backward schedules.
- `derivpricer.market.dated`: dated OIS bootstrap and FX-forward-implied curves.
- `derivpricer.india`: 2026 NSE F&O and currency holidays, lot sizes, MIBOR OIS and USDINR
  conventions (with sources); NSE expiry calendars (Tuesday index expiries, USDINR
  weekly/monthly, holiday moves); settlement dates; intraday time to expiry;
  `price_nse_option` with lot scaling and settlement-timing adjustment; `IndiaMarket`
  (MIBOR OIS, SOFR OIS, USD-collateral INR curve from forward points).
- GUI: India (NSE) tab.
- `pyproject.toml`: installable from GitHub, `derivpricer-gui` entry point.
- 18 new tests (83 in total); CI installs the package and runs all examples.
- Docs: TECHNICAL.md section 13, README and ROADMAP updates; `examples/india_nse.py`.

[0.3.1]: https://github.com/pi-theta-analytics-consulting/Derivatives-Pricer/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/pi-theta-analytics-consulting/Derivatives-Pricer/releases/tag/v0.3.0
