"""Thorlabs XA-style stage control panel (one card per axis)."""
from __future__ import annotations

import json
import time

from PySide6.QtCore import QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QGroupBox,
                               QHBoxLayout, QLabel, QMessageBox, QPushButton, QSizePolicy,
                               QVBoxLayout, QWidget)

from scanner.devices import thorlabs_xa as xa
from scanner.devices.thorlabs_xa import StatusBit
from scanner.gui import icons, theme

POLL_MS = 100
SPIN_MIN_WIDTH = 92
HOME_TIMEOUT_S = 120.0  # one axis; the DRV208 homes to its reverse limit switch
MOVE_TIMEOUT_S = 60.0   # one axis of a saved-position move
OVERSHOOT_UM = 10.0     # − moves overshoot and come back from + (backlash), like the mapping

# saved positions: key, title, axis order of the move (one axis at a time).
# 로딩 moves Z first (retract before XY travel), 정렬 시작 moves Z last (approach after XY)
PRESETS = (("align", "정렬 시작", ("X", "Y", "Z")),
           ("load", "로딩", ("Z", "X", "Y")))
PRESET_TITLES = {k: t for k, t, _ in PRESETS}
PRESET_ORDER = {k: o for k, _, o in PRESETS}


def _fmt_coords(pos: dict[str, float], unit: str) -> str:
    return " · ".join(f"{n} {pos[n]:.4f}" for n in ("X", "Y", "Z") if n in pos) + f" {unit}"


def _tint(hex_color: str, alpha: float) -> str:
    c = QColor(hex_color)
    return f"rgba({c.red()},{c.green()},{c.blue()},{alpha})"


def confirm_homing(parent, names: list[str]) -> bool:
    """Ask before homing: it moves the axes to their reverse limit switch."""
    box = QMessageBox(QMessageBox.Warning, "스테이지 Home",
                      f"다음 축이 Home되지 않았습니다: {', '.join(names)}\n\n"
                      "Home하지 않으면 표시 위치와 이동 범위 제한(소프트 리밋)이 실제와 맞지 "
                      "않을 수 있습니다 (DRV208은 위치 센서가 없는 개방 루프 구동).\n\n"
                      "Home하면 각 축이 한 축씩 차례로 리밋 스위치(역방향 끝)까지 이동했다가 "
                      "원점을 잡습니다.\n"
                      "⚠ 시작하기 전에 대물렌즈와 시료 사이 간격 등 충돌 위험이 없는지 "
                      "확인하세요. 특히 Z축에 주의하세요.\n\n지금 Home할까요?",
                      QMessageBox.Yes | QMessageBox.No, parent)
    box.button(QMessageBox.Yes).setText("지금 Home")
    box.button(QMessageBox.No).setText("나중에")
    box.setDefaultButton(QMessageBox.No)
    box.setEscapeButton(QMessageBox.No)
    return box.exec() == QMessageBox.Yes


class Led(QLabel):
    def __init__(self, text: str, on_color: str = theme.SUCCESS):
        super().__init__(text)
        self.on_color = on_color
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumWidth(44)
        self._on: bool | None = None
        self.set_on(False)

    def set_on(self, on: bool) -> None:
        # called every poll (10 Hz x 18 LEDs); restyling under the app stylesheet is costly,
        # so only touch the stylesheet when the state actually changes
        if on == self._on:
            return
        self._on = on
        # badge: tinted fill + colored text when on, quiet chip when off
        c = QColor(self.on_color)
        bg = f"rgba({c.red()},{c.green()},{c.blue()},0.18)" if on else theme.SECONDARY
        fg = self.on_color if on else theme.MUTED
        border = f"rgba({c.red()},{c.green()},{c.blue()},0.45)" if on else theme.BORDER
        self.setStyleSheet(f"background:{bg}; color:{fg}; border:1px solid {border};"
                           "border-radius:3px; padding:1px 4px; font-size:8pt;")


def _spin(lo: float, hi: float, val: float, decimals: int = 4, step: float = 0.01,
          suffix: str = "") -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(decimals)
    s.setSingleStep(step)
    s.setValue(val)
    s.setSuffix(suffix)
    s.setKeyboardTracking(False)
    s.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
    # the size hint is sized for the largest value of the range (e.g. "1000.0000 mm/s²"),
    # which kept the stage panel wide; real values fit in much less
    s.setMinimumWidth(SPIN_MIN_WIDTH)
    return s


class AxisCard(QGroupBox):
    error = Signal(str)

    def __init__(self, axis: xa.XaAxis, parent=None):
        super().__init__(parent)
        self.axis = axis
        unit = axis.unit_name
        lo, hi = axis.travel_range() or (-1e6, 1e6)
        self.setTitle(f"{axis.name}  —  {axis.connected_product() or 'unknown'}")

        # position display
        self.pos_label = QLabel("—")
        self.pos_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.pos_label.setStyleSheet(f"background:{theme.CARD}; color:{theme.BRIGHT};"
                                     "font:16pt 'Cascadia Mono', 'Consolas'; padding:1px 10px;"
                                     f"border-radius:{theme.RADIUS}px;"
                                     f"border:1px solid {theme.BORDER_STRONG};")
        self.unit_label = theme.muted(QLabel(unit))
        self.unit_label.setStyleSheet("font-size:12pt;")

        # status LEDs
        self.leds = {
            "enabled": Led("Enabled"),
            "homed": Led("Homed"),
            "moving": Led("Moving", theme.WARNING),
            "rev_lim": Led("Rev Lim", theme.DANGER),
            "fwd_lim": Led("Fwd Lim", theme.DANGER),
            "error": Led("Error", theme.DANGER),
        }

        # buttons
        # icons only where they help (Home, Stop, jog): the button row must stay narrow
        self.enable_btn = QPushButton("Enable")
        self.enable_btn.setCheckable(True)
        self.home_btn = icons.set_icon(QPushButton("Home"), "home")
        self.ident_btn = QPushButton("Identify")
        self.ident_btn.setToolTip("컨트롤러의 이 축 LED를 깜빡여 위치를 확인합니다")
        self.stop_btn = icons.set_icon(QPushButton("Stop"), "stop", theme.DANGER)
        theme.danger(self.stop_btn)

        # arrows change Move to / Step by 1 µm (the DRV208 microstep is ~1.2 nm; its
        # repeatability, 3.6 µm unidirectional, is what limits real positioning)
        fine = 0.001 if unit == "mm" else 1.0

        # move to
        self.target = _spin(lo, hi, 0.0, step=fine, suffix=f" {unit}")
        self.move_btn = QPushButton("Move To")

        # jog / step
        self.step = _spin(0.0001, max(hi - lo, 1.0), 0.05, step=fine, suffix=f" {unit}")
        self.jog_rev = icons.set_icon(QPushButton(), "left")
        self.jog_fwd = icons.set_icon(QPushButton(), "right")
        self.cont_rev = icons.set_icon(QPushButton(), "left2")
        self.cont_fwd = icons.set_icon(QPushButton(), "right2")
        for b in (self.jog_rev, self.jog_fwd, self.cont_rev, self.cont_fwd):
            b.setMinimumWidth(36)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.cont_rev.setToolTip("누르고 있는 동안 연속 이동")
        self.cont_fwd.setToolTip("누르고 있는 동안 연속 이동")
        self.jog_rev.setToolTip("Step 만큼 이동")
        self.jog_fwd.setToolTip("Step 만큼 이동")

        # velocity
        self.vel = _spin(0.0001, 1000, 1.0, step=0.1, suffix=f" {unit}/s")
        self.acc = _spin(0.0001, 1000, 1.0, step=0.1, suffix=f" {unit}/s²")
        self.vel_btn = QPushButton("Apply")
        self.vel_btn.setToolTip("속도와 가속도 적용")

        self.labels = {name: theme.muted(QLabel(name))
                       for name in ("Move to", "Step", "Velocity", "Accel")}
        self._grid = QGridLayout(self)
        self._grid.setVerticalSpacing(6)
        self._grid.setContentsMargins(0, 4, 0, 0)  # the card's own padding provides the inset
        self.compact: bool | None = None
        self.set_compact(False)
        self.locked = False  # True while a mapping scan drives the stage
        self.homed: bool | None = None   # from the last status poll (None = not read yet)
        self.homing = False
        self.moving = False
        self.position: float | None = None

        self.enable_btn.toggled.connect(self._on_enable)
        self.home_btn.clicked.connect(self._home)
        self.ident_btn.clicked.connect(lambda: self._do(self.axis.identify))
        self.stop_btn.clicked.connect(lambda: self._do(self.axis.stop, True))
        self.move_btn.clicked.connect(lambda: self._do(self.axis.move_to, self.target.value()))
        self.jog_rev.clicked.connect(lambda: self._do(self.axis.move_by, -self.step.value()))
        self.jog_fwd.clicked.connect(lambda: self._do(self.axis.move_by, self.step.value()))
        self.cont_rev.pressed.connect(lambda: self._do(self.axis.move_continuous, False))
        self.cont_fwd.pressed.connect(lambda: self._do(self.axis.move_continuous, True))
        self.cont_rev.released.connect(lambda: self._do(self.axis.stop, False))
        self.cont_fwd.released.connect(lambda: self._do(self.axis.stop, False))
        self.vel_btn.clicked.connect(self._apply_velocity)

        # per-axis Step / Velocity / Accel survive restarts (and controller power cycles)
        self.settings = QSettings("scaning_sp", "Stage")
        self._key = f"axis_{axis.name}"
        self._load_params()
        self.step.valueChanged.connect(lambda v: self.settings.setValue(f"{self._key}/step", v))
        self.refresh()

    def restore_saved(self) -> None:
        """Re-apply the last used Step (UI) and Velocity/Accel (controller). Called after the
        card's signals are connected so the messages reach the output panel."""
        s, k = self.settings, self._key
        if s.contains(f"{k}/step"):
            self.step.setValue(float(s.value(f"{k}/step")))
        if s.contains(f"{k}/velocity") and s.contains(f"{k}/accel"):
            v, a = float(s.value(f"{k}/velocity")), float(s.value(f"{k}/accel"))
            if abs(v - self.vel.value()) > 1e-6 or abs(a - self.acc.value()) > 1e-6:
                try:
                    self.axis.set_velocity(v, a)
                except xa.XaError as e:
                    self.error.emit(f"{self.axis.name}: 저장된 속도 적용 실패 ({e})")
                    return
                self.vel.setValue(v)
                self.acc.setValue(a)
                self.error.emit(f"{self.axis.name}: 저장된 속도 {v:g} {self.axis.unit_name}/s, "
                                f"가속도 {a:g} {self.axis.unit_name}/s² 적용")

    def _apply_velocity(self) -> None:
        v, a = self.vel.value(), self.acc.value()
        try:
            self.axis.set_velocity(v, a)
        except xa.XaError as e:
            self.error.emit(f"{self.axis.name}: {e}")
            return
        self.settings.setValue(f"{self._key}/velocity", v)
        self.settings.setValue(f"{self._key}/accel", a)

    def set_compact(self, on: bool) -> None:
        """Wide: few long rows (short card). Compact: label | field | button rows, LEDs in
        2 x 3 and the jog buttons on their own row, for a narrow stage side bar."""
        if on == self.compact:
            return
        self.compact = on
        lay = self._grid
        while lay.count():  # widgets stay children of the card; only the layout is rebuilt
            sub = lay.takeAt(0).layout()
            while sub is not None and sub.count():
                sub.takeAt(0)
        for col in range(4):
            lay.setColumnStretch(col, 0)
        self.labels["Accel"].setVisible(on)
        cols = 3 if on else 4
        lay.setHorizontalSpacing(8 if on else 10)

        def row_of(row: int, widgets, col: int = 0, span: int = cols, stretch=None) -> None:
            box = QHBoxLayout()
            box.setSpacing(6)
            for i, w in enumerate(widgets):
                box.addWidget(w, stretch[i] if stretch else 0)
            lay.addLayout(box, row, col, 1, span)

        L = self.labels
        leds = list(self.leds.values())
        jog = (self.cont_rev, self.jog_rev, self.jog_fwd, self.cont_fwd)
        buttons = (self.enable_btn, self.home_btn, self.ident_btn, self.stop_btn)
        row_of(0, (self.pos_label, self.unit_label), stretch=(1, 0))
        if on:
            lay.setColumnStretch(1, 1)
            row_of(1, leds[:3])
            row_of(2, leds[3:])
            grid = QGridLayout()  # Enable / Home over Identify / Stop
            grid.setSpacing(6)
            for k, b in enumerate(buttons):
                grid.addWidget(b, k // 2, k % 2)
            lay.addLayout(grid, 3, 0, 1, cols)
            lay.addWidget(L["Move to"], 4, 0)
            lay.addWidget(self.target, 4, 1)
            lay.addWidget(self.move_btn, 4, 2)
            lay.addWidget(L["Step"], 5, 0)
            lay.addWidget(self.step, 5, 1, 1, 2)
            row_of(6, jog)
            lay.addWidget(L["Velocity"], 7, 0)
            lay.addWidget(self.vel, 7, 1, 1, 2)
            lay.addWidget(L["Accel"], 8, 0)
            lay.addWidget(self.acc, 8, 1)
            lay.addWidget(self.vel_btn, 8, 2)
        else:
            lay.setColumnStretch(1, 1)
            lay.setColumnStretch(2, 1)
            row_of(1, leds)
            row_of(2, buttons)
            lay.addWidget(L["Move to"], 3, 0)
            lay.addWidget(self.target, 3, 1, 1, 2)
            lay.addWidget(self.move_btn, 3, 3)
            lay.addWidget(L["Step"], 4, 0)
            lay.addWidget(self.step, 4, 1)
            row_of(4, jog, col=2, span=2)
            lay.addWidget(L["Velocity"], 5, 0)
            lay.addWidget(self.vel, 5, 1)
            lay.addWidget(self.acc, 5, 2)
            lay.addWidget(self.vel_btn, 5, 3)

    def _do(self, fn, *args) -> None:
        try:
            fn(*args)
        except xa.XaError as e:
            self.error.emit(f"{self.axis.name}: {e}")

    def _home(self) -> None:
        """Home is an explicit operator action; enable the channel first if needed."""
        try:
            if self.locked:
                self.error.emit(f"{self.axis.name}: 매핑 중에는 Home할 수 없습니다.")
                return
            if not self.axis.status().has(StatusBit.ENABLED):
                self.axis.set_enabled(True)
            self.axis.home()
            self.error.emit(f"{self.axis.name}: Home 명령 전송")
        except xa.XaError as e:
            self.error.emit(f"{self.axis.name}: Home 실패 ({e})")

    def _load_params(self) -> None:
        try:
            v, a = self.axis.get_velocity()
            self.vel.setValue(v)
            self.acc.setValue(a)
            self.step.setValue(self.axis.get_jog_step())
        except xa.XaError as e:
            self.error.emit(f"{self.axis.name}: {e}")

    def _on_enable(self, on: bool) -> None:
        self._do(self.axis.set_enabled, on)

    def refresh(self) -> None:
        try:
            st = self.axis.status()
        except xa.XaError:
            return
        self.pos_label.setText(f"{st.position:.4f}")
        enabled = st.has(StatusBit.ENABLED)
        self.leds["enabled"].set_on(enabled)
        self.homed = st.has(StatusBit.HOMED)
        self.homing = st.has(StatusBit.HOMING)
        self.moving = st.moving
        self.position = st.position
        self.leds["homed"].set_on(self.homed)
        self.leds["moving"].set_on(st.moving)
        self.leds["rev_lim"].set_on(st.has(StatusBit.CCW_HARD_LIMIT) or st.has(StatusBit.CCW_SOFT_LIMIT))
        self.leds["fwd_lim"].set_on(st.has(StatusBit.CW_HARD_LIMIT) or st.has(StatusBit.CW_SOFT_LIMIT))
        self.leds["error"].set_on(st.has(StatusBit.ERROR) or st.has(StatusBit.POSITION_ERROR)
                                  or st.has(StatusBit.INSTRUMENT_ERROR))
        self.enable_btn.blockSignals(True)
        self.enable_btn.setChecked(enabled)
        self.enable_btn.setText("Disable" if enabled else "Enable")
        self.enable_btn.blockSignals(False)
        self.home_btn.setEnabled(not self.locked)
        for w in (self.move_btn, self.jog_rev, self.jog_fwd, self.cont_rev, self.cont_fwd):
            w.setEnabled(enabled and not self.locked)

    def set_locked(self, on: bool) -> None:
        """Lock the manual motion controls (mapping scan running); Stop stays usable."""
        self.locked = on
        for w in (self.enable_btn, self.vel_btn, self.target, self.step, self.vel, self.acc):
            w.setEnabled(not on)
        self.refresh()


class StagePanel(QWidget):
    message = Signal(str)
    stop_all_pressed = Signal()  # STOP ALL clicked (a running mapping scan aborts)

    def __init__(self, parent=None):
        super().__init__(parent)
        # denser than the app default so all three axes fit without scrolling on a 1080p screen
        self.setStyleSheet(
            "QPushButton{padding:3px 10px; min-height:15px;}"
            "QAbstractSpinBox, QComboBox{padding-top:2px; padding-bottom:2px; min-height:15px;}"
            "QGroupBox{padding-top:28px;}")
        self.lib: xa.XaLibrary | None = None
        self.controller: xa.XaController | None = None
        self.cards: list[AxisCard] = []
        self.compact = False
        self.locked = False

        self.device_combo = QComboBox()
        self.device_combo.setToolTip("Controller")
        # don't let the long controller name widen the side bar; full text in the tooltip
        self.device_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.device_combo.setMinimumContentsLength(8)
        self.device_combo.currentTextChanged.connect(
            lambda t: self.device_combo.setToolTip(f"Controller: {t}" if t else "Controller"))
        self.refresh_btn = icons.set_icon(QPushButton(), "refresh")  # icon only: narrow side bar
        self.refresh_btn.setToolTip("Scan — 컨트롤러 다시 검색")
        self.connect_btn = icons.set_icon(QPushButton("Connect"), "plug")
        self.stop_all_btn = icons.set_icon(QPushButton("STOP ALL"), "stop", theme.DANGER)
        theme.danger(self.stop_all_btn)
        self.stop_all_btn.setEnabled(False)

        # shown while connected axes are not homed: the DRV208 is open loop, so positions and
        # the soft travel limits are only meaningful after homing
        self.home_banner = QFrame()
        self.home_banner.setStyleSheet(
            f"QFrame{{background:{_tint(theme.WARNING, 0.12)}; border:1px solid "
            f"{_tint(theme.WARNING, 0.45)}; border-radius:{theme.RADIUS}px;}}"
            f"QLabel{{color:{theme.WARNING}; background:transparent; border:none;}}")
        self.home_label = QLabel()
        self.home_label.setWordWrap(True)
        self.home_all_btn = icons.set_icon(QPushButton("Home…"), "home", theme.WARNING)
        self.home_all_btn.setToolTip("Home되지 않은 축을 한 축씩 차례로 Home합니다 (확인 후)")
        self.home_all_btn.clicked.connect(lambda: self.home_unhomed(ask=True))
        banner_lay = QHBoxLayout(self.home_banner)
        banner_lay.setContentsMargins(8, 4, 6, 4)
        banner_lay.addWidget(self.home_label, 1)
        banner_lay.addWidget(self.home_all_btn)
        self.home_banner.hide()

        # saved positions (정렬 시작 / 로딩): save the current XYZ, move back one axis at a time
        self.positions_box = QGroupBox("Positions")
        grid = QGridLayout(self.positions_box)
        grid.setContentsMargins(0, 2, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        self.preset_widgets: dict[str, tuple[QLabel, QPushButton, QPushButton]] = {}
        for row, (key, title, order) in enumerate(PRESETS):
            name = QLabel(title)
            name.setStyleSheet("font-weight:700;")
            coords = theme.muted(QLabel())
            coords.setWordWrap(True)
            save = icons.set_icon(QPushButton("저장"), "save")
            save.setToolTip(f"현재 위치를 '{title}'로 저장")
            go = icons.set_icon(QPushButton("이동"), "target")
            go.setToolTip(f"'{title}'로 이동 — 순서: {' → '.join(order)}, 한 축씩")
            save.clicked.connect(lambda _=False, k=key: self.save_preset(k))
            go.clicked.connect(lambda _=False, k=key: self.move_to_preset(k, ask=True))
            grid.addWidget(name, 2 * row, 0)
            grid.addWidget(save, 2 * row, 2)
            grid.addWidget(go, 2 * row, 3)
            grid.addWidget(coords, 2 * row + 1, 0, 1, 4)
            self.preset_widgets[key] = (coords, save, go)
        self.positions_box.hide()
        self._move_steps: list[tuple[AxisCard, float]] = []
        self._move_current: tuple[AxisCard, float] | None = None
        self._move_started = 0.0
        self._move_stuck: float | None = None
        self._move_name = ""

        self._home_queue: list[AxisCard] = []
        self._home_current: AxisCard | None = None
        self._home_started = 0.0

        top = QHBoxLayout()
        top.setSpacing(theme.SPACING)
        top.addWidget(self.device_combo, 1)
        top.addWidget(self.refresh_btn)
        top.addWidget(self.connect_btn)

        self.cards_box = QVBoxLayout()
        self.cards_box.setSpacing(8)
        lay = theme.spaced(QVBoxLayout(self), margins=8)
        lay.addLayout(top)
        lay.addWidget(self.stop_all_btn)
        lay.addWidget(self.home_banner)
        lay.addWidget(self.positions_box)
        line = QFrame()  # themed 1 px divider (QFrame.HLine draws a bright system line)
        line.setFixedHeight(1)
        line.setStyleSheet(f"background:{theme.BORDER_STRONG}; border:none;")
        lay.addWidget(line)
        lay.addLayout(self.cards_box)
        lay.addStretch(1)

        self.refresh_btn.clicked.connect(lambda: self.scan())
        self.connect_btn.clicked.connect(self.toggle_connection)
        self.stop_all_btn.clicked.connect(self.stop_all)
        self.stop_all_btn.clicked.connect(self.stop_all_pressed)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)

    # -- homing ------------------------------------------------------------------------
    def unhomed_axes(self) -> list[str]:
        """Connected axes whose last status says "not homed"."""
        return [c.axis.name for c in self.cards if c.homed is False]

    def home_unhomed(self, ask: bool = True, parent=None) -> bool:
        """Home every not-homed axis, one after another (never two axes moving at once).
        Asks first: homing drives each axis to its reverse limit switch."""
        names = self.unhomed_axes()
        if not names or self.busy() or self.locked:
            return False
        if ask and not confirm_homing(parent or self, names):
            return False
        self._home_queue = [c for c in self.cards if c.axis.name in names]
        self.message.emit(f"Home 시작: {', '.join(names)} (한 축씩)")
        self._home_next()
        return True

    def _home_next(self) -> None:
        self._home_current = self._home_queue.pop(0) if self._home_queue else None
        card = self._home_current
        if card is None:
            self.message.emit("Home 완료")
            return
        try:
            # The sequential Home… flow can be used immediately after connecting, when
            # channels are commonly disabled. TLMC_Home is accepted by the API but does
            # not start motion until the channel is enabled.
            if not card.axis.status().has(StatusBit.ENABLED):
                card.axis.set_enabled(True)
            card.axis.home()
        except xa.XaError as e:
            self.message.emit(f"{card.axis.name}: Home 실패 ({e})")
            self._home_queue.clear()
            self._home_current = None
            return
        self._home_started = time.monotonic()

    def _check_homing(self) -> None:
        card = self._home_current
        if card is None:
            return
        elapsed = time.monotonic() - self._home_started
        if elapsed < 0.5:  # give the controller time to report HOMING
            return
        if card.homed and not card.homing:
            self.message.emit(f"{card.axis.name}: Home 완료")
            self._home_next()
        elif elapsed > HOME_TIMEOUT_S:
            self.message.emit(f"{card.axis.name}: Home이 {HOME_TIMEOUT_S:.0f}초 안에 끝나지 않아 "
                              "나머지 축의 Home을 취소했습니다.")
            self._home_queue.clear()
            self._home_current = None

    # -- saved positions ------------------------------------------------------------------
    def _settings(self) -> QSettings:
        return QSettings("scaning_sp", "Stage")

    def preset(self, key: str) -> dict[str, float] | None:
        raw = self._settings().value(f"preset_{key}", "")
        try:
            data = json.loads(raw) if raw else None
        except ValueError:
            return None
        return {k: float(v) for k, v in data.items()} if isinstance(data, dict) else None

    def save_preset(self, key: str, ask: bool = True) -> bool:
        title = PRESET_TITLES[key]
        pos = {c.axis.name: c.position for c in self.cards if c.position is not None}
        if not pos:
            return False
        unit = self.cards[0].axis.unit_name
        lines = [f"현재 위치를 '{title}'로 저장할까요?", "", _fmt_coords(pos, unit)]
        old = self.preset(key)
        if old:
            lines += ["", f"기존: {_fmt_coords(old, unit)}"]
        if self.unhomed_axes():
            lines += ["", f"⚠ {', '.join(self.unhomed_axes())}축이 Home되지 않았습니다. 저장한 "
                      "좌표는 Home 기준이라, Home하면 실제 위치가 달라집니다."]
        if key == "load":
            lines += ["", "로딩으로 이동할 때는 Z를 먼저 움직입니다. Z가 대물렌즈에서 먼 쪽"
                      "(후퇴한 상태)일 때 저장하세요."]
        if ask and QMessageBox.question(self, "위치 저장", "\n".join(lines)) != QMessageBox.Yes:
            return False
        self._settings().setValue(f"preset_{key}", json.dumps(pos))
        self.message.emit(f"'{title}' 위치 저장: {_fmt_coords(pos, unit)}")
        self._update_presets()
        return True

    def move_to_preset(self, key: str, ask: bool = True) -> bool:
        """Move to a saved position one axis at a time, in the preset's order (로딩: Z first,
        정렬 시작: Z last); moves in the − direction overshoot and come back from +."""
        title, order = PRESET_TITLES[key], PRESET_ORDER[key]
        target = self.preset(key)
        if not target or self.locked or self.busy():
            return False
        cards = {c.axis.name: c for c in self.cards}
        steps = [(cards[n], target[n]) for n in order if n in cards and n in target]
        if not steps:
            return False
        if ask:
            unit = self.cards[0].axis.unit_name
            lines = [f"'{title}'로 이동할까요?", "", _fmt_coords(target, unit),
                     f"순서: {' → '.join(c.axis.name for c, _ in steps)} (한 축씩)"]
            if self.unhomed_axes():
                lines += ["", f"⚠ {', '.join(self.unhomed_axes())}축이 Home되지 않아 저장할 때와 "
                          "실제 위치가 다를 수 있습니다."]
            lines += ["", "⚠ 이동 경로에 대물렌즈·시료 등 충돌 위험이 없는지 확인하세요."]
            if QMessageBox.question(self, "위치 이동", "\n".join(lines)) != QMessageBox.Yes:
                return False
        self._move_name = title
        self._move_steps = []
        overshoot = OVERSHOOT_UM / (1000.0 if self.cards[0].axis.unit_name == "mm" else 1.0)
        for card, pos in steps:
            now = card.position if card.position is not None else pos
            if pos < now - 1e-9:  # − direction: overshoot, then approach from +
                self._move_steps.append((card, pos - overshoot))
            self._move_steps.append((card, pos))
        self.message.emit(f"'{title}'로 이동 시작 ({' → '.join(c.axis.name for c, _ in steps)})")
        self._next_move()
        self._update_presets()  # lock the buttons right away, not on the next poll
        self._update_home_banner()
        return True

    def busy(self) -> bool:
        """Homing or a preset move in progress."""
        return bool(self._home_queue or self._home_current or self._move_steps or self._move_current)

    def _next_move(self) -> None:
        self._move_current = self._move_steps.pop(0) if self._move_steps else None
        if self._move_current is None:
            self.message.emit(f"'{self._move_name}' 도착")
            return
        card, pos = self._move_current
        try:
            card.axis.move_to(pos)
        except xa.XaError as e:
            self.message.emit(f"{card.axis.name}: 이동 실패 ({e}) — 나머지 이동 취소")
            self._cancel_moves()
            return
        self._move_started, self._move_stuck = time.monotonic(), None

    def _check_moves(self) -> None:
        if self._move_current is None:
            return
        card, pos = self._move_current
        now = time.monotonic()
        if now - self._move_started < 0.3 or card.moving or card.position is None:
            if now - self._move_started > MOVE_TIMEOUT_S:
                self.message.emit(f"{card.axis.name}: {MOVE_TIMEOUT_S:.0f}초 안에 도착하지 않아 "
                                  "이동을 취소했습니다.")
                self._cancel_moves()
            return
        tol = 0.0005 if card.axis.unit_name == "mm" else 0.5  # 0.5 µm
        if abs(card.position - pos) > tol:
            self._move_stuck = self._move_stuck or now
            if now - self._move_stuck < 0.5:
                return
        self._next_move()

    def _cancel_moves(self) -> None:
        self._move_steps.clear()
        self._move_current = None

    def _update_presets(self) -> None:
        connected = bool(self.cards)
        self.positions_box.setVisible(connected)
        if not connected:
            return
        unit = self.cards[0].axis.unit_name
        busy = self.busy()
        have_pos = any(c.position is not None for c in self.cards)
        for key, (coords, save, go) in self.preset_widgets.items():
            p = self.preset(key)
            moving_here = self._move_current is not None and self._move_name == PRESET_TITLES[key]
            coords.setText("이동 중…" if moving_here else
                           _fmt_coords(p, unit) if p else "저장 안 됨")
            save.setEnabled(have_pos and not busy and not self.locked)
            go.setEnabled(p is not None and not busy and not self.locked)

    def _update_home_banner(self) -> None:
        names = self.unhomed_axes()
        busy = self._home_current is not None
        if busy:
            self.home_label.setText(f"Home 중: {self._home_current.axis.name}"
                                    + (f" (대기: {', '.join(c.axis.name for c in self._home_queue)})"
                                       if self._home_queue else ""))
        elif names:
            self.home_label.setText(f"Home 안 됨: {', '.join(names)} — 절대 위치와 이동 범위 "
                                    "제한을 신뢰할 수 없습니다.")
        self.home_banner.setVisible(busy or bool(names))
        self.home_all_btn.setEnabled(not self.busy() and not self.locked and bool(names))

    def set_compact(self, on: bool) -> None:
        """Switch every axis card between the wide and the narrow layout."""
        self.compact = on
        for card in self.cards:
            card.set_compact(on)

    def _error(self, text: str, interactive: bool) -> None:
        if interactive:
            QMessageBox.critical(self, "Thorlabs XA", text)
        else:
            self.message.emit(text.replace("\n", " "))

    def _ensure_lib(self, interactive: bool = True) -> bool:
        if self.lib is not None:
            return True
        try:
            self.lib = xa.XaLibrary()
            self.lib.startup()
            return True
        except (OSError, xa.XaError) as e:
            self.lib = None
            self._error(f"XA 라이브러리를 열 수 없습니다:\n{e}", interactive)
            return False

    def scan(self, interactive: bool = True) -> int:
        """Refresh the controller list; returns the number of controllers found."""
        if not self._ensure_lib(interactive):
            return 0
        self.device_combo.clear()
        try:
            for d in self.lib.list_devices():
                if not d.parent:  # top-level controllers only
                    self.device_combo.addItem(f"{d.part_number}  {d.device}  ({d.description})",
                                              d.device)
        except xa.XaError as e:
            self.message.emit(str(e))
        if self.device_combo.count() == 0:
            self.message.emit("Thorlabs 컨트롤러를 찾지 못했습니다.")
        last = QSettings("scaning_sp", "Stage").value("controller", "")
        if last and self.device_combo.findData(last) >= 0:  # the controller used last time
            self.device_combo.setCurrentIndex(self.device_combo.findData(last))
        return self.device_combo.count()

    def toggle_connection(self) -> None:
        if self.controller:
            self.disconnect_stage()
        else:
            self.connect_stage()

    def connect_stage(self, interactive: bool = True) -> bool:
        """Open the selected controller (no motion). With interactive=False errors go to the
        message signal instead of a dialog."""
        if not self._ensure_lib(interactive):
            return False
        if self.device_combo.count() == 0:
            self.scan(interactive)
        serial = self.device_combo.currentData()
        if not serial:
            return False
        QSettings("scaning_sp", "Stage").setValue("controller", serial)
        try:
            try:
                self.controller = xa.XaController(self.lib, serial)
            except xa.XaError as e:
                # first open right after another process released the device can time out
                self.message.emit(f"연결 재시도 ({e})")
                self.controller = xa.XaController(self.lib, serial)
        except xa.XaError as e:
            self._error(f"연결 실패: {e}", interactive)
            return False
        for axis in self.controller.axes:
            card = AxisCard(axis)
            card.error.connect(self.message)
            card.restore_saved()
            self.cards.append(card)
            self.cards_box.addWidget(card)
        # start narrow so the side bar learns how far it can shrink; it switches back to the
        # wide layout right away when there is room (FitWidthScrollArea in main_window)
        self.set_compact(True)
        self.connect_btn.setText("Disconnect")
        icons.set_icon(self.connect_btn, "unplug")
        self.stop_all_btn.setEnabled(True)
        self.device_combo.setEnabled(False)
        self.timer.start(POLL_MS)
        self.message.emit(f"Stage {serial} 연결됨 ({len(self.controller.axes)} axes)")
        self._update_home_banner()
        self._update_presets()
        if self.unhomed_axes():
            self.message.emit(f"Home되지 않은 축: {', '.join(self.unhomed_axes())}")
            if interactive:  # startup: the main window asks once it is on screen
                self.home_unhomed(ask=True)
        return True

    def disconnect_stage(self) -> None:
        self.timer.stop()
        self._home_queue.clear()
        self._home_current = None
        self._cancel_moves()
        self.home_banner.hide()
        self.positions_box.hide()
        for card in self.cards:
            card.deleteLater()
        self.cards.clear()
        controller, self.controller = self.controller, None
        try:
            if controller:
                controller.close()
        finally:
            self.connect_btn.setText("Connect")
            icons.set_icon(self.connect_btn, "plug")
            self.stop_all_btn.setEnabled(False)
            self.device_combo.setEnabled(True)

    def stop_all(self) -> None:
        if self._home_current or self._home_queue:
            self.message.emit("STOP ALL: Home 취소")
        if self._move_current or self._move_steps:
            self.message.emit(f"STOP ALL: '{self._move_name}' 이동 취소")
        self._home_queue.clear()
        self._home_current = None
        self._cancel_moves()
        if self.controller:
            self.controller.stop_all(immediate=True)

    def set_locked(self, on: bool) -> None:
        """Mapping scan running: lock manual motion on every axis card (STOP ALL and the
        per-axis Stop buttons stay enabled) and the controller selection."""
        self.locked = on
        for card in self.cards:
            card.set_locked(on)
        self.connect_btn.setEnabled(not on)
        self.refresh_btn.setEnabled(not on)
        self._update_home_banner()
        self._update_presets()

    def axis(self, name: str) -> xa.XaAxis | None:
        if self.controller:
            for ax in self.controller.axes:
                if ax.name == name:
                    return ax
        return None

    def _poll(self) -> None:
        for card in self.cards:
            card.refresh()
        self._check_homing()
        self._check_moves()
        self._update_home_banner()
        self._update_presets()

    def shutdown(self) -> None:
        try:
            self.disconnect_stage()
        finally:
            if self.lib:
                try:
                    self.lib.shutdown()
                finally:
                    self.lib = None
