"""Startup dialog: runs device initialization steps in order and shows their progress."""
from __future__ import annotations

import time
from typing import Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QGridLayout, QLabel,
                               QPlainTextEdit, QProgressBar, QVBoxLayout)

# a step returns True (ok), False (failed) or None (skipped)
Step = tuple[str, Callable[[], "bool | None"]]

STATE_STYLE = {
    "wait": ("○", "#888888"),
    "run": ("●", "#5e6ad2"),
    "ok": ("✔", "#4caf50"),
    "fail": ("✖", "#f44336"),
    "skip": ("–", "#888888"),
}


class StartupDialog(QDialog):
    def __init__(self, steps: list[Step], parent=None):
        super().__init__(parent)
        self.setWindowTitle("장비 초기화")
        self.setModal(True)
        self.setMinimumWidth(480)
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.steps = steps
        self._running = False

        grid = QGridLayout()
        grid.setColumnStretch(2, 1)
        self._icons: list[QLabel] = []
        self._results: list[QLabel] = []
        for row, (name, _) in enumerate(steps):
            icon, text, result = QLabel(), QLabel(name), QLabel()
            icon.setFixedWidth(20)
            result.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            grid.addWidget(icon, row, 0)
            grid.addWidget(text, row, 1)
            grid.addWidget(result, row, 2)
            self._icons.append(icon)
            self._results.append(result)
            self._set_state(row, "wait")

        self.progress = QProgressBar()
        self.progress.setRange(0, len(steps))
        self.progress.setValue(0)
        self.status = QLabel("초기화 준비 중…")
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(500)
        self.log_view.setFixedHeight(130)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.buttons.rejected.connect(self.reject)
        self.buttons.setEnabled(False)

        lay = QVBoxLayout(self)
        lay.addLayout(grid)
        lay.addWidget(self.progress)
        lay.addWidget(self.status)
        lay.addWidget(self.log_view)
        lay.addWidget(self.buttons)

    def _set_state(self, row: int, state: str, result: str = "") -> None:
        icon, color = STATE_STYLE[state]
        self._icons[row].setText(icon)
        self._icons[row].setStyleSheet(f"color:{color}; font-weight:bold;")
        self._results[row].setText(result)
        self._results[row].setStyleSheet(f"color:{color};")

    def log(self, text: str) -> None:
        self.log_view.appendPlainText(f"[{time.strftime('%H:%M:%S')}] {text}")

    def run(self) -> bool:
        """Show the dialog, run all steps and return when it is closed. Closes by itself when
        every step succeeded, otherwise waits for the user to read the log. True if all ok."""
        self.show()
        self._running = True
        failed = 0
        for row, (name, fn) in enumerate(self.steps):
            self._set_state(row, "run", "진행 중…")
            self.status.setText(f"{name}…")
            QApplication.processEvents()  # device calls block; paint before each one
            t0 = time.perf_counter()
            try:
                ok = fn()
            except Exception as e:  # never let a device error abort startup
                self.log(f"{name}: {e}")
                ok = False
            dt = time.perf_counter() - t0
            if ok is None:
                self._set_state(row, "skip", "건너뜀")
            elif ok:
                self._set_state(row, "ok", f"완료 ({dt:.1f}s)")
            else:
                self._set_state(row, "fail", "실패")
                failed += 1
            self.progress.setValue(row + 1)
            QApplication.processEvents()
        self._running = False
        self.buttons.setEnabled(True)
        if failed:
            self.status.setText(f"<b style='color:#f44336'>{failed}개 항목 실패</b> — "
                                "로그를 확인하고 패널에서 다시 연결하세요.")
        else:
            self.status.setText("<b style='color:#4caf50'>초기화 완료</b>")
            QTimer.singleShot(1200, self.accept)
        self.exec()
        return failed == 0

    def reject(self):
        if not self._running:  # can't close while a step is running
            super().reject()
