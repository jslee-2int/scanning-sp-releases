import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from scanner.gui import theme
from scanner.gui.main_window import ICON_PATH, MainWindow


def main():
    if sys.platform == "win32":
        # own taskbar group + icon instead of python.exe's
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("BrightQuantum.ScanningSP")
    app = QApplication(sys.argv)
    theme.apply(app)
    app.setWindowIcon(QIcon(str(ICON_PATH)))
    # only dialogs are on screen until init is done; closing them must not quit
    app.setQuitOnLastWindowClosed(False)
    win = MainWindow()
    win.initialize_devices()  # blocks until the startup dialog closes
    win.show_with_saved_layout()
    app.setQuitOnLastWindowClosed(True)
    win.check_stage_homed()
    win.check_for_updates()  # background; shows a dialog only when a new version exists
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
