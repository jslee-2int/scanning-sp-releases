"""Main window laid out like the VS Code workbench:

    activity bar | side bar (Camera / Spectrometer / Mapping) | editor tabs (Live, Scanning, Mapping)
                 |                                         | panel (Output)          | stage
    status bar (device state, cursor)

The stage control is a secondary side bar on the right, shared by both editor tabs."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import cv2
from PySide6.QtCore import QEvent, QPoint, QRectF, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QImage, QKeySequence, QPainter
from PySide6.QtWidgets import (QDoubleSpinBox, QFileDialog, QHeaderView, QHBoxLayout, QLabel,
                               QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QScrollArea,
                               QSizePolicy, QSpacerItem, QSplitter, QStackedWidget,
                               QTableWidget, QTableWidgetItem, QTabWidget, QToolBar,
                               QToolButton, QVBoxLayout, QWidget)

from scanner import APP_NAME, __version__, updater
from scanner.devices import thorlabs_xa as xa
from scanner.gui import icons, theme
from scanner.gui.camera_panel import CameraPanel
from scanner.gui.image_view import (TOOL_CIRCLE_3PT, TOOL_CIRCLE_DRAG, TOOL_SELECT, ImageView)
from scanner.gui.gap_panel import GapPanel, GapView
from scanner.gui.laser_panel import LaserPanel, LaserView
from scanner.gui.mapping_panel import (MappingPanel, MappingResultViewer, MappingView,
                                       SpectrumFileViewer)
from scanner.gui.spectrum_panel import SpectrumPanel
from scanner.gui.stage_panel import StagePanel
from scanner.gui.startup_dialog import StartupDialog
from scanner.gui.update_dialog import UpdateCheckThread, UpdateDialog

# installed builds live in Program Files (read-only) -> save captures under Documents
CAPTURE_DIR = (Path.home() / "Documents" / "ScanningSP" / "captures" if getattr(sys, "frozen", False)
               else Path(__file__).resolve().parents[2] / "captures")
ICON_PATH = Path(__file__).resolve().parent / "assets" / "app.ico"
# bump to discard saved layouts after layout changes
LAYOUT_KEY = "workbench_v1"
VIEW_CAMERA, VIEW_SPECTRUM, VIEW_MAPPING, VIEW_GAP, VIEW_LASER = 0, 1, 2, 3, 4
OUTPUT_LINES = 2000
# default workbench sizes in px (tuned on a maximized 1920x1080 window)
DEFAULT_SIDE_BAR, DEFAULT_STAGE, DEFAULT_PANEL = 280, 371, 198


class FitWidthScrollArea(QScrollArea):
    """Vertical-only scroll area for a panel with a wide and a compact layout (the stage
    panel: `compact` attribute + `set_compact()`).

    It can be narrowed down to the compact layout's minimum width. The panel uses the wide
    layout (shorter axis cards) whenever it fits and switches to the compact one when the side
    bar is dragged narrower."""

    HYSTERESIS = 8  # px; avoids flipping back and forth right at the threshold

    def __init__(self):
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._min = {True: None, False: None}  # last measured minimum width per layout

    def setWidget(self, widget: QWidget) -> None:
        super().setWidget(widget)
        widget.installEventFilter(self)
        self._fit()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.LayoutRequest:
            self._fit()
        return super().eventFilter(obj, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        panel = self.widget()
        compact = bool(getattr(panel, "compact", False))
        self._min[compact] = panel.minimumSizeHint().width()
        room = self.viewport().width()
        if hasattr(panel, "set_compact"):
            if not compact and room < self._min[False]:
                panel.set_compact(True)   # relayout -> LayoutRequest -> _fit again
            elif (compact and self._min[False] is not None
                  and room >= self._min[False] + self.HYSTERESIS):
                panel.set_compact(False)
        narrowest = self._min[True] or self._min[False]
        self.setMinimumWidth(narrowest + self.verticalScrollBar().sizeHint().width()
                             + 2 * self.frameWidth())


class Section(QWidget):
    """Collapsible side bar section with a VS Code style "▾ TITLE" header."""

    def __init__(self, title: str, content: QWidget, stretch: bool = False, margins: int = 8):
        super().__init__()
        self.stretch = stretch
        self.content = content
        self.header = QToolButton()
        self.header.setObjectName("sectionHeader")
        self.header.setText(title.upper())
        self.header.setCheckable(True)
        self.header.setChecked(True)
        self.header.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.header.setIconSize(QSize(14, 14))
        self.header.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.header.toggled.connect(self.set_expanded)
        body = QWidget()
        body_lay = QVBoxLayout(body)
        body_lay.setContentsMargins(margins, 2, margins, margins)
        body_lay.addWidget(content)
        self.body = body
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.header)
        lay.addWidget(body, 1)
        self.set_expanded(True)

    @property
    def expanded(self) -> bool:
        return self.header.isChecked()

    def set_expanded(self, on: bool) -> None:
        self.header.setChecked(on)
        self.header.setIcon(icons.chevron_icon(on))
        self.body.setVisible(on)
        grow = on and self.stretch
        self.setSizePolicy(QSizePolicy.Preferred,
                           QSizePolicy.Expanding if grow else QSizePolicy.Maximum)
        view = self.parentWidget()
        if isinstance(view, SideBarView):
            view.relayout()


class SideBarView(QWidget):
    """One side bar view: an upper-case title followed by collapsible sections."""

    def __init__(self, title: str, sections: list[Section]):
        super().__init__()
        self.sections = sections
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(view_title(title))
        for s in sections:
            lay.addWidget(s, 1 if s.stretch else 0)
        # takes the leftover height only when no growing section is expanded
        self.filler = QSpacerItem(0, 0, QSizePolicy.Minimum, QSizePolicy.Expanding)
        lay.addItem(self.filler)
        self.relayout()

    def relayout(self) -> None:
        grow = any(s.expanded and s.stretch for s in self.sections)
        self.filler.changeSize(0, 0, QSizePolicy.Minimum,
                               QSizePolicy.Minimum if grow else QSizePolicy.Expanding)
        self.layout().invalidate()


def view_title(text: str) -> QLabel:
    label = QLabel(text.upper())
    label.setObjectName("viewTitle")
    return label


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {__version__} — Camera & Stage")
        self.resize(1600, 950)

        self.view = ImageView()
        self.camera_panel = CameraPanel()
        self.stage_panel = StagePanel()
        self.spectrum_panel = SpectrumPanel()
        self.circle_table = QTableWidget(0, 5)
        self.circle_table.setHorizontalHeaderLabels(["#", "X px", "Y px", "Ø px", "Ø µm"])
        self.circle_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.circle_table.verticalHeader().setVisible(False)
        self.circle_table.verticalHeader().setDefaultSectionSize(22)
        self.circle_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.circle_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.circle_table.setShowGrid(False)

        # -- editor area: Live / Scanning / Mapping tabs ---------------------------------
        self.live = QWidget()
        self.live.setObjectName("editorPage")
        live_lay = QVBoxLayout(self.live)
        live_lay.setContentsMargins(0, 0, 0, 0)
        live_lay.setSpacing(0)
        live_lay.addWidget(self._build_toolbar())
        live_lay.addWidget(self.view, 1)
        self.scan_page = QWidget()
        self.scan_page.setObjectName("editorPage")
        theme.spaced(QVBoxLayout(self.scan_page)).addWidget(self.spectrum_panel.plot_card)
        self.map_view = MappingView(show_live=True)
        self.map_view.setObjectName("editorPage")
        self.mapping = MappingPanel(self.stage_panel, self.spectrum_panel, self.map_view,
                                    CAPTURE_DIR, parent=self)
        self.mapping_results = MappingResultViewer(CAPTURE_DIR, parent=self)
        self.spectrum_results = SpectrumFileViewer(parent=self)
        self.gap_view = GapView()
        self.gap = GapPanel(self.stage_panel, self.spectrum_panel, self.gap_view, CAPTURE_DIR,
                            parent=self)
        self.laser_view = LaserView()
        self.laser = LaserPanel(self.laser_view, parent=self)
        self.saved_results_tabs = QTabWidget()
        self.saved_results_tabs.addTab(self.mapping_results.view, "Mapping")
        self.saved_results_tabs.addTab(self.spectrum_results.view, "Spectrum")
        self.mapping_results.loaded.connect(lambda: self.saved_results_tabs.setCurrentIndex(0))
        self.spectrum_results.loaded.connect(lambda: self.saved_results_tabs.setCurrentIndex(1))
        self.tabs = QTabWidget()
        self.tabs.setObjectName("editor")
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(self.live, "Live")
        self.tabs.addTab(self.scan_page, "Scanning")
        self.tabs.addTab(self.map_view, "Mapping")
        self.tabs.addTab(self.gap_view, "Gap")
        self.tabs.addTab(self.laser_view, "Laser")
        self.tabs.addTab(self.saved_results_tabs, "View")

        # -- bottom panel: output log ---------------------------------------------------
        self.output = QPlainTextEdit()
        self.output.setObjectName("output")
        self.output.setReadOnly(True)
        self.output.setMaximumBlockCount(OUTPUT_LINES)
        self.panel_tabs = QTabWidget()
        self.panel_tabs.setObjectName("panel")
        self.panel_tabs.addTab(self.output, "OUTPUT")
        close_panel = QToolButton()
        close_panel.setIcon(icons.close_icon())
        close_panel.setIconSize(QSize(14, 14))
        close_panel.setToolTip("패널 닫기 (Ctrl+J)")
        close_panel.clicked.connect(lambda: self.set_panel_visible(False))
        self.panel_tabs.setCornerWidget(close_panel, Qt.TopRightCorner)
        self.panel = QWidget()
        self.panel.setObjectName("panelArea")
        theme.spaced(QVBoxLayout(self.panel)).addWidget(self.panel_tabs)

        self.v_split = QSplitter(Qt.Vertical)
        self.v_split.setHandleWidth(1)
        self.v_split.addWidget(self.tabs)
        self.v_split.addWidget(self.panel)
        self.v_split.setCollapsible(0, False)
        self.v_split.setStretchFactor(0, 1)

        # -- side bar (left) and secondary side bar (stage, right) ----------------------
        self.side_bar = QStackedWidget()
        self.side_bar.setObjectName("sideBar")
        self.side_bar.addWidget(SideBarView("Camera", [
            Section("Camera", self.camera_panel),
            Section("Circles", self.circle_table, stretch=True, margins=0)]))
        self.side_bar.addWidget(SideBarView("Spectrometer", [
            Section("Spectrometer", self.spectrum_panel),
            Section("Background", self.spectrum_panel.background_panel),
            Section("Analysis", self.spectrum_panel.analysis_panel)]))
        self.side_bar.addWidget(SideBarView("Mapping", [
            Section(title, widget) for title, widget in self.mapping.sections]))
        self.side_bar.addWidget(SideBarView("Gap", [
            Section(title, widget) for title, widget in self.gap.sections]))
        self.side_bar.addWidget(SideBarView("Laser", [
            Section(title, widget) for title, widget in self.laser.sections]))
        self.side_bar.addWidget(SideBarView("View", [
            Section("Saved mapping", self.mapping_results.controls),
            Section("Spectrum file", self.spectrum_results.controls)]))
        self.side_bar.setMinimumWidth(240)

        scroll = FitWidthScrollArea()
        scroll.setWidget(self.stage_panel)
        self.secondary = QWidget()
        self.secondary.setObjectName("secondarySideBar")
        sec_lay = QVBoxLayout(self.secondary)
        sec_lay.setContentsMargins(0, 0, 0, 0)
        sec_lay.setSpacing(0)
        sec_lay.addWidget(view_title("Stage — Thorlabs uMC3"))
        sec_lay.addWidget(scroll, 1)

        self.h_split = QSplitter(Qt.Horizontal)
        self.h_split.setHandleWidth(1)
        for w in (self.side_bar, self.v_split, self.secondary):
            self.h_split.addWidget(w)
        self.h_split.setCollapsible(1, False)
        self.h_split.setStretchFactor(1, 1)

        central = QWidget()
        lay = QHBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._build_activity_bar())
        lay.addWidget(self.h_split, 1)
        self.setCentralWidget(central)

        self._build_status_bar()
        self._build_menus()
        self._update_thread: UpdateCheckThread | None = None

        self.camera_panel.frame_ready.connect(self.view.set_frame)
        for panel in (self.camera_panel, self.stage_panel, self.spectrum_panel, self.mapping,
                      self.gap, self.laser):
            panel.message.connect(self.show_message)
        # STOP ALL also ends a running scan, without driving the stage back to the origin
        self.stage_panel.stop_all_pressed.connect(lambda: (self.mapping.stop(emergency=True),
                                                          self.gap.stop(emergency=True)))
        self.spectrum_panel.save_requested.connect(self.save_spectrum)
        self.view.mouse_moved.connect(lambda x, y: self.coord_label.setText(f"x={x:.1f}  y={y:.1f} px"))
        self.view.circles_changed.connect(self._update_circle_table)
        self.circle_table.itemSelectionChanged.connect(self._select_from_table)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        self._on_tab_changed(self.tabs.currentIndex())

        self._device_timer = QTimer(self)
        self._device_timer.timeout.connect(self._update_device_status)
        self._device_timer.start(1000)
        self._update_device_status()

    # -- workbench parts --------------------------------------------------------------
    def _build_activity_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("activityBar")
        bar.setFixedWidth(48)
        lay = QVBoxLayout(bar)
        lay.setContentsMargins(0, 0, 0, 4)
        lay.setSpacing(0)

        def button(icon, tip: str, slot, checkable=True) -> QToolButton:
            b = QToolButton()
            b.setIcon(icon)
            b.setIconSize(QSize(24, 24))
            b.setToolTip(tip)
            b.setCheckable(checkable)
            b.setAutoRaise(True)
            b.clicked.connect(slot)
            lay.addWidget(b)
            return b

        self.view_buttons = [
            button(icons.activity_camera_icon(), "Camera (Ctrl+Shift+1)",
                   lambda: self.activate_view(VIEW_CAMERA, toggle=True)),
            button(icons.activity_spectrum_icon(), "Spectrometer (Ctrl+Shift+2)",
                   lambda: self.activate_view(VIEW_SPECTRUM, toggle=True)),
            button(icons.activity_mapping_icon(), "Mapping (Ctrl+Shift+3)",
                   lambda: self.activate_view(VIEW_MAPPING, toggle=True)),
            button(icons.activity_gap_icon(), "Gap (Ctrl+Shift+4)",
                   lambda: self.activate_view(VIEW_GAP, toggle=True)),
            button(icons.activity_laser_icon(), "Laser (Ctrl+Shift+5)",
                   lambda: self.activate_view(VIEW_LASER, toggle=True))]
        self.stage_button = button(icons.activity_stage_icon(), "Stage (Ctrl+Alt+B)",
                                   lambda on: self.set_secondary_visible(on))
        lay.addStretch(1)
        self.settings_button = button(icons.activity_settings_icon(), "관리", self._show_settings_menu,
                                      checkable=False)
        return bar

    def _build_status_bar(self) -> None:
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        self.device_items = {}
        for key, text, slot in (
                ("camera", "Camera", lambda: self.activate_view(VIEW_CAMERA)),
                ("stage", "Stage", lambda: self.set_secondary_visible(True)),
                ("spectrometer", "Spectrometer", lambda: self.activate_view(VIEW_SPECTRUM)),
                ("laser", "Laser", lambda: self.activate_view(VIEW_LASER))):
            b = QToolButton()
            b.setAutoRaise(True)
            b.clicked.connect(slot)
            b.setProperty("label", text)
            sb.addWidget(b)
            self.device_items[key] = b
        # Messages go in their own label next to the device items: QStatusBar.showMessage() draws
        # over the device buttons instead of hiding them once their text changes.
        self.msg_label = QLabel()
        self.msg_label.setContentsMargins(12, 0, 0, 0)
        self.msg_label.setMinimumWidth(0)
        self.msg_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        sb.addWidget(self.msg_label, 1)
        self.msg_timer = QTimer(self)
        self.msg_timer.setSingleShot(True)
        self.msg_timer.timeout.connect(self.msg_label.clear)
        self.coord_label = QLabel()
        sb.addPermanentWidget(self.coord_label)
        sb.addPermanentWidget(QLabel(f"v{__version__}"))

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("파일")
        for act, text in zip(self.save_actions,
                             ("이미지 저장…", "원 표시 포함 이미지 저장…", "스펙트럼 저장 (CSV)…")):
            act.setText(text)
            file_menu.addAction(act)
        file_menu.addSeparator()
        exit_act = file_menu.addAction("종료", self.close)
        exit_act.setShortcut(QKeySequence("Alt+F4"))
        exit_act.setIcon(icons.ui("power"))

        view_menu = self.menuBar().addMenu("보기")
        for text, key, slot in (
                ("Camera", "Ctrl+Shift+1", lambda: self.activate_view(VIEW_CAMERA)),
                ("Spectrometer", "Ctrl+Shift+2", lambda: self.activate_view(VIEW_SPECTRUM)),
                ("Mapping", "Ctrl+Shift+3", lambda: self.activate_view(VIEW_MAPPING)),
                ("Gap", "Ctrl+Shift+4", lambda: self.activate_view(VIEW_GAP)),
                ("Laser", "Ctrl+Shift+5", lambda: self.activate_view(VIEW_LASER)),
                (None, None, None),
                ("기본 사이드바 표시/숨기기", "Ctrl+B",
                 lambda: self.set_side_bar_visible(self.side_bar.isHidden())),
                ("스테이지 (보조 사이드바) 표시/숨기기", "Ctrl+Alt+B",
                 lambda: self.set_secondary_visible(self.secondary.isHidden())),
                ("패널 표시/숨기기", "Ctrl+J",
                 lambda: self.set_panel_visible(self.panel.isHidden())),
                (None, None, None),
                ("다음 편집기 탭", "Ctrl+Tab",
                 lambda: self.tabs.setCurrentIndex((self.tabs.currentIndex() + 1) % self.tabs.count()))):
            if text is None:
                view_menu.addSeparator()
                continue
            act = view_menu.addAction(text)
            act.setShortcut(QKeySequence(key))
            act.triggered.connect(slot)
            view_icon = {"Camera": icons.activity_camera_icon,
                         "Spectrometer": icons.activity_spectrum_icon,
                         "Mapping": icons.activity_mapping_icon,
                         "Gap": icons.activity_gap_icon,
                         "Laser": icons.activity_laser_icon}.get(text)
            if view_icon:
                act.setIcon(view_icon())

        help_menu = self.menuBar().addMenu("도움말")
        self._add_help_actions(help_menu)

    def _add_help_actions(self, menu: QMenu) -> None:
        menu.addAction(icons.ui("download"), "업데이트 확인…",
                       lambda: self.check_for_updates(manual=True))
        menu.addSeparator()
        menu.addAction(icons.ui("info"), f"{APP_NAME} {__version__} 정보…", self.show_about)

    def _show_settings_menu(self) -> None:
        menu = QMenu(self)
        self._add_help_actions(menu)
        b = self.settings_button
        pos = b.mapToGlobal(QPoint(b.width(), b.height()))
        menu.exec(pos - QPoint(0, menu.sizeHint().height()))

    # -- view switching (VS Code: clicking the active view's icon hides the side bar) ---
    def activate_view(self, index: int, toggle: bool = False) -> None:
        if toggle and not self.side_bar.isHidden() and self.side_bar.currentIndex() == index:
            self.set_side_bar_visible(False)
            return
        self.side_bar.setCurrentIndex(index)
        self.set_side_bar_visible(True)
        self.tabs.setCurrentIndex(index)

    def _on_tab_changed(self, index: int) -> None:
        self.side_bar.setCurrentIndex(index)
        self._sync_activity_bar()

    def set_side_bar_visible(self, on: bool) -> None:
        self.side_bar.setVisible(on)
        self._sync_activity_bar()

    def set_secondary_visible(self, on: bool) -> None:
        self.secondary.setVisible(on)
        self._sync_activity_bar()

    def set_panel_visible(self, on: bool) -> None:
        self.panel.setVisible(on)

    def _sync_activity_bar(self) -> None:
        for i, b in enumerate(self.view_buttons):
            b.setChecked(not self.side_bar.isHidden() and self.side_bar.currentIndex() == i)
        self.stage_button.setChecked(not self.secondary.isHidden())

    def _update_device_status(self) -> None:
        state = {"camera": self.camera_panel.camera.is_open,
                 "stage": self.stage_panel.controller is not None,
                 "spectrometer": self.spectrum_panel.spec.is_open,
                 "laser": self.laser.connected}
        for key, b in self.device_items.items():
            on = state[key]
            b.setText(f"{'●' if on else '○'} {b.property('label')}")
            b.setToolTip(f"{b.property('label')}: {'연결됨' if on else '연결 안 됨'}")

    def initialize_devices(self) -> bool:
        """Find and connect the camera and stage, showing progress in a dialog.
        Connecting the stage only opens the channels; it never moves the stage."""
        cam, stage, spec = self.camera_panel, self.stage_panel, self.spectrum_panel
        laser = self.laser
        steps = [
            ("카메라 검색", lambda: cam.scan() > 0),
            ("카메라 연결 및 영상 시작",
             lambda: cam.open_camera(interactive=False) if cam.cam_combo.count() else None),
            ("Thorlabs XA 라이브러리 로드 / 컨트롤러 검색",
             lambda: stage.scan(interactive=False) > 0),
            ("스테이지 연결 (uMC3)",
             lambda: stage.connect_stage(interactive=False) if stage.device_combo.count() else None),
            ("분광기 연결 (Wasatch / ENLIGHTEN)", lambda: spec.open_spectrometer(interactive=False)),
            ("레이저 드라이버 연결 (CLD1015)", laser.startup_connect),
        ]
        # no parent: this runs before the main window is shown, so the dialog needs its own
        # taskbar entry and screen-centered placement
        dlg = StartupDialog(steps)
        for panel in (cam, stage, spec, laser):
            panel.message.connect(dlg.log)
        try:
            return dlg.run()
        finally:
            for panel in (cam, stage, spec, laser):
                panel.message.disconnect(dlg.log)
            self._update_device_status()

    def show_with_saved_layout(self) -> None:
        """Restore the last window geometry and workbench layout; default is maximized."""
        settings = QSettings("scaning_sp", "MainWindow")
        settings.beginGroup(LAYOUT_KEY)
        h, v = settings.value("h_split"), settings.value("v_split")
        # defaults (first start): side bar / stage / panel keep these sizes, the editor takes
        # the rest of the (maximized) window
        if h is None or not self.h_split.restoreState(h):
            self.h_split.setSizes([DEFAULT_SIDE_BAR, 1000, DEFAULT_STAGE])
        if v is None or not self.v_split.restoreState(v):
            self.v_split.setSizes([800, DEFAULT_PANEL])
        flag = lambda key: settings.value(key, True, type=bool)
        self.set_side_bar_visible(flag("side_bar"))
        self.set_secondary_visible(flag("secondary"))
        self.set_panel_visible(flag("panel"))
        self.tabs.setCurrentIndex(settings.value("tab", 0, type=int))
        settings.endGroup()
        geometry = settings.value("geometry")
        if geometry is not None and self.restoreGeometry(geometry):
            self.show()
        else:
            self.showMaximized()

    def _menu_action(self, icon, slot, key: str) -> QAction:
        """Window-wide action that lives only in a menu (not on the Live toolbar)."""
        act = QAction(icon, "", self)
        act.setShortcut(QKeySequence(key))
        act.triggered.connect(slot)
        self.addAction(act)
        return act

    def _build_toolbar(self) -> QToolBar:
        """Editor actions of the Live tab (like VS Code's editor title toolbar)."""
        tb = QToolBar("Tools")
        tb.setObjectName("tools")
        tb.setIconSize(QSize(20, 20))
        tb.setToolButtonStyle(Qt.ToolButtonIconOnly)
        tb.setMovable(False)

        def action(icon, text, slot, key=None, tip="", checkable=False) -> QAction:
            act = QAction(icon, text, self, checkable=checkable)
            if key:
                act.setShortcut(QKeySequence(key))
            act.setToolTip(f"{text} — {tip} ({key})" if key else
                           f"{text} — {tip}" if tip else text)
            act.triggered.connect(slot)
            tb.addAction(act)
            return act

        group = QActionGroup(self)
        for icon, text, tool, key, tip in (
                (icons.select_icon(), "Select", TOOL_SELECT, "S", "선택/이동/크기조절 (테두리 드래그)"),
                (icons.circle_drag_icon(), "Circle", TOOL_CIRCLE_DRAG, "C",
                 "중심 클릭 후 드래그로 반지름 지정"),
                (icons.circle_3pt_icon(), "Circle 3pt", TOOL_CIRCLE_3PT, "T", "원주 위의 세 점 클릭")):
            act = action(icon, text, lambda _=False, t=tool: self.view.set_tool(t), key, tip,
                         checkable=True)
            group.addAction(act)
            if tool == TOOL_SELECT:
                act.setChecked(True)
        tb.addSeparator()

        action(icons.delete_icon(), "Delete", self.view.delete_selected, tip="선택한 원 삭제 (Del)")
        action(icons.clear_icon(), "Clear", self.view.clear_circles, tip="모든 원 삭제")
        tb.addSeparator()
        action(icons.fit_icon(), "Fit", self.view.fit, "F", "화면에 맞추기")
        cross = action(icons.crosshair_icon(), "Crosshair", lambda: None, "X", "중앙 십자선",
                       checkable=True)
        cross.toggled.connect(self.view.set_crosshair)
        view_settings = QSettings("scaning_sp", "View")  # scale / crosshair survive restarts
        cross.setChecked(view_settings.value("crosshair", False, type=bool))
        cross.toggled.connect(lambda on: QSettings("scaning_sp", "View").setValue("crosshair", on))
        tb.addSeparator()

        tb.addWidget(theme.muted(QLabel(" Scale ")))
        self.scale_spin = QDoubleSpinBox()
        self.scale_spin.setDecimals(4)
        self.scale_spin.setRange(0, 1000)
        self.scale_spin.setSingleStep(0.01)
        self.scale_spin.setSuffix(" µm/px")
        self.scale_spin.setSpecialValueText("uncalibrated")
        self.scale_spin.setToolTip("픽셀 당 실제 길이. 0이면 픽셀 단위만 표시")
        self.scale_spin.valueChanged.connect(self.view.set_scale)
        self.scale_spin.valueChanged.connect(self._update_circle_table)
        self.scale_spin.setValue(float(view_settings.value("um_per_px", 0.0)))
        self.view.set_scale(self.scale_spin.value())  # also when the saved value is 0
        self.scale_spin.valueChanged.connect(
            lambda v: QSettings("scaning_sp", "View").setValue("um_per_px", v))
        tb.addWidget(self.scale_spin)
        tb.addSeparator()

        # shared with the 파일 menu (one QAction each, so shortcuts aren't ambiguous)
        self.save_actions = [
            action(icons.save_icon(), "Save Image", self.save_image, "Ctrl+S", "원본 이미지 저장"),
            action(icons.save_overlay_icon(), "Save w/ Overlay", self.save_overlay, "Ctrl+Shift+S",
                   "원 표시 포함 저장"),
            self._menu_action(icons.save_spectrum_icon(), self.save_spectrum, "Ctrl+Alt+S")]
        return tb

    def check_stage_homed(self) -> None:
        """After startup: offer to home the axes that aren't (asked once, never automatic —
        homing moves the stage)."""
        if self.stage_panel.unhomed_axes():
            self.set_secondary_visible(True)  # the stage panel shows the progress
            self.stage_panel.home_unhomed(ask=True, parent=self)

    # -- updates ----------------------------------------------------------------
    def check_for_updates(self, manual: bool = False) -> None:
        """Check the release repo in the background. Automatic checks stay silent unless a
        new (not skipped) version exists; manual checks always report the result."""
        if self._update_thread and self._update_thread.isRunning():
            return
        t = UpdateCheckThread(self)
        t.found.connect(lambda rel: self._on_update_found(rel, manual))
        if manual:
            t.up_to_date.connect(lambda v: QMessageBox.information(
                self, "업데이트", f"최신 버전을 사용 중입니다. ({__version__})"))
            t.failed.connect(lambda msg: QMessageBox.warning(self, "업데이트", msg))
        else:
            t.failed.connect(lambda msg: self.show_message(f"업데이트 확인 실패: {msg}"))
        self._update_thread = t
        t.start()

    def _on_update_found(self, rel, manual: bool) -> None:
        settings = QSettings("scaning_sp", "MainWindow")
        if not manual and settings.value("update/skip_version") == rel.version:
            return
        dlg = UpdateDialog(rel, self)
        if dlg.exec() == UpdateDialog.Accepted:
            self.close_without_asking()  # installer is running; it restarts the program
        elif dlg.skipped:
            settings.setValue("update/skip_version", rel.version)

    def show_about(self) -> None:
        QMessageBox.about(self, f"{APP_NAME} 정보",
                          f"<b>{APP_NAME}</b> {__version__}<br>Camera &amp; Stage<br><br>"
                          f"업데이트: <a href='{updater.RELEASES_PAGE}'>{updater.RELEASES_PAGE}</a>")

    def show_message(self, text: str) -> None:
        self.msg_label.setText(text.replace("\n", " "))
        self.msg_timer.start(8000)
        self.output.appendPlainText(f"[{time.strftime('%H:%M:%S')}] {text}")

    def _update_circle_table(self) -> None:
        circles = self.view.circles
        self.circle_table.blockSignals(True)
        self.circle_table.setRowCount(len(circles))
        scale = self.view.um_per_px
        for row, c in enumerate(circles):
            d = 2 * c.radius
            values = [str(c.index), f"{c.center.x():.1f}", f"{c.center.y():.1f}", f"{d:.1f}",
                      f"{d * scale:.2f}" if scale > 0 else "-"]
            for col, v in enumerate(values):
                self.circle_table.setItem(row, col, QTableWidgetItem(v))
        self.circle_table.blockSignals(False)

    def _select_from_table(self) -> None:
        rows = {i.row() for i in self.circle_table.selectedItems()}
        self.view.scene().clearSelection()
        for r in rows:
            if r < len(self.view.circles):
                self.view.circles[r].setSelected(True)

    def _capture_path(self, suffix: str, ext: str = ".png",
                      filters: str = "Images (*.png *.bmp *.tif)") -> str:
        CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
        default = CAPTURE_DIR / f"{time.strftime('%Y%m%d_%H%M%S')}{suffix}{ext}"
        path, _ = QFileDialog.getSaveFileName(self, "Save", str(default), filters)
        return path

    def save_image(self) -> None:
        frame = self.camera_panel.last_frame
        if frame is None:
            self.show_message("저장할 프레임이 없습니다.")
            return
        frame = frame.copy()
        path = self._capture_path("")
        if path:
            ok, buf = cv2.imencode(Path(path).suffix or ".png", frame)
            if ok:
                buf.tofile(path)  # supports non-ASCII paths
                self.show_message(f"저장됨: {path}")

    def save_spectrum(self) -> None:
        text = self.spectrum_panel.snapshot_csv()  # taken now, before the dialog
        if text is None:
            self.show_message("저장할 스펙트럼이 없습니다.")
            return
        path = self._capture_path("_spectrum", ".csv", "CSV (*.csv)")
        if path:
            Path(path).write_text(text, encoding="utf-8")
            self.show_message(f"저장됨: {path}")

    def save_overlay(self) -> None:
        rect = self.view.sceneRect()
        if rect.isEmpty():
            self.show_message("저장할 프레임이 없습니다.")
            return
        path = self._capture_path("_overlay")
        if not path:
            return
        img = QImage(int(rect.width()), int(rect.height()), QImage.Format_RGB888)
        painter = QPainter(img)
        painter.setRenderHint(QPainter.Antialiasing)
        self.view.scene().render(painter, QRectF(img.rect()), rect)
        painter.end()
        if img.save(path):
            self.show_message(f"저장됨: {path}")

    def close_without_asking(self) -> None:
        """Close for the program's own reasons (update installer started)."""
        self._confirmed_close = True
        self.close()

    def _confirm_close(self) -> bool:
        if getattr(self, "_confirmed_close", False):
            return True
        if self.gap.running:
            text = "Gap 스캔이 진행 중입니다. 스캔을 중지하고 종료할까요?"
        elif self.mapping.running:
            text = ("매핑 스캔이 진행 중입니다. 스캔을 중지하고 종료할까요?\n"
                    "(지금까지 측정한 데이터는 저장됩니다)")
        else:
            text = f"{APP_NAME}을(를) 종료할까요?"
        box = QMessageBox(QMessageBox.Question, "종료", text,
                          QMessageBox.Yes | QMessageBox.No, self)
        box.button(QMessageBox.Yes).setText("종료")
        box.button(QMessageBox.No).setText("취소")
        box.setDefaultButton(QMessageBox.No)  # Enter / Esc must not quit by accident
        box.setEscapeButton(QMessageBox.No)
        return box.exec() == QMessageBox.Yes

    def closeEvent(self, event):
        if not self._confirm_close():
            event.ignore()
            return
        self._confirmed_close = True  # don't ask again if close() is reached a second time
        settings = QSettings("scaning_sp", "MainWindow")
        settings.setValue("geometry", self.saveGeometry())
        settings.beginGroup(LAYOUT_KEY)
        settings.setValue("h_split", self.h_split.saveState())
        settings.setValue("v_split", self.v_split.saveState())
        settings.setValue("side_bar", not self.side_bar.isHidden())
        settings.setValue("secondary", not self.secondary.isHidden())
        settings.setValue("panel", not self.panel.isHidden())
        settings.setValue("tab", self.tabs.currentIndex())
        settings.endGroup()
        self._device_timer.stop()
        # Always release every device, even if an earlier panel fails while stopping. The
        # stage goes right after the scans stop: a controller that is still open when the
        # process ends (or when a slow camera / spectrometer close hangs) is not found by the
        # next start.
        for name, shutdown in (
                ("laser", self.laser.shutdown),       # LD output off first
                ("mapping", self.mapping.shutdown),
                ("gap", self.gap.shutdown),
                ("stage", self.stage_panel.shutdown),
                ("camera", self.camera_panel.shutdown),
                ("spectrometer", self.spectrum_panel.shutdown)):
            t = time.monotonic()
            try:
                shutdown()
                xa.log(f"shutdown {name} ok ({time.monotonic() - t:.2f}s)")
            except Exception as exc:
                xa.log(f"shutdown {name} ERROR {exc!r}")
                self.output.appendPlainText(f"{name} shutdown error: {exc}")
        super().closeEvent(event)
