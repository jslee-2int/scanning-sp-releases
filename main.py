import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QLockFile, Qt
from PySide6.QtGui import QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from scanner.gui import theme
from scanner.gui.main_window import ICON_PATH, MainWindow

INSTANCE_NAME = "BrightQuantum.ScanningSP"


def notify_running_instance() -> bool:
    """Ask the already running instance to show its window. False if none answered."""
    sock = QLocalSocket()
    sock.connectToServer(INSTANCE_NAME)
    if not sock.waitForConnected(1500):
        return False
    sock.write(b"show")
    sock.waitForBytesWritten(1500)
    sock.disconnectFromServer()
    return True


def start_instance_server(holder: dict) -> QLocalServer:
    """Listen for a second launch; bring holder["win"] to the front when it connects."""
    QLocalServer.removeServer(INSTANCE_NAME)  # stale socket of a crashed run
    server = QLocalServer()

    def on_connection():
        conn = server.nextPendingConnection()
        if conn is not None:
            conn.readyRead.connect(conn.readAll)
            conn.disconnected.connect(conn.deleteLater)
        win = holder.get("win")
        if win is None or not win.isVisible():
            return  # still starting up
        win.setWindowState((win.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
        win.show()
        win.raise_()
        win.activateWindow()

    server.newConnection.connect(on_connection)
    server.listen(INSTANCE_NAME)
    return server


def main():
    if sys.platform == "win32":
        # own taskbar group + icon instead of python.exe's
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("BrightQuantum.ScanningSP")
    app = QApplication(sys.argv)
    theme.apply(app)
    app.setWindowIcon(QIcon(str(ICON_PATH)))
    # one instance only: the spectrometer's USB interface can be claimed by a single process
    lock = QLockFile(str(Path(tempfile.gettempdir()) / f"{INSTANCE_NAME}.lock"))
    lock.setStaleLockTime(0)  # a lock is stale as soon as its owner process is gone
    if not lock.tryLock(100):
        if not notify_running_instance():
            QMessageBox.warning(None, "Scanning SP", "Scanning SP이(가) 이미 실행 중입니다.")
        return
    holder: dict = {}
    server = start_instance_server(holder)  # noqa: F841 (kept alive for the whole run)
    # only dialogs are on screen until init is done; closing them must not quit
    app.setQuitOnLastWindowClosed(False)
    win = MainWindow()
    win.initialize_devices()  # blocks until the startup dialog closes
    win.show_with_saved_layout()
    holder["win"] = win
    # any way the event loop ends (window close, app.quit(), update installer, logoff)
    # releases the stage controller; idempotent, the window's closeEvent does it first
    app.aboutToQuit.connect(win.stage_panel.shutdown)
    app.setQuitOnLastWindowClosed(True)
    win.check_stage_homed()
    win.check_for_updates()  # background; shows a dialog only when a new version exists
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
