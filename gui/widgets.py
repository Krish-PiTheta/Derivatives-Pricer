"""Reusable widgets."""
from __future__ import annotations

import matplotlib
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
from matplotlib.figure import Figure
from PySide6.QtWidgets import QDoubleSpinBox, QVBoxLayout, QWidget

matplotlib.rcParams.update({"font.size": 8.5, "axes.titlesize": 10, "legend.fontsize": 8.5})

PLOT_COLORS = ["#2a6fdb", "#e07a1f", "#2e9e5b", "#c23b5a"]


class PlotWidget(QWidget):
    """Matplotlib figure with toolbar."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.figure = Figure(figsize=(7, 4.5), tight_layout=True)
        self.canvas = FigureCanvasQTAgg(self.figure)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(NavigationToolbar2QT(self.canvas, self))
        layout.addWidget(self.canvas)

    def clear(self):
        self.figure.clear()

    def draw(self):
        self.canvas.draw_idle()


def spin(value, lo, hi, decimals=4, step=1.0, suffix=""):
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(decimals)
    s.setSingleStep(step)
    s.setValue(value)
    s.setSuffix(suffix)
    s.setKeyboardTracking(False)
    s.setMinimumWidth(120)
    return s


def style_axes(ax, title, xlabel, ylabel):
    ax.set_title(title, loc="left")
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.grid(True, alpha=0.25)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
