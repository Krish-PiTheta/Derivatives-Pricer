"""India (NSE) tab: price NSE index and USDINR options on real dates with NSE/CCIL conventions."""
from __future__ import annotations

import datetime as dt
import math
import warnings

from PySide6.QtCore import QDateTime, Qt, QThreadPool
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDateTimeEdit, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QMessageBox, QPushButton, QScrollArea, QSpinBox, QSplitter, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from derivpricer import EuropeanOption, OptionType, available_engines
from derivpricer.dates import CalendarCoverageWarning, summarise_coverage
from derivpricer.india import IndiaConventions, IndiaMarket, expiries, price_nse_option

from .widgets import spin
from .worker import Worker

RATES_CURVES = "INR curves (dated quotes)"
RATES_FLAT = "Flat rates"

# Starting values only: enter the live spot and vol before pricing.
DEFAULT_SPOT = {"NIFTY": 26000.0, "BANKNIFTY": 58000.0, "FINNIFTY": 27000.0, "MIDCPNIFTY": 13000.0, "USDINR": 88.50}
DEFAULT_VOL = {"NIFTY": 12.0, "BANKNIFTY": 14.0, "FINNIFTY": 13.0, "MIDCPNIFTY": 16.0, "USDINR": 4.0}
STRIKE_STEP = {"NIFTY": 50, "BANKNIFTY": 100, "FINNIFTY": 50, "MIDCPNIFTY": 25, "USDINR": 0.25}

GREEKS = [("delta", "Delta"), ("gamma", "Gamma"), ("vega", "Vega (1 vol pt)"), ("theta", "Theta (1 day)"),
          ("rho", "Rho (1% INR rate)"), ("carry_rho", "Rho (1% div. yield / USD rate)")]


def _now_rounded():
    now = dt.datetime.now().replace(second=0, microsecond=0)
    return now


class IndiaTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.conv = IndiaConventions.load()
        self.pool = QThreadPool.globalInstance()
        self.market: IndiaMarket | None = None
        self.market_note = ""
        self._busy = False

        split = QSplitter(Qt.Horizontal)
        split.addWidget(self._build_form())
        split.addWidget(self._build_outputs())
        split.setStretchFactor(1, 1)
        split.setSizes([380, 900])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)

        self._load_sample_market()
        self._on_contract_changed()

    # ================================================================ layout
    def _build_form(self):
        w = QWidget()
        v = QVBoxLayout(w)

        trade = QGroupBox("NSE contract")
        f = QFormLayout(trade)
        self.valuation = QDateTimeEdit(QDateTime(_now_rounded()))
        self.valuation.setDisplayFormat("ddd dd-MMM-yyyy HH:mm")
        self.valuation.setCalendarPopup(True)
        self.valuation.dateTimeChanged.connect(self._refresh_expiries)
        now_btn = QPushButton("Now")
        now_btn.setMaximumWidth(48)
        now_btn.clicked.connect(lambda: self.valuation.setDateTime(QDateTime(_now_rounded())))
        vrow = QHBoxLayout()
        vrow.addWidget(self.valuation, 1)
        vrow.addWidget(now_btn)
        self.contract = QComboBox()
        self.contract.addItems(self.conv.contracts())
        self.contract.currentIndexChanged.connect(self._on_contract_changed)
        self.expiry = QComboBox()
        self.expiry.currentIndexChanged.connect(self._update_expiry_info)
        self.option_type = QComboBox()
        self.option_type.addItems([t.value for t in OptionType])
        self.strike = spin(26000.0, 1e-4, 1e7, 2, 50.0)
        self.lots = QSpinBox()
        self.lots.setRange(1, 100000)
        self.lots.setValue(1)
        self.lot_label = QLabel()
        f.addRow("Valuation", vrow)
        f.addRow("Underlying", self.contract)
        f.addRow("Expiry", self.expiry)
        f.addRow("Call / Put", self.option_type)
        f.addRow("Strike", self.strike)
        f.addRow("Lots", self.lots)
        f.addRow("Lot size", self.lot_label)
        v.addWidget(trade)

        mkt = QGroupBox("Market")
        g = QFormLayout(mkt)
        self.spot = spin(26000.0, 1e-4, 1e7, 4, 50.0)
        self.vol = spin(12.0, 0.01, 300.0, 2, 0.5, " %")
        self.div = spin(1.2, -5.0, 20.0, 3, 0.1, " %")
        self.rates_mode = QComboBox()
        self.rates_mode.addItems([RATES_CURVES, RATES_FLAT])
        self.rates_mode.currentIndexChanged.connect(self._on_rates_mode)
        self.collateral = QComboBox()
        self.collateral.addItems(["USD", "INR"])
        self.inr_rate = spin(5.5, -5, 50, 3, 0.05, " %")
        self.usd_rate = spin(3.75, -5, 50, 3, 0.05, " %")
        self.load_btn = QPushButton("Load quotes JSON…")
        self.load_btn.clicked.connect(self._load_quotes)
        self.quotes_label = QLabel()
        self.quotes_label.setWordWrap(True)
        self.quotes_label.setStyleSheet("color: #555555;")
        g.addRow("Spot", self.spot)
        g.addRow("Volatility", self.vol)
        g.addRow("Dividend yield", self.div)
        g.addRow("Rates", self.rates_mode)
        g.addRow("Collateral (USDINR)", self.collateral)
        g.addRow("INR rate (flat)", self.inr_rate)
        g.addRow("USD rate (flat)", self.usd_rate)
        g.addRow(self.load_btn)
        g.addRow(self.quotes_label)
        self.mkt_form = g
        v.addWidget(mkt)

        eng = QGroupBox("Engine")
        h = QFormLayout(eng)
        self.engine = QComboBox()
        self.engine.addItems(available_engines(EuropeanOption(1.0)))
        h.addRow("Engine", self.engine)
        v.addWidget(eng)

        self.price_btn = QPushButton("Price NSE option")
        self.price_btn.setMinimumHeight(34)
        self.price_btn.clicked.connect(self.on_price)
        v.addWidget(self.price_btn)
        v.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidget(w)
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(370)
        return scroll

    def _build_outputs(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.title = QLabel("Choose a contract and expiry, then press Price NSE option.")
        f = QFont()
        f.setPointSize(11)
        f.setBold(True)
        self.title.setFont(f)
        self.title.setWordWrap(True)
        v.addWidget(self.title)
        self.result = self._table(["Measure", "Per unit", "Per lot", "Total"])
        v.addWidget(self.result, 3)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(self.info)
        v.addWidget(QLabel("Expiry calendar  (* = moved for a holiday)"))
        self.exp_table = self._table(["Last trading day", "Type", "Settles", "Note"])
        v.addWidget(self.exp_table, 2)
        self.hol_label = QLabel("")
        self.hol_label.setWordWrap(True)
        self.hol_label.setStyleSheet("color: #555555;")
        v.addWidget(self.hol_label)
        return w

    @staticmethod
    def _table(headers):
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setAlternatingRowColors(True)
        return t

    # ================================================================ state
    def _val_dt(self) -> dt.datetime:
        return self.valuation.dateTime().toPython()

    def _spec(self):
        return self.conv.spec(self.contract.currentText())

    def _load_sample_market(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", CalendarCoverageWarning)
            self.market = IndiaMarket.sample(self._val_dt().date())
        self.market_note = "Sample quotes (ILLUSTRATIVE, not market data)"
        self._update_quotes_label()

    def _load_quotes(self):
        path, _ = QFileDialog.getOpenFileName(self, "Load INR quotes", "", "JSON (*.json)")
        if not path:
            return
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", CalendarCoverageWarning)
                self.market = IndiaMarket.from_json(path, self._val_dt().date())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Quotes", f"Could not build INR curves:\n{exc}")
            return
        self.market_note = f"Quotes: {path}"
        self.rates_mode.setCurrentText(RATES_CURVES)
        self._update_quotes_label()

    def _update_quotes_label(self):
        m = self.market
        if m is None:
            self.quotes_label.setText("")
            return
        txt = (f"{self.market_note}. Valuation {m.valuation:%d-%b-%Y}, USDINR spot {m.usdinr_spot:g}, "
               f"MIBOR OIS 1Y {float(m.inr_ois.zero_rate(1.0)) * 100:.2f}%, "
               f"INR (USD-collat.) 1Y {float(m.inr_usd.zero_rate(1.0)) * 100:.2f}%, "
               f"SOFR 1Y {float(m.usd_ois.zero_rate(1.0)) * 100:.2f}%.")
        if m.warnings:
            txt += "\n" + "\n".join(m.warnings)
        self.quotes_label.setText(txt)

    def _on_contract_changed(self):
        spec = self._spec()
        name = spec["name"]
        fx = spec["kind"] == "currency"
        self.lot_label.setText(f"{spec['lot_size']:g} {'USD' if fx else 'units'} per lot")
        step = STRIKE_STEP.get(name, 50)
        nd = 4 if fx else 2
        for s in (self.spot, self.strike):
            s.setDecimals(nd)
            s.setSingleStep(step)
        S = self.market.usdinr_spot if (fx and self.market) else DEFAULT_SPOT.get(name, 100.0)
        self.spot.setValue(S)
        self.strike.setValue(round(S / step) * step)
        self.vol.setValue(DEFAULT_VOL.get(name, 15.0))
        self.div.setValue(float(spec.get("default_dividend_yield", 0.0)))
        self.mkt_form.setRowVisible(self.div, not fx)
        self.mkt_form.setRowVisible(self.collateral, fx)
        self._on_rates_mode()
        self._refresh_expiries()

    def _on_rates_mode(self):
        flat = self.rates_mode.currentText() == RATES_FLAT
        fx = self._spec()["kind"] == "currency"
        self.mkt_form.setRowVisible(self.inr_rate, flat)
        self.mkt_form.setRowVisible(self.usd_rate, flat and fx)
        self.mkt_form.setRowVisible(self.collateral, fx and not flat)
        self.load_btn.setVisible(not flat)
        self.quotes_label.setVisible(not flat)

    def _refresh_expiries(self):
        name = self.contract.currentText()
        if not name:
            return
        val = self._val_dt()
        spec = self._spec()
        hh, mm = (int(x) for x in spec.get("expiry_time", "15:30").split(":"))
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", CalendarCoverageWarning)
            exps = [e for e in expiries(name, val.date(), 4, self.conv)
                    if dt.datetime.combine(e.date, dt.time(hh, mm)) > val]
            cal = self.conv.calendar(spec["calendar"])
            hols = cal.holidays_between(val.date(), val.date() + dt.timedelta(days=120))
        prev = self.expiry.currentData()
        if prev is not None and prev.underlying != name:
            prev = None                      # new contract: start from the nearest expiry
        self.expiry.blockSignals(True)
        self.expiry.clear()
        for e in exps:
            self.expiry.addItem(e.label, e)
        idx = next((i for i, e in enumerate(exps) if prev is not None and e.date == prev.date), 0)
        self.expiry.setCurrentIndex(idx)
        self.expiry.blockSignals(False)

        self.exp_table.setRowCount(len(exps))
        for i, e in enumerate(exps):
            for j, s in enumerate([f"{e.date:%a %d-%b-%Y} {spec.get('expiry_time', '15:30')}", e.kind,
                                   f"{e.settlement_date:%a %d-%b-%Y}", e.note]):
                self.exp_table.setItem(i, j, QTableWidgetItem(s))
        hol_txt = "; ".join(f"{d:%d-%b} {n}" for d, n in hols) or "none"
        cov = summarise_coverage(caught)
        self.hol_label.setText(f"{cal.name} holidays in the next 120 days: {hol_txt}."
                               + ("\n" + "\n".join(cov) if cov else ""))
        self._update_expiry_info()

    def _update_expiry_info(self):
        e = self.expiry.currentData()
        if e is None:
            return
        self.price_btn.setToolTip(f"Final settlement {e.settlement_date:%d-%b-%Y}")

    # ================================================================ pricing
    def on_price(self):
        if self._busy:
            return
        e = self.expiry.currentData()
        if e is None:
            QMessageBox.warning(self, "NSE option", "No live expiry for this valuation time.")
            return
        spec = self._spec()
        fx = spec["kind"] == "currency"
        flat = self.rates_mode.currentText() == RATES_FLAT
        kwargs = dict(underlying=spec["name"], expiry_date=e.date, strike=self.strike.value(),
                      option_type=self.option_type.currentText(), spot=self.spot.value(),
                      vol=self.vol.value() / 100, valuation=self._val_dt(), lots=self.lots.value(),
                      engine=self.engine.currentText(), conventions=self.conv)
        if flat:
            kwargs.update(rate=self.inr_rate.value() / 100, usd_rate=self.usd_rate.value() / 100)
        else:
            if self.market is None or self.market.valuation != self._val_dt().date():
                self._rebuild_market_for_date()
            kwargs.update(market=self.market, collateral=self.collateral.currentText())
        if not fx:
            kwargs["dividend_yield"] = self.div.value() / 100

        self._busy = True
        self.price_btn.setEnabled(False)
        worker = Worker(lambda: price_nse_option(**kwargs))
        worker.setAutoDelete(False)
        self._worker = worker
        worker.signals.finished.connect(self._show)
        worker.signals.error.connect(self._error)
        self.pool.start(worker)

    def _rebuild_market_for_date(self):
        quotes = self.market.quotes if self.market else None
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", CalendarCoverageWarning)
            self.market = (IndiaMarket.from_quotes(quotes, self._val_dt().date()) if quotes
                           else IndiaMarket.sample(self._val_dt().date()))
        self._update_quotes_label()

    def _done(self):
        self._busy = False
        self.price_btn.setEnabled(True)

    def _error(self, msg):
        self._done()
        QMessageBox.critical(self, "NSE option", msg)

    def _show(self, r):
        self._done()
        fx = self._spec()["kind"] == "currency"
        ccy = "INR"
        self.title.setText(f"{r.underlying} {r.expiry.date:%d-%b-%Y} {r.strike:g} {r.option_type.value}  ×  "
                           f"{r.lots} lot{'s' if r.lots > 1 else ''}  —  {r.engine}")
        gl, gt = r.greeks_lot(), r.greeks_total()
        rows = [(f"Premium ({ccy})", r.price_unit, r.price_lot, r.premium)]
        if fx:
            rows.append(("Premium (% of USD notional)", r.price_unit / self.spot.value() * 100, None, None))
        for k, lbl in GREEKS:
            if k in r.greeks_unit:
                rows.append((lbl, r.greeks_unit[k], gl[k], gt[k]))
        self.result.setRowCount(len(rows))
        for i, row in enumerate(rows):
            self.result.setItem(i, 0, QTableWidgetItem(row[0]))
            for j, val in enumerate(row[1:], start=1):
                nd = 4 if j == 1 else 2
                txt = "—" if val is None or (isinstance(val, float) and math.isnan(val)) else f"{val:,.{nd}f}"
                it = QTableWidgetItem(txt)
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.result.setItem(i, j, it)
        lines = [
            f"Time to expiry {r.days_to_expiry:.3f} days (ACT/365 to {r.expiry.date:%a %d-%b-%Y} "
            f"{self._spec().get('expiry_time', '15:30')}). Premium settles {r.premium_settlement_date:%a %d-%b-%Y}; "
            f"final settlement {r.expiry.settlement_date:%a %d-%b-%Y}"
            + (" at the RBI reference rate." if fx else " (cash)."),
            f"Rates: {r.rates_source}. Settlement-timing factor {r.settlement_factor:.6f}.",
        ]
        if r.expiry.note:
            lines.append(f"Expiry {r.expiry.note}.")
        if r.stderr is not None and not math.isnan(r.stderr):
            lines.append(f"Monte Carlo standard error {r.stderr:.4f} per unit.")
        lines += r.warnings
        self.info.setText("\n".join(lines))
