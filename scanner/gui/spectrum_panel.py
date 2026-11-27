"""Live spectrum (Wasatch spectrometer): connection / integration time controls (this widget)
and the wavelength/intensity plot card (`self.plot_card`); the main window places both on the
Scanning tab."""
from __future__ import annotations

import time

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QSettings, QSize, Qt, QThread, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QCheckBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QMessageBox,
                               QPushButton, QSizePolicy, QSpinBox, QToolButton, QVBoxLayout,
                               QWidget)

from scanner.devices.spectrometer import WasatchSpectrometer, list_spectrometers
from scanner.gui import icons, theme

DEFAULT_INTEGRATION_MS = 100


def analyze_peak(wavelengths: np.ndarray, spectrum: np.ndarray):
    """Return the strongest peak and baseline-corrected FWHM using only NumPy."""
    x = np.asarray(wavelengths, dtype=float)
    y = np.asarray(spectrum, dtype=float)
    if x.size != y.size or y.size < 3:
        return None
    finite = np.isfinite(x) & np.isfinite(y)
    if not np.all(finite):
        if np.count_nonzero(finite) < 3:
            return None
        x, y = x[finite], y[finite]

    peak_i = int(np.argmax(y))
    peak_y = float(y[peak_i])
    baseline = float(np.percentile(y, 10))
    if peak_y <= baseline:
        return None
    half = baseline + (peak_y - baseline) * 0.5

    peak_nm = float(x[peak_i])
    peak_counts = peak_y
    if 0 < peak_i < y.size - 1:
        denom = y[peak_i - 1] - 2.0 * peak_y + y[peak_i + 1]
        if denom < 0:
            delta = float(np.clip(0.5 * (y[peak_i - 1] - y[peak_i + 1]) / denom,
                                  -1.0, 1.0))
            dx = (x[peak_i + 1] - x[peak_i] if delta >= 0
                  else x[peak_i] - x[peak_i - 1])
            peak_nm += delta * float(dx)
            peak_counts -= 0.25 * float(y[peak_i - 1] - y[peak_i + 1]) * delta

    left_below = np.flatnonzero(y[:peak_i] <= half)
    right_below = np.flatnonzero(y[peak_i + 1:] <= half)
    left_nm = right_nm = None
    if left_below.size:
        j = int(left_below[-1])
        dy = y[j + 1] - y[j]
        if dy != 0:
            left_nm = float(x[j] + (half - y[j]) / dy * (x[j + 1] - x[j]))
    if right_below.size:
        j = peak_i + 1 + int(right_below[0])
        dy = y[j] - y[j - 1]
        if dy != 0:
            right_nm = float(x[j - 1] + (half - y[j - 1]) / dy *
                             (x[j] - x[j - 1]))
    fwhm = right_nm - left_nm if left_nm is not None and right_nm is not None else None
    return peak_nm, peak_counts, float(half), left_nm, right_nm, fwhm


class SpectrumThread(QThread):
    # spectrum, time.monotonic() when its read (exposure) started — lets the mapping use only
    # spectra exposed after the stage settled
    spectrum_ready = Signal(np.ndarray, float)
    failed = Signal(str)

    def __init__(self, spec: WasatchSpectrometer):
        super().__init__()
        self.spec = spec
        self._running = True
        self.pending_integration: int | None = None  # applied from this thread (single USB user)
        self.busy = False  # True while the GUI has a spectrum queued; newer ones are dropped

    def run(self) -> None:
        while self._running:
            try:
                if self.pending_integration is not None:
                    ms, self.pending_integration = self.pending_integration, None
                    self.spec.set_integration_ms(ms)
                t0 = time.monotonic()
                y = self.spec.read()
            except Exception as e:
                self.failed.emit(str(e))
                return
            if y is not None and not self.busy:
                self.busy = True
                self.spectrum_ready.emit(y, t0)

    def stop(self) -> None:
        self._running = False
        # a read can block for up to ~2x the integration time
        self.wait(max(3000, 2 * self.spec.integration_ms() + 2000) if self.spec.is_open else 3000)


class SpectrumPanel(QWidget):
    message = Signal(str)
    save_requested = Signal()
    spectrum_acquired = Signal(np.ndarray, float)  # every displayed spectrum + exposure start

    def __init__(self, parent=None):
        super().__init__(parent)
        self.spec = WasatchSpectrometer()
        self.thread: SpectrumThread | None = None
        self.last_spectrum: np.ndarray | None = None
        self.background_spectrum: np.ndarray | None = None
        self.settings = QSettings("scaning_sp", "Spectrometer")

        self.device_label = QLabel("-")
        # let the model name shrink instead of widening the dock
        self.device_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.range_label = QLabel("-")
        self.integration = QSpinBox()
        self.integration.setSuffix(" ms")
        self.integration.setRange(1, 60000)
        self.integration.setValue(int(self.settings.value("integration_ms", DEFAULT_INTEGRATION_MS)))
        self.integration.setKeyboardTracking(False)
        self.integration.setToolTip("Integration time")
        self.open_btn = icons.set_icon(QPushButton("Connect"), "plug")
        self.save_btn = icons.set_icon(QPushButton("Save spectrum (CSV)"), "save")
        self.background_btn = QPushButton("Measure background")
        self.save_background_btn = QPushButton("Save temporary")
        self.load_background_btn = QPushButton("Load saved")
        self.clear_background_btn = QPushButton("Clear background")
        self.subtract_background = QCheckBox("Subtract background")
        self.subtract_background.setEnabled(False)
        self.load_background_btn.setEnabled(bool(self.settings.value("background_spectrum", None)))
        self.background_status = theme.muted(QLabel("Background: not measured"))
        self.background_panel = self._build_background_panel()
        self.save_btn.setToolTip("현재 스펙트럼을 CSV로 저장 (Ctrl+Alt+S)")

        self.plot_card = self._build_plot_card()
        self.analysis_enabled = QCheckBox("Live analysis")
        self.analysis_enabled.setToolTip("Update peak and FWHM markers with each spectrum")
        self.analysis_peak = QLabel("—")
        self.analysis_peak_counts = QLabel("—")
        self.analysis_fwhm = QLabel("—")
        self.analysis_panel = self._build_analysis_panel()
        self.analysis_enabled.toggled.connect(self._set_analysis_enabled)

        top = QHBoxLayout()
        top.addWidget(self.device_label, 1)
        top.addWidget(self.open_btn)
        form = QFormLayout()
        form.addRow("Wavelength", self.range_label)
        form.addRow("Integration time", self.integration)
        form.addRow(self.save_btn)
        theme.style_form(form)
        lay = theme.spaced(QVBoxLayout(self))
        lay.addLayout(theme.spaced(top))
        lay.addLayout(form)

        self.open_btn.clicked.connect(self.toggle)
        self.save_btn.clicked.connect(self.save_requested)
        self.integration.valueChanged.connect(self._on_integration)
        self.background_btn.clicked.connect(self.measure_background)
        self.save_background_btn.clicked.connect(self.save_background)
        self.load_background_btn.clicked.connect(self.load_background)
        self.clear_background_btn.clicked.connect(self.clear_background)
        self.subtract_background.toggled.connect(self._refresh_display)

    def toggle(self) -> None:
        if self.spec.is_open:
            self.close_spectrometer()
        else:
            self.open_spectrometer()

    def open_spectrometer(self, interactive: bool = True) -> bool | None:
        """Connect and start continuous acquisition. Returns None if no spectrometer is
        attached. With interactive=False errors go to the message signal."""
        try:
            if list_spectrometers() == 0:
                self.message.emit("분광기를 찾지 못했습니다.")
                return None
            name = self.spec.open()
            lo, hi = self.spec.integration_range_ms()
            self.integration.blockSignals(True)
            self.integration.setRange(lo, hi)
            self.integration.blockSignals(False)
            self.spec.set_integration_ms(self.integration.value())
        except Exception as e:
            self.spec.close()
            msg = f"분광기 연결 실패: {e}\n(ENLIGHTEN이 실행 중이면 종료 후 다시 시도하세요.)"
            if interactive:
                QMessageBox.critical(self, "Spectrometer", msg)
            else:
                self.message.emit(msg.replace("\n", " "))
            return False
        wl = self.spec.wavelengths
        self.plot.setXRange(wl[0], wl[-1], padding=0)
        self.device_label.setText(self.spec.model)
        self.device_label.setToolTip(name)
        self.range_label.setText(f"{wl[0]:.1f} – {wl[-1]:.1f} nm ({len(wl)} px)")
        self.thread = SpectrumThread(self.spec)
        self.thread.spectrum_ready.connect(self._on_spectrum)
        self.thread.failed.connect(lambda m: self.message.emit(f"Spectrum error: {m}"))
        self.thread.start()
        self.open_btn.setText("Disconnect")
        icons.set_icon(self.open_btn, "unplug")
        self.message.emit(f"Spectrometer {name} 연결됨")
        return True

    def close_spectrometer(self) -> None:
        if self.thread:
            self.thread.stop()
            self.thread = None
        self.spec.close()
        self.open_btn.setText("Connect")
        icons.set_icon(self.open_btn, "plug")

    def _on_integration(self, ms: int) -> None:
        self.settings.setValue("integration_ms", ms)
        if self.thread:
            self.thread.pending_integration = ms

    def _build_plot_card(self) -> QFrame:
        """Card with a "Spectrum" header + hover readout and a minimal, Linear-style plot."""
        pg.setConfigOptions(antialias=True)
        self.plot = pg.PlotWidget(background=theme.CARD)
        self.plot.setFrameShape(QFrame.NoFrame)
        pi = self.plot.getPlotItem()
        pi.hideButtons()  # double-click resets the view instead of the "A" button
        pi.setMenuEnabled(True)
        pi.vb.setMouseMode(pg.ViewBox.RectMode)  # left-drag to zoom into a rectangle
        tick_font = QFont(theme.FONT_FAMILY, 8)
        label_style = {"color": theme.MUTED, "font-size": "9pt"}
        pi.setLabel("bottom", "Wavelength (nm)", **label_style)
        pi.setLabel("left", "Intensity (counts)", **label_style)
        for name in ("bottom", "left"):
            ax = pi.getAxis(name)
            ax.enableAutoSIPrefix(False)
            ax.setPen(pg.mkPen(theme.BORDER_STRONG))   # also the grid line color
            ax.setTextPen(pg.mkPen(theme.MUTED))
            ax.setStyle(tickFont=tick_font, tickLength=0, tickTextOffset=8)
        pi.getAxis("left").setWidth(56)
        pi.showGrid(x=True, y=True, alpha=0.9)
        pi.vb.setBorder(pg.mkPen(theme.BORDER_STRONG))  # full frame, same color as the axes
        pi.setContentsMargins(4, 8, 16, 4)  # l, t, r, b
        # keep width 1: antialiased pens wider than 1 px take ~1.5 s per redraw in Qt
        self.curve = pi.plot(pen=pg.mkPen(theme.PRIMARY, width=1))

        # hover cursor + readout
        self.cursor = pg.InfiniteLine(angle=90, movable=False,
                                      pen=pg.mkPen(theme.MUTED, width=1, style=Qt.DashLine))
        self.cursor.setVisible(False)
        pi.addItem(self.cursor, ignoreBounds=True)
        self.readout = theme.muted(QLabel(""))
        # fixed slot so changing text never needs a relayout (which clipped it to a few chars)
        self.readout.setMinimumWidth(240)
        self.readout.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.plot.scene().sigMouseMoved.connect(self._on_hover)
        self.plot.scene().sigMouseClicked.connect(
            lambda ev: ev.double() and pi.enableAutoRange())

        self.peak_marker = pg.InfiniteLine(
            angle=90, movable=False, pen=pg.mkPen(theme.WARNING, width=1.5))
        self.left_marker = pg.InfiniteLine(
            angle=90, movable=False,
            pen=pg.mkPen(theme.PRIMARY, width=1, style=Qt.DashLine))
        self.right_marker = pg.InfiniteLine(
            angle=90, movable=False,
            pen=pg.mkPen(theme.PRIMARY, width=1, style=Qt.DashLine))
        self.half_marker = pg.InfiniteLine(
            angle=0, movable=False,
            pen=pg.mkPen(theme.PRIMARY, width=1, style=Qt.DotLine))
        for marker in (self.peak_marker, self.left_marker, self.right_marker, self.half_marker):
            marker.setVisible(False)
            pi.addItem(marker, ignoreBounds=True)

        card = QFrame()
        card.setObjectName("card")
        header = QHBoxLayout()
        title = QLabel("Spectrum")
        title.setStyleSheet("font-weight:700;")
        header.addWidget(title)

        def tool(icon, tip, slot, checkable=False):
            btn = QToolButton()
            btn.setIcon(icon)
            btn.setIconSize(QSize(16, 16))
            btn.setFixedSize(25, 25)
            btn.setAutoRaise(True)
            btn.setToolTip(tip)
            btn.setCheckable(checkable)
            btn.clicked.connect(lambda _=False: slot())
            return btn

        self.home_view_btn = tool(icons.plot_home_icon(), "Home: auto-range X and Y",
                                  self._reset_plot_view)
        self.x_range_btn = tool(icons.plot_x_axis_icon(), "Auto-range X axis",
                                lambda: pi.enableAutoRange(axis=pg.ViewBox.XAxis))
        self.y_range_btn = tool(icons.plot_y_axis_icon(), "Auto-range Y axis",
                                lambda: pi.enableAutoRange(axis=pg.ViewBox.YAxis))
        self.log_scale_btn = tool(icons.plot_log_icon(), "Toggle logarithmic Y scale",
                                  lambda: None, checkable=True)
        self.log_scale_btn.toggled.connect(self._set_log_scale)
        for btn in (self.home_view_btn, self.x_range_btn, self.y_range_btn, self.log_scale_btn):
            header.addWidget(btn)
        header.addStretch(1)
        header.addWidget(self.readout)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(13, 10, 13, 8)
        lay.setSpacing(4)
        lay.addLayout(header)
        lay.addWidget(self.plot, 1)
        return card

    def _reset_plot_view(self) -> None:
        self.plot.getPlotItem().enableAutoRange()

    def _set_log_scale(self, on: bool) -> None:
        pi = self.plot.getPlotItem()
        pi.setLogMode(y=on)
        pi.enableAutoRange(axis=pg.ViewBox.YAxis)
        if self.analysis_enabled.isChecked() and self.last_spectrum is not None:
            self._update_analysis(self.last_spectrum)

    def _build_analysis_panel(self) -> QWidget:
        panel = QWidget()
        form = QFormLayout()
        form.addRow("Peak wavelength", self.analysis_peak)
        form.addRow("Peak intensity", self.analysis_peak_counts)
        form.addRow("FWHM", self.analysis_fwhm)
        theme.style_form(form)
        lay = theme.spaced(QVBoxLayout(panel))
        lay.addWidget(self.analysis_enabled)
        lay.addLayout(form)
        lay.addStretch(1)
        return panel

    def _build_background_panel(self) -> QWidget:
        panel = QWidget()
        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        row1.addWidget(self.background_btn)
        row1.addWidget(self.clear_background_btn)
        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        row2.addWidget(self.save_background_btn)
        row2.addWidget(self.load_background_btn)
        lay = theme.spaced(QVBoxLayout(panel))
        lay.addLayout(row1)
        lay.addLayout(row2)
        lay.addWidget(self.subtract_background)
        lay.addWidget(self.background_status)
        return panel

    def _on_hover(self, pos) -> None:
        vb = self.plot.getPlotItem().vb
        x, y = self.spec.wavelengths, self.last_spectrum
        if y is None or len(x) != len(y) or not vb.sceneBoundingRect().contains(pos):
            self.cursor.setVisible(False)
            self.readout.setText("")
            return
        nm = vb.mapSceneToView(pos).x()
        i = int(np.clip(np.searchsorted(x, nm), 0, len(x) - 1))
        if i > 0 and abs(x[i - 1] - nm) < abs(x[i] - nm):
            i -= 1
        self.cursor.setPos(x[i])
        self.cursor.setVisible(True)
        self.readout.setText(f"{x[i]:.2f} nm   ·   {y[i]:g} counts")

    def _set_analysis_enabled(self, on: bool) -> None:
        for marker in (self.peak_marker, self.left_marker, self.right_marker, self.half_marker):
            marker.setVisible(False)
        if on and self.last_spectrum is not None:
            self._update_analysis(self.last_spectrum)
        elif on:
            self.analysis_peak.setText("Waiting for spectrum")
            self.analysis_peak_counts.setText("—")
            self.analysis_fwhm.setText("—")
        else:
            self.analysis_peak.setText("—")
            self.analysis_peak_counts.setText("—")
            self.analysis_fwhm.setText("—")

    def _update_analysis(self, y: np.ndarray) -> None:
        result = analyze_peak(self.spec.wavelengths, y)
        if result is None:
            self.analysis_peak.setText("Not found")
            self.analysis_peak_counts.setText("—")
            self.analysis_fwhm.setText("—")
            for marker in (self.peak_marker, self.left_marker, self.right_marker, self.half_marker):
                marker.setVisible(False)
            return
        peak_nm, peak_counts, half, left_nm, right_nm, fwhm = result
        self.analysis_peak.setText(f"{peak_nm:.2f} nm")
        self.analysis_peak_counts.setText(f"{peak_counts:g} counts")
        self.peak_marker.setPos(peak_nm)
        self.peak_marker.setVisible(True)
        has_width = fwhm is not None
        self.left_marker.setVisible(has_width)
        self.right_marker.setVisible(has_width)
        self.half_marker.setVisible(has_width)
        if has_width:
            self.left_marker.setPos(left_nm)
            self.right_marker.setPos(right_nm)
            if self.log_scale_btn.isChecked():
                self.half_marker.setVisible(half > 0)
                if half > 0:
                    self.half_marker.setPos(float(np.log10(half)))
            else:
                self.half_marker.setPos(half)
            self.analysis_fwhm.setText(f"{fwhm:.2f} nm")
        else:
            self.analysis_fwhm.setText("Unavailable")

    def _on_spectrum(self, y: np.ndarray, t0: float) -> None:
        self.last_spectrum = y
        x = self.spec.wavelengths
        if len(x) == len(y):
            shown = self._display_spectrum(y)
            self.curve.setData(x, shown)
            if self.analysis_enabled.isChecked():
                self._update_analysis(shown)
        self.spectrum_acquired.emit(self._display_spectrum(y), t0)
        if self.thread:
            self.thread.busy = False

    def measure_background(self) -> None:
        """Store the currently displayed detector spectrum as the session background."""
        y = self.last_spectrum
        if y is None:
            self.message.emit("Background 측정 전에 스펙트럼을 연결하고 한 번 이상 읽어야 합니다.")
            return
        self.background_spectrum = np.array(y, dtype=float, copy=True)
        self.subtract_background.setEnabled(True)
        self.save_background_btn.setEnabled(True)
        self.background_status.setText("Background: measured")
        self.message.emit("Background spectrum captured")
        self._refresh_display()

    def clear_background(self) -> None:
        self.background_spectrum = None
        self.subtract_background.blockSignals(True)
        self.subtract_background.setChecked(False)
        self.subtract_background.blockSignals(False)
        self.subtract_background.setEnabled(False)
        self.save_background_btn.setEnabled(False)
        self.background_status.setText("Background: not measured")
        self._refresh_display()

    def save_background(self) -> None:
        if self.background_spectrum is None:
            self.message.emit("저장할 Background가 없습니다.")
            return
        self.settings.setValue("background_spectrum", self.background_spectrum.tolist())
        self.settings.setValue("background_wavelengths", self.spec.wavelengths.tolist())
        self.load_background_btn.setEnabled(True)
        self.message.emit("Background를 임시 저장했습니다.")

    def load_background(self) -> None:
        try:
            saved = np.asarray(self.settings.value("background_spectrum"), dtype=float)
            saved_wl = np.asarray(self.settings.value("background_wavelengths"), dtype=float)
        except (TypeError, ValueError):
            saved = saved_wl = np.asarray([])
        current_wl = np.asarray(self.spec.wavelengths, dtype=float)
        if (saved.size == 0 or saved.size != current_wl.size or saved_wl.size != current_wl.size
                or not np.allclose(saved_wl, current_wl, rtol=0, atol=1e-6)):
            self.message.emit("저장된 Background와 현재 분광기 파장이 맞지 않습니다.")
            return
        self.background_spectrum = saved
        self.subtract_background.setEnabled(True)
        self.save_background_btn.setEnabled(True)
        self.background_status.setText("Background: loaded")
        self._refresh_display()

    def _display_spectrum(self, y: np.ndarray) -> np.ndarray:
        if (self.subtract_background.isChecked() and self.background_spectrum is not None
                and len(self.background_spectrum) == len(y)):
            return np.asarray(y, dtype=float) - self.background_spectrum
        return y

    def _refresh_display(self) -> None:
        y = self.last_spectrum
        x = self.spec.wavelengths
        if y is None or len(x) != len(y):
            return
        shown = self._display_spectrum(y)
        self.curve.setData(x, shown)
        if self.analysis_enabled.isChecked():
            self._update_analysis(shown)

    def snapshot_csv(self) -> str | None:
        """The current spectrum as CSV text (metadata as '#' comment lines), or None."""
        raw, x = self.last_spectrum, self.spec.wavelengths
        y = self._display_spectrum(raw) if raw is not None else None
        if y is None or len(x) != len(y):
            return None
        lines = [f"# Model,{self.spec.model}",
                 f"# Serial,{self.spec.serial}",
                 f"# Integration Time (ms),{self.spec.integration_ms() if self.spec.is_open else ''}",
                 f"# Timestamp,{time.strftime('%Y-%m-%d %H:%M:%S')}",
                 f"# Background subtracted,{self.subtract_background.isChecked()}",
                 "Pixel,Wavelength (nm),Intensity (counts)"]
        lines += [f"{i},{w:.4f},{v:g}" for i, (w, v) in enumerate(zip(x, y))]
        return "\n".join(lines) + "\n"

    def shutdown(self) -> None:
        self.close_spectrometer()
