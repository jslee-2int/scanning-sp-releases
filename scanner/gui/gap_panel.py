"""Gap tab: Fabry-Perot analysis of the fiber facet - air - sample cavity versus stage Z.

GapView (editor tab) shows the spectra of a Z scan as a wavelength x Z image, the intensity of
one band versus Z, the fringe-derived gap versus Z (linear fit -> contact position) and the
selected spectrum with its fringe fit.  GapPanel (side bar) holds the scan / analysis
settings and drives the scan (GapRunner, a Z-only state machine on a QTimer, same timing
rules as MapRunner).  Saved gap folders (one spectrum CSV per Z) can be reopened without
hardware.  The maths lives in scanner/gap.py.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton,
                               QSpinBox, QVBoxLayout, QWidget)

from scanner import gap, mapping
from scanner.gap import GapScan
from scanner.gui import icons, theme
from scanner.gui.mapping_panel import (MOVE_TIMEOUT_S, STUCK_ACCEPT_S, _fmt_duration)

MAX_POINTS = 5000


# -- scan state machine --------------------------------------------------------------
class GapRunner(QObject):
    point = Signal(int)                      # index of the spectrum just recorded
    progress = Signal(int, int, float)       # done, total, remaining seconds
    finished = Signal(str, str)              # "done" | "stopped" | "error", message
    message = Signal(str)

    TICK_MS = 15

    def __init__(self, axis, targets: list[float], per_mm: float, spectra_signal,
                 wavelengths: np.ndarray, settle_ms: int, average: int, integration_ms: float,
                 overshoot_mm: float, return_to: float | None, parent=None):
        super().__init__(parent)
        self.axis, self.targets, self.per_mm = axis, targets, per_mm
        self.spectra_signal = spectra_signal
        self.settle_ms, self.average, self.integration_ms = settle_ms, average, integration_ms
        self.overshoot = overshoot_mm * per_mm
        self.return_to = return_to
        self.scan = GapScan(np.full(len(targets), np.nan), np.asarray(wavelengths, float),
                            np.full((len(targets), len(wavelengths)), np.nan))
        step = abs(targets[1] - targets[0]) if len(targets) > 1 else 1.0
        self.tol = max(0.5e-3 * per_mm, 0.2 * step)
        self.i = 0
        self.state = "idle"
        self.paused = False
        self.leg: float | None = None            # final target while a backlash leg is moving
        self.target = 0.0
        self.t_state = self.t_ready = self.t_start = 0.0
        self.t_stuck: float | None = None
        self.acc: list[np.ndarray] = []
        self.timer = QTimer(self)
        self.timer.setInterval(self.TICK_MS)
        self.timer.timeout.connect(self._tick)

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
        if self.state in ("idle", "finished"):
            return
        self._stop_axis()
        self._finish("stopped", "사용자가 중지했습니다.", go_home=not emergency)

    def _stop_axis(self) -> None:
        try:
            self.axis.stop(False)
        except Exception:
            pass

    def _goto(self, i: int) -> None:
        pos = self.targets[i]
        try:
            last = self.axis.status().position
            self.target = pos
            self.leg = None
            go = pos
            if self.overshoot > 0 and pos < last - 1e-9:
                go, self.leg = pos - self.overshoot, pos   # approach from the + side
            self.axis.move_to(go)
        except Exception as e:
            self._fail(f"이동 명령 실패: {e}")
            return
        self.cmd = go
        self.state = "moving"
        self.t_state = time.monotonic()
        self.t_stuck = None

    def _tick(self) -> None:
        now = time.monotonic()
        if self.state == "moving":
            try:
                st = self.axis.status()
            except Exception as e:
                self._fail(f"스테이지 상태 확인 실패: {e}")
                return
            if st.moving:
                if now - self.t_state > MOVE_TIMEOUT_S:
                    self._stop_axis()
                    self._fail(f"이동이 {MOVE_TIMEOUT_S:.0f}초 안에 끝나지 않았습니다.")
                return
            if abs(st.position - self.cmd) > self.tol:
                self.t_stuck = self.t_stuck or now
                if now - self.t_stuck < STUCK_ACCEPT_S:
                    return
            if self.leg is not None:
                try:
                    self.axis.move_to(self.leg)
                except Exception as e:
                    self._fail(f"이동 명령 실패: {e}")
                    return
                self.cmd, self.leg = self.leg, None
                self.t_state, self.t_stuck = now, None
                return
            self.state = "settling"
            self.t_state = now
        elif self.state == "settling":
            if now - self.t_state >= self.settle_ms / 1000:
                self.state = "acquiring"
                self.acc = []
                self.t_ready = self.t_state = now
        elif self.state == "acquiring":
            if now - self.t_state > 3.0 + 3 * self.average * self.integration_ms / 1000:
                self._fail("스펙트럼을 받지 못했습니다 (분광기 연결을 확인하세요).")

    def _on_spectrum(self, y: np.ndarray, t0: float) -> None:
        if self.state != "acquiring" or t0 < self.t_ready:
            return
        if len(y) != len(self.scan.wavelengths):
            self._fail("스펙트럼 길이가 파장 배열과 다릅니다.")
            return
        self.acc.append(np.asarray(y, dtype=float))
        if len(self.acc) < self.average:
            return
        try:
            z = self.axis.status().position
        except Exception:
            z = self.targets[self.i]
        self.scan.z_mm[self.i] = z / self.per_mm
        self.scan.spectra[self.i] = np.mean(self.acc, axis=0)
        self.point.emit(self.i)
        self.i += 1
        elapsed = time.monotonic() - self.t_start
        self.progress.emit(self.i, len(self.targets),
                           elapsed / self.i * (len(self.targets) - self.i))
        if self.i >= len(self.targets):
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
        if go_home and self.return_to is not None:
            try:
                self.axis.move_to(self.return_to)
                text += " 시작 위치로 복귀합니다."
            except Exception as e:
                text += f" (복귀 실패: {e})"
        self.finished.emit(status, text)


class SimGapRig(QObject):
    """Simulated Z axis + spectrometer: a fiber at Z over a mirror-like sample whose surface
    is at CONTACT_MM; spectra carry the Fabry-Perot fringes of the gap."""
    spectrum_acquired = Signal(np.ndarray, float)
    CONTACT_MM = 5.0
    Z0_MM = 5.6

    def __init__(self, integration_ms: int = 60, parent=None):
        super().__init__(parent)
        self.axis = mapping.SimAxis("Z", self.Z0_MM)
        self.wavelengths = np.linspace(801.0, 1078.0, 1024)
        self.integration_ms = integration_ms
        self.rng = np.random.default_rng(3)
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
        wl = self.wavelengths
        d_um = max((self.axis.true_position() - self.CONTACT_MM) * 1000.0, 1.0)
        env = 4000 * np.exp(-((wl - 880) / 70) ** 2)
        y = env * (gap.fp_reflectance(wl, d_um, 0.6) - 0.05) + self.rng.normal(0, 8, wl.size)
        self.spectrum_acquired.emit(y, t0)


# -- plots ------------------------------------------------------------------------------
def _plot(title: str | None, bottom: str, left: str, widget_style: dict) -> pg.PlotItem:
    p = pg.PlotItem()
    p.hideButtons()
    p.setLabel("bottom", bottom, **widget_style)
    p.setLabel("left", left, **widget_style)
    for name in ("bottom", "left"):
        ax = p.getAxis(name)
        ax.setPen(pg.mkPen(theme.BORDER_STRONG))
        ax.setTextPen(pg.mkPen(theme.MUTED))
    p.getAxis("left").setWidth(64)
    p.showGrid(x=True, y=True, alpha=0.25)
    if title:
        p.setTitle(title, color=theme.MUTED, size="9pt")
    return p


class GapView(QWidget):
    """The four plots plus the fit summary."""
    z_picked = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.scan: GapScan | None = None
        self.results: list[gap.FringeResult] = []
        self.sel: int | None = None
        self.line: gap.GapLine | None = None
        style = {"color": theme.MUTED, "font-size": "9pt"}

        self.glw = pg.GraphicsLayoutWidget()
        self.glw.setBackground(theme.CARD)
        self.p_map = _plot("Spectra vs Z", "Z (mm)", "Wavelength (nm)", style)
        self.p_sig = _plot("Band intensity vs Z", "Z (mm)", "Counts", style)
        self.p_gap = _plot("Fringe gap vs Z", "Z (mm)", "Gap (µm)", style)
        self.p_spec = _plot("Spectrum at selected Z", "Wavelength (nm)", "Counts", style)
        self.glw.addItem(self.p_map, 0, 0)
        self.glw.addItem(self.p_spec, 0, 1)
        self.glw.addItem(self.p_sig, 1, 0)
        self.glw.addItem(self.p_gap, 1, 1)

        self.image = pg.ImageItem(axisOrder="row-major")
        self.image.setLookupTable(pg.colormap.get("viridis").getLookupTable(0.0, 1.0, 256))
        self.p_map.addItem(self.image)
        self.band_region = pg.LinearRegionItem(
            orientation="horizontal", movable=False,
            brush=pg.mkBrush(QColor(248, 81, 73, 40)), pen=pg.mkPen(QColor(248, 81, 73, 120)))
        self.p_map.addItem(self.band_region, ignoreBounds=True)
        self.sig_curve = self.p_sig.plot(pen=pg.mkPen(theme.PRIMARY, width=1.5),
                                         symbol="o", symbolSize=5,
                                         symbolBrush=theme.PRIMARY, symbolPen=None)
        self.gap_pts = self.p_gap.plot(pen=None, symbol="o", symbolSize=7,
                                       symbolBrush=theme.SUCCESS, symbolPen=None)
        self.gap_fit = self.p_gap.plot(pen=pg.mkPen(theme.WARNING, width=1.5,
                                                    style=Qt.DashLine))
        self.spec_curve = self.p_spec.plot(pen=pg.mkPen(theme.PRIMARY, width=1))
        self.spec_fit = self.p_spec.plot(pen=pg.mkPen(theme.WARNING, width=1.5))
        self.markers = [pg.InfiniteLine(angle=90, movable=False,
                                        pen=pg.mkPen(theme.DANGER, width=1))
                        for _ in range(3)]
        for plot, m in zip((self.p_map, self.p_sig, self.p_gap), self.markers):
            plot.addItem(m, ignoreBounds=True)
            m.setVisible(False)
        for plot in (self.p_map, self.p_sig, self.p_gap):
            plot.scene().sigMouseClicked.connect(self._on_click)

        self.summary = theme.muted(QLabel("스캔을 실행하거나 저장된 gap 폴더를 여세요."))
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay = theme.spaced(QVBoxLayout(self))
        lay.addWidget(self.glw, 1)
        lay.addWidget(self.summary)

    # -- data -------------------------------------------------------------------------
    def clear(self) -> None:
        self.scan, self.results, self.line, self.sel = None, [], None, None
        for c in (self.sig_curve, self.gap_pts, self.gap_fit, self.spec_curve, self.spec_fit):
            c.setData([], [])
        self.image.clear()
        for m in self.markers:
            m.setVisible(False)

    def set_scan(self, scan: GapScan, results: list[gap.FringeResult], band: tuple[float, float],
                 summary: str, line: gap.GapLine | None) -> None:
        self.scan, self.results, self.line = scan, results, line
        ok = np.isfinite(scan.z_mm)
        z = scan.z_mm[ok]
        if z.size == 0:
            return
        wl = scan.wavelengths
        data = np.nan_to_num(scan.spectra[ok].T)            # [pixel, z]
        order = np.argsort(wl)
        data = data[order]
        wl_sorted = wl[order]
        dz = (np.ptp(z) / (len(z) - 1)) if len(z) > 1 else 1.0
        self.image.setImage(data, autoLevels=False,
                            levels=(float(np.percentile(data, 1)), float(np.percentile(data, 99.5))))
        self.image.setRect(z[0] - dz / 2, wl_sorted[0], np.ptp(z) + dz, np.ptp(wl_sorted))
        self.band_region.setRegion((band[0] - band[1], band[0] + band[1]))
        sig = scan.band_signal(band[0], band[1])[ok]
        self.sig_curve.setData(z, sig)
        gz = [zz for zz, r in zip(z, np.asarray(results, dtype=object)[ok]) if r.ok]
        gg = [r.gap_um for r in np.asarray(results, dtype=object)[ok] if r.ok]
        self.gap_pts.setData(gz, gg)
        if line and len(gz) >= 2:
            zz = np.array([min(gz), max(gz)])
            self.gap_fit.setData(zz, line.slope_um_per_mm * (zz - line.contact_z_mm))
        else:
            self.gap_fit.setData([], [])
        self.summary.setText(summary)
        if self.sel is None or self.sel >= scan.n or not ok[self.sel]:
            self.sel = int(np.nonzero(ok)[0][-1])
        self.select(self.sel)

    def select(self, i: int) -> None:
        if self.scan is None or not (0 <= i < self.scan.n) or not np.isfinite(self.scan.z_mm[i]):
            return
        self.sel = i
        z = float(self.scan.z_mm[i])
        for m in self.markers:
            m.setValue(z)
            m.setVisible(True)
        y = self.scan.spectra[i]
        self.spec_curve.setData(self.scan.wavelengths, y)
        r = self.results[i] if i < len(self.results) else None
        if r is not None and r.fit is not None:
            self.spec_fit.setData(self.scan.wavelengths, r.fit)
            title = f"Z {z:.4f} mm — gap {r.gap_um:.1f} µm (SNR {r.snr:.0f})"
        else:
            self.spec_fit.setData([], [])
            title = f"Z {z:.4f} mm — " + (r.reason if r is not None else "")
        self.p_spec.setTitle(title, color=theme.MUTED, size="9pt")
        self.z_picked.emit(z)

    def _on_click(self, ev) -> None:
        if self.scan is None or ev.button() != Qt.LeftButton:
            return
        for plot in (self.p_map, self.p_sig, self.p_gap):
            if plot.sceneBoundingRect().contains(ev.scenePos()):
                x = plot.vb.mapSceneToView(ev.scenePos()).x()
                zs = np.where(np.isfinite(self.scan.z_mm), self.scan.z_mm, np.inf)
                self.select(int(np.argmin(np.abs(zs - x))))
                return


# -- side bar -----------------------------------------------------------------------------
class GapPanel(QObject):
    message = Signal(str)
    running_changed = Signal(bool)

    SETTINGS = (  # name, default
        ("z_start", 0.0), ("z_stop", 0.5), ("step", 50.0), ("settle", 200), ("average", 1),
        ("overshoot", 10.0), ("band", 840.0), ("band_half", 10.0), ("min_gap", 20.0),
        ("snr", 8.0), ("r_sample", 30.0), ("return", True), ("simulate", False))

    def __init__(self, stage_panel, spectrum_panel, view: GapView, capture_dir: Path,
                 parent=None):
        super().__init__(parent)
        self.stage, self.spectrum, self.view = stage_panel, spectrum_panel, view
        self.capture_dir = capture_dir
        self.runner: GapRunner | None = None
        self.sim: SimGapRig | None = None
        self.scan: GapScan | None = None
        self.folder: Path | None = None
        self.settings = QSettings("scaning_sp", "Gap")
        self._analysis_timer = QTimer(self, singleShot=True, interval=250)
        self._analysis_timer.timeout.connect(self.refresh)

        def dspin(lo, hi, dec, suffix, step=1.0):
            s = QDoubleSpinBox()
            s.setRange(lo, hi)
            s.setDecimals(dec)
            s.setSingleStep(step)
            s.setSuffix(suffix)
            s.setKeyboardTracking(False)
            s.setMinimumWidth(90)
            return s

        self.z_start = dspin(-100, 100, 4, " mm", 0.1)
        self.z_stop = dspin(-100, 100, 4, " mm", 0.1)
        self.use_start = QPushButton("현재 위치")
        self.use_stop = QPushButton("현재 위치")
        self.step = dspin(0.01, 5000, 2, " µm", 10)
        self.summary = theme.muted(QLabel(""))
        self.summary.setWordWrap(True)
        self.settle = QSpinBox()
        self.settle.setRange(0, 10000)
        self.settle.setSuffix(" ms")
        self.settle.setSingleStep(50)
        self.average = QSpinBox()
        self.average.setRange(1, 200)
        self.average.setSuffix(" 회")
        self.overshoot = dspin(0, 200, 1, " µm", 1)
        self.return_home = QCheckBox("끝나면 시작 위치로 복귀")
        self.simulate = QCheckBox("시뮬레이션 (장비 없이 시험)")
        self.band = dspin(200, 2000, 1, " nm", 1)
        self.band_half = dspin(0, 200, 1, " nm", 1)
        self.min_gap = dspin(1, 5000, 1, " µm", 5)
        self.snr = dspin(1, 100, 1, "", 1)
        self.r_sample = dspin(0.1, 100, 1, " %", 5)
        self.laser_label = theme.muted(QLabel(
            f"레이저 {gap.LASER_NM:g} nm · 광섬유 n = {gap.N_FIBER:g}\n"
            f"Z 주기 λ/2 = {gap.z_period_nm() :.1f} nm"))
        self.laser_label.setWordWrap(True)
        self.info = theme.muted(QLabel(""))
        self.info.setWordWrap(True)

        self.start_btn = icons.set_icon(QPushButton("스캔 시작"), "play", "#ffffff")
        self.start_btn.setDefault(True)
        self.pause_btn = icons.set_icon(QPushButton("일시정지"), "pause")
        self.pause_btn.setCheckable(True)
        self.stop_btn = theme.danger(icons.set_icon(QPushButton("중지"), "stop", theme.DANGER))
        self.progress = QProgressBar()
        self.status = theme.muted(QLabel("대기 중"))
        self.status.setWordWrap(True)
        self.open_btn = icons.set_icon(QPushButton("gap 폴더 열기…"), "folder")
        self.reveal_btn = icons.set_icon(QPushButton("결과 폴더 보기"), "folder")
        self.reveal_btn.setEnabled(False)

        self._load_settings()
        self.edit_widgets = [self.z_start, self.z_stop, self.use_start, self.use_stop, self.step,
                             self.settle, self.average, self.overshoot, self.return_home,
                             self.simulate]
        self.analysis_widgets = [self.band, self.band_half, self.min_gap, self.snr,
                                 self.r_sample]
        for w in self.edit_widgets + self.analysis_widgets:
            if isinstance(w, QPushButton):
                continue
            sig = w.toggled if isinstance(w, QCheckBox) else w.valueChanged
            sig.connect(self._on_edit)
        for w in self.analysis_widgets:
            w.valueChanged.connect(lambda *_: self._analysis_timer.start())
        self.use_start.clicked.connect(lambda: self._use_current(self.z_start))
        self.use_stop.clicked.connect(lambda: self._use_current(self.z_stop))
        self.start_btn.clicked.connect(self.start)
        self.pause_btn.toggled.connect(self._on_pause)
        self.stop_btn.clicked.connect(lambda: self.stop())
        self.open_btn.clicked.connect(self.choose_folder)
        self.reveal_btn.clicked.connect(self._reveal)
        self._set_running(False)
        self._on_edit()

        def row(spin, btn):
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(6)
            h.addWidget(spin, 1)
            h.addWidget(btn)
            return w

        self.sections = [
            ("Z scan", self._form([("시작 Z", row(self.z_start, self.use_start)),
                                   ("끝 Z", row(self.z_stop, self.use_stop)),
                                   ("스텝", self.step), (None, self.summary)])),
            ("Fabry-Perot", self._form([(None, self.laser_label), ("신호 파장", self.band),
                                        ("구간 ±", self.band_half), ("최소 gap", self.min_gap),
                                        ("fringe SNR ≥", self.snr),
                                        ("샘플 반사율", self.r_sample), (None, self.info)])),
            ("Run", self._run_box()),
            ("Open", self._form([(None, self.open_btn)])),
        ]

    @staticmethod
    def _form(rows) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(0, 0, 0, 0)
        for label, field in rows:
            form.addRow(field) if label is None else form.addRow(label, field)
        theme.style_form(form)
        return w

    def _run_box(self) -> QWidget:
        w = self._form([("안정화 대기", self.settle), ("평균", self.average),
                        ("오버슈트", self.overshoot), (None, self.return_home),
                        (None, self.simulate)])
        lay = w.layout()
        lay.addRow(self.start_btn)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        for b in (self.pause_btn, self.stop_btn):
            buttons.addWidget(b)
        lay.addRow(buttons)
        lay.addRow(self.progress)
        lay.addRow(self.status)
        lay.addRow(self.reveal_btn)
        return w

    # -- settings ---------------------------------------------------------------------
    def _widgets(self) -> dict:
        return {"z_start": self.z_start, "z_stop": self.z_stop, "step": self.step,
                "settle": self.settle, "average": self.average, "overshoot": self.overshoot,
                "band": self.band, "band_half": self.band_half, "min_gap": self.min_gap,
                "snr": self.snr, "r_sample": self.r_sample, "return": self.return_home,
                "simulate": self.simulate}

    def _load_settings(self) -> None:
        for name, default in self.SETTINGS:
            widget, value = self._widgets()[name], self.settings.value(name, default)
            if isinstance(widget, QCheckBox):
                widget.setChecked(str(value).lower() in ("true", "1"))
            elif isinstance(widget, QSpinBox):
                widget.setValue(int(float(value)))
            else:
                widget.setValue(float(value))

    def _save_settings(self) -> None:
        for name, w in self._widgets().items():
            self.settings.setValue(name, w.isChecked() if isinstance(w, QCheckBox) else w.value())

    def _targets(self) -> list[float]:
        """Z positions in mm, start -> stop, at least the end point included."""
        a, b, step = self.z_start.value(), self.z_stop.value(), self.step.value() / 1000.0
        n = int(np.floor(abs(b - a) / step + 1e-9)) + 1
        direction = 1.0 if b >= a else -1.0
        pts = [a + direction * step * i for i in range(n)]
        if abs(pts[-1] - b) > 1e-9:
            pts.append(b)
        return pts

    def _on_edit(self, *_) -> None:
        pts = self._targets()
        integ = self._integration_ms()
        est = len(pts) * (0.15 + self.settle.value() / 1000
                          + (self.average.value() + 0.5) * integ / 1000)
        text = f"{len(pts):,}점 · 약 {_fmt_duration(est)} (노출 {integ:g} ms 기준)"
        step_nm = self.step.value() * 1000
        if step_nm > gap.z_period_nm() / 4:
            text += (f"\n스텝 {self.step.value():g} µm > λ/8 — Z 방향 fringe는 분해되지 않고, "
                     "스펙트럼의 fringe 간격으로 gap을 구합니다.")
        if len(pts) > MAX_POINTS:
            text += f"\n점이 너무 많습니다 (최대 {MAX_POINTS:,})."
        self.summary.setText(text)
        self.info.setText(self._model_info())
        self._save_settings()

    def _model_info(self) -> str:
        r = self.r_sample.value() / 100
        return (f"예상 fringe 가시도 V ≈ {gap.fringe_visibility(r):.2f}\n"
                f"gap 100 µm → 스펙트럼 주기 {gap.spectral_period_nm(self.band.value(), 100):.2f} nm "
                f"(분광기 약 0.28 nm/px, 측정 한계 gap ≈ 0.75 mm)")

    def _integration_ms(self) -> float:
        return 60.0 if self.simulate.isChecked() else float(self.spectrum.integration.value())

    def _use_current(self, spin: QDoubleSpinBox) -> None:
        ax = self.stage.axis("Z")
        if ax is None:
            QMessageBox.warning(self.view, "Gap", "스테이지 Z축이 연결되어 있지 않습니다.")
            return
        spin.setValue(ax.status().position / (1000.0 if ax.unit_name == "µm" else 1.0))

    # -- run ----------------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self.runner is not None

    def _set_running(self, on: bool) -> None:
        for w in self.edit_widgets:
            w.setEnabled(not on)
        self.start_btn.setEnabled(not on)
        self.open_btn.setEnabled(not on)
        self.pause_btn.setEnabled(on)
        self.stop_btn.setEnabled(on)
        if not on:
            self.pause_btn.setChecked(False)
        self.running_changed.emit(on)

    def _rig(self):
        """(axis, per_mm, spectra signal, wavelengths, integration ms) or raises."""
        if self.simulate.isChecked():
            if self.sim is None:
                self.sim = SimGapRig(parent=self)
            return self.sim.axis, 1.0, self.sim.spectrum_acquired, self.sim.wavelengths, \
                float(self.sim.integration_ms)
        if self.stage.busy():
            raise RuntimeError("스테이지가 Home 또는 저장 위치로 이동 중입니다. 끝난 뒤 시작하세요.")
        ax = self.stage.axis("Z")
        if ax is None:
            raise RuntimeError("스테이지 Z축이 연결되어 있지 않습니다.")
        if ax.unit_name not in ("mm", "µm"):
            raise RuntimeError(f"스테이지 단위({ax.unit_name})를 지원하지 않습니다.")
        from scanner.devices.thorlabs_xa import StatusBit
        if not ax.status().has(StatusBit.ENABLED):
            raise RuntimeError("Z축이 Enable 상태가 아닙니다.")
        spec = self.spectrum
        if not spec.spec.is_open or spec.thread is None:
            raise RuntimeError("분광기가 연결되어 있지 않습니다.")
        return (ax, 1000.0 if ax.unit_name == "µm" else 1.0, spec.spectrum_acquired,
                spec.spec.wavelengths, float(spec.integration.value()))

    def start(self) -> None:
        if self.running:
            return
        targets = self._targets()
        if len(targets) < 2 or len(targets) > MAX_POINTS:
            QMessageBox.warning(self.view, "Gap", f"점 수가 2~{MAX_POINTS:,}개여야 합니다.")
            return
        try:
            axis, per_mm, signal, wavelengths, integ = self._rig()
            start_pos = axis.status().position
        except Exception as e:
            QMessageBox.warning(self.view, "Gap", f"스캔을 시작할 수 없습니다.\n\n{e}")
            return
        pts = [t * per_mm for t in targets]
        overshoot_mm = self.overshoot.value() / 1000.0
        lo, hi = min(pts) - overshoot_mm * per_mm, max(pts)
        if not self.simulate.isChecked():
            from scanner.devices.thorlabs_xa import StatusBit
            if axis.status().has(StatusBit.HOMED):
                rng = axis.travel_range()
                if rng and (lo < rng[0] or hi > rng[1]):
                    QMessageBox.warning(
                        self.view, "Gap",
                        f"Z 범위 {lo:.4f} ~ {hi:.4f}가 이동 범위 {rng[0]:g} ~ {rng[1]:g}를 벗어납니다.")
                    return
        lines = [f"Z: {targets[0]:.4f} → {targets[-1]:.4f} mm, 스텝 {self.step.value():g} µm "
                 f"({len(targets):,}점)",
                 f"노출 {integ:g} ms × {self.average.value()}회 평균",
                 "", "Z축이 시작 위치로 먼저 이동합니다. 광섬유와 샘플이 충돌하지 않는지 "
                     "확인하세요. 시작할까요?"]
        if self.simulate.isChecked():
            lines.insert(0, "[시뮬레이션]")
        elif not axis.status().has(StatusBit.HOMED):
            lines[:0] = ["⚠ Z축이 Home되지 않았습니다. 이동 범위 검사를 신뢰할 수 없습니다.", ""]
        if QMessageBox.question(self.view, "Gap 스캔 시작", "\n".join(lines)) != QMessageBox.Yes:
            return
        self.runner = GapRunner(
            axis, pts, per_mm, signal, wavelengths, self.settle.value(), self.average.value(),
            integ, overshoot_mm, start_pos if self.return_home.isChecked() else None, parent=self)
        self.scan = self.runner.scan
        self.view.clear()
        self.runner.point.connect(self._on_point)
        self.runner.progress.connect(self._on_progress)
        self.runner.finished.connect(self._on_finished)
        self.runner.message.connect(self.message)
        self.progress.setRange(0, len(pts))
        self.progress.setValue(0)
        self.status.setText("스캔 중…")
        self.reveal_btn.setEnabled(False)
        self.folder = None
        if not self.simulate.isChecked():
            self.stage.set_locked(True)
            self.spectrum.integration.setEnabled(False)
        else:
            self.sim.start()
        self._set_running(True)
        self.message.emit(f"Gap 스캔 시작: {len(pts):,}점")
        self.runner.start()

    def _on_pause(self, on: bool) -> None:
        if self.runner:
            self.runner.pause(on)
            self.status.setText("일시정지 (현재 점 측정 후 멈춤)" if on else "스캔 중…")

    def stop(self, emergency: bool = False) -> None:
        if self.runner:
            self.runner.stop(emergency)

    def _on_point(self, i: int) -> None:
        self._analysis_timer.start()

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
        done = np.isfinite(runner.scan.z_mm)
        if done.any():
            self.scan = GapScan(runner.scan.z_mm[done], runner.scan.wavelengths,
                                runner.scan.spectra[done],
                                {"status": status, "message": text,
                                 "step_um": self.step.value(), "average": self.average.value(),
                                 "laser_nm": gap.LASER_NM})
            folder = self.capture_dir / f"{time.strftime('%Y%m%d_%H%M%S')}_gap"
            try:
                self.scan.save(folder, runner.integration_ms)
                self.folder = folder
                self.reveal_btn.setEnabled(True)
                text += f" → {folder}"
            except OSError as e:
                text += f" (저장 실패: {e})"
            self.refresh()
            try:
                self.view.glw.grab().save(str(folder / "gap.png"))
            except Exception:
                pass
        label = {"done": "완료", "stopped": "중지", "error": "오류"}[status]
        self.status.setText(f"{label}: {text}")
        self.message.emit(f"Gap {label}: {text}")
        if status == "error":
            QMessageBox.warning(self.view, "Gap", text)
        runner.deleteLater()

    # -- analysis ---------------------------------------------------------------------------
    def refresh(self) -> None:
        """(Re)analyse the current scan with the analysis settings and redraw."""
        scan = self.runner.scan if self.runner else self.scan
        if scan is None:
            return
        ok = np.isfinite(scan.z_mm)
        if not ok.any():
            return
        results = []
        for i in range(scan.n):
            if not ok[i]:
                results.append(gap.FringeResult(None, reason="미측정"))
                continue
            results.append(gap.analyze_fringes(scan.wavelengths, scan.spectra[i],
                                               min_gap_um=self.min_gap.value(),
                                               snr_min=self.snr.value()))
        gz = [z for z, r in zip(scan.z_mm, results) if r.ok]
        gg = [r.gap_um for r in results if r.ok]
        line = gap.fit_gap_vs_z(gz, gg) if len(gz) >= 3 else None
        n_ok = len(gz)
        text = [f"{int(ok.sum())}점 중 fringe 검출 {n_ok}점 (SNR ≥ {self.snr.value():g}, "
                f"gap ≥ {self.min_gap.value():g} µm)"]
        if line is not None:
            text.append(f"gap ≈ {line.slope_um_per_mm:.0f} µm/mm × (Z − {line.contact_z_mm:.4f} mm), "
                        f"잔차 rms {line.rms_um:.1f} µm "
                        f"({'기울기가 ±1000 µm/mm에서 벗어남 — 오검출 가능' if abs(abs(line.slope_um_per_mm) - 1000) > 150 else '기울기 정상'})")
        elif n_ok:
            text.append(f"검출된 gap {gg[0]:.1f} µm (선형 피팅에는 3점 이상 필요)")
        else:
            text.append("fringe가 검출되지 않았습니다. 이 분광기는 약 0.75 mm보다 큰 gap의 "
                        "fringe(주기 < 0.56 nm)를 분해하지 못하므로, 광섬유를 샘플에 가까이 "
                        "(gap < 0.7 mm) 하고 스캔하세요.")
        zf = gap.z_fringe(scan.z_mm[ok], scan.band_signal(self.band.value(), self.band_half.value())[ok])
        if zf is not None:
            text.append(f"Z 방향 강도 주기 {zf[0]:.1f} nm (이론 λ/2 = {gap.z_period_nm():.1f} nm)")
        self.view.set_scan(scan, results, (self.band.value(), self.band_half.value()),
                           "\n".join(text), line)

    def choose_folder(self) -> None:
        start = self.capture_dir / "gap"
        path = QFileDialog.getExistingDirectory(
            self.view, "gap 폴더 열기", str(start if start.exists() else self.capture_dir))
        if path:
            self.load_folder(Path(path))

    def load_folder(self, folder: Path) -> bool:
        try:
            scan = gap.load_folder(folder)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self.view, "Gap", f"폴더를 열 수 없습니다.\n\n{e}")
            return False
        self.scan, self.folder = scan, Path(folder)
        self.reveal_btn.setEnabled(True)
        self.status.setText(f"불러옴: {folder} ({scan.n}점, Z {scan.z_mm[0]:g}~{scan.z_mm[-1]:g} mm)")
        self.refresh()
        return True

    def _reveal(self) -> None:
        if self.folder is not None and self.folder.exists():
            os.startfile(self.folder)

    def shutdown(self) -> None:
        if self.runner:
            self.runner.stop(emergency=True)
