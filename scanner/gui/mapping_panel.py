"""PL mapping: settings in the side bar (MappingPanel), live heatmap on the Mapping editor tab
(MappingView), and the scan state machine (MapRunner).

MapRunner runs in the GUI thread on a QTimer, so every stage call happens on the same thread
as the stage panel's status polling. Spectra come from the spectrometer's own reader thread
with the time their exposure started; for each point only a spectrum whose exposure started
after the stage settled is used.
"""
from __future__ import annotations

import csv
import dataclasses
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QObject, QPointF, QRectF, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QDoubleSpinBox, QFormLayout, QGraphicsRectItem, QHBoxLayout,
                               QLabel, QMessageBox, QProgressBar, QPushButton, QSizePolicy,
                               QSpinBox, QSplitter, QVBoxLayout, QWidget)

from scanner import mapping
from scanner.gui import icons, theme
from scanner.mapping import MapData, MapPlan

MOVE_TIMEOUT_S = 30.0
STUCK_ACCEPT_S = 0.5   # stage stopped but outside the tolerance: accept after this long


def _fmt_duration(s: float) -> str:
    s = int(round(s))
    if s < 60:
        return f"{s}초"
    if s < 3600:
        return f"{s // 60}분 {s % 60:02d}초"
    return f"{s // 3600}시간 {s % 3600 // 60:02d}분"


# -- scan state machine ---------------------------------------------------------------
class MapRunner(QObject):
    point = Signal(int, int, int, float)     # iz, iy, ix, value
    moved = Signal(float, float, float)      # target offsets (µm) x, y, z
    progress = Signal(int, int, float)       # done, total, remaining seconds (estimate)
    finished = Signal(str, str)              # "done" | "stopped" | "error", message
    message = Signal(str)

    TICK_MS = 15

    def __init__(self, plan: MapPlan, axes: dict, spectra_signal, data: MapData,
                 integration_ms: float, parent=None):
        super().__init__(parent)
        self.plan, self.axes, self.data = plan, axes, data
        self.spectra_signal = spectra_signal
        self.integration_ms = integration_ms
        self.points = list(plan.points())
        self.idx = mapping.band_indices(data.wavelengths, plan.wavelength_nm, plan.band_nm)
        steps = [plan.step_x_um, plan.step_y_um] + ([plan.step_z_um] if plan.z_enabled else [])
        self.tol = max(0.5, 0.2 * min(steps)) * plan.unit_per_um  # stage units
        self.i = 0
        self.state = "idle"
        self.paused = False
        self.commanded: dict[str, float] = {}
        self.moving_axes: dict[str, float] = {}
        self.approach: dict[str, float] = {}
        self.t_state = self.t_ready = self.t_start = 0.0
        self.t_stuck: float | None = None
        self.warned_tolerance = False
        self.timer = QTimer(self)
        self.timer.setInterval(self.TICK_MS)
        self.timer.timeout.connect(self._tick)

    # -- control ----------------------------------------------------------------------
    def start(self) -> None:
        self.spectra_signal.connect(self._on_spectrum)
        self.t_start = time.monotonic()
        self.timer.start()
        self._goto(0)

    def pause(self, on: bool) -> None:
        self.paused = on
        if not on and self.state == "paused":
            self._goto(self.i)

    def stop(self, emergency: bool = False) -> None:
        """Stop the scan. emergency (STOP ALL): the axes were already stopped and the stage
        stays where it is; otherwise it returns to the origin if the plan says so."""
        if self.state in ("idle", "finished"):
            return
        self._stop_axes()
        self._finish("stopped", "사용자가 중지했습니다.", go_home=not emergency)

    # -- internals --------------------------------------------------------------------
    def _stop_axes(self) -> None:
        for ax in self.axes.values():
            try:
                ax.stop(False)
            except Exception:
                pass

    def _goto(self, i: int) -> None:
        iz, iy, ix, z, y, x = self.points[i]
        targets = {"X": self.plan.target("X", x), "Y": self.plan.target("Y", y)}
        if self.plan.z_enabled:
            targets["Z"] = self.plan.target("Z", z)
        self.moving_axes = {}
        self.approach = {}  # second leg of a backlash-corrected move: axis -> final target
        overshoot = max(self.plan.overshoot_um, 0.0) * self.plan.unit_per_um
        try:
            for name, pos in targets.items():
                last = self.commanded.get(name)
                if last is not None and abs(last - pos) <= 1e-9:
                    continue  # spiral steps can keep one coordinate unchanged
                if last is None:
                    try:
                        last = self.axes[name].status().position
                    except Exception:
                        last = pos
                leg = pos
                if overshoot > 0 and pos < last - 1e-9:
                    # − direction: go past the target and approach it from below (+)
                    leg = pos - overshoot
                    self.approach[name] = pos
                self.axes[name].move_to(leg)
                self.commanded[name] = pos
                self.moving_axes[name] = leg
        except Exception as e:
            self._fail(f"이동 명령 실패: {e}")
            return
        self.moved.emit(x, y, z)
        self.state = "moving"
        self.t_state = time.monotonic()
        self.t_stuck = None

    def _tick(self) -> None:
        now = time.monotonic()
        if self.state == "moving":
            try:
                statuses = {n: self.axes[n].status() for n in self.moving_axes}
            except Exception as e:
                self._fail(f"스테이지 상태 확인 실패: {e}")
                return
            if any(s.moving for s in statuses.values()):
                if now - self.t_state > MOVE_TIMEOUT_S:
                    self._stop_axes()
                    self._fail(f"이동이 {MOVE_TIMEOUT_S:.0f}초 안에 끝나지 않았습니다.")
                return
            off = {n: abs(s.position - self.moving_axes[n]) for n, s in statuses.items()}
            if any(e > self.tol for e in off.values()):
                # stopped short of the target (backlash, tolerance): the measured position
                # is recorded anyway, so accept after a moment instead of hanging
                self.t_stuck = self.t_stuck or now
                if now - self.t_stuck < STUCK_ACCEPT_S:
                    return
                if not self.warned_tolerance:
                    self.warned_tolerance = True
                    worst = max(off.values()) / self.plan.unit_per_um
                    self.message.emit(f"목표 위치와 {worst:.2f} µm 차이로 정지 — 스테이지가 "
                                      "보고한 위치로 기록합니다.")
            if self.approach:  # backlash correction: second leg, + direction onto the target
                try:
                    for name, pos in self.approach.items():
                        self.axes[name].move_to(pos)
                except Exception as e:
                    self._fail(f"이동 명령 실패: {e}")
                    return
                self.moving_axes, self.approach = dict(self.approach), {}
                self.t_state, self.t_stuck = now, None
                return
            self.state = "settling"
            self.t_state = now
        elif self.state == "settling":
            if now - self.t_state >= self.plan.settle_ms / 1000:
                self.state = "acquiring"
                self.t_ready = self.t_state = now
        elif self.state == "acquiring":
            if now - self.t_state > 3.0 + 3 * self.integration_ms / 1000:
                self._fail("스펙트럼을 받지 못했습니다 (분광기 연결을 확인하세요).")

    def _position(self) -> tuple[float, float, float]:
        pos = []
        for name in ("X", "Y", "Z"):
            ax = self.axes.get(name)
            try:
                pos.append(ax.status().position if ax is not None else float("nan"))
            except Exception:
                pos.append(float("nan"))
        return tuple(pos)

    def _on_spectrum(self, y: np.ndarray, t0: float) -> None:
        if self.state != "acquiring" or t0 < self.t_ready:
            return  # exposure started before the stage settled
        if len(y) != len(self.data.wavelengths):
            self._fail("스펙트럼 길이가 파장 배열과 다릅니다.")
            return
        iz, iy, ix = self.points[self.i][:3]
        value = mapping.intensity(y, self.idx, self.plan.metric)
        self.data.record(iz, iy, ix, y, value, self._position())
        self.point.emit(iz, iy, ix, value)
        self.i += 1
        elapsed = time.monotonic() - self.t_start
        remaining = elapsed / self.i * (len(self.points) - self.i)
        self.progress.emit(self.i, len(self.points), remaining)
        if self.i >= len(self.points):
            self._finish("done", f"{self.i}점 측정 완료 ({_fmt_duration(elapsed)})")
        elif self.paused:
            self.state = "paused"
        else:
            self._goto(self.i)

    def _fail(self, text: str) -> None:
        self._finish("error", text, go_home=False)

    def _finish(self, status: str, text: str, go_home: bool = True) -> None:
        self.timer.stop()
        self.state = "finished"
        try:
            self.spectra_signal.disconnect(self._on_spectrum)
        except (RuntimeError, TypeError):
            pass
        if go_home and self.plan.return_to_origin:
            try:
                self.axes["X"].move_to(self.plan.origin_x)
                self.axes["Y"].move_to(self.plan.origin_y)
                if self.plan.z_enabled:
                    self.axes["Z"].move_to(self.plan.origin_z)
                self.moved.emit(0.0, 0.0, 0.0)
                text += " 원점으로 복귀합니다."
            except Exception as e:
                text += f" (원점 복귀 실패: {e})"
        self.finished.emit(status, text)


# -- simulator rig ---------------------------------------------------------------------
class SimRig(QObject):
    """Simulated stage (X, Y, Z axes) + spectrometer streaming spectra of mapping.SimSample."""
    spectrum_acquired = Signal(np.ndarray, float)

    def __init__(self, integration_ms: int = 60, backlash_um: float = 3.0, parent=None):
        super().__init__(parent)
        # backlash like the DRV208 (2.4 µm corrected): shows the path shift when the
        # backlash correction is off
        self.axes = {n: mapping.SimAxis(n, 5.0, backlash=backlash_um / mapping.UM_PER_MM)
                     for n in "XYZ"}
        self.sample = mapping.SimSample(5.0, 5.0, 5.0)
        self.wavelengths = self.sample.wavelengths
        self.integration_ms = integration_ms
        self._t0 = time.monotonic()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._expose)

    def start(self) -> None:
        self._t0 = time.monotonic()
        self.timer.start(self.integration_ms)

    def stop(self) -> None:
        self.timer.stop()

    def _expose(self) -> None:
        t0, self._t0 = self._t0, time.monotonic()
        x, y, z = (self.axes[n].true_position() for n in "XYZ")
        self.spectrum_acquired.emit(self.sample.spectrum(x, y, z), t0)


# -- heatmap view ---------------------------------------------------------------------
class MappingView(QWidget):
    """Heatmap with a selected-point spectrum and an optional live spectrum."""
    goto_requested = Signal(float, float, float)   # x, y, z offsets (µm)

    def __init__(self, parent=None, allow_goto: bool = True, show_live: bool = False):
        super().__init__(parent)
        self.allow_goto = allow_goto
        self.data: MapData | SimpleNamespace | None = None
        self.iz = 0
        self.sel: tuple[int, int] | None = None
        self._refresh_timer = QTimer(self, singleShot=True, interval=120)
        self._refresh_timer.timeout.connect(self.refresh)

        # toolbar
        self.slice_combo = QComboBox()
        self.slice_combo.currentIndexChanged.connect(self._on_slice)
        self.auto_levels = QCheckBox("자동 범위 (백분위)")
        self.auto_levels.setChecked(True)
        self.lo_pct = self._spin(0, 50, 1.0, " %")
        self.hi_pct = self._spin(50, 100, 99.5, " %")
        self.lo_val = self._spin(-1e9, 1e9, 0, "")
        self.hi_val = self._spin(-1e9, 1e9, 1000, "")
        for w in (self.lo_val, self.hi_val):
            w.setDecimals(0)
        self.contours = QCheckBox("등고선")
        self.flip_x = QCheckBox("X 반전")
        self.flip_y = QCheckBox("Y 반전")
        self.auto_scale_btn = QPushButton("Auto scale")
        self.scale_settings_btn = QPushButton("Scale settings")
        self.auto_scale_btn.clicked.connect(self.auto_scale)
        self.scale_settings_btn.clicked.connect(self.open_scale_settings)
        for w in (self.auto_levels, self.contours):
            w.toggled.connect(self.refresh)
        for w in (self.lo_pct, self.hi_pct, self.lo_val, self.hi_val):
            w.valueChanged.connect(self.refresh)
        self.flip_x.toggled.connect(lambda on: self.plot.invertX(on))
        self.flip_y.toggled.connect(lambda on: self.plot.invertY(on))
        self.auto_levels.toggled.connect(self._sync_level_widgets)

        bar = QHBoxLayout()
        bar.setContentsMargins(10, 6, 10, 6)
        bar.setSpacing(8)
        for w in (theme.muted(QLabel("Z")), self.slice_combo, self.auto_levels, self.lo_pct,
                  self.hi_pct, theme.muted(QLabel("수동")), self.lo_val, self.hi_val,
                  self.contours, self.flip_x, self.flip_y, self.auto_scale_btn,
                  self.scale_settings_btn):
            bar.addWidget(w)
        bar.addStretch(1)
        self.readout = theme.muted(QLabel(""))
        self.readout.setMinimumWidth(260)
        self.readout.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        bar.addWidget(self.readout)

        # heatmap
        pg.setConfigOptions(antialias=True)
        self.glw = pg.GraphicsLayoutWidget()
        self.glw.setBackground(theme.CARD)
        self.plot = self.glw.addPlot()
        self.plot.setAspectLocked(True)
        self.plot.hideButtons()
        label_style = {"color": theme.MUTED, "font-size": "9pt"}
        self.plot.setLabel("bottom", "X offset (µm)", **label_style)
        self.plot.setLabel("left", "Y offset (µm)", **label_style)
        for name in ("bottom", "left"):
            ax = self.plot.getAxis(name)
            ax.setPen(pg.mkPen(theme.BORDER_STRONG))
            ax.setTextPen(pg.mkPen(theme.MUTED))
        self.img = pg.ImageItem()
        self.plot.addItem(self.img)
        self.cmap = pg.colormap.get("inferno")
        self.colorbar = pg.ColorBarItem(values=(0, 1), colorMap=self.cmap, interactive=False,
                                        width=14)
        self.colorbar.setImageItem(self.img, insert_in=self.plot)
        self.marker = QGraphicsRectItem()
        self.marker.setPen(pg.mkPen("#ff3030", width=2))
        self.marker.setBrush(pg.mkBrush(0, 0, 0, 0))
        self.marker.setZValue(20)
        self.marker.setVisible(False)
        self.sel_box = pg.ScatterPlotItem(size=14, symbol="s", pen=pg.mkPen("#ffffff", width=1.5),
                                          brush=None)
        self.plot.addItem(self.marker)
        self.plot.addItem(self.sel_box)
        self.isocurves: list[pg.IsocurveItem] = []
        self.plot.scene().sigMouseMoved.connect(self._on_hover)
        self.plot.scene().sigMouseClicked.connect(self._on_click)

        self.spec_plot, self.spec_curve, self.band = self._spectrum_plot(label_style)
        self.sel_hint = "맵에서 점을 클릭하면 그 위치의 스펙트럼을 표시합니다."
        self.sel_label = theme.muted(QLabel(self.sel_hint))
        self.sel_label.setWordWrap(True)
        self.goto_btn = icons.set_icon(QPushButton("이 위치로 이동"), "target")
        self.goto_btn.setEnabled(False)
        self.goto_btn.setVisible(self.allow_goto)
        self.goto_btn.clicked.connect(self._goto_selected)
        spec_box = QWidget()
        sl = QVBoxLayout(spec_box)
        sl.setContentsMargins(10, 4, 10, 6)
        sl.setSpacing(4)
        head = QHBoxLayout()
        head.addWidget(self.sel_label, 1)
        head.addWidget(self.goto_btn)
        sl.addLayout(head)
        sl.addWidget(self.spec_plot, 1)

        self.live_curve = None
        spectra_box = spec_box
        if show_live:
            live_plot, self.live_curve, self.live_band = self._spectrum_plot(label_style)
            self.live_hint = "실시간 스펙트럼 · 측정 대기"
            self.live_label = theme.muted(QLabel(self.live_hint))
            self.live_label.setWordWrap(True)
            live_box = QWidget()
            live_layout = QVBoxLayout(live_box)
            live_layout.setContentsMargins(10, 4, 10, 6)
            live_layout.setSpacing(4)
            live_layout.addWidget(self.live_label)
            live_layout.addWidget(live_plot, 1)

            spectra_box = QSplitter(Qt.Horizontal)
            spectra_box.setLayoutDirection(Qt.LeftToRight)
            spectra_box.setHandleWidth(1)
            spectra_box.setChildrenCollapsible(False)
            spectra_box.addWidget(live_box)
            spectra_box.addWidget(spec_box)
            spectra_box.setSizes([1_000, 1_000])

        split = QSplitter(Qt.Vertical)
        split.setHandleWidth(1)
        split.addWidget(self.glw)
        split.addWidget(spectra_box)
        split.setStretchFactor(0, 1)
        split.setSizes([600, 220])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(bar)
        lay.addWidget(split, 1)
        self._sync_level_widgets(True)
        self._restore_options()

    @staticmethod
    def _spectrum_plot(label_style):
        plot = pg.PlotWidget(background=theme.CARD)
        sp = plot.getPlotItem()
        sp.hideButtons()
        sp.setLabel("bottom", "Wavelength (nm)", **label_style)
        sp.setLabel("left", "Counts", **label_style)
        for name in ("bottom", "left"):
            ax = sp.getAxis(name)
            ax.setPen(pg.mkPen(theme.BORDER_STRONG))
            ax.setTextPen(pg.mkPen(theme.MUTED))
        sp.getAxis("left").setWidth(64)  # room for the axis label next to 5-digit counts
        sp.showGrid(x=True, y=True, alpha=0.25)
        curve = sp.plot(pen=pg.mkPen(theme.PRIMARY, width=1))
        band = pg.LinearRegionItem(movable=False,
                                   brush=pg.mkBrush(QColor(248, 81, 73, 50)),
                                   pen=pg.mkPen(QColor(248, 81, 73, 120)))
        sp.addItem(band, ignoreBounds=True)
        band.setVisible(False)
        return plot, curve, band

    # display options survive restarts
    def _option_widgets(self) -> dict:
        return {"auto_levels": self.auto_levels, "lo_pct": self.lo_pct, "hi_pct": self.hi_pct,
                "lo_val": self.lo_val, "hi_val": self.hi_val, "contours": self.contours,
                "flip_x": self.flip_x, "flip_y": self.flip_y}

    def _restore_options(self) -> None:
        s = QSettings("scaning_sp", "MappingView")
        for name, w in self._option_widgets().items():
            if s.contains(name):
                if isinstance(w, QCheckBox):
                    w.setChecked(s.value(name, type=bool))
                else:
                    w.setValue(float(s.value(name)))
            (w.toggled if isinstance(w, QCheckBox) else w.valueChanged).connect(self._save_options)

    def _save_options(self, *_) -> None:
        s = QSettings("scaning_sp", "MappingView")
        for name, w in self._option_widgets().items():
            s.setValue(name, w.isChecked() if isinstance(w, QCheckBox) else w.value())

    @staticmethod
    def _spin(lo, hi, val, suffix) -> QDoubleSpinBox:
        s = QDoubleSpinBox()
        s.setRange(lo, hi)
        s.setDecimals(1)
        s.setValue(val)
        s.setSuffix(suffix)
        s.setKeyboardTracking(False)
        s.setMinimumWidth(80)
        return s

    def _sync_level_widgets(self, auto: bool) -> None:
        for w in (self.lo_pct, self.hi_pct):
            w.setEnabled(auto)
        for w in (self.lo_val, self.hi_val):
            w.setEnabled(not auto)

    # -- data -----------------------------------------------------------------------
    def set_data(self, data: MapData | None) -> None:
        self.data = data
        self.marker.setVisible(False)
        self.sel = None
        self.sel_box.setData([], [])
        self.spec_curve.setData([], [])
        self.sel_label.setText(self.sel_hint)
        self.band.setVisible(data is not None)
        if self.live_curve is not None:
            self.live_curve.setData([], [])
            self.live_label.setText(self.live_hint)
            self.live_band.setVisible(data is not None)
        self.goto_btn.setEnabled(False)
        self.slice_combo.blockSignals(True)
        self.slice_combo.clear()
        if data is not None:
            for z in data.plan.zs:
                self.slice_combo.addItem(f"{z:+g} µm")
            p = data.plan
            band_range = (p.wavelength_nm - p.band_nm, p.wavelength_nm + p.band_nm)
            self.band.setRegion(band_range)
            if self.live_curve is not None:
                self.live_band.setRegion(band_range)
        self.slice_combo.blockSignals(False)
        self.slice_combo.setEnabled(data is not None and len(data.plan.zs) > 1)
        self.iz = 0
        self.refresh()
        if data is not None:
            p = data.plan
            self.plot.setRange(xRange=(p.xs[0] - p.step_x_um, p.xs[-1] + p.step_x_um),
                               yRange=(p.ys[0] - p.step_y_um, p.ys[-1] + p.step_y_um))

    def show_slice(self, iz: int) -> None:
        if self.slice_combo.currentIndex() != iz:
            self.slice_combo.setCurrentIndex(iz)

    def _on_slice(self, iz: int) -> None:
        self.iz = max(iz, 0)
        self.refresh()
        if self.sel:
            self._show_spectrum(*self.sel)

    def point_updated(self, iz: int, iy: int, ix: int, value: float) -> None:
        if iz != self.iz:
            self.show_slice(iz)  # follow the scan into the next Z slice
        if not self._refresh_timer.isActive():
            self._refresh_timer.start()

        if self.live_curve is not None and self.data is not None:
            p = self.data.plan
            self.live_curve.setData(self.data.wavelengths, self.data.spectra[iz, iy, ix])
            self.live_label.setText(
                f"최근 측정 · X {p.xs[ix]:+g}, Y {p.ys[iy]:+g}, Z {p.zs[iz]:+g} µm"
                f" · {p.wavelength_nm:g} nm 세기 {value:,.0f}")
        if iz == self.iz and self.sel == (iy, ix):
            self._show_spectrum(iy, ix)

    def set_marker(self, x: float, y: float) -> None:
        if self.data is None:
            self.marker.setVisible(False)
            return
        p = self.data.plan
        self.marker.setRect(QRectF(x - p.step_x_um / 2, y - p.step_y_um / 2,
                                   p.step_x_um, p.step_y_um))
        self.marker.setVisible(True)

    def auto_scale(self) -> None:
        """Automatically fit the intensity-to-color range to measured values."""
        self.auto_levels.setChecked(True)
        self.refresh()

    def open_scale_settings(self) -> None:
        """Set explicit intensity limits for the heatmap colorbar."""
        dialog = QDialog(self)
        dialog.setWindowTitle("Intensity color scale")
        form = QFormLayout(dialog)
        lo = self._spin(-1e9, 1e9, self.lo_val.value(), "")
        hi = self._spin(-1e9, 1e9, self.hi_val.value(), "")
        lo.setDecimals(3)
        hi.setDecimals(3)
        form.addRow("Intensity minimum", lo)
        form.addRow("Intensity maximum", hi)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        if lo.value() >= hi.value():
            QMessageBox.warning(self, "Intensity color scale",
                                "Intensity minimum must be less than maximum.")
            return
        self.auto_levels.setChecked(False)
        self.lo_val.setValue(lo.value())
        self.hi_val.setValue(hi.value())
        self.refresh()

    def refresh(self) -> None:
        if self.data is None:
            self.img.clear()
            self._update_contours(np.full((1, 1), np.nan), 0, 1)
            return
        p = self.data.plan
        values = self.data.values[self.iz]            # [y, x]
        finite = values[np.isfinite(values)]
        if self.auto_levels.isChecked() and finite.size:
            lo, hi = np.percentile(finite, [self.lo_pct.value(), self.hi_pct.value()])
        else:
            lo, hi = self.lo_val.value(), self.hi_val.value()
        if not hi > lo:
            hi = lo + 1
        # ImageItem is column-major (image[x, y]); NaN (not measured yet) stays transparent
        self.img.setImage(values.T, autoLevels=False, levels=(lo, hi))
        nx, ny = len(p.xs), len(p.ys)
        self.img.setRect(QRectF(p.xs[0] - p.step_x_um / 2, p.ys[0] - p.step_y_um / 2,
                                nx * p.step_x_um, ny * p.step_y_um))
        self.colorbar.setLevels((lo, hi))
        self._update_contours(values, lo, hi)

    def _update_contours(self, values: np.ndarray, lo: float, hi: float) -> None:
        for c in self.isocurves:
            scene = c.scene()
            if scene is not None:
                scene.removeItem(c)
        self.isocurves = []
        if not self.contours.isChecked() or not np.isfinite(values).any():
            return
        filled = np.where(np.isfinite(values), values, np.nanmin(values)).T
        for k, level in enumerate(np.linspace(lo, hi, 6)[1:-1]):
            c = pg.IsocurveItem(data=filled, level=level,
                                pen=pg.mkPen(QColor(255, 255, 255, 90 + 35 * k), width=1))
            c.setParentItem(self.img)  # image pixel coordinates -> follows setRect
            self.isocurves.append(c)

    # -- mouse ------------------------------------------------------------------------
    def _index_at(self, scene_pos) -> tuple[int, int] | None:
        if self.data is None or not self.plot.vb.sceneBoundingRect().contains(scene_pos):
            return None
        p = self.data.plan
        pt = self.plot.vb.mapSceneToView(scene_pos)
        ix = int(round((pt.x() - p.xs[0]) / p.step_x_um))
        iy = int(round((pt.y() - p.ys[0]) / p.step_y_um))
        if 0 <= ix < len(p.xs) and 0 <= iy < len(p.ys):
            return iy, ix
        return None

    def _on_hover(self, pos) -> None:
        at = self._index_at(pos)
        if at is None:
            self.readout.setText("")
            return
        iy, ix = at
        p, v = self.data.plan, self.data.values[self.iz, iy, ix]
        val = "—" if np.isnan(v) else f"{v:,.0f}"
        self.readout.setText(f"x {p.xs[ix]:+g} µm · y {p.ys[iy]:+g} µm · {val}")

    def _on_click(self, ev) -> None:
        at = self._index_at(ev.scenePos())
        if at is None or ev.button() != Qt.LeftButton:
            return
        self.sel = at
        self._show_spectrum(*at)

    def _show_spectrum(self, iy: int, ix: int) -> None:
        p = self.data.plan
        self.sel_box.setData([p.xs[ix]], [p.ys[iy]])
        v = self.data.values[self.iz, iy, ix]
        where = f"x {p.xs[ix]:+g} µm, y {p.ys[iy]:+g} µm, z {p.zs[self.iz]:+g} µm"
        if np.isnan(v):
            self.spec_curve.setData([], [])
            self.sel_label.setText(f"{where} — 아직 측정하지 않은 점")
        else:
            self.spec_curve.setData(self.data.wavelengths, np.asarray(self.data.spectra[self.iz, iy, ix]))
            self.sel_label.setText(f"{where} — {p.wavelength_nm:g} nm 세기 {v:,.0f}")
        self.goto_btn.setEnabled(self.allow_goto)

    def _goto_selected(self) -> None:
        if self.sel and self.data is not None:
            iy, ix = self.sel
            p = self.data.plan
            self.goto_requested.emit(float(p.xs[ix]), float(p.ys[iy]), float(p.zs[self.iz]))


def _values_from_spectra(plan: MapPlan, spectra, wavelengths) -> np.ndarray:
    """Per-point intensity of an unfinished scan. Points not yet measured are all-zero rows
    of the memory-mapped spectra.npy and stay NaN."""
    if spectra.ndim != 4 or spectra.shape[:3] != plan.shape:
        raise ValueError(f"spectra.npy shape {spectra.shape} does not match plan {plan.shape}")
    idx = mapping.band_indices(np.asarray(wavelengths), plan.wavelength_nm, plan.band_nm)
    values = np.full(plan.shape, np.nan)
    for iz in range(plan.shape[0]):
        block = np.asarray(spectra[iz], dtype=np.float64)           # [y, x, pixel]
        measured = np.any(block != 0, axis=-1)
        seg = block[..., idx]
        v = seg.max(axis=-1) if plan.metric == "max" else seg.mean(axis=-1)
        values[iz] = np.where(measured, v, np.nan)
    return values


class MappingResultViewer(QObject):
    """Load saved mapping data for viewing without connecting to stage hardware."""
    loaded = Signal()

    def __init__(self, default_dir: Path, parent=None):
        super().__init__(parent)
        self.default_dir = Path(default_dir)
        self.data = None  # retains read-only memmaps while the result is displayed
        self.view = MappingView(allow_goto=False)

        self.open_btn = icons.set_icon(QPushButton("Open mapping folder"), "folder")
        self.folder_label = theme.muted(QLabel("No mapping result loaded"))
        self.folder_label.setWordWrap(True)
        self.details_label = theme.muted(QLabel(""))
        self.details_label.setWordWrap(True)
        self.controls = QWidget()
        lay = theme.spaced(QVBoxLayout(self.controls))
        lay.addWidget(self.open_btn)
        lay.addWidget(self.folder_label)
        lay.addWidget(self.details_label)
        lay.addStretch(1)
        self.open_btn.clicked.connect(self.choose_folder)

    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self.controls, "Open saved mapping", str(self.default_dir))
        if folder:
            self.load_folder(Path(folder))

    def load_folder(self, folder: Path) -> bool:
        """Load and validate one saved result folder before replacing the current view."""
        folder = Path(folder)
        try:
            meta = json.loads((folder / "params.json").read_text(encoding="utf-8"))
            if not isinstance(meta, dict):
                raise ValueError("params.json must contain a JSON object")
            plan_data = meta.get("plan")
            if not isinstance(plan_data, dict):
                raise ValueError("params.json does not contain a scan plan")
            known = {f.name for f in dataclasses.fields(MapPlan)}  # results of other versions
            plan = MapPlan(**{k: v for k, v in plan_data.items() if k in known})
            spectra = np.load(folder / "spectra.npy", mmap_mode="r", allow_pickle=False)
            wavelengths = np.load(folder / "wavelengths.npy", mmap_mode="r", allow_pickle=False)
            if (folder / "values.npy").exists():
                values = np.load(folder / "values.npy", mmap_mode="r", allow_pickle=False)
            else:  # scan was cut off before it could save: rebuild from the spectra written so far
                values = _values_from_spectra(plan, spectra, wavelengths)
                meta["status"] = "interrupted"
            if values.shape != plan.shape:
                raise ValueError(f"values.npy shape {values.shape} does not match plan {plan.shape}")
            if (wavelengths.ndim != 1 or wavelengths.size == 0 or spectra.ndim != 4
                    or spectra.shape[:3] != values.shape
                    or spectra.shape[3] != wavelengths.size):
                raise ValueError("spectra.npy and wavelengths.npy dimensions do not match")
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
            QMessageBox.critical(self.controls, "Open mapping",
                                 f"Could not load mapping result:\n{exc}")
            return False

        loaded = SimpleNamespace(plan=plan, values=values, spectra=spectra,
                                 wavelengths=wavelengths, folder=folder)
        self.data = loaded
        self.view.set_data(loaded)
        self.view.show_slice(int(np.argmin(np.abs(plan.zs))))
        points_done = int(np.count_nonzero(np.isfinite(values)))
        status = meta.get("status", "unknown")
        self.folder_label.setText(str(folder))
        self.details_label.setText(
            f"{status} · {points_done:,}/{plan.total:,} points · "
            f"{len(plan.zs)} Z slice(s) · {len(wavelengths)} spectral pixels")
        self.loaded.emit()
        return True


class SpectrumFileViewer(QObject):
    """Open and display a spectrum CSV without opening the spectrometer."""
    loaded = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.view = QWidget()
        self.file_label = theme.muted(QLabel("No spectrum loaded"))
        self.file_label.setWordWrap(True)
        self.details_label = theme.muted(QLabel(""))
        self.details_label.setWordWrap(True)
        self.plot = pg.PlotWidget(background=theme.CARD)
        self.plot.setLabel("bottom", "Wavelength (nm)")
        self.plot.setLabel("left", "Intensity (counts)")
        self.plot.showGrid(x=True, y=True, alpha=0.25)
        self.curve = self.plot.plot(pen=pg.mkPen(theme.PRIMARY, width=1))
        lay = theme.spaced(QVBoxLayout(self.view))
        lay.addWidget(self.plot, 1)

        self.open_btn = icons.set_icon(QPushButton("Open spectrum CSV"), "folder")
        self.controls = QWidget()
        controls_lay = theme.spaced(QVBoxLayout(self.controls))
        controls_lay.addWidget(self.open_btn)
        controls_lay.addWidget(self.file_label)
        controls_lay.addWidget(self.details_label)
        controls_lay.addStretch(1)
        self.open_btn.clicked.connect(self.choose_file)

    def choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self.controls, "Open spectrum CSV", "", "Spectrum CSV (*.csv);;All files (*.*)")
        if path:
            self.load_file(Path(path))

    def load_file(self, path: Path) -> bool:
        path = Path(path)
        try:
            metadata = {}
            wavelengths, intensities = [], []
            x_col = y_col = None
            have_header = False
            with path.open("r", encoding="utf-8-sig", newline="") as stream:
                for row in csv.reader(stream):
                    if not row:
                        continue
                    first = row[0].strip()
                    if first.startswith("#"):
                        note = first.lstrip("#").strip()
                        if len(row) > 1 and note:
                            metadata[note] = row[1].strip()
                        continue
                    if not have_header:
                        header = [cell.strip().lower() for cell in row]
                        x_col = next((i for i, name in enumerate(header)
                                      if "wavelength" in name), None)
                        y_col = next((i for i, name in enumerate(header)
                                      if "intensity" in name or "counts" in name), None)
                        if x_col is None or y_col is None:
                            x_col, y_col = 0, 1
                        have_header = True
                        continue
                    if max(x_col, y_col) >= len(row):
                        continue
                    try:
                        wavelengths.append(float(row[x_col]))
                        intensities.append(float(row[y_col]))
                    except ValueError:
                        continue
            x = np.asarray(wavelengths, dtype=float)
            y = np.asarray(intensities, dtype=float)
            finite = np.isfinite(x) & np.isfinite(y)
            x, y = x[finite], y[finite]
            if x.size < 2:
                raise ValueError("CSV must contain at least two wavelength/intensity rows")
        except (OSError, UnicodeError, csv.Error, ValueError, TypeError) as exc:
            QMessageBox.critical(self.controls, "Open spectrum",
                                 f"Could not load spectrum CSV:\n{exc}")
            return False

        self.curve.setData(x, y)
        self.plot.enableAutoRange()
        self.file_label.setText(str(path))
        details = [f"{x.size:,} points", f"{x.min():.2f}–{x.max():.2f} nm"]
        for key in ("Model", "Serial", "Integration Time (ms)", "Timestamp",
                    "Background subtracted"):
            if key in metadata and metadata[key]:
                details.append(f"{key}: {metadata[key]}")
        self.details_label.setText("\n".join(details))
        self.loaded.emit()
        return True


# -- side bar -------------------------------------------------------------------------
class MappingPanel(QObject):
    """Scan settings / run controls (four side bar sections) and the glue between the stage
    panel, the spectrometer, MapRunner and MappingView."""
    message = Signal(str)
    running_changed = Signal(bool)

    SETTINGS = (  # name, default
        ("range_x", 50.0), ("range_y", 50.0), ("step_x", 5.0), ("step_y", 5.0),
        ("wavelength", 870.0), ("band", 2.0), ("metric", 0),
        ("z_enabled", False), ("z_direction", 0), ("range_z", 20.0), ("step_z", 5.0),
        ("settle", 50), ("return", True), ("backlash", True), ("overshoot", 10.0),
        ("simulate", False))

    def __init__(self, stage_panel, spectrum_panel, view: MappingView, capture_dir: Path,
                 parent=None):
        super().__init__(parent)
        self.stage, self.spectrum, self.view = stage_panel, spectrum_panel, view
        self.capture_dir = capture_dir
        self.runner: MapRunner | None = None
        self.sim: SimRig | None = None
        self.data: MapData | None = None
        self.data_simulated = False  # `data` came from the simulator (goto moves sim axes)
        self.settings = QSettings("scaning_sp", "Mapping")
        view.goto_requested.connect(self.goto_offset)

        def dspin(lo, hi, dec, suffix, step=1.0):
            s = QDoubleSpinBox()
            s.setRange(lo, hi)
            s.setDecimals(dec)
            s.setSingleStep(step)
            s.setSuffix(suffix)
            s.setKeyboardTracking(False)
            s.setMinimumWidth(90)
            return s

        # scan area
        self.range_x = dspin(0, 20000, 1, " µm", 10)
        self.range_y = dspin(0, 20000, 1, " µm", 10)
        self.step_x = dspin(0.1, 1000, 2, " µm", 1)
        self.step_y = dspin(0.1, 1000, 2, " µm", 1)
        self.same_step = QCheckBox("X/Y 스텝 같게")
        self.same_step.setChecked(True)
        self.summary = theme.muted(QLabel(""))
        self.summary.setWordWrap(True)
        # signal
        self.wavelength = dspin(200, 2000, 1, " nm", 1)
        self.band = dspin(0, 100, 1, " nm", 0.5)
        self.metric = QComboBox()
        self.metric.addItems(["구간 평균", "구간 최대"])
        # z
        self.z_enabled = QCheckBox("Z 단계마다 반복")
        self.z_direction = QComboBox()
        self.z_direction.addItem("− 방향", -1)
        self.z_direction.addItem("+ 방향", 1)
        self.range_z = dspin(0, 5000, 1, " µm", 5)
        self.step_z = dspin(0.1, 500, 2, " µm", 1)
        # run
        self.settle = QSpinBox()
        self.settle.setRange(0, 5000)
        self.settle.setSuffix(" ms")
        self.settle.setSingleStep(10)
        self.return_home = QCheckBox("끝나면 원점으로 복귀")
        self.backlash = QCheckBox("백래시 보정 (항상 + 방향 접근)")
        self.backlash.setToolTip(
            "− 방향으로 갈 때 목표를 오버슈트만큼 지나쳤다가 + 방향으로 돌아와 멈춥니다.\n"
            "DRV208은 위치 센서가 없어(개방 루프) 방향이 바뀌면 백래시(약 2.4 µm) 때문에\n"
            "지그재그의 홀수/짝수 줄이 어긋나는데, 이를 막습니다. 역방향 줄은 이동이 2번이라 조금 느립니다.")
        self.overshoot = dspin(1, 200, 1, " µm", 1)
        self.simulate = QCheckBox("시뮬레이션 (장비 없이 시험)")
        self.start_btn = icons.set_icon(QPushButton("스캔 시작"), "play", "#ffffff")
        self.start_btn.setDefault(True)
        self.pause_btn = icons.set_icon(QPushButton("일시정지"), "pause")
        self.pause_btn.setCheckable(True)
        self.stop_btn = theme.danger(icons.set_icon(QPushButton("중지"), "stop", theme.DANGER))
        self.progress = QProgressBar()
        self.progress.setTextVisible(True)
        self.status = theme.muted(QLabel("대기 중"))
        self.status.setWordWrap(True)
        self.open_btn = icons.set_icon(QPushButton("결과 폴더 열기"), "folder")
        self.open_btn.setEnabled(False)

        self._load_settings()
        self.edit_widgets = [self.range_x, self.range_y, self.step_x, self.step_y, self.same_step,
                             self.wavelength, self.band, self.metric,
                             self.z_enabled, self.z_direction, self.range_z, self.step_z, self.settle,
                             self.return_home, self.backlash, self.overshoot, self.simulate]
        for w in self.edit_widgets:
            sig = (w.toggled if isinstance(w, QCheckBox) else
                   w.currentIndexChanged if isinstance(w, QComboBox) else w.valueChanged)
            sig.connect(self._on_edit)
        self.step_x.valueChanged.connect(lambda v: self.same_step.isChecked() and self.step_y.setValue(v))
        self.same_step.toggled.connect(lambda on: (self.step_y.setEnabled(not on),
                                                   on and self.step_y.setValue(self.step_x.value())))
        self.step_y.setEnabled(not self.same_step.isChecked())
        self.start_btn.clicked.connect(self.start)
        self.pause_btn.toggled.connect(self._on_pause)
        self.stop_btn.clicked.connect(lambda: self.stop())
        self.open_btn.clicked.connect(self._open_folder)
        self._set_running(False)
        self._on_edit()

        self.sections = [
            ("Scan area", self._form([("X 범위 ±", self.range_x), ("Y 범위 ±", self.range_y),
                                      ("스텝 X", self.step_x), ("스텝 Y", self.step_y),
                                      (None, self.same_step), (None, self.summary)])),
            ("Signal", self._form([("파장", self.wavelength), ("구간 ±", self.band),
                                   ("값", self.metric)])),
            ("Z (optional)", self._form([(None, self.z_enabled), ("Z 방향", self.z_direction),
                                         ("Z 이동 거리", self.range_z),
                                         ("Z 스텝", self.step_z)])),
            ("Run", self._run_box()),
        ]

    @staticmethod
    def _form(rows) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(0, 0, 0, 0)
        for label, field in rows:
            if label is None:
                form.addRow(field)
            else:
                form.addRow(label, field)
        theme.style_form(form)
        return w

    def _run_box(self) -> QWidget:
        w = self._form([("안정화 대기", self.settle), (None, self.backlash),
                        ("오버슈트", self.overshoot), (None, self.return_home),
                        (None, self.simulate)])
        lay = w.layout()
        lay.addRow(self.start_btn)  # full width, then pause / stop side by side
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        for b in (self.pause_btn, self.stop_btn):
            buttons.addWidget(b)
        lay.addRow(buttons)
        lay.addRow(self.progress)
        lay.addRow(self.status)
        lay.addRow(self.open_btn)
        return w

    # -- settings ---------------------------------------------------------------------
    def _widgets(self) -> dict:
        return {"range_x": self.range_x, "range_y": self.range_y, "step_x": self.step_x,
                "step_y": self.step_y, "wavelength": self.wavelength, "band": self.band,
                "metric": self.metric, "z_enabled": self.z_enabled,
                "z_direction": self.z_direction, "range_z": self.range_z,
                "step_z": self.step_z, "settle": self.settle,
                "return": self.return_home, "backlash": self.backlash,
                "overshoot": self.overshoot, "simulate": self.simulate}

    def _load_settings(self) -> None:
        w = self._widgets()
        for name, default in self.SETTINGS:
            widget, value = w[name], self.settings.value(name, default)
            if isinstance(widget, QCheckBox):
                widget.setChecked(str(value).lower() in ("true", "1"))
            elif isinstance(widget, QComboBox):
                widget.setCurrentIndex(int(value))
            elif isinstance(widget, QSpinBox):
                widget.setValue(int(float(value)))
            else:
                widget.setValue(float(value))

    def _save_settings(self) -> None:
        for name, widget in self._widgets().items():
            value = (widget.isChecked() if isinstance(widget, QCheckBox) else
                     widget.currentIndex() if isinstance(widget, QComboBox) else widget.value())
            self.settings.setValue(name, value)

    def _on_edit(self, *_) -> None:
        z = self.z_enabled.isChecked()
        for w in (self.z_direction, self.range_z, self.step_z):
            w.setEnabled(z and not self.running)
        self.overshoot.setEnabled(self.backlash.isChecked() and not self.running)
        try:
            plan = self._plan(origin=(0.0, 0.0, 0.0 if z else None))
        except ValueError:
            self.summary.setText("스텝은 0보다 커야 합니다.")
            return
        nz, ny, nx = plan.shape
        integ = self._integration_ms()
        text = f"{nx} × {ny}"
        if plan.z_enabled:
            text += f" × Z {nz} (0 → {plan.zs[-1]:+g} µm)"
        text += f" = {plan.total:,}점 · 약 {_fmt_duration(plan.estimate_s(integ))}"
        text += f"\n(노출 {integ:g} ms 기준)"
        self.summary.setText(text)
        self._save_settings()

    def _integration_ms(self) -> float:
        if self.simulate.isChecked():
            return 60.0
        return float(self.spectrum.integration.value())

    def _plan(self, origin) -> MapPlan:
        ox, oy, oz = origin
        return MapPlan(
            origin_x=ox, origin_y=oy, origin_z=oz,
            range_x_um=self.range_x.value(), range_y_um=self.range_y.value(),
            step_x_um=self.step_x.value(), step_y_um=self.step_y.value(),
            z_enabled=self.z_enabled.isChecked() and oz is not None,
            range_z_um=self.range_z.value(), step_z_um=self.step_z.value(),
            z_direction=self.z_direction.currentData(),
            wavelength_nm=self.wavelength.value(), band_nm=self.band.value(),
            metric="max" if self.metric.currentIndex() == 1 else "mean",
            settle_ms=self.settle.value(),
            return_to_origin=self.return_home.isChecked(),
            overshoot_um=self.overshoot.value() if self.backlash.isChecked() else 0.0)

    # -- run ----------------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self.runner is not None

    def _set_running(self, on: bool) -> None:
        for w in self.edit_widgets:
            w.setEnabled(not on)
        self.step_y.setEnabled(not on and not self.same_step.isChecked())
        z = self.z_enabled.isChecked()
        for w in (self.z_direction, self.range_z, self.step_z):
            w.setEnabled(z and not on)
        self.overshoot.setEnabled(self.backlash.isChecked() and not on)
        self.start_btn.setEnabled(not on)
        self.pause_btn.setEnabled(on)
        self.stop_btn.setEnabled(on)
        if not on:
            self.pause_btn.setChecked(False)
        self.view.goto_btn.setEnabled(not on and self.view.sel is not None)
        self.running_changed.emit(on)

    def _rig(self):
        """(axes, spectra signal, wavelengths, integration ms, unit/µm) or raises RuntimeError."""
        if self.simulate.isChecked():
            if self.sim is None:
                self.sim = SimRig(parent=self)
            return (self.sim.axes, self.sim.spectrum_acquired, self.sim.wavelengths,
                    self.sim.integration_ms, 1 / mapping.UM_PER_MM)
        if self.stage.busy():
            raise RuntimeError("스테이지가 Home 또는 저장 위치로 이동 중입니다. 끝난 뒤 시작하세요.")
        need = ["X", "Y"] + (["Z"] if self.z_enabled.isChecked() else [])
        axes = {}
        for name in need:
            ax = self.stage.axis(name)
            if ax is None:
                raise RuntimeError(f"스테이지 {name}축이 연결되어 있지 않습니다.")
            axes[name] = ax
        units = {ax.unit_name for ax in axes.values()}
        if units == {"mm"}:
            per_um = 1 / mapping.UM_PER_MM
        elif units == {"µm"}:
            per_um = 1.0
        else:
            raise RuntimeError(f"스테이지 단위({', '.join(sorted(units))})를 지원하지 않습니다.")
        from scanner.devices.thorlabs_xa import StatusBit
        for name, ax in axes.items():
            if not ax.status().has(StatusBit.ENABLED):
                raise RuntimeError(f"{name}축이 Enable 상태가 아닙니다.")
        spec = self.spectrum
        if not spec.spec.is_open or spec.thread is None:
            raise RuntimeError("분광기가 연결되어 있지 않습니다.")
        return (axes, spec.spectrum_acquired, spec.spec.wavelengths,
                float(spec.integration.value()), per_um)

    def start(self) -> None:
        if self.running:
            return
        try:
            axes, signal, wavelengths, integ, per_um = self._rig()
            pos = {n: ax.status().position for n, ax in axes.items()}
        except Exception as e:
            QMessageBox.warning(self.view, "Mapping", f"스캔을 시작할 수 없습니다.\n\n{e}")
            return
        plan = self._plan((pos["X"], pos["Y"], pos.get("Z")))
        plan.unit_per_um = per_um
        band = mapping.band_indices(wavelengths, plan.wavelength_nm, plan.band_nm)
        if not (wavelengths.min() <= plan.wavelength_nm <= wavelengths.max()):
            QMessageBox.warning(self.view, "Mapping",
                                f"{plan.wavelength_nm:g} nm가 분광기 범위 "
                                f"({wavelengths.min():.0f}–{wavelengths.max():.0f} nm) 밖입니다.")
            return
        problems = []
        if not self.simulate.isChecked():
            from scanner.devices.thorlabs_xa import StatusBit
        for name, ax in axes.items():
            # The controller's absolute travel range is meaningful only after homing. For
            # unhomed open-loop axes, the confirmation below asks the operator to verify
            # clearance instead of rejecting a relative scan from the controller's zero.
            if not self.simulate.isChecked() and not ax.status().has(StatusBit.HOMED):
                continue
            lo, hi = plan.extent(name)
            rng = ax.travel_range()
            if rng and (lo < rng[0] or hi > rng[1]):
                problems.append(f"{name}: {lo:.4f} ~ {hi:.4f} (이동 범위 {rng[0]:g} ~ {rng[1]:g})")
        if problems:
            QMessageBox.warning(self.view, "Mapping",
                                "스캔 영역이 스테이지 이동 범위를 벗어납니다.\n\n" + "\n".join(problems))
            return
        nz, ny, nx = plan.shape
        unit = "mm" if per_um < 1 else "µm"
        origin = f"X {plan.origin_x:.4f}, Y {plan.origin_y:.4f}"
        if plan.z_enabled:
            origin += f", Z {plan.origin_z:.4f}"
        grid = f"{nx} × {ny}" + (f" × Z {nz} (0 → {plan.zs[-1]:+g} µm, 스텝 {plan.step_z_um:g} µm)"
                                 if plan.z_enabled else "")
        lines = [f"원점 (현재 위치): {origin} {unit}",
                 f"영역: X ±{plan.range_x_um:g} µm, Y ±{plan.range_y_um:g} µm, "
                 f"스텝 {plan.step_x_um:g} × {plan.step_y_um:g} µm",
                 f"점: {grid}",
                 f"총 {plan.total:,}점 · 예상 {_fmt_duration(plan.estimate_s(integ))}",
                 f"신호: {plan.wavelength_nm:g} ± {plan.band_nm:g} nm ({len(band)} px), "
                 f"노출 {integ:g} ms",
                 "",
                 "스캔하는 동안 스테이지가 지그재그로 움직입니다. 시작할까요?"]
        if self.simulate.isChecked():
            lines.insert(0, "[시뮬레이션]")
        else:
            from scanner.devices.thorlabs_xa import StatusBit
            unhomed = [n for n, ax in axes.items() if not ax.status().has(StatusBit.HOMED)]
            if unhomed:
                lines[:0] = [f"⚠ {', '.join(unhomed)}축이 Home되지 않았습니다. 이동 범위 검사를 "
                             "신뢰할 수 없으니, 스캔 영역 주변에 장애물이 없는지 확인하세요. "
                             "(Stage 패널의 Home…)", ""]
        if QMessageBox.question(self.view, "Mapping 시작", "\n".join(lines)) != QMessageBox.Yes:
            return

        folder = self.capture_dir / f"{time.strftime('%Y%m%d_%H%M%S')}_map"
        try:
            self.data = MapData(plan, np.asarray(wavelengths, dtype=float), folder)
        except OSError as e:
            QMessageBox.critical(self.view, "Mapping", f"결과 폴더를 만들 수 없습니다.\n{e}")
            return
        self.data_simulated = self.simulate.isChecked()
        self.view.set_data(self.data)
        self.view.set_marker(0.0, 0.0)
        self.runner = MapRunner(plan, axes, signal, self.data, integ, parent=self)
        self.runner.point.connect(self.view.point_updated)
        self.runner.moved.connect(lambda x, y, z: self.view.set_marker(x, y))
        self.runner.progress.connect(self._on_progress)
        self.runner.finished.connect(self._on_finished)
        self.runner.message.connect(self.message)
        self.progress.setRange(0, plan.total)
        self.progress.setValue(0)
        self.status.setText("스캔 중…")
        self.open_btn.setEnabled(True)
        if not self.simulate.isChecked():
            self.stage.set_locked(True)
            self.spectrum.integration.setEnabled(False)
        else:
            self.sim.start()
        self._set_running(True)
        self.message.emit(f"Mapping 시작: {plan.total:,}점 → {folder}")
        self.runner.start()

    def _on_pause(self, on: bool) -> None:
        if self.runner:
            self.runner.pause(on)
            self.status.setText("일시정지 (현재 점 측정 후 멈춤)" if on else "스캔 중…")

    def stop(self, emergency: bool = False) -> None:
        if self.runner:
            self.runner.stop(emergency)

    def _on_progress(self, done: int, total: int, remaining: float) -> None:
        self.progress.setValue(done)
        if not self.pause_btn.isChecked():
            self.status.setText(f"{done:,} / {total:,}점 · 남은 시간 약 {_fmt_duration(remaining)}")

    def _on_finished(self, status: str, text: str) -> None:
        runner, self.runner = self.runner, None
        if self.sim:
            self.sim.stop()
        self.stage.set_locked(False)
        self.spectrum.integration.setEnabled(True)
        self._set_running(False)
        self.view.refresh()
        folder = None
        if self.data is not None:
            try:
                folder = self.data.save(status, {"message": text})
                self.view.glw.grab().save(str(folder / "heatmap.png"))
            except OSError as e:
                text += f" (저장 실패: {e})"
        label = {"done": "완료", "stopped": "중지", "error": "오류"}[status]
        self.status.setText(f"{label}: {text}")
        self.message.emit(f"Mapping {label}: {text}" + (f" → {folder}" if folder else ""))
        if status == "error":
            QMessageBox.warning(self.view, "Mapping", text)
        runner.deleteLater()

    def _open_folder(self) -> None:
        if self.data is not None and self.data.folder.exists():
            os.startfile(self.data.folder)

    def goto_offset(self, x_um: float, y_um: float, z_um: float) -> None:
        """Move the stage to a map point (the side bar's "이 위치로 이동")."""
        if self.running or self.data is None:
            return
        p = self.data.plan
        targets = {"X": p.target("X", x_um), "Y": p.target("Y", y_um)}
        if p.z_enabled:
            targets["Z"] = p.target("Z", z_um)
        axes = (self.sim.axes if self.data_simulated and self.sim is not None
                else {n: self.stage.axis(n) for n in targets})
        if any(a is None for a in axes.values()):
            QMessageBox.warning(self.view, "Mapping", "스테이지가 연결되어 있지 않습니다.")
            return
        text = ", ".join(f"{n} {v:.4f}" for n, v in targets.items())
        if QMessageBox.question(self.view, "이동", f"스테이지를 이동할까요?\n\n{text}") != QMessageBox.Yes:
            return
        try:
            for n, v in targets.items():
                axes[n].move_to(v)
            self.view.set_marker(x_um, y_um)
            self.message.emit(f"이동: {text}")
        except Exception as e:
            QMessageBox.warning(self.view, "이동", f"이동 실패: {e}")

    def shutdown(self) -> None:
        if self.runner:
            self.runner.stop(emergency=True)
