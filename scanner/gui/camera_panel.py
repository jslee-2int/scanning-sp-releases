"""Camera connection, live grab thread and exposure/gain controls."""
from __future__ import annotations

import time

import numpy as np
from PySide6.QtCore import QSettings, QThread, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout,
                               QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget)

from scanner.devices.camera import HuaTengCamera, list_cameras
from scanner.gui import icons, theme


class GrabThread(QThread):
    frame_ready = Signal(np.ndarray)
    failed = Signal(str)

    def __init__(self, camera: HuaTengCamera):
        super().__init__()
        self.camera = camera
        self._running = True
        self.busy = False  # True while the GUI has a frame queued; newer frames are dropped

    def run(self) -> None:
        while self._running:
            try:
                frame = self.camera.grab(200)
            except Exception as e:
                self.failed.emit(str(e))
                return
            if frame is not None and not self.busy:
                self.busy = True
                self.frame_ready.emit(frame)

    def stop(self) -> None:
        self._running = False
        self.wait(2000)


class CameraPanel(QWidget):
    frame_ready = Signal(np.ndarray)
    message = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.camera = HuaTengCamera()
        self.thread: GrabThread | None = None
        self.last_frame: np.ndarray | None = None
        self._fps_t = time.perf_counter()
        self._fps_n = 0

        self.cam_combo = QComboBox()
        # don't let the long camera name (IP, SN) widen the dock; full text goes in the tooltip
        self.cam_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cam_combo.setMinimumContentsLength(10)
        self.cam_combo.currentTextChanged.connect(self.cam_combo.setToolTip)
        self.scan_btn = icons.set_icon(QPushButton("Scan"), "refresh")
        self.open_btn = icons.set_icon(QPushButton("Open"), "plug")
        self.fps_label = QLabel("- fps")
        self.res_label = QLabel("-")

        self.auto_exp = QCheckBox("Auto exposure")
        self.exposure = QDoubleSpinBox()
        self.exposure.setSuffix(" ms")
        self.exposure.setDecimals(3)
        self.exposure.setKeyboardTracking(False)
        self.gain = QDoubleSpinBox()
        self.gain.setSuffix(" x")
        self.gain.setDecimals(2)
        self.gain.setSingleStep(0.1)
        self.gain.setKeyboardTracking(False)
        self.wb_btn = icons.set_icon(QPushButton("White balance (once)"), "drop")

        top = QHBoxLayout()
        top.addWidget(self.cam_combo, 1)
        top.addWidget(self.scan_btn)
        top.addWidget(self.open_btn)
        form = QFormLayout()
        form.addRow("Resolution", self.res_label)
        form.addRow("Frame rate", self.fps_label)
        form.addRow(self.auto_exp)
        form.addRow("Exposure", self.exposure)
        form.addRow("Gain", self.gain)
        form.addRow(self.wb_btn)
        theme.style_form(form)
        lay = theme.spaced(QVBoxLayout(self))
        lay.addLayout(theme.spaced(top))
        lay.addLayout(form)

        # last used camera / exposure / gain, re-applied when a camera is opened (the camera
        # itself comes up with its defaults after a power cycle)
        self.settings = QSettings("scaning_sp", "Camera")

        self.scan_btn.clicked.connect(self.scan)
        self.open_btn.clicked.connect(self.toggle)
        self.auto_exp.toggled.connect(self._on_auto_exp)
        self.exposure.valueChanged.connect(self._on_exposure)
        self.gain.valueChanged.connect(self._on_gain)
        self.wb_btn.clicked.connect(lambda: self.camera.is_open and self.camera.white_balance_once())
        self._set_controls_enabled(False)

    def _on_exposure(self, ms: float) -> None:
        if self.camera.is_open:
            self.camera.set_exposure(ms * 1000)
            if not self.auto_exp.isChecked():  # auto exposure updates the box every second
                self.settings.setValue("exposure_ms", ms)

    def _on_gain(self, gain: float) -> None:
        if self.camera.is_open:
            self.camera.set_gain(gain)
            self.settings.setValue("gain", gain)

    def _set_controls_enabled(self, on: bool) -> None:
        for w in (self.auto_exp, self.exposure, self.gain, self.wb_btn):
            w.setEnabled(on)

    def scan(self) -> int:
        """Refresh the camera list; returns the number of cameras found."""
        self.cam_combo.clear()
        try:
            self.cam_combo.addItems(list_cameras())
        except Exception as e:
            self.message.emit(f"카메라 검색 실패: {e}")
        if self.cam_combo.count() == 0:
            self.message.emit("카메라를 찾지 못했습니다.")
        last = self.settings.value("camera", "")
        if last and self.cam_combo.findText(last) >= 0:  # the camera used last time
            self.cam_combo.setCurrentIndex(self.cam_combo.findText(last))
        return self.cam_combo.count()

    def toggle(self) -> None:
        if self.camera.is_open:
            self.close_camera()
        else:
            self.open_camera()

    def open_camera(self, interactive: bool = True) -> bool:
        """Open the selected camera and start grabbing. With interactive=False errors go to
        the message signal instead of a dialog."""
        if self.cam_combo.count() == 0:
            self.scan()
        if self.cam_combo.count() == 0:
            return False
        try:
            name = self.camera.open(max(self.cam_combo.currentIndex(), 0))
        except Exception as e:
            if interactive:
                QMessageBox.critical(self, "Camera", f"카메라 열기 실패:\n{e}")
            else:
                self.message.emit(f"카메라 열기 실패: {e}")
            return False
        self.settings.setValue("camera", self.cam_combo.currentText())
        self._apply_saved()
        self._load_params()
        self.thread = GrabThread(self.camera)
        self.thread.frame_ready.connect(self._on_frame)
        self.thread.failed.connect(lambda m: self.message.emit(f"Grab error: {m}"))
        self.thread.start()
        self.open_btn.setText("Close")
        icons.set_icon(self.open_btn, "unplug")
        self.cam_combo.setEnabled(False)
        self._set_controls_enabled(True)
        self.message.emit(f"Camera {name} 열림")
        return True

    def close_camera(self) -> None:
        if self.thread:
            self.thread.stop()
            self.thread = None
        self.camera.close()
        self.open_btn.setText("Open")
        icons.set_icon(self.open_btn, "plug")
        self.cam_combo.setEnabled(True)
        self._set_controls_enabled(False)
        self.fps_label.setText("- fps")

    def _apply_saved(self) -> None:
        """Put the last used auto exposure / exposure / gain back on the camera."""
        s = self.settings
        try:
            if s.contains("auto_exposure"):
                self.camera.set_auto_exposure(s.value("auto_exposure", type=bool))
            if s.contains("exposure_ms") and not self.camera.auto_exposure():
                lo, hi = self.camera.exposure_range()
                self.camera.set_exposure(min(max(float(s.value("exposure_ms")) * 1000, lo), hi))
            if s.contains("gain"):
                lo, hi = self.camera.gain_range()
                self.camera.set_gain(min(max(float(s.value("gain")), lo), hi))
        except Exception as e:  # a value the camera rejects must not block opening it
            self.message.emit(f"저장된 카메라 설정 적용 실패: {e}")

    def _load_params(self) -> None:
        lo, hi = self.camera.exposure_range()
        self.exposure.blockSignals(True)
        self.exposure.setRange(lo / 1000, hi / 1000)
        self.exposure.setValue(self.camera.exposure() / 1000)
        self.exposure.blockSignals(False)
        glo, ghi = self.camera.gain_range()
        self.gain.blockSignals(True)
        self.gain.setRange(glo, ghi)
        self.gain.setValue(self.camera.gain())
        self.gain.blockSignals(False)
        self.auto_exp.blockSignals(True)
        self.auto_exp.setChecked(self.camera.auto_exposure())
        self.auto_exp.blockSignals(False)
        self.exposure.setEnabled(not self.auto_exp.isChecked())

    def _on_auto_exp(self, on: bool) -> None:
        if self.camera.is_open:
            self.camera.set_auto_exposure(on)
            self.exposure.setEnabled(not on)
            self.settings.setValue("auto_exposure", on)
            if not on:
                self.settings.setValue("exposure_ms", self.exposure.value())

    def _on_frame(self, frame: np.ndarray) -> None:
        self.last_frame = frame
        self.frame_ready.emit(frame)
        if self.thread:
            self.thread.busy = False
        self._fps_n += 1
        now = time.perf_counter()
        if now - self._fps_t >= 1.0:
            self.fps_label.setText(f"{self._fps_n / (now - self._fps_t):.1f} fps")
            self.res_label.setText(f"{frame.shape[1]} x {frame.shape[0]}")
            self._fps_t, self._fps_n = now, 0
            if self.auto_exp.isChecked():
                self.exposure.blockSignals(True)
                self.exposure.setValue(self.camera.exposure() / 1000)
                self.exposure.blockSignals(False)

    def shutdown(self) -> None:
        self.close_camera()
