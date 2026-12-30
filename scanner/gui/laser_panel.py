"""Laser tab: Thorlabs CLD1015 laser diode driver + TEC controller.

LaserView (editor tab) shows the live readouts, the protection status and a strip chart of LD
current and temperature.  LaserPanel (side bar) holds the connection, the LD / TEC setpoints
and the output switches, and polls the instrument once a second.

Safety: connecting only reads.  Setpoints are applied with an explicit button, the LD output
needs a confirmation to be switched on, the current setpoint cannot exceed the instrument's own
limit, and the LD output is switched off when the instrument is closed (disconnect / exit).
"""
from __future__ import annotations

import collections
import time

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGridLayout,
                               QHBoxLayout, QLabel, QMessageBox, QPushButton, QSizePolicy,
                               QVBoxLayout, QWidget)

from scanner.devices import cld1015
from scanner.devices.cld1015 import LaserError, LaserState
from scanner.gui import icons, theme

POLL_MS = 1000
WINDOW_S = 1800        # the strip chart always shows a fixed 30 min window
RAMP_S = 3.0           # LD on: 0 -> setpoint, LD off: present level -> 0, in this time
RAMP_TICK_MS = 100
MAX_FAILS = 3          # consecutive poll failures before the panel disconnects


def soft(text: str) -> str:
    """Allow line breaks after , / ( in text with no spaces (a serial / IDN string would
    otherwise run past the side bar's edge instead of wrapping)."""
    for ch in ",/(":
        text = text.replace(ch, ch + "\u200b")
    return text


class WrapLabel(QLabel):
    """Word-wrapped label that always gets the height its text needs at its current width.

    A plain wrapped QLabel inside the side bar sections is laid out with the height of one line
    when its text is set before the window is shown (the section does not redo its
    height-for-width pass), so the lines overlap and are cut off. This one sets its minimum height
    from heightForWidth() whenever its width or text changes."""

    def __init__(self, text: str = ""):
        super().__init__(text)
        self.setWordWrap(True)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)

    def _fit(self) -> None:
        w = self.width()
        if w <= 1:
            return
        h = self.heightForWidth(w)
        if h != self.minimumHeight():
            self.setMinimumHeight(h)
            self.updateGeometry()

    def setText(self, text: str) -> None:
        super().setText(text)
        self._fit()

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._fit()

    def showEvent(self, e) -> None:
        super().showEvent(e)
        QTimer.singleShot(0, self._fit)


class _Readout(QWidget):
    def __init__(self, title: str, unit: str):
        super().__init__()
        self.unit = unit
        self.value = QLabel("—")
        self.value.setStyleSheet(f"font-size: 22pt; color: {theme.BRIGHT};")
        self.value.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        cap = theme.muted(QLabel(title))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 4, 8, 4)
        lay.setSpacing(0)
        lay.addWidget(cap)
        lay.addWidget(self.value)

    def set(self, v: float | None, fmt: str) -> None:
        self.value.setText("—" if v is None or not np.isfinite(v) else f"{fmt % v} {self.unit}")


class LaserView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        style = {"color": theme.MUTED, "font-size": "9pt"}
        self.out_ld = QLabel("LD OFF")
        self.out_tec = QLabel("TEC OFF")
        for lab in (self.out_ld, self.out_tec):
            lab.setAlignment(Qt.AlignCenter)
            lab.setMinimumWidth(90)
        self.r_cur = _Readout("LD 전류", "mA")
        self.r_volt = _Readout("LD 전압", "V")
        self.r_temp = _Readout("온도", "°C")
        self.r_tec = _Readout("TEC 전류", "A")
        top = QHBoxLayout()
        top.setSpacing(12)
        top.addWidget(self.out_ld)
        top.addWidget(self.out_tec)
        for r in (self.r_cur, self.r_volt, self.r_temp, self.r_tec):
            top.addWidget(r)
        top.addStretch(1)
        self.status = QLabel("연결 안 됨")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)

        self.glw = pg.GraphicsLayoutWidget()
        self.glw.setBackground(theme.CARD)
        self.p_cur = self.glw.addPlot(row=0, col=0)
        self.p_temp = self.glw.addPlot(row=1, col=0)
        for plot, label, unit in ((self.p_cur, "LD current", "mA"), (self.p_temp, "Temperature", "°C")):
            plot.hideButtons()
            plot.setLabel("left", label, units=None, **style)
            plot.setLabel("bottom", "경과 시간 (분)", **style)
            plot.showGrid(x=True, y=True, alpha=0.25)
            plot.getAxis("left").setWidth(64)
            plot.getAxis("left").enableAutoSIPrefix(False)   # no "(x0.001)" scale on mA / °C
            for name in ("bottom", "left"):
                plot.getAxis(name).setPen(pg.mkPen(theme.BORDER_STRONG))
                plot.getAxis(name).setTextPen(pg.mkPen(theme.MUTED))
        self.p_cur.setLabel("left", "LD current (mA)", **style)
        self.p_temp.setLabel("left", "Temperature (°C)", **style)
        self.c_cur = self.p_cur.plot(pen=pg.mkPen(theme.PRIMARY, width=1.5))
        self.c_temp = self.p_temp.plot(pen=pg.mkPen(theme.WARNING, width=1.5))
        self.set_cur = pg.InfiniteLine(angle=0, pen=pg.mkPen(theme.MUTED, style=Qt.DashLine))
        self.set_temp = pg.InfiniteLine(angle=0, pen=pg.mkPen(theme.MUTED, style=Qt.DashLine))
        self.p_cur.addItem(self.set_cur, ignoreBounds=True)
        self.p_temp.addItem(self.set_temp, ignoreBounds=True)
        self.t0 = time.monotonic()
        self.hist = collections.deque()      # (t seconds, current mA, temperature °C)
        self.cur_max = 410.0
        for plot in (self.p_cur, self.p_temp):
            plot.setMouseEnabled(x=False, y=False)   # fixed ranges
            plot.setXRange(0, WINDOW_S / 60, padding=0)
        self.set_current_range(self.cur_max)
        self.p_temp.enableAutoRange(axis="y")

        lay = theme.spaced(QVBoxLayout(self))
        lay.addLayout(top)
        lay.addWidget(self.status)
        lay.addWidget(self.glw, 1)
        self._badge(self.out_ld, False)
        self._badge(self.out_tec, False)

    @staticmethod
    def _badge(label: QLabel, on: bool, danger: bool = False) -> None:
        color = theme.DANGER if (on and danger) else theme.SUCCESS if on else theme.SECONDARY
        label.setStyleSheet(f"background:{color}; color:{theme.BRIGHT}; border-radius:4px; "
                            "padding:6px 10px; font-weight:600;")

    def set_current_range(self, limit_ma: float) -> None:
        """Current plot: 0 .. the instrument's current limit."""
        self.cur_max = limit_ma
        self.p_cur.setYRange(0, limit_ma, padding=0.03)

    def clear(self) -> None:
        self.hist.clear()
        for plot in (self.p_cur, self.p_temp):
            plot.setXRange(0, WINDOW_S / 60, padding=0)
        self.c_cur.setData([], [])
        self.c_temp.setData([], [])
        for r in (self.r_cur, self.r_volt, self.r_temp, self.r_tec):
            r.set(None, "")
        self.out_ld.setText("LD OFF")
        self.out_tec.setText("TEC OFF")
        self._badge(self.out_ld, False)
        self._badge(self.out_tec, False)
        self.t0 = time.monotonic()

    def update_state(self, s: LaserState, ld_setpoint: float, temp_setpoint: float) -> None:
        now = time.monotonic() - self.t0
        self.hist.append((now, s.ld_current * 1000, s.temperature))
        while self.hist and now - self.hist[0][0] > WINDOW_S:
            self.hist.popleft()
        t, i, temp = (np.array(x) for x in zip(*self.hist))
        self.c_cur.setData(t / 60, i)
        self.c_temp.setData(t / 60, temp)
        lo = max(0.0, now - WINDOW_S)       # fixed 30 min span; slides once it is full
        for plot in (self.p_cur, self.p_temp):
            plot.setXRange(lo / 60, (lo + WINDOW_S) / 60, padding=0)
        self.set_cur.setValue(ld_setpoint * 1000)
        self.set_temp.setValue(temp_setpoint)
        self.r_cur.set(s.ld_current * 1000, "%.2f")
        self.r_volt.set(s.ld_voltage, "%.3f")
        self.r_temp.set(s.temperature, "%.2f")
        self.r_tec.set(s.tec_current, "%.3f")
        self.out_ld.setText("LD ON" if s.ld_on else "LD OFF")
        self.out_tec.setText("TEC ON" if s.tec_on else "TEC OFF")
        self._badge(self.out_ld, s.ld_on, danger=True)
        self._badge(self.out_tec, s.tec_on)
        warn = s.warnings
        self.status.setText("정상" if not warn else "⚠ " + " · ".join(warn))
        self.status.setStyleSheet(f"color: {theme.MUTED if not warn else theme.WARNING};")


class LaserPanel(QObject):
    message = Signal(str)
    connection_changed = Signal(bool)

    def __init__(self, view: LaserView, parent=None):
        super().__init__(parent)
        self.view = view
        self.dev: cld1015.Cld1015 | cld1015.SimCld1015 | None = None
        self.settings = QSettings("scaning_sp", "Laser")
        self.fails = 0
        self.state = LaserState()
        self.applied_current = 0.0   # A / °C as last read from or sent to the instrument
        self.applied_temp = 25.0
        self.timer = QTimer(self)
        self.timer.setInterval(POLL_MS)
        self.timer.timeout.connect(self._poll)

        def dspin(lo, hi, dec, suffix, step):
            s = QDoubleSpinBox()
            s.setRange(lo, hi)
            s.setDecimals(dec)
            s.setSingleStep(step)
            s.setSuffix(suffix)
            s.setKeyboardTracking(False)
            s.setMinimumWidth(80)
            return s

        self.res_combo = QComboBox()
        self.res_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.res_combo.setMinimumContentsLength(12)
        self.refresh_btn = icons.set_icon(QPushButton("검색"), "refresh")
        self.connect_btn = icons.set_icon(QPushButton("Connect"), "plug")
        self.simulate = QCheckBox("시뮬레이션 (장비 없이 시험)")
        self.info = theme.muted(WrapLabel("연결 안 됨"))

        self.i_set = dspin(0, 1515, 2, " mA", 1)
        self.i_apply = QPushButton("전류 적용")
        self.i_limit = theme.muted(WrapLabel("장비 전류 한계: —"))
        self.ld_btn = QPushButton("LD 출력 켜기")
        self.ld_btn.setCheckable(False)
        self.ld_btn.setToolTip(f"켜기: 전류를 0 → 설정값으로 {RAMP_S:g}초 동안 서서히 올립니다.\n"
                               f"끄기: 현재 전류 → 0으로 {RAMP_S:g}초 동안 서서히 내린 뒤 출력을 끕니다.")
        self.off_now_btn = theme.danger(QPushButton("즉시 OFF (램프 없음)"))
        self.off_now_btn.setToolTip("비상용: 전류를 내리지 않고 바로 LD 출력을 끕니다.")
        self.ramp: dict | None = None            # running ramp, see _start_ramp
        self.ramp_timer = QTimer(self)
        self.ramp_timer.setInterval(RAMP_TICK_MS)
        self.ramp_timer.timeout.connect(self._ramp_tick)

        self.t_set = dspin(10, 50, 2, " °C", 0.5)
        self.t_apply = QPushButton("온도 적용")
        self.tec_btn = QPushButton("TEC 출력 켜기")

        self.connect_btn.clicked.connect(self.toggle_connection)
        self.refresh_btn.clicked.connect(self.scan)
        self.i_apply.clicked.connect(self.apply_current)
        self.ld_btn.clicked.connect(self.toggle_ld)
        self.off_now_btn.clicked.connect(self.emergency_off)
        self.t_apply.clicked.connect(self.apply_temperature)
        self.tec_btn.clicked.connect(self.toggle_tec)

        res_row = QWidget()
        h = QHBoxLayout(res_row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        h.addWidget(self.res_combo, 1)
        h.addWidget(self.refresh_btn)
        self.sections = [
            ("Connection", self._form([(None, res_row), (None, self.simulate),
                                       (None, self.connect_btn), (None, self.info)])),
            ("Laser diode", self._form([("전류 설정", self.i_set), (None, self.i_limit),
                                        (None, self.i_apply), (None, self.ld_btn),
                                        (None, self.off_now_btn)])),
            ("TEC", self._form([("온도 설정", self.t_set), (None, self.t_apply),
                                (None, self.tec_btn)])),
        ]
        self._set_connected(False)
        self.scan()

    @staticmethod
    def _form(rows) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(0, 0, 0, 0)
        for label, field in rows:
            form.addRow(field) if label is None else form.addRow(label, field)
        theme.style_form(form)
        return w

    # -- connection -----------------------------------------------------------------
    @property
    def connected(self) -> bool:
        return self.dev is not None

    def scan(self) -> None:
        last = self.settings.value("resource", "")
        self.res_combo.clear()
        for r in cld1015.list_resources():
            parts = r.split("::")
            self.res_combo.addItem(parts[3] if len(parts) > 3 else r, r)   # serial number
            self.res_combo.setItemData(self.res_combo.count() - 1, r, Qt.ToolTipRole)
        i = self.res_combo.findData(last)
        if i >= 0:
            self.res_combo.setCurrentIndex(i)
        if self.res_combo.count() == 0:
            self.res_combo.addItem("(CLD101x를 찾지 못했습니다)", "")

    def startup_connect(self) -> bool | None:
        """Startup dialog step: None (skipped) when no CLD101x is present, otherwise whether the
        read-only connect worked."""
        if self.connected:
            return True
        self.scan()
        if not self.res_combo.currentData():
            self.message.emit("CLD1015를 찾지 못했습니다 (USB / VISA 드라이버 확인).")
            return None
        return self.connect_device(interactive=False)

    def toggle_connection(self) -> None:
        if self.connected:
            self.disconnect_device()
        else:
            self.connect_device()

    def connect_device(self, interactive: bool = True) -> bool:
        try:
            if self.simulate.isChecked():
                self.dev = cld1015.SimCld1015()
            else:
                res = self.res_combo.currentData()
                if not res:
                    raise LaserError("연결할 CLD101x가 없습니다. USB와 VISA/Thorlabs 드라이버를 "
                                     "확인하고 '검색'을 누르세요.")
                self.dev = cld1015.Cld1015(res)
                self.settings.setValue("resource", res)
            lim = self.dev.limits
            state = self.dev.read_state(with_setpoints=True)
        except LaserError as e:
            self.dev = None
            self.message.emit(f"Laser 연결 실패: {e}")
            if interactive:
                QMessageBox.warning(self.view, "Laser", f"연결 실패\n\n{e}")
            return False
        self.fails = 0
        self.i_set.setMaximum(lim.current_limit * 1000)
        self.t_set.setRange(lim.temp_min, lim.temp_max)
        self.view.set_current_range(lim.current_limit * 1000)
        self.applied_current, self.applied_temp = state.ld_setpoint, state.temp_setpoint
        self.i_set.setValue(state.ld_setpoint * 1000)
        self.t_set.setValue(state.temp_setpoint)
        self.i_limit.setText(soft(f"장비 전류 한계: {lim.current_limit * 1000:.1f} mA "
                                  f"(하드웨어 최대 {lim.current_max * 1000:.0f} mA)"))
        self.info.setText(soft(f"{lim.idn}\n소스 모드: LD {lim.mode} / TEC {lim.tec_mode}"))
        self.view.clear()
        self._set_connected(True)
        self._show(state)
        self.timer.start()
        self.message.emit(f"Laser {lim.idn} 연결됨 (LD {'ON' if state.ld_on else 'OFF'}, "
                          f"TEC {'ON' if state.tec_on else 'OFF'})")
        return True

    def disconnect_device(self, ramp: bool = True) -> None:
        self.timer.stop()
        self.ramp_timer.stop()
        self.ramp = None
        dev, self.dev = self.dev, None
        try:
            if dev:
                if ramp and self.state.ld_on:   # lower the current gently, then off
                    self.message.emit(f"Laser 전류를 {RAMP_S:g}초 동안 내린 뒤 끕니다…")
                    try:
                        dev.ramp_off_blocking(RAMP_S)
                    except LaserError as e:
                        self.message.emit(f"Laser 램프 다운 실패: {e}")
                dev.close()  # switches the LD output off (again) and releases the instrument
                self.message.emit("Laser 연결 해제 (LD 출력 OFF)")
        except Exception as e:
            self.message.emit(f"Laser 연결 해제 중 오류: {e}")
        self.state = LaserState()
        self._set_connected(False)

    def _set_connected(self, on: bool) -> None:
        self.connect_btn.setText("Disconnect" if on else "Connect")
        icons.set_icon(self.connect_btn, "unplug" if on else "plug")
        self.res_combo.setEnabled(not on)
        self.refresh_btn.setEnabled(not on)
        self.simulate.setEnabled(not on)
        for w in (self.i_set, self.i_apply, self.ld_btn, self.off_now_btn, self.t_set,
                  self.t_apply, self.tec_btn):
            w.setEnabled(on)
        if not on:
            self.view.status.setText("연결 안 됨")
            self.view.status.setStyleSheet(f"color: {theme.MUTED};")
            self.view.clear()
        self.connection_changed.emit(on)

    # -- polling ----------------------------------------------------------------------
    def _poll(self) -> None:
        if not self.dev:
            return
        try:
            state = self.dev.read_state()
        except LaserError as e:
            self.fails += 1
            self.message.emit(f"Laser 통신 오류 ({self.fails}/{MAX_FAILS}): {e}")
            if self.fails >= MAX_FAILS:
                self.message.emit("Laser 통신이 끊겨 연결을 해제합니다.")
                self.disconnect_device(ramp=False)    # no point ramping on a dead link
            return
        self.fails = 0
        self._show(state)

    def _show(self, state: LaserState) -> None:
        self.state = state
        self.view.update_state(state, self.applied_current, self.applied_temp)
        self._update_ld_button()
        self.tec_btn.setText("TEC 출력 끄기" if state.tec_on else "TEC 출력 켜기")

    # -- actions ----------------------------------------------------------------------
    def _run(self, what: str, fn) -> bool:
        try:
            fn()
            return True
        except LaserError as e:
            self.message.emit(f"Laser {what} 실패: {e}")
            QMessageBox.warning(self.view, "Laser", f"{what} 실패\n\n{e}")
            return False

    def _update_ld_button(self) -> None:
        if self.ramp:
            self.ld_btn.setText("LD 끄는 중… (전류 내림)" if self.ramp["off"]
                                else "LD 켜는 중… 누르면 취소")
        else:
            self.ld_btn.setText("LD 출력 끄기 (3초 램프)" if self.state.ld_on
                                else "LD 출력 켜기 (3초 램프)")
        self.i_apply.setEnabled(self.connected and not self.ramp)

    def apply_current(self) -> None:
        if not self.dev or self.ramp:
            return
        amps = self.i_set.value() / 1000
        if self.state.ld_on:
            if QMessageBox.question(
                    self.view, "전류 변경",
                    f"LD 출력이 켜져 있습니다. 전류를 {amps * 1000:.2f} mA로 서서히 바꿀까요?"
            ) != QMessageBox.Yes:
                return
            span = abs(amps - self.state.ld_current)
            if span < 1e-6:
                return
            # a full-scale change takes RAMP_S, a small change is correspondingly quick
            dur = max(0.3, RAMP_S * span / max(self.dev.limits.current_limit, 1e-6))
            if amps > self.dev.limits.current_limit + 1e-9:
                self._run("전류 설정", lambda: self.dev.set_current(amps))   # reports the limit
                return
            self._start_ramp(self.state.ld_current, amps, dur, off=False)
            return
        if self._run("전류 설정", lambda: self.dev.set_current(amps)):
            self.applied_current = amps
            self.message.emit(f"Laser 전류 설정 {amps * 1000:.2f} mA")

    # -- ramps ----------------------------------------------------------------------
    def _start_ramp(self, start: float, end: float, seconds: float, off: bool) -> None:
        self.ramp = {"start": start, "end": end, "dur": seconds, "off": off,
                     "t0": time.monotonic()}
        self.ramp_timer.start()
        self._update_ld_button()

    def _ramp_tick(self) -> None:
        r = self.ramp
        if not r or not self.dev:
            self.ramp_timer.stop()
            return
        f = min(1.0, (time.monotonic() - r["t0"]) / r["dur"])
        level = r["start"] + (r["end"] - r["start"]) * f
        try:
            self.dev.write_current(level)
            self.applied_current = level
        except LaserError as e:
            self._abort_ramp(f"램프 중 통신 오류: {e}")
            return
        if f >= 1.0:
            self._finish_ramp()

    def _finish_ramp(self) -> None:
        r, self.ramp = self.ramp, None
        self.ramp_timer.stop()
        try:
            if r["off"]:
                self.dev.set_ld_output(False)
                self.applied_current = 0.0
                self.message.emit("Laser LD 출력 OFF (전류를 0으로 내린 뒤)")
            else:
                self.dev.set_current(r["end"])   # full check: lands exactly on the setpoint
                self.applied_current = r["end"]
                self.message.emit(f"Laser 전류 {r['end'] * 1000:.2f} mA 도달")
        except LaserError as e:
            self.message.emit(f"Laser 램프 마무리 실패: {e}")
        self._poll()
        self._update_ld_button()

    def _abort_ramp(self, why: str) -> None:
        self.ramp = None
        self.ramp_timer.stop()
        self.message.emit(f"Laser {why} — LD 출력을 끕니다.")
        try:
            self.dev.set_ld_output(False)
        except Exception as e:
            self.message.emit(f"Laser LD 출력 끄기 실패: {e}")
        self._update_ld_button()

    def emergency_off(self) -> None:
        """Switch the LD output off immediately, no ramp (also stops a running ramp)."""
        if not self.dev:
            return
        self.ramp_timer.stop()
        self.ramp = None
        if self._run("즉시 OFF", lambda: self.dev.set_ld_output(False)):
            self.applied_current = 0.0
            self.message.emit("Laser LD 출력 즉시 OFF")
        self._poll()

    def toggle_ld(self) -> None:
        if not self.dev:
            return
        limit = max(self.dev.limits.current_limit, 1e-6)
        if self.ramp:   # a ramp is running: the button turns it around into a ramp down
            level = max(self.applied_current, 0.0)
            self._start_ramp(level, 0.0, max(0.3, RAMP_S * level / limit), off=True)
            return
        if self.state.ld_on:
            level = max(self.state.ld_current, 0.0)
            self.message.emit(f"Laser 전류를 {RAMP_S:g}초 동안 {level * 1000:.1f} → 0 mA로 "
                              "내린 뒤 끕니다.")
            self._start_ramp(level, 0.0, RAMP_S, off=True)
            return
        target = self.i_set.value() / 1000
        warn = self.state.warnings
        text = (f"LD 출력을 켭니다.\n\n전류를 0 → {target * 1000:.2f} mA로 {RAMP_S:g}초 동안 "
                f"서서히 올립니다.\n장비 전류 한계: {self.dev.limits.current_limit * 1000:.1f} mA"
                "\n\n레이저가 방출됩니다. 보호안경과 빔 경로를 확인했습니까?")
        if warn:
            text = "⚠ 장비 경고: " + " · ".join(warn) + "\n\n" + text
        box = QMessageBox(QMessageBox.Warning, "LD 출력 켜기", text,
                          QMessageBox.Yes | QMessageBox.No, self.view)
        box.setDefaultButton(QMessageBox.No)
        box.setEscapeButton(QMessageBox.No)
        if box.exec() != QMessageBox.Yes:
            return
        # the output starts from 0 mA, then ramps up
        if not self._run("전류 0 설정", lambda: self.dev.set_current(0.0)):
            return
        if not self._run("LD 출력 켜기", lambda: self.dev.set_ld_output(True)):
            return
        self.applied_current = 0.0
        self.message.emit(f"Laser LD 출력 ON — 전류를 0 → {target * 1000:.2f} mA로 "
                          f"{RAMP_S:g}초 동안 올립니다.")
        self._start_ramp(0.0, target, RAMP_S, off=False)

    def apply_temperature(self) -> None:
        if self.dev and self._run("온도 설정", lambda: self.dev.set_temperature(self.t_set.value())):
            self.applied_temp = self.t_set.value()
            self.message.emit(f"Laser 온도 설정 {self.t_set.value():.2f} °C")

    def toggle_tec(self) -> None:
        if not self.dev:
            return
        on = not self.state.tec_on
        if self._run("TEC 출력", lambda: self.dev.set_tec_output(on)):
            self.message.emit(f"Laser TEC 출력 {'ON' if on else 'OFF'}")
        self._poll()

    def shutdown(self) -> None:
        """App exit: LD output off, instrument released."""
        self.disconnect_device()
