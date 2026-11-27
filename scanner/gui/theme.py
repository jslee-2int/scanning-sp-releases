"""Dark theme modeled on VS Code's "Dark Modern" color theme.

Apply once with apply(app) right after creating the QApplication (Fusion style + palette +
stylesheet + dark Windows title bars). The workbench parts (activity bar, side bar, editor
tabs, panel, status bar) are styled by object name; see main_window.py.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication, QFormLayout, QLabel, QLayout, QWidget

BACKGROUND = "#181818"   # sideBar / panel / activityBar / tab bar background
CARD = "#1f1f1f"         # editor.background (image view, plot)
INPUT = "#313131"        # input.background
SECONDARY = "#313131"    # button.secondaryBackground
HOVER = "#3c3c3c"        # button.secondaryHoverBackground
LIST_HOVER = "#2a2d2e"   # list.hoverBackground
SELECTION = "#04395e"    # list.activeSelectionBackground
BORDER = "#2b2b2b"       # sideBar / panel / tab borders
BORDER_STRONG = "#3c3c3c"  # input.border, dropdown.border
FOREGROUND = "#cccccc"   # foreground
BRIGHT = "#ffffff"       # tab.activeForeground, activityBar.foreground
MUTED = "#9d9d9d"        # descriptionForeground, tab.inactiveForeground
ICON = "#868686"         # activityBar.inactiveForeground
DISABLED = "#6e6e6e"
PRIMARY = "#0078d4"      # focusBorder, button.background, activityBar.activeBorder
PRIMARY_HOVER = "#026ec1"  # button.hoverBackground
LINK = "#4daafc"         # textLink.foreground
PRIMARY_FG = "#ffffff"
STATUS_BG = "#0078d4"    # status bar (classic VS Code blue)
STATUS_FG = "#ffffff"
DANGER = "#f85149"       # errorForeground
SUCCESS = "#2ea043"
WARNING = "#cca700"
RADIUS = 4
FONT_FAMILY = "Noto Sans KR"  # bundled (assets/fonts, SIL OFL) since Windows 10 lacks it
MONO_FAMILY = "'Cascadia Mono', 'Consolas', monospace"
FONT_PT = 9
SPACING = 6              # default gap between controls


def _rgba(hex_color: str, alpha: float) -> str:
    c = QColor(hex_color)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {alpha})"


_ASSETS = (Path(__file__).resolve().parent / "assets").as_posix()

STYLESHEET = f"""
QWidget {{
    background: {BACKGROUND}; color: {FOREGROUND};
    font-family: "{FONT_FAMILY}", "Segoe UI", sans-serif; font-size: {FONT_PT}pt;
}}
QWidget:disabled {{ color: {DISABLED}; }}
QLabel {{ background: transparent; }}
QLabel[muted="true"] {{ color: {MUTED}; }}
QLabel[heading="true"] {{ font-weight: 700; font-size: {FONT_PT + 1}pt; }}

/* ---- workbench parts (object names set in main_window.py) ---- */
QMainWindow::separator {{ background: {BORDER}; width: 1px; height: 1px; }}
QSplitter::handle {{ background: {BORDER}; }}

#activityBar {{ background: {BACKGROUND}; border-right: 1px solid {BORDER}; }}
#activityBar QToolButton {{
    background: transparent; border: none; border-left: 2px solid transparent;
    border-radius: 0; padding: 12px 10px 12px 8px;
}}
#activityBar QToolButton:checked {{ border-left: 2px solid {PRIMARY}; }}
#activityBar QToolButton:hover {{ background: transparent; }}

#sideBar, #secondarySideBar {{ background: {BACKGROUND}; }}
#sideBar QWidget, #secondarySideBar QWidget {{ background: {BACKGROUND}; }}
QLabel#viewTitle {{
    color: {FOREGROUND}; font-size: {FONT_PT - 1}pt; padding: 9px 12px 9px 20px;
    letter-spacing: 0.5px;
}}
QToolButton#sectionHeader {{
    background: transparent; color: {FOREGROUND}; border: none; border-top: 1px solid {BORDER};
    border-radius: 0; padding: 3px 4px; font-size: {FONT_PT - 1}pt; font-weight: 700;
    text-align: left;
}}
QToolButton#sectionHeader:hover {{ background: {LIST_HOVER}; }}
QToolButton#sectionHeader:focus {{ outline: none; }}

QTabWidget#editor::pane {{ border: none; background: {CARD}; }}
QTabWidget#editor > QTabBar {{ background: {BACKGROUND}; }}
QTabWidget#editor > QTabBar::tab {{
    background: {BACKGROUND}; color: {MUTED}; padding: 7px 22px 7px 14px; margin: 0;
    border: none; border-right: 1px solid {BORDER}; border-bottom: 1px solid {BORDER};
    border-top: 1px solid transparent; min-width: 70px;
}}
QTabWidget#editor > QTabBar::tab:hover {{ color: {FOREGROUND}; background: {LIST_HOVER}; }}
QTabWidget#editor > QTabBar::tab:selected {{
    background: {CARD}; color: {BRIGHT}; border-top: 1px solid {PRIMARY};
    border-bottom: 1px solid {CARD};
}}
#editorPage, #editorPage QWidget {{ background: {CARD}; }}
#editorPage QToolBar {{
    background: {CARD}; border: none; border-bottom: 1px solid {BORDER}; spacing: 2px;
    padding: 2px 6px;
}}

QTabWidget#panel::pane {{ border: none; background: {BACKGROUND}; }}
QTabWidget#panel > QTabBar {{ background: {BACKGROUND}; }}
QTabWidget#panel > QTabBar::tab {{
    background: transparent; color: {MUTED}; padding: 6px 2px 4px 2px; margin: 0 10px;
    border: none; border-bottom: 1px solid transparent; font-size: {FONT_PT - 1}pt;
}}
QTabWidget#panel > QTabBar::tab:hover {{ color: {FOREGROUND}; }}
QTabWidget#panel > QTabBar::tab:selected {{ color: {FOREGROUND}; border-bottom: 1px solid {PRIMARY}; }}
#panelArea {{ background: {BACKGROUND}; border-top: 1px solid {BORDER}; }}
QPlainTextEdit#output {{
    background: {BACKGROUND}; border: none; border-radius: 0; padding: 2px 12px;
    font-family: {MONO_FAMILY}; font-size: {FONT_PT}pt; color: {FOREGROUND};
}}

QStatusBar {{ background: {STATUS_BG}; color: {STATUS_FG}; border: none; min-height: 22px; }}
QStatusBar::item {{ border: none; }}
QStatusBar QLabel {{ color: {STATUS_FG}; padding: 0 6px; font-size: {FONT_PT - 0.5}pt; }}
QStatusBar QToolButton {{
    background: transparent; color: {STATUS_FG}; border: none; border-radius: 0;
    padding: 1px 8px; font-size: {FONT_PT - 0.5}pt;
}}
QStatusBar QToolButton:hover {{ background: rgba(255, 255, 255, 0.12); }}

/* ---- menus ---- */
QMenuBar {{ background: {BACKGROUND}; color: {FOREGROUND}; border-bottom: 1px solid {BORDER}; }}
QMenuBar::item {{ padding: 4px 8px; border-radius: {RADIUS}px; background: transparent; }}
QMenuBar::item:selected {{ background: rgba(255, 255, 255, 0.1); }}
QMenu {{
    background: {CARD}; border: 1px solid #454545; border-radius: {RADIUS + 2}px; padding: 4px;
}}
QMenu::item {{ padding: 5px 26px 5px 14px; border-radius: {RADIUS}px; }}
QMenu::item:selected {{ background: {PRIMARY}; color: {PRIMARY_FG}; }}
QMenu::icon {{ padding-left: 8px; }}
QMenu::separator {{ height: 1px; background: #454545; margin: 4px 0; }}

QToolBar {{ background: {BACKGROUND}; border: none; spacing: 2px; padding: 2px; }}
QToolBar::separator {{ background: {BORDER_STRONG}; width: 1px; margin: 6px 4px; }}
QToolButton {{
    background: transparent; border: 1px solid transparent; border-radius: 5px; padding: 3px;
}}
QToolButton:hover {{ background: rgba(90, 93, 94, 0.31); }}
QToolButton:checked {{ background: rgba(90, 93, 94, 0.31); border-color: {PRIMARY}; }}

/* ---- controls ---- */
QPushButton {{
    background: {SECONDARY}; color: {FOREGROUND}; border: 1px solid {BORDER_STRONG};
    border-radius: {RADIUS}px; padding: 4px 12px; min-height: 16px;
}}
QPushButton:hover {{ background: {HOVER}; }}
QPushButton:pressed {{ background: #454545; }}
QPushButton:checked, QPushButton:default {{
    background: {PRIMARY}; color: {PRIMARY_FG}; border-color: {PRIMARY};
}}
QPushButton:checked:hover, QPushButton:default:hover {{ background: {PRIMARY_HOVER}; }}
QPushButton:disabled {{ background: {BACKGROUND}; color: {DISABLED}; border-color: {BORDER}; }}
QPushButton:focus {{ outline: none; }}

QLineEdit, QAbstractSpinBox, QComboBox, QTextEdit, QPlainTextEdit {{
    background: {INPUT}; color: {FOREGROUND}; border: 1px solid {BORDER_STRONG};
    border-radius: {RADIUS}px; padding: 3px 6px; min-height: 16px;
    selection-background-color: {SELECTION}; selection-color: {BRIGHT};
}}
QLineEdit:focus, QAbstractSpinBox:focus, QComboBox:focus, QTextEdit:focus,
QPlainTextEdit:focus {{ border-color: {PRIMARY}; }}
QLineEdit:disabled, QAbstractSpinBox:disabled, QComboBox:disabled {{
    color: {DISABLED}; background: {BACKGROUND}; border-color: {BORDER};
}}
QAbstractSpinBox {{ padding-left: 18px; padding-right: 18px; qproperty-alignment: AlignCenter; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
    subcontrol-origin: border; width: 16px; border: none; background: transparent;
}}
QAbstractSpinBox::up-button {{ subcontrol-position: top right; margin: 1px 1px 0 0; }}
QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; margin: 0 1px 1px 0; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{
    background: {HOVER}; border-radius: 3px;
}}
QAbstractSpinBox::up-arrow {{ image: url({_ASSETS}/arrow_up.svg); width: 9px; height: 9px; }}
QAbstractSpinBox::down-arrow {{ image: url({_ASSETS}/arrow_down.svg); width: 9px; height: 9px; }}
QComboBox {{ padding-right: 22px; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox::down-arrow {{ image: url({_ASSETS}/arrow_down.svg); width: 9px; height: 9px; }}
QComboBox QAbstractItemView {{
    background: {INPUT}; border: 1px solid {PRIMARY}; selection-background-color: {SELECTION};
    outline: none;
}}

QCheckBox {{ spacing: 6px; background: transparent; }}
QCheckBox::indicator {{
    width: 14px; height: 14px; border: 1px solid {BORDER_STRONG}; border-radius: 3px;
    background: {INPUT};
}}
QCheckBox::indicator:hover {{ border-color: {MUTED}; }}
QCheckBox::indicator:checked {{
    background: {PRIMARY}; border-color: {PRIMARY}; image: url({_ASSETS}/check.svg);
}}

/* group boxes render as flat side-bar sections (title + top divider, no card) */
QGroupBox {{
    background: transparent; border: none; border-top: 1px solid {BORDER}; border-radius: 0;
    margin-top: 0; padding: 26px 4px 8px 4px; font-weight: 700;
}}
QGroupBox::title {{
    subcontrol-origin: border; subcontrol-position: top left; left: 4px; top: 7px;
    padding: 0; color: {FOREGROUND}; background: transparent;
}}
QGroupBox > QWidget {{ font-weight: 400; }}
QFrame#card {{ background: {CARD}; border: none; }}
QFrame#card QLabel {{ background: transparent; }}

/* destructive action (Stop): tinted, not a solid red block */
QPushButton[danger="true"] {{
    background: {_rgba(DANGER, 0.12)}; color: {DANGER}; border-color: {_rgba(DANGER, 0.45)};
    font-weight: 700;
}}
QPushButton[danger="true"]:hover {{ background: {_rgba(DANGER, 0.22)}; }}
QPushButton[danger="true"]:pressed {{ background: {_rgba(DANGER, 0.32)}; }}
QPushButton[danger="true"]:disabled {{
    background: {_rgba(DANGER, 0.04)}; color: {_rgba(DANGER, 0.35)}; border-color: {_rgba(DANGER, 0.15)};
}}

QTableView {{
    background: {BACKGROUND}; alternate-background-color: {LIST_HOVER}; border: none;
    gridline-color: {BORDER}; selection-background-color: {SELECTION}; selection-color: {BRIGHT};
    outline: none;
}}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{
    background: {BACKGROUND}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER};
    padding: 4px; font-weight: 400;
}}
QTableCornerButton::section {{ background: {BACKGROUND}; border: none; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle {{ background: rgba(121, 121, 121, 0.4); border-radius: 0; margin: 0; }}
QScrollBar::handle:hover {{ background: rgba(100, 100, 100, 0.7); }}
QScrollBar::handle:vertical {{ min-height: 24px; }}
QScrollBar::handle:horizontal {{ min-width: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: {BACKGROUND}; border: none; }}

QProgressBar {{
    background: {SECONDARY}; border: none; border-radius: 2px; text-align: center;
    color: {FOREGROUND}; min-height: 10px;
}}
QProgressBar::chunk {{ background: {PRIMARY}; border-radius: 2px; }}

QToolTip {{
    background: #202020; color: {FOREGROUND}; border: 1px solid #454545;
    border-radius: {RADIUS}px; padding: 3px 6px;
}}
QDialog {{ background: {BACKGROUND}; }}
"""


def palette() -> QPalette:
    p = QPalette()
    for role, color in (
            (QPalette.Window, BACKGROUND), (QPalette.WindowText, FOREGROUND),
            (QPalette.Base, INPUT), (QPalette.AlternateBase, LIST_HOVER),
            (QPalette.Text, FOREGROUND), (QPalette.PlaceholderText, MUTED),
            (QPalette.Button, SECONDARY), (QPalette.ButtonText, FOREGROUND),
            (QPalette.Highlight, PRIMARY), (QPalette.HighlightedText, PRIMARY_FG),
            (QPalette.ToolTipBase, "#202020"), (QPalette.ToolTipText, FOREGROUND),
            (QPalette.Link, LINK), (QPalette.LinkVisited, LINK),
            (QPalette.BrightText, DANGER), (QPalette.Light, HOVER), (QPalette.Midlight, SECONDARY),
            (QPalette.Mid, BORDER_STRONG), (QPalette.Dark, BACKGROUND), (QPalette.Shadow, "#000000")):
        p.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor(DISABLED))
    return p


def muted(label: QLabel) -> QLabel:
    """Secondary text (field names, units) so values stand out."""
    label.setProperty("muted", True)
    return label


def danger(button):
    """Mark a QPushButton as a destructive action (see QPushButton[danger] above)."""
    button.setProperty("danger", True)
    return button


def heading(label: QLabel) -> QLabel:
    label.setProperty("heading", True)
    return label


def style_form(form: QFormLayout) -> QFormLayout:
    """Consistent spacing and muted field names for a QFormLayout (call after adding rows)."""
    form.setHorizontalSpacing(12)
    form.setVerticalSpacing(SPACING)
    form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    for row in range(form.rowCount()):
        item = form.itemAt(row, QFormLayout.LabelRole)
        if item and isinstance(item.widget(), QLabel):
            muted(item.widget())
    return form


def spaced(layout: QLayout, margins: int = 0) -> QLayout:
    layout.setSpacing(SPACING)
    layout.setContentsMargins(margins, margins, margins, margins)
    return layout


def load_font() -> str:
    """Register the bundled Noto Sans KR; returns the family to use."""
    fid = QFontDatabase.addApplicationFont(f"{_ASSETS}/fonts/NotoSansKR-VF.ttf")
    families = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
    return families[0] if families else FONT_FAMILY


class _DarkTitleBars(QObject):
    """Makes every top-level window's Windows title bar dark (DWM immersive dark mode;
    on Windows 11 the caption is also tinted to the background color)."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow():
            dark_title_bar(obj)
        return False


def dark_title_bar(window: QWidget) -> None:
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes
    hwnd = wintypes.HWND(int(window.winId()))
    dwm = ctypes.windll.dwmapi
    on = ctypes.c_int(1)
    for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (Win10 20H1+ / older builds)
        if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), ctypes.sizeof(on)) == 0:
            break
    c = QColor(BACKGROUND)
    colorref = ctypes.c_uint(c.red() | c.green() << 8 | c.blue() << 16)
    dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(colorref), ctypes.sizeof(colorref))  # Win11 caption


def apply(app: QApplication) -> None:
    app.setStyle("Fusion")
    font = QFont(load_font(), FONT_PT)
    font.setHintingPreference(QFont.PreferNoHinting)
    app.setFont(font)
    app.setPalette(palette())
    app.setStyleSheet(STYLESHEET)
    app._dark_title_bars = _DarkTitleBars(app)  # keep a reference
    app.installEventFilter(app._dark_title_bars)
