"""Main application window."""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import Qt, QThreadPool
from PySide6.QtGui import QAction, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView,
    QLabel, QMainWindow, QMessageBox, QPushButton, QScrollArea, QSpinBox, QSplitter,
    QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from derivpricer import (
    AssetClass, BarrierOption, BarrierType, Deposit, DigitalOption, DigitalType, EuropeanOption,
    AmericanOption, FlatCurve, FlatVol, Forward, MarketData, OptionType, Swap,
    available_engines, bootstrap_curve, make_engine, price, split_pair,
)
from derivpricer.engines import AnalyticEngine
from derivpricer.risk import compute_greeks

from .india_tab import IndiaTab
from .multicurve_tab import MultiCurveTab
from .widgets import PLOT_COLORS, PlotWidget, spin, style_axes
from .worker import Worker

RATES_FLAT, RATES_SINGLE, RATES_MULTI = "Flat inputs", "Single curve (Curve Builder)", "Multi-curve"

PRODUCTS = ["European Option", "American Option", "Digital Option", "Barrier Option", "Forward"]

GREEK_LABELS = [
    ("delta", "Delta"), ("gamma", "Gamma"), ("vega", "Vega (1 vol pt)"),
    ("theta", "Theta (1 day)"), ("rho", "Rho (1% dom. rate)"), ("carry_rho", "Rho (1% carry)"),
]

DEFAULT_CURVE = [
    ("Deposit", 0.25, 6.50), ("Deposit", 0.5, 6.60), ("Deposit", 1.0, 6.70),
    ("Swap", 2.0, 6.55), ("Swap", 3.0, 6.50), ("Swap", 5.0, 6.45),
    ("Swap", 7.0, 6.50), ("Swap", 10.0, 6.60),
]


def fmt(x, nd=6):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "—"
    return f"{x:,.{nd}f}"


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Derivatives Pricer — Phase 1")
        self.resize(1320, 820)
        self.pool = QThreadPool.globalInstance()
        self.bootstrapped_curve = None
        self.multicurve = None
        self._busy = False

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self._build_inputs())
        splitter.addWidget(self._build_outputs())
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([400, 920])
        self.setCentralWidget(splitter)
        self._build_menu()
        self.statusBar().showMessage("Ready")

        self._on_asset_class_changed()
        self._on_product_changed()
        self.mc_tab.on_build(silent=True)
        self.expiry.valueChanged.connect(self._update_curve_info)
        self.spot.valueChanged.connect(self._update_curve_info)

    # ================================================================ layout
    def _build_menu(self):
        file_menu = self.menuBar().addMenu("&File")
        quit_act = QAction("E&xit", self)
        quit_act.triggered.connect(self.close)
        file_menu.addAction(quit_act)
        help_menu = self.menuBar().addMenu("&Help")
        about = QAction("&About", self)
        about.triggered.connect(lambda: QMessageBox.information(
            self, "About",
            "Derivatives Pricer — Phase 1\n\nFX & equity forwards, European/American, digital and "
            "barrier options.\nEngines: Analytic, Binomial tree, Crank-Nicolson FD, Monte Carlo."))
        help_menu.addAction(about)

    def _build_inputs(self):
        panel = QWidget()
        v = QVBoxLayout(panel)

        # --- trade -----------------------------------------------------------
        trade = QGroupBox("Trade")
        f = QFormLayout(trade)
        self.asset_class = QComboBox()
        self.asset_class.addItems([AssetClass.EQUITY.value, AssetClass.FX.value])
        self.asset_class.currentIndexChanged.connect(self._on_asset_class_changed)
        self.product = QComboBox()
        self.product.addItems(PRODUCTS)
        self.product.currentIndexChanged.connect(self._on_product_changed)
        self.option_type = QComboBox()
        self.option_type.addItems([t.value for t in OptionType])
        self.strike = spin(100.0, 1e-6, 1e9, 4)
        self.expiry = spin(1.0, 1 / 365, 50.0, 4, 0.25, " y")
        self.notional = spin(1_000_000, 0, 1e12, 0, 100_000)
        self.digital_type = QComboBox()
        self.digital_type.addItems([t.value for t in DigitalType])
        self.payout = spin(1.0, 0, 1e9, 4)
        self.barrier_type = QComboBox()
        self.barrier_type.addItems([t.value for t in BarrierType])
        self.barrier_type.currentIndexChanged.connect(self._suggest_barrier)
        self.barrier = spin(90.0, 1e-6, 1e9, 4)
        self.rebate = spin(0.0, 0, 1e9, 4)
        f.addRow("Asset class", self.asset_class)
        f.addRow("Product", self.product)
        f.addRow("Call / Put", self.option_type)
        f.addRow("Strike", self.strike)
        f.addRow("Expiry", self.expiry)
        f.addRow("Notional", self.notional)
        f.addRow("Digital type", self.digital_type)
        f.addRow("Cash payout", self.payout)
        f.addRow("Barrier type", self.barrier_type)
        f.addRow("Barrier level", self.barrier)
        f.addRow("Rebate", self.rebate)
        self.trade_form = f
        v.addWidget(trade)

        # --- market ----------------------------------------------------------
        mkt = QGroupBox("Market data")
        g = QFormLayout(mkt)
        self.spot = spin(100.0, 1e-6, 1e9, 4)
        self.dom_rate = spin(6.5, -10, 100, 4, 0.25, " %")
        self.carry_rate = spin(1.5, -10, 100, 4, 0.25, " %")
        self.vol = spin(20.0, 0.01, 500, 4, 1.0, " %")
        self.rates_source = QComboBox()
        self.rates_source.addItems([RATES_FLAT, RATES_SINGLE, RATES_MULTI])
        self.rates_source.model().item(1).setEnabled(False)
        self.rates_source.model().item(2).setEnabled(False)
        self.rates_source.currentIndexChanged.connect(self._on_rates_source_changed)
        self.market_key = QComboBox()
        self.market_key.currentIndexChanged.connect(self._on_market_key_changed)
        self.market_key_label = QLabel("FX pair")
        self.curve_info = QLabel("")
        self.curve_info.setWordWrap(True)
        self.curve_info.setStyleSheet("color: #555555;")
        self.carry_label = QLabel("Dividend yield")
        self.dom_label = QLabel("Risk-free rate")
        g.addRow("Rates from", self.rates_source)
        g.addRow(self.market_key_label, self.market_key)
        g.addRow("Spot", self.spot)
        g.addRow(self.dom_label, self.dom_rate)
        g.addRow(self.carry_label, self.carry_rate)
        g.addRow("Volatility", self.vol)
        g.addRow(self.curve_info)
        self.market_form = g
        v.addWidget(mkt)

        # --- engine ----------------------------------------------------------
        eng = QGroupBox("Pricing engine")
        h = QFormLayout(eng)
        self.engine = QComboBox()
        self.mc_paths = QSpinBox()
        self.mc_paths.setRange(1_000, 5_000_000)
        self.mc_paths.setSingleStep(50_000)
        self.mc_paths.setValue(100_000)
        self.mc_steps = QSpinBox()
        self.mc_steps.setRange(1, 5000)
        self.mc_steps.setValue(100)
        self.fd_grid = QSpinBox()
        self.fd_grid.setRange(50, 5000)
        self.fd_grid.setValue(400)
        self.tree_steps = QSpinBox()
        self.tree_steps.setRange(10, 20000)
        self.tree_steps.setValue(1000)
        h.addRow("Engine", self.engine)
        h.addRow("MC paths", self.mc_paths)
        h.addRow("MC time steps", self.mc_steps)
        h.addRow("FD grid (space = time)", self.fd_grid)
        h.addRow("Tree steps", self.tree_steps)
        v.addWidget(eng)

        btns = QHBoxLayout()
        self.price_btn = QPushButton("Price")
        self.price_btn.setDefault(True)
        self.price_btn.setMinimumHeight(34)
        self.price_btn.clicked.connect(self.on_price)
        self.compare_btn = QPushButton("Compare engines")
        self.compare_btn.setMinimumHeight(34)
        self.compare_btn.clicked.connect(self.on_compare)
        btns.addWidget(self.price_btn)
        btns.addWidget(self.compare_btn)
        v.addLayout(btns)
        v.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidget(panel)
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(380)
        return scroll

    def _build_outputs(self):
        self.tabs = QTabWidget()

        # results
        res = QWidget()
        rv = QVBoxLayout(res)
        self.result_title = QLabel("Press Price to value the trade.")
        f = QFont()
        f.setPointSize(11)
        f.setBold(True)
        self.result_title.setFont(f)
        self.result_title.setWordWrap(True)
        self.result_table = self._make_table(["Measure", "Per unit", "Total (× notional)"])
        self.result_info = QLabel("")
        self.result_info.setWordWrap(True)
        rv.addWidget(self.result_title)
        rv.addWidget(self.result_table)
        rv.addWidget(self.result_info)
        self.tabs.addTab(res, "Results")

        # compare
        cmp_w = QWidget()
        cv = QVBoxLayout(cmp_w)
        cv.addWidget(QLabel("Same trade priced by every engine that supports it."))
        self.compare_table = self._make_table(
            ["Engine", "Price (per unit)", "Std. error", "Diff vs first", "Time (s)"])
        cv.addWidget(self.compare_table)
        self.tabs.addTab(cmp_w, "Engine comparison")

        # charts
        ch = QWidget()
        chv = QVBoxLayout(ch)
        ctl = QHBoxLayout()
        self.chart_kind = QComboBox()
        self.chart_kind.addItems(["Price vs spot (with payoff)", "Delta vs spot", "Gamma vs spot",
                                  "Vega vs spot", "Price vs volatility", "Price vs time to expiry"])
        self.chart_btn = QPushButton("Plot")
        self.chart_btn.clicked.connect(self.on_chart)
        ctl.addWidget(QLabel("Chart"))
        ctl.addWidget(self.chart_kind, 1)
        ctl.addWidget(self.chart_btn)
        chv.addLayout(ctl)
        self.plot = PlotWidget()
        chv.addWidget(self.plot)
        self.tabs.addTab(ch, "Charts")

        # curve builder
        self.tabs.addTab(self._build_curve_tab(), "Curve Builder")
        self.mc_tab = MultiCurveTab()
        self.mc_tab.built.connect(self._on_multicurve_built)
        self.tabs.addTab(self.mc_tab, "Multi-Curve")
        self.india_tab = IndiaTab()
        self.tabs.addTab(self.india_tab, "India (NSE)")
        return self.tabs

    def _build_curve_tab(self):
        w = QWidget()
        h = QHBoxLayout(w)
        left = QVBoxLayout()
        left.addWidget(QLabel("Instruments (rates in %; swaps annual fixed, single curve)"))
        self.curve_table = QTableWidget(0, 3)
        self.curve_table.setHorizontalHeaderLabels(["Type", "Tenor (y)", "Rate (%)"])
        self.curve_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        for typ, ten, rate in DEFAULT_CURVE:
            self._add_curve_row(typ, ten, rate)
        left.addWidget(self.curve_table)
        row = QHBoxLayout()
        add = QPushButton("Add row")
        add.clicked.connect(lambda: self._add_curve_row("Swap", 15.0, 6.7))
        rem = QPushButton("Remove row")
        rem.clicked.connect(lambda: self.curve_table.removeRow(max(self.curve_table.currentRow(), 0))
                            if self.curve_table.rowCount() else None)
        boot = QPushButton("Bootstrap")
        boot.clicked.connect(self.on_bootstrap)
        row.addWidget(add)
        row.addWidget(rem)
        row.addWidget(boot)
        left.addLayout(row)
        self.pillar_table = self._make_table(["Tenor", "Discount factor", "Zero rate (cc %)"])
        left.addWidget(self.pillar_table)
        lw = QWidget()
        lw.setLayout(left)
        lw.setMaximumWidth(380)
        h.addWidget(lw)
        self.curve_plot = PlotWidget()
        h.addWidget(self.curve_plot, 1)
        return w

    def _add_curve_row(self, typ, tenor, rate):
        r = self.curve_table.rowCount()
        self.curve_table.insertRow(r)
        combo = QComboBox()
        combo.addItems(["Deposit", "Swap"])
        combo.setCurrentText(typ)
        self.curve_table.setCellWidget(r, 0, combo)
        self.curve_table.setItem(r, 1, QTableWidgetItem(f"{tenor:g}"))
        self.curve_table.setItem(r, 2, QTableWidgetItem(f"{rate:g}"))

    @staticmethod
    def _make_table(headers):
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setAlternatingRowColors(True)
        return t

    # ============================================================ reactions
    def _set_row_visible(self, widget, visible):
        self.trade_form.setRowVisible(widget, visible)

    def _on_asset_class_changed(self):
        fx = self.asset_class.currentText() == AssetClass.FX.value
        self.carry_label.setText("Foreign rate" if fx else "Dividend yield")
        self.dom_label.setText("Domestic rate" if fx else "Risk-free rate")
        changed = fx != getattr(self, "_was_fx", False)
        self._was_fx = fx
        if fx and changed:
            self.spot.setValue(83.25)
            self.strike.setValue(84.0)
            self.carry_rate.setValue(4.5)
            self.vol.setValue(5.0)
            self.barrier.setValue(80.0)
        elif not fx and changed:
            self.spot.setValue(100.0)
            self.strike.setValue(100.0)
            self.carry_rate.setValue(1.5)
            self.vol.setValue(20.0)
            self.barrier.setValue(90.0)
        self._refresh_market_keys()

    def _on_product_changed(self):
        p = self.product.currentText()
        self._set_row_visible(self.option_type, p != "Forward")
        self._set_row_visible(self.digital_type, p == "Digital Option")
        self._set_row_visible(self.payout, p == "Digital Option")
        for w in (self.barrier_type, self.barrier, self.rebate):
            self._set_row_visible(w, p == "Barrier Option")
        current = self.engine.currentText()
        self.engine.clear()
        self.engine.addItems(available_engines(self._build_product()))
        idx = self.engine.findText(current)
        if idx >= 0:
            self.engine.setCurrentIndex(idx)

    def _suggest_barrier(self):
        bt = BarrierType(self.barrier_type.currentText())
        S = self.spot.value()
        if bt.is_down and self.barrier.value() >= S:
            self.barrier.setValue(round(S * 0.9, 4))
        if not bt.is_down and self.barrier.value() <= S:
            self.barrier.setValue(round(S * 1.1, 4))

    # ============================================================ model I/O
    def _build_product(self):
        p = self.product.currentText()
        T, N, K = self.expiry.value(), self.notional.value(), self.strike.value()
        ot = OptionType(self.option_type.currentText())
        if p == "Forward":
            return Forward(T, N, strike=K)
        if p == "European Option":
            return EuropeanOption(T, N, option_type=ot, strike=K)
        if p == "American Option":
            return AmericanOption(T, N, option_type=ot, strike=K)
        if p == "Digital Option":
            return DigitalOption(T, N, option_type=ot, strike=K,
                                 digital_type=DigitalType(self.digital_type.currentText()),
                                 payout=self.payout.value())
        return BarrierOption(T, N, option_type=ot, strike=K,
                             barrier_type=BarrierType(self.barrier_type.currentText()),
                             barrier=self.barrier.value(), rebate=self.rebate.value())

    def _build_market(self):
        src = self.rates_source.currentText()
        fx = self.asset_class.currentText() == AssetClass.FX.value
        vol = FlatVol(self.vol.value() / 100)
        if src == RATES_MULTI and self.multicurve is not None:
            key = self.market_key.currentText()
            if fx:
                return self.multicurve.fx_market_data(key, vol, spot=self.spot.value())
            return self.multicurve.equity_market_data(key, self.spot.value(),
                                                      FlatCurve(self.carry_rate.value() / 100), vol)
        dom = (self.bootstrapped_curve if (src == RATES_SINGLE and self.bootstrapped_curve)
               else FlatCurve(self.dom_rate.value() / 100))
        return MarketData(spot=self.spot.value(), discount_curve=dom,
                          carry_curve=FlatCurve(self.carry_rate.value() / 100),
                          vol_surface=FlatVol(self.vol.value() / 100),
                          asset_class=AssetClass(self.asset_class.currentText()))

    def _engine_settings(self, fast=False):
        paths = self.mc_paths.value()
        grid = self.fd_grid.value()
        return dict(n_paths=min(paths, 20_000) if fast else paths,
                    time_steps=self.mc_steps.value(),
                    space_steps=min(grid, 200) if fast else grid,
                    steps=min(self.tree_steps.value(), 300) if fast else self.tree_steps.value())

    def _engine(self, name, fast=False):
        s = self._engine_settings(fast)
        eng = make_engine(name, **s)
        # FD uses the same number of time and space steps
        if hasattr(eng, "N") and hasattr(eng, "M"):
            eng.N = eng.M
        return eng

    # ============================================================ actions
    def _run(self, fn, on_done, label):
        if self._busy:
            return
        self._busy = True
        for b in (self.price_btn, self.compare_btn, self.chart_btn):
            b.setEnabled(False)
        self.statusBar().showMessage(f"{label}…")
        worker = Worker(fn)
        worker.setAutoDelete(False)
        self._worker = worker  # keep a reference so signals are not garbage-collected
        worker.signals.finished.connect(lambda r: (self._done(), on_done(r)))
        worker.signals.error.connect(lambda e: (self._done(), self._error(e)))
        self.pool.start(worker)

    def _done(self):
        self._busy = False
        for b in (self.price_btn, self.compare_btn, self.chart_btn):
            b.setEnabled(True)

    def _error(self, msg):
        self.statusBar().showMessage("Error")
        QMessageBox.critical(self, "Pricing error", msg)

    # --- price ----------------------------------------------------------------
    def on_price(self):
        try:
            product, market = self._build_product(), self._build_market()
            engine = self._engine(self.engine.currentText())
        except Exception as exc:  # noqa: BLE001
            self._error(str(exc))
            return
        self._run(lambda: price(product, market, engine), self._show_result, "Pricing")

    def _show_result(self, res):
        p = res.product
        fx = self._build_market().asset_class is AssetClass.FX
        self.result_title.setText(f"{p.label}  —  {res.engine}")
        rows = [("Price", res.price, res.premium)]
        if fx:
            rows.append(("Price (domestic pips)", res.price * 1e4, None))
            rows.append(("Price (% of foreign notional)", res.price / self.spot.value() * 100, None))
        for key, label in GREEK_LABELS:
            v = res.greeks.get(key)
            rows.append((label, v, None if v is None else v * res.notional))
        self.result_table.setRowCount(len(rows))
        for i, (lbl, a, b) in enumerate(rows):
            self.result_table.setItem(i, 0, QTableWidgetItem(lbl))
            for j, val in ((1, a), (2, b)):
                item = QTableWidgetItem(fmt(val, 6 if j == 1 else 2))
                item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.result_table.setItem(i, j, item)
        info = f"Computed in {res.elapsed:.2f}s (price + 10 bump revaluations)."
        if res.stderr is not None and not math.isnan(res.stderr):
            info += f"  Monte Carlo standard error: {res.stderr:.6f} per unit."
        src = self.rates_source.currentText()
        if src == RATES_SINGLE and self.bootstrapped_curve is not None:
            info += "  Domestic discounting on bootstrapped curve."
        elif src == RATES_MULTI and self.multicurve is not None:
            info += "  " + self._curve_description()
        self.result_info.setText(info)
        self.tabs.setCurrentIndex(0)
        self.statusBar().showMessage(f"Priced: {res.price:,.6f} per unit, premium {res.premium:,.2f}")

    # --- compare ----------------------------------------------------------------
    def on_compare(self):
        product, market = self._build_product(), self._build_market()
        names = available_engines(product)

        def job():
            import time
            out = []
            for n in names:
                eng = self._engine(n)
                t0 = time.perf_counter()
                v = eng.price(product, market)
                out.append((n, v, getattr(eng, "last_stderr", None), time.perf_counter() - t0))
            return out

        self._run(job, self._show_compare, "Comparing engines")

    def _show_compare(self, rows):
        base = rows[0][1] if rows else 0.0
        self.compare_table.setRowCount(len(rows))
        for i, (n, v, se, t) in enumerate(rows):
            vals = [n, fmt(v), fmt(se) if se is not None else "—", fmt(v - base), f"{t:.3f}"]
            for j, s in enumerate(vals):
                item = QTableWidgetItem(s)
                if j:
                    item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.compare_table.setItem(i, j, item)
        self.tabs.setCurrentIndex(1)
        self.statusBar().showMessage("Engine comparison done")

    # --- charts ----------------------------------------------------------------
    def on_chart(self):
        product, market = self._build_product(), self._build_market()
        kind = self.chart_kind.currentText()
        name = self.engine.currentText()
        # analytic engine is used for profiles when it supports the product (fast and exact)
        analytic = AnalyticEngine()
        engine = analytic if analytic.supports(product) else self._engine(name, fast=True)

        def job():
            S0 = market.spot
            if kind.startswith("Price vs volatility"):
                xs = np.linspace(0.02, max(0.8, market.vol(getattr(product, "strike", S0), product.expiry) * 2.5), 40)
                from dataclasses import replace
                ys = [engine.price(product, replace(market, vol_surface=FlatVol(s))) for s in xs]
                return kind, xs * 100, {"Price": ys}, None
            if kind.startswith("Price vs time"):
                xs = np.linspace(max(product.expiry / 40, 1 / 365), product.expiry, 40)
                ys = [engine.price(product.with_expiry(t), market) for t in xs]
                return kind, xs, {"Price": ys}, None
            xs = np.linspace(S0 * 0.5, S0 * 1.5, 121 if engine is analytic else 41)
            if isinstance(product, BarrierOption):
                H = product.barrier
                xs = np.unique(np.sort(np.concatenate([xs, [H * 0.999, H * 1.001]])))
            if kind.startswith("Price"):
                ys = [engine.price(product, market.with_spot(s)) for s in xs]
                payoff = product.payoff(xs)
                if isinstance(product, BarrierOption) and product.barrier_type.is_knock_out:
                    payoff = np.where([product.is_breached(s) for s in xs], product.rebate, payoff)
                return kind, xs, {"Today": ys}, payoff
            key = kind.split()[0].lower()
            ys = [compute_greeks(product, market.with_spot(s), engine)[key] for s in xs]
            return kind, xs, {kind.split()[0]: ys}, None

        self._run(job, self._show_chart, "Building chart")

    def _show_chart(self, data):
        kind, xs, series, payoff = data
        self.plot.clear()
        ax = self.plot.figure.add_subplot(111)
        for (lbl, ys), c in zip(series.items(), PLOT_COLORS):
            ax.plot(xs, ys, color=c, lw=2, label=lbl)
        if payoff is not None:
            ax.plot(xs, payoff, color="#888888", lw=1.2, ls="--", label="Payoff at expiry")
        product = self._build_product()
        xlabel = "Spot"
        if "volatility" in kind:
            xlabel = "Volatility (%)"
        elif "time" in kind:
            xlabel = "Time to expiry (years)"
        else:
            ax.axvline(self.spot.value(), color="#bbbbbb", lw=0.8)
            if isinstance(product, BarrierOption):
                ax.axvline(product.barrier, color="#c23b5a", lw=1, ls=":", label="Barrier")
        ylabel = kind.split(" vs ")[0] + " (per unit notional)"
        style_axes(ax, product.label, xlabel, ylabel)
        ax.legend(frameon=False)
        self.plot.draw()
        self.tabs.setCurrentIndex(2)
        self.statusBar().showMessage("Chart ready")

    # --- curve ----------------------------------------------------------------
    def on_bootstrap(self):
        try:
            insts = []
            for r in range(self.curve_table.rowCount()):
                typ = self.curve_table.cellWidget(r, 0).currentText()
                tenor = float(self.curve_table.item(r, 1).text())
                rate = float(self.curve_table.item(r, 2).text()) / 100
                insts.append(Deposit(tenor, rate) if typ == "Deposit" else Swap(tenor, rate, 1))
            curve = bootstrap_curve(insts)
        except Exception as exc:  # noqa: BLE001
            self._error(f"Bootstrap failed: {exc}")
            return
        self.bootstrapped_curve = curve
        self.rates_source.model().item(1).setEnabled(True)
        self.rates_source.setCurrentText(RATES_SINGLE)

        times, dfs = curve.nodes
        self.pillar_table.setRowCount(len(times) - 1)
        for i, (t, d) in enumerate(zip(times[1:], dfs[1:])):
            for j, s in enumerate([f"{t:g}y", f"{d:.6f}", f"{-math.log(d) / t * 100:.4f}"]):
                self.pillar_table.setItem(i, j, QTableWidgetItem(s))

        ts = np.linspace(0.01, times[-1], 300)
        self.curve_plot.clear()
        ax1 = self.curve_plot.figure.add_subplot(211)
        ax1.plot(ts, curve.zero_rate(ts) * 100, color=PLOT_COLORS[0], lw=2, label="Zero rate")
        fwd = curve.forward_rate(ts, ts + 0.25) * 100
        ax1.plot(ts, fwd, color=PLOT_COLORS[1], lw=1.5, label="3M forward")
        style_axes(ax1, "Bootstrapped curve", "", "Rate (%)")
        ax1.legend(frameon=False)
        ax2 = self.curve_plot.figure.add_subplot(212)
        ax2.plot(ts, curve.discount(ts), color=PLOT_COLORS[2], lw=2)
        style_axes(ax2, "Discount factors", "Maturity (years)", "DF")
        self.curve_plot.draw()
        self.statusBar().showMessage("Curve bootstrapped and selected for domestic discounting")

    # --- multi-curve -------------------------------------------------------------
    def _on_multicurve_built(self, market):
        first = self.multicurve is None
        self.multicurve = market
        self.rates_source.model().item(2).setEnabled(True)
        self._refresh_market_keys()
        if not first:
            self.rates_source.setCurrentText(RATES_MULTI)
            self.statusBar().showMessage("Multi-curve set built and selected for pricing")
        self._on_rates_source_changed()

    def _refresh_market_keys(self):
        if not hasattr(self, "market_key"):
            return
        fx = self.asset_class.currentText() == AssetClass.FX.value
        self.market_key_label.setText("FX pair" if fx else "Currency")
        current = self.market_key.currentText()
        self.market_key.blockSignals(True)
        self.market_key.clear()
        if self.multicurve is not None:
            items = self.multicurve.available_pairs() if fx else list(self.multicurve.currencies)
            self.market_key.addItems(items)
            idx = self.market_key.findText(current)
            if idx < 0 and fx:
                idx = self.market_key.findText("USDINR")
            self.market_key.setCurrentIndex(max(idx, 0))
        self.market_key.blockSignals(False)
        self._on_rates_source_changed()

    def _on_rates_source_changed(self):
        src = self.rates_source.currentText()
        fx = self.asset_class.currentText() == AssetClass.FX.value
        multi = src == RATES_MULTI and self.multicurve is not None
        self.market_form.setRowVisible(self.market_key, multi)
        self.dom_rate.setEnabled(src == RATES_FLAT)
        self.carry_rate.setEnabled(not (multi and fx))
        if multi:
            self._on_market_key_changed()  # pull spot for the selected pair from the curve set
        else:
            self._update_curve_info()

    def _on_market_key_changed(self):
        if (self.rates_source.currentText() == RATES_MULTI and self.multicurve is not None
                and self.asset_class.currentText() == AssetClass.FX.value):
            try:
                S = self.multicurve.fx_spot(self.market_key.currentText())
            except KeyError:
                S = None
            if S is not None:
                nd = 2 if S >= 20 else 4
                self.spot.setValue(round(S, 6))
                self.strike.setValue(round(S, nd))
                self._suggest_barrier()
        self._update_curve_info()

    def _curve_description(self):
        m, key = self.multicurve, self.market_key.currentText()
        if not key:
            return ""
        if self.asset_class.currentText() == AssetClass.FX.value:
            base, quote = split_pair(key)
            T = self.expiry.value()
            fwd = m.fx_forward(key, T, spot=self.spot.value())
            return (f"Domestic {quote}: {m.discount_source(quote)}. Foreign {base}: {m.discount_source(base)}. "
                    f"Forward at {T:g}y: {fwd:,.6g}.")
        return f"Discounting: {m.discount_source(key, key)}. Dividend yield from the input above."

    def _update_curve_info(self):
        if not hasattr(self, "curve_info"):
            return
        if self.rates_source.currentText() == RATES_MULTI and self.multicurve is not None:
            try:
                self.curve_info.setText(self._curve_description())
            except Exception as exc:  # noqa: BLE001
                self.curve_info.setText(str(exc))
        else:
            self.curve_info.setText("")
