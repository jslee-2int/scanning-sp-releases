"""Background update check and the update dialog (download -> verify -> install -> restart)."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QProgressBar, QTextBrowser,
                               QVBoxLayout)

from scanner import __version__, updater
from scanner.updater import Release, UpdateError


class UpdateCheckThread(QThread):
    found = Signal(object)      # Release
    up_to_date = Signal(str)    # latest version
    failed = Signal(str)

    def run(self):
        try:
            rel = updater.latest_release()
        except (UpdateError, ValueError, KeyError) as e:
            self.failed.emit(str(e))
            return
        if updater.is_newer(rel.version):
            self.found.emit(rel)
        else:
            self.up_to_date.emit(rel.version)


class _DownloadThread(QThread):
    progress = Signal(int, int)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, rel: Release):
        super().__init__()
        self.rel = rel
        self.cancelled = False

    def run(self):
        def report(done: int, total: int) -> bool:
            self.progress.emit(done, total)
            return not self.cancelled
        try:
            self.done.emit(str(updater.download(self.rel, report)))
        except UpdateError as e:
            self.failed.emit(str(e))


class UpdateDialog(QDialog):
    """accept() = installer started, the program must quit. `skipped` = skip this version."""

    def __init__(self, rel: Release, parent=None):
        super().__init__(parent)
        self.setWindowTitle("업데이트")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.setMinimumSize(520, 420)
        self.rel = rel
        self.skipped = False
        self._thread: _DownloadThread | None = None

        title = QLabel(f"<b>새 버전 {rel.version}</b>을(를) 사용할 수 있습니다. (현재 {__version__})")
        notes = QTextBrowser()
        notes.setOpenExternalLinks(True)
        notes.setMarkdown(rel.notes or "(변경 내용 없음)")
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.status = QLabel()
        self.status.setWordWrap(True)

        self.buttons = QDialogButtonBox()
        if updater.can_install():
            self.update_btn = self.buttons.addButton("지금 업데이트", QDialogButtonBox.AcceptRole)
            self.update_btn.clicked.connect(self._start)
        else:  # dev checkout: just point to the download page
            self.update_btn = self.buttons.addButton("다운로드 페이지 열기", QDialogButtonBox.AcceptRole)
            self.update_btn.clicked.connect(
                lambda: QDesktopServices.openUrl(QUrl(rel.page_url)))
        self.later_btn = self.buttons.addButton("나중에", QDialogButtonBox.RejectRole)
        self.skip_btn = self.buttons.addButton("이 버전 건너뛰기", QDialogButtonBox.DestructiveRole)
        self.later_btn.clicked.connect(self.reject)
        self.skip_btn.clicked.connect(self._skip)

        lay = QVBoxLayout(self)
        lay.addWidget(title)
        lay.addWidget(QLabel("변경 내용"))
        lay.addWidget(notes, 1)
        lay.addWidget(self.progress)
        lay.addWidget(self.status)
        lay.addWidget(self.buttons)

    def _skip(self) -> None:
        self.skipped = True
        self.reject()

    def _start(self) -> None:
        self.update_btn.setEnabled(False)
        self.skip_btn.setEnabled(False)
        self.later_btn.setText("취소")
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.status.setText("다운로드 중…")
        self._thread = _DownloadThread(self.rel)
        self._thread.progress.connect(self._on_progress)
        self._thread.done.connect(self._on_downloaded)
        self._thread.failed.connect(self._on_failed)
        self._thread.start()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(done)
        self.status.setText(f"다운로드 중… {done / 1e6:.1f} / {total / 1e6:.1f} MB")

    def _on_downloaded(self, path: str) -> None:
        self.status.setText("체크섬 확인 완료. 설치 프로그램을 시작합니다…")
        try:
            updater.launch_installer(Path(path))
        except UpdateError as e:
            self._on_failed(str(e))
            return
        self.accept()

    def _on_failed(self, msg: str) -> None:
        self.progress.setVisible(False)
        self.status.setText(f"<span style='color:#f44336'>{msg}</span>")
        self.update_btn.setEnabled(True)
        self.skip_btn.setEnabled(True)
        self.later_btn.setText("나중에")

    def reject(self) -> None:
        if self._thread and self._thread.isRunning():
            self._thread.cancelled = True  # thread reports failure "취소" and re-enables buttons
            return
        super().reject()
