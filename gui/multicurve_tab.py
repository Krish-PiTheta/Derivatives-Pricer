"""Multi-curve builder tab: OIS, IBOR projection and FX-implied curves for USD, EUR, JPY, INR."""
from __future__ import annotations

import copy
import math

import numpy as np
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from derivpricer import (
    MultiCurveMarket, SAMPLE_QUOTES_PATH, ibor_forward, load_quotes, save_quotes, split_pair,
)

from .widgets import PLOT_COLORS, PlotWidget, spin, style_axes

CCY_COLORS = {"USD": PLOT_COLORS[0], "EUR": PLOT_COLORS[1], "JPY": PLOT_COLORS[2], "INR": PLOT_COLORS[3]}
ROW_TYPES = {"ois": ["Deposit", "OIS"], "ibor": ["Fixing", "FRA", "Swap"], "fx": ["Forward"]}
COLLATERAL_NONE = "None (own OIS)"


class MultiCurveTab(QWidget):
    """Edit quotes, build the curve set and show it. Emits ``built`` with the MultiCurveMarket."""

    built = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.quotes = load_quotes(SAMPLE_QUOTES_PATH)
        self.market: MultiCurveMarket | None = None
        self._current_set = None
        self._loading = False

        outer = QVBoxLayout(self)
        bar = QHBoxLayout()
        for text, slot in (("Load sample", self.on_load_sample), ("Load JSON…", self.on_load_json),
                           ("Save JSON…", self.on_save_json)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            bar.addWidget(b)
        bar.addSpacing(16)
        bar.addWidget(QLabel("Collateral"))
        self.collateral = QComboBox()
        self.collateral.currentIndexChanged.connect(self._on_collateral_changed)
        bar.addWidget(self.collateral)
        bar.addStretch(1)
        self.build_btn = QPushButton("Build curves")
        self.build_btn.setMinimumHeight(30)
        self.build_btn.clicked.connect(self.on_build)
        bar.addWidget(self.build_btn)
        outer.addLayout(bar)

        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setStyleSheet("color: #a05a00;")
        outer.addWidget(self.note)

        body = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(QLabel("Quote set"))
        self.set_combo = QComboBox()
        self.set_combo.currentIndexChanged.connect(self._on_set_changed)
        left.addWidget(self.set_combo)
        spot_row = QHBoxLayout()
        self.spot_label = QLabel("Spot")
        self.fx_spot = spin(1.0, 1e-8, 1e9, 6)
        spot_row.addWidget(self.spot_label)
        spot_row.addWidget(self.fx_spot, 1)
        left.addLayout(spot_row)
        self.conv_label = QLabel()
        self.conv_label.setWordWrap(True)
        left.addWidget(self.conv_label)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Type", "Start (y)", "Tenor/End (y)", "Quote"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().setVisible(False)
        left.addWidget(self.table, 3)
        rows = QHBoxLayout()
        add = QPushButton("Add row")
        add.clicked.connect(self._add_blank_row)
        rem = QPushButton("Remove row")
        rem.clicked.connect(lambda: self.table.removeRow(max(self.table.currentRow(), 0))
                            if self.table.rowCount() else None)
        rows.addWidget(add)
        rows.addWidget(rem)
        left.addLayout(rows)

        left.addWidget(QLabel("Built curve"))
        self.pillars = QTableWidget(0, 3)
        self.pillars.setHorizontalHeaderLabels(["Pillar", "Discount factor", "Zero rate (cc %)"])
        self.pillars.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.pillars.verticalHeader().setVisible(False)
        self.pillars.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.pillars.setAlternatingRowColors(True)
        left.addWidget(self.pillars, 2)

        lw = QWidget()
        lw.setLayout(left)
        lw.setMaximumWidth(440)
        body.addWidget(lw)
        self.plot = PlotWidget()
        body.addWidget(self.plot, 1)
        outer.addLayout(body, 1)

        self._load_quotes_into_ui()

    # ------------------------------------------------------------ quote sets
    def _sets(self):
        out = []
        for ccy, spec in self.quotes.get("currencies", {}).items():
            out.append((f"{ccy} · {spec.get('ois_index', 'OIS')} OIS (discounting)", ("ois", ccy, None)))
            for idx in spec.get("indices", {}):
                out.append((f"{ccy} · {idx} projection", ("ibor", ccy, idx)))
        for pair in self.quotes.get("fx", {}):
            out.append((f"FX · {pair} forwards", ("fx", None, pair)))
        return out

    def _load_quotes_into_ui(self):
        self._loading = True
        self._current_set = None
        self.set_combo.clear()
        for label, key in self._sets():
            self.set_combo.addItem(label, key)
        self.collateral.clear()
        ccys = list(self.quotes.get("currencies", {}))
        self.collateral.addItems(ccys + [COLLATERAL_NONE])
        coll = self.quotes.get("collateral") or COLLATERAL_NONE
        self.collateral.setCurrentText(coll if coll in ccys else COLLATERAL_NONE)
        self.note.setText(self.quotes.get("description", ""))
        self._loading = False
        self._on_set_changed()

    def _set_spec(self, key):
        kind, ccy, name = key
        if kind == "ois":
            return self.quotes["currencies"][ccy]
        if kind == "ibor":
            return self.quotes["currencies"][ccy]["indices"][name]
        return self.quotes["fx"][name]

    def _on_set_changed(self):
        if self._loading:
            return
        try:
            self._commit_table()
        except ValueError as exc:
            QMessageBox.warning(self, "Quote table", str(exc))
        key = self.set_combo.currentData()
        self._current_set = key
        if key is None:
            return
        kind, ccy, name = key
        spec = self._set_spec(key)
        self.table.setRowCount(0)
        is_fx = kind == "fx"
        self.spot_label.setVisible(is_fx)
        self.fx_spot.setVisible(is_fx)
        self.table.setColumnHidden(1, kind != "ibor")
        self.table.horizontalHeaderItem(3).setText("Outright" if is_fx else "Rate (%)")
        if kind == "ois":
            self.conv_label.setText(
                f"Overnight index {spec.get('ois_index')}. Deposits are simple rates; OIS fixed leg "
                f"{_freq(spec.get('ois_fixed_freq', 1))}. Discount curve for {ccy} collateral.")
            for r in spec["ois"]:
                self._add_row(r["type"], None, r["tenor"], r["rate"])
        elif kind == "ibor":
            self.conv_label.setText(
                f"{name}: fixed leg {_freq(spec.get('fixed_freq', 1))}, floating leg "
                f"{_freq(spec.get('float_freq', 2))}. Bootstrapped with {ccy} OIS discounting. "
                "FRA: Start and End in years.")
            for r in spec["quotes"]:
                if r["type"] == "FRA":
                    self._add_row("FRA", r["start"], r["end"], r["rate"])
                else:
                    self._add_row(r["type"], None, r["tenor"], r["rate"])
        else:
            base, quote = split_pair(name)
            self.spot_label.setText(f"Spot ({quote} per {base})")
            self.fx_spot.setValue(float(spec["spot"]))
            coll = self.quotes.get("collateral")
            implied = quote if base == coll else base if quote == coll else None
            self.conv_label.setText(
                f"Outright forwards. With {coll} collateral these imply the {implied} discount curve "
                f"from the {coll} OIS curve." if implied else
                "Forwards are only used when one side of the pair is the collateral currency.")
            for r in spec.get("forwards", []):
                self._add_row("Forward", None, r["tenor"], r["outright"])
        self._show_pillars()

    def _add_row(self, typ, start, tenor, quote):
        kind = self._current_set[0] if self._current_set else "ois"
        r = self.table.rowCount()
        self.table.insertRow(r)
        combo = QComboBox()
        combo.addItems(ROW_TYPES[kind])
        combo.setCurrentText(typ)
        self.table.setCellWidget(r, 0, combo)
        self.table.setItem(r, 1, QTableWidgetItem("" if start is None else f"{start:g}"))
        self.table.setItem(r, 2, QTableWidgetItem(f"{tenor:.6g}"))
        self.table.setItem(r, 3, QTableWidgetItem(f"{quote:.8g}"))

    def _add_blank_row(self):
        if not self._current_set:
            return
        kind = self._current_set[0]
        last = float(self.table.item(self.table.rowCount() - 1, 2).text()) if self.table.rowCount() else 1.0
        typ = {"ois": "OIS", "ibor": "Swap", "fx": "Forward"}[kind]
        quote = float(self.table.item(self.table.rowCount() - 1, 3).text()) if self.table.rowCount() else 1.0
        self._add_row(typ, None, last + 5, quote)

    def _commit_table(self):
        """Write the visible table back into ``self.quotes``."""
        key = self._current_set
        if key is None:
            return
        kind, ccy, name = key
        rows = []
        for r in range(self.table.rowCount()):
            typ = self.table.cellWidget(r, 0).currentText()
            try:
                start_txt = (self.table.item(r, 1).text() if self.table.item(r, 1) else "").strip()
                tenor = float(self.table.item(r, 2).text())
                quote = float(self.table.item(r, 3).text())
            except (AttributeError, ValueError):
                raise ValueError(f"Row {r + 1} of the {self.set_combo.itemText(self.set_combo.findData(key))} "
                                 "table is not a number.") from None
            if kind == "fx":
                rows.append({"tenor": tenor, "outright": quote})
            elif typ == "FRA":
                if not start_txt:
                    raise ValueError(f"Row {r + 1}: an FRA needs a start time.")
                rows.append({"type": "FRA", "start": float(start_txt), "end": tenor, "rate": quote})
            else:
                rows.append({"type": typ, "tenor": tenor, "rate": quote})
        spec = self._set_spec(key)
        if kind == "ois":
            spec["ois"] = rows
        elif kind == "ibor":
            spec["quotes"] = rows
        else:
            spec["forwards"] = rows
            spec["spot"] = self.fx_spot.value()

    def _on_collateral_changed(self):
        if self._loading:
            return
        txt = self.collateral.currentText()
        self.quotes["collateral"] = None if txt == COLLATERAL_NONE else txt

    # ------------------------------------------------------------ actions
    def on_load_sample(self):
        self.quotes = load_quotes(SAMPLE_QUOTES_PATH)
        self._load_quotes_into_ui()
        self.on_build()

    def on_load_json(self):
        path, _ = QFileDialog.getOpenFileName(self, "Load curve quotes", "", "JSON (*.json)")
        if not path:
            return
        try:
            q = load_quotes(path)
            MultiCurveMarket.from_quotes(q)  # validate before replacing
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(self, "Load failed", str(exc))
            return
        self.quotes = q
        self._load_quotes_into_ui()
        self.on_build()

    def on_save_json(self):
        try:
            self._commit_table()
        except ValueError as exc:
            QMessageBox.warning(self, "Quote table", str(exc))
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save curve quotes", "curve_quotes.json", "JSON (*.json)")
        if path:
            save_quotes(self.quotes, path)

    def on_build(self, silent=False):
        try:
            self._commit_table()
            market = MultiCurveMarket.from_quotes(copy.deepcopy(self.quotes))
        except Exception as exc:  # noqa: BLE001
            if not silent:
                QMessageBox.critical(self, "Curve build failed", str(exc))
            return False
        self.market = market
        self._show_pillars()
        self._plot()
        self.built.emit(market)
        return True

    # ------------------------------------------------------------ display
    def _selected_curve(self):
        if self.market is None or self._current_set is None:
            return None
        kind, ccy, name = self._current_set
        try:
            if kind == "ois":
                return self.market.ois_curve(ccy)
            if kind == "ibor":
                return self.market.projection_curve(name)
            base, quote = split_pair(name)
            coll = self.market.collateral
            other = quote if base == coll else base
            return self.market.fx_implied.get((other, coll))
        except KeyError:
            return None

    def _show_pillars(self):
        curve = self._selected_curve()
        if curve is None:
            self.pillars.setRowCount(0)
            return
        times, dfs = curve.nodes
        self.pillars.setRowCount(len(times) - 1)
        for i, (t, d) in enumerate(zip(times[1:], dfs[1:])):
            for j, s in enumerate([_tenor(t), f"{d:.8f}", f"{-math.log(d) / t * 100:.4f}"]):
                self.pillars.setItem(i, j, QTableWidgetItem(s))

    def _plot(self):
        m = self.market
        if m is None:
            return
        self.plot.clear()
        ts = np.linspace(0.05, 10, 300)
        ax1 = self.plot.figure.add_subplot(211)
        for ccy, cc in m.currencies.items():
            col = CCY_COLORS.get(ccy, "#555555")
            ax1.plot(ts, cc.discount.zero_rate(ts) * 100, color=col, lw=2, label=f"{ccy} {cc.ois_index} OIS")
            implied = m.fx_implied.get((ccy, m.collateral))
            if implied is not None:
                ax1.plot(ts, implied.zero_rate(ts) * 100, color=col, lw=1.3, ls="--",
                         label=f"{ccy} {m.collateral}-collateral (FX implied)")
        style_axes(ax1, "Discount curves: zero rates (solid = OIS, dashed = FX-implied)", "", "Zero rate (cc %)")
        ax1.legend(frameon=False, ncol=2, fontsize=7.5)

        ax2 = self.plot.figure.add_subplot(212)
        t6 = np.linspace(0.0, 9.5, 200)
        i = 0
        for ccy, cc in m.currencies.items():
            for idx, crv in cc.projections.items():
                col = CCY_COLORS.get(ccy, "#555555")
                ax2.plot(t6, ibor_forward(crv, t6, t6 + 0.5) * 100, color=col, lw=2, label=f"{idx} 6M fwd")
                ax2.plot(t6, ibor_forward(cc.discount, t6, t6 + 0.5) * 100, color=col, lw=1.2, ls=":",
                         label=f"{ccy} {cc.ois_index} 6M fwd")
                i += 1
        if i:
            style_axes(ax2, "Projection vs OIS: 6M simple forwards (gap = IBOR-OIS spread)",
                       "Maturity (years)", "Forward (%)")
            ax2.legend(frameon=False, ncol=2, fontsize=7.5)
        self.plot.draw()


def _freq(f):
    return {1: "annual", 2: "semi-annual", 4: "quarterly", 12: "monthly"}.get(int(f), f"{f}x a year")


def _tenor(t):
    m = t * 12
    if abs(m - round(m)) < 1e-6 and m < 12:
        return f"{int(round(m))}M"
    return f"{t:g}Y"
