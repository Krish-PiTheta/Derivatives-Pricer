"""Entry point for the installed ``derivpricer-gui`` command."""
import sys
from pathlib import Path


def main():
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from .main_window import MainWindow

    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setApplicationName("Derivatives Pricer")
    icon = Path(__file__).resolve().parent.parent / "assets" / "pricer_icon.png"
    if icon.exists():
        app.setWindowIcon(QIcon(str(icon)))
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
