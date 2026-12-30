"""Toolbar icons drawn with QPainter (no external image files)."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

from scanner.gui import theme

SIZE = 64
FG = QColor("#d8d9dd")
ACCENT = QColor(theme.PRIMARY)
RED = QColor(theme.DANGER)
BG = QColor(theme.BACKGROUND)


def _icon(draw) -> QIcon:
    pm = QPixmap(SIZE, SIZE)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    draw(p)
    p.end()
    return QIcon(pm)


def _pen(color: QColor = FG, width: float = 4, style=Qt.SolidLine) -> QPen:
    pen = QPen(color, width, style)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    return pen


def _dot(p: QPainter, x: float, y: float, color: QColor, r: float = 5) -> None:
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(color))
    p.drawEllipse(QPointF(x, y), r, r)


def select_icon() -> QIcon:
    def draw(p):
        arrow = QPolygonF([QPointF(14, 6), QPointF(14, 50), QPointF(25, 39), QPointF(33, 57),
                           QPointF(41, 53), QPointF(33, 36), QPointF(48, 36)])
        p.setPen(_pen(BG, 3))
        p.setBrush(QBrush(FG))
        p.drawPolygon(arrow)
    return _icon(draw)


def circle_drag_icon() -> QIcon:
    def draw(p):
        p.setPen(_pen(ACCENT, 4))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(32, 32), 24, 24)
        p.setPen(_pen(FG, 3, Qt.DashLine))
        p.drawLine(QPointF(32, 32), QPointF(49, 15))
        _dot(p, 32, 32, FG)
        _dot(p, 49, 15, RED)
    return _icon(draw)


def circle_3pt_icon() -> QIcon:
    def draw(p):
        p.setPen(_pen(ACCENT, 4))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(32, 32), 24, 24)
        for x, y in ((8, 32), (44, 11.2), (44, 52.8)):
            _dot(p, x, y, RED, 6)
    return _icon(draw)


def delete_icon() -> QIcon:
    def draw(p):
        p.setPen(_pen(ACCENT, 3, Qt.DashLine))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(28, 28), 20, 20)
        p.setPen(_pen(RED, 6))
        p.drawLine(QPointF(38, 38), QPointF(56, 56))
        p.drawLine(QPointF(56, 38), QPointF(38, 56))
    return _icon(draw)


def clear_icon() -> QIcon:
    def draw(p):
        p.setPen(_pen(FG, 4))
        p.setBrush(Qt.NoBrush)
        # trash can
        p.drawLine(QPointF(12, 16), QPointF(52, 16))
        p.drawLine(QPointF(26, 16), QPointF(28, 9))
        p.drawLine(QPointF(28, 9), QPointF(36, 9))
        p.drawLine(QPointF(36, 9), QPointF(38, 16))
        path = QPainterPath(QPointF(17, 16))
        path.lineTo(20, 56)
        path.lineTo(44, 56)
        path.lineTo(47, 16)
        p.drawPath(path)
        for x in (26, 32, 38):
            p.drawLine(QPointF(x, 24), QPointF(x, 48))
    return _icon(draw)


def fit_icon() -> QIcon:
    def draw(p):
        p.setPen(_pen(FG, 4))
        p.setBrush(Qt.NoBrush)
        for sx, sy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
            cx, cy = 32 - sx * 22, 32 - sy * 22
            p.drawLine(QPointF(cx, cy), QPointF(cx + sx * 12, cy))
            p.drawLine(QPointF(cx, cy), QPointF(cx, cy + sy * 12))
        p.setPen(_pen(ACCENT, 3))
        p.drawRect(QRectF(22, 24, 20, 16))
    return _icon(draw)


def crosshair_icon() -> QIcon:
    def draw(p):
        p.setPen(_pen(RED, 3))
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(32, 6), QPointF(32, 58))
        p.drawLine(QPointF(6, 32), QPointF(58, 32))
        p.drawEllipse(QPointF(32, 32), 14, 14)
    return _icon(draw)


def _floppy(p: QPainter) -> None:
    p.setPen(_pen(FG, 4))
    p.setBrush(Qt.NoBrush)
    path = QPainterPath(QPointF(10, 10))
    path.lineTo(46, 10)
    path.lineTo(54, 18)
    path.lineTo(54, 54)
    path.lineTo(10, 54)
    path.closeSubpath()
    p.drawPath(path)
    p.drawRect(QRectF(20, 10, 22, 14))
    p.drawRect(QRectF(18, 34, 28, 20))


def save_icon() -> QIcon:
    return _icon(_floppy)


def save_spectrum_icon() -> QIcon:
    def draw(p):
        _floppy(p)
        p.setPen(_pen(ACCENT, 4))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF([QPointF(30, 58), QPointF(38, 50), QPointF(44, 30),
                                  QPointF(50, 54), QPointF(56, 44), QPointF(62, 48)]))
    return _icon(draw)


def plot_home_icon() -> QIcon:
    def draw(p):
        p.setPen(_pen(FG, 3))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF([QPointF(8, 18), QPointF(8, 54), QPointF(56, 54)]))
        p.drawLine(QPointF(18, 42), QPointF(28, 32))
        p.drawLine(QPointF(28, 32), QPointF(38, 42))
        p.drawLine(QPointF(38, 42), QPointF(48, 25))
        p.drawLine(QPointF(48, 25), QPointF(48, 35))
        p.drawLine(QPointF(48, 25), QPointF(39, 28))
    return _icon(draw)


def plot_x_axis_icon() -> QIcon:
    def draw(p):
        p.setPen(_pen(FG, 3))
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(8, 32), QPointF(56, 32))
        p.drawPolyline(QPolygonF([QPointF(8, 32), QPointF(18, 24)]))
        p.drawPolyline(QPolygonF([QPointF(8, 32), QPointF(18, 40)]))
        p.drawPolyline(QPolygonF([QPointF(56, 32), QPointF(46, 24)]))
        p.drawPolyline(QPolygonF([QPointF(56, 32), QPointF(46, 40)]))
        p.drawLine(QPointF(32, 24), QPointF(32, 40))
    return _icon(draw)


def plot_y_axis_icon() -> QIcon:
    def draw(p):
        p.setPen(_pen(FG, 3))
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(32, 56), QPointF(32, 8))
        p.drawPolyline(QPolygonF([QPointF(32, 8), QPointF(24, 18)]))
        p.drawPolyline(QPolygonF([QPointF(32, 8), QPointF(40, 18)]))
        p.drawPolyline(QPolygonF([QPointF(32, 56), QPointF(24, 46)]))
        p.drawPolyline(QPolygonF([QPointF(32, 56), QPointF(40, 46)]))
        p.drawLine(QPointF(24, 32), QPointF(40, 32))
    return _icon(draw)


def plot_log_icon() -> QIcon:
    def draw(p):
        p.setPen(_pen(FG, 3))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF([QPointF(8, 8), QPointF(8, 56), QPointF(58, 56)]))
        p.drawPolyline(QPolygonF([QPointF(13, 48), QPointF(20, 37), QPointF(29, 28),
                                  QPointF(40, 21), QPointF(54, 15)]))
    return _icon(draw)


def save_overlay_icon() -> QIcon:
    def draw(p):
        _floppy(p)
        p.setPen(_pen(ACCENT, 4))
        p.setBrush(QBrush(BG))
        p.drawEllipse(QPointF(46, 46), 13, 13)
    return _icon(draw)


# -- activity bar (VS Code style: thin monochrome outlines, gray when off, white when on) --
def _activity_icon(draw) -> QIcon:
    """`draw(painter, color)`; returns an icon whose checked/hovered state is brighter."""
    icon = QIcon()
    for color, mode, state in ((theme.ICON, QIcon.Normal, QIcon.Off),
                               (theme.BRIGHT, QIcon.Active, QIcon.Off),
                               (theme.BRIGHT, QIcon.Normal, QIcon.On),
                               (theme.BRIGHT, QIcon.Active, QIcon.On)):
        pm = QPixmap(SIZE, SIZE)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        draw(p, QColor(color))
        p.end()
        icon.addPixmap(pm, mode, state)
    return icon


def activity_camera_icon() -> QIcon:
    def draw(p, c):
        p.setPen(_pen(c, 3.5))
        p.setBrush(Qt.NoBrush)
        body = QPainterPath()
        body.addRoundedRect(QRectF(6, 18, 52, 36), 6, 6)
        p.drawPath(body)
        p.drawPolyline(QPolygonF([QPointF(20, 18), QPointF(25, 10), QPointF(39, 10),
                                  QPointF(44, 18)]))
        p.drawEllipse(QPointF(32, 36), 10, 10)
    return _activity_icon(draw)


def activity_spectrum_icon() -> QIcon:
    def draw(p, c):
        p.setPen(_pen(c, 3.5))
        p.setBrush(Qt.NoBrush)
        p.drawPolyline(QPolygonF([QPointF(8, 8), QPointF(8, 56), QPointF(58, 56)]))
        p.drawPolyline(QPolygonF([QPointF(14, 48), QPointF(22, 44), QPointF(28, 30),
                                  QPointF(33, 14), QPointF(38, 32), QPointF(44, 42),
                                  QPointF(56, 46)]))
    return _activity_icon(draw)


def activity_mapping_icon() -> QIcon:
    """3 x 3 heatmap cells, the brighter ones filled."""
    def draw(p, c):
        p.setPen(_pen(c, 3))
        hot = {(1, 1): 1.0, (0, 1): 0.45, (1, 0): 0.45, (2, 1): 0.45, (1, 2): 0.45}
        for i in range(3):
            for j in range(3):
                fill = QColor(c)
                fill.setAlphaF(hot.get((i, j), 0.0))
                p.setBrush(QBrush(fill) if (i, j) in hot else Qt.NoBrush)
                p.drawRoundedRect(QRectF(8 + i * 17, 8 + j * 17, 14, 14), 2.5, 2.5)
    return _activity_icon(draw)


def activity_gap_icon() -> QIcon:
    """Fiber (top) over a sample surface (bottom) with the gap between them."""
    def draw(p, c):
        p.setPen(_pen(c, 3.5))
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(14, 10), QPointF(50, 10))
        p.drawLine(QPointF(14, 54), QPointF(50, 54))
        p.drawLine(QPointF(32, 17), QPointF(32, 47))
        for tip, a, b in (((32, 17), (26, 23), (38, 23)), ((32, 47), (26, 41), (38, 41))):
            p.drawPolyline(QPolygonF([QPointF(*a), QPointF(*tip), QPointF(*b)]))
    return _activity_icon(draw)


def activity_laser_icon() -> QIcon:
    """Laser diode: a package with a beam leaving to the right."""
    def draw(p, c):
        p.setPen(_pen(c, 3.5))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(6, 20, 24, 24), 3, 3)
        p.drawLine(QPointF(30, 32), QPointF(58, 32))
        p.drawLine(QPointF(40, 22), QPointF(52, 28))
        p.drawLine(QPointF(40, 42), QPointF(52, 36))
    return _activity_icon(draw)


def activity_stage_icon() -> QIcon:
    def draw(p, c):
        p.setPen(_pen(c, 3.5))
        p.setBrush(Qt.NoBrush)
        p.drawLine(QPointF(32, 6), QPointF(32, 58))
        p.drawLine(QPointF(6, 32), QPointF(58, 32))
        for tip, a, b in (((32, 6), (25, 13), (39, 13)), ((32, 58), (25, 51), (39, 51)),
                          ((6, 32), (13, 25), (13, 39)), ((58, 32), (51, 25), (51, 39))):
            p.drawPolyline(QPolygonF([QPointF(*a), QPointF(*tip), QPointF(*b)]))
    return _activity_icon(draw)


def activity_settings_icon() -> QIcon:
    def draw(p, c):
        p.setPen(_pen(c, 3.5))
        p.setBrush(Qt.NoBrush)
        teeth = QPolygonF()
        for i in range(32):  # 8 teeth: alternate outer/inner radius in 4-step groups
            r = 26 if i % 4 in (0, 1) else 19
            a = math.radians(i * 360 / 32 + 5.6)
            teeth.append(QPointF(32 + r * math.cos(a), 32 + r * math.sin(a)))
        p.drawPolygon(teeth)
        p.drawEllipse(QPointF(32, 32), 8, 8)
    return _activity_icon(draw)


def close_icon() -> QIcon:
    def draw(p):
        p.setPen(_pen(QColor(theme.FOREGROUND), 4))
        p.drawLine(QPointF(18, 18), QPointF(46, 46))
        p.drawLine(QPointF(46, 18), QPointF(18, 46))
    return _icon(draw)


def chevron_icon(down: bool) -> QIcon:
    """Section header twisty (▸ collapsed / ▾ expanded)."""
    def draw(p):
        p.setPen(_pen(QColor(theme.FOREGROUND), 5))
        pts = ((22, 26), (32, 38), (42, 26)) if down else ((26, 20), (38, 32), (26, 44))
        p.drawPolyline(QPolygonF([QPointF(*pt) for pt in pts]))
    return _icon(draw)


# -- button / menu icons (single color line icons, VS Code codicon style) ------------------
BUTTON_FG = "#d4d4d4"


def _line(p: QPainter, c: QColor, width: float = 5) -> None:
    p.setPen(_pen(c, width))
    p.setBrush(Qt.NoBrush)


def _poly(*pts) -> QPolygonF:
    return QPolygonF([QPointF(x, y) for x, y in pts])


def _draw_refresh(p, c):
    _line(p, c)
    p.drawArc(QRectF(12, 12, 40, 40), 60 * 16, 290 * 16)
    p.drawPolyline(_poly((44, 6), (44, 18), (32, 18)))


def _draw_plug(p, c):
    _line(p, c)
    p.drawLine(QPointF(24, 6), QPointF(24, 18))
    p.drawLine(QPointF(40, 6), QPointF(40, 18))
    path = QPainterPath(QPointF(14, 18))
    path.lineTo(50, 18)
    path.lineTo(50, 30)
    path.cubicTo(50, 40, 42, 46, 32, 46)
    path.cubicTo(22, 46, 14, 40, 14, 30)
    path.closeSubpath()
    p.drawPath(path)
    p.drawLine(QPointF(32, 46), QPointF(32, 58))


def _draw_unplug(p, c):
    _draw_plug(p, c)
    p.drawLine(QPointF(8, 56), QPointF(56, 8))


def _draw_play(p, c):
    p.setPen(_pen(c, 3))
    p.setBrush(QBrush(c))
    p.drawPolygon(_poly((18, 10), (52, 32), (18, 54)))


def _draw_pause(p, c):
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(c))
    p.drawRoundedRect(QRectF(15, 10, 11, 44), 2.5, 2.5)
    p.drawRoundedRect(QRectF(38, 10, 11, 44), 2.5, 2.5)


def _draw_stop(p, c):
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(c))
    p.drawRoundedRect(QRectF(13, 13, 38, 38), 5, 5)


def _draw_home(p, c):
    _line(p, c)
    p.drawPolyline(_poly((6, 32), (32, 8), (58, 32)))
    p.drawPolyline(_poly((14, 26), (14, 56), (50, 56), (50, 26)))
    p.drawPolyline(_poly((26, 56), (26, 40), (38, 40), (38, 56)))


def _draw_power(p, c):
    _line(p, c)
    p.drawArc(QRectF(10, 12, 44, 44), 120 * 16, -240 * 16)
    p.drawLine(QPointF(32, 6), QPointF(32, 30))


def _draw_flash(p, c):
    _line(p, c, 4.5)
    p.drawPolygon(_poly((36, 4), (14, 36), (30, 36), (26, 60), (50, 26), (34, 26)))


def _draw_target(p, c):
    _line(p, c)
    p.drawEllipse(QPointF(32, 32), 20, 20)
    for a, b in (((32, 4), (32, 16)), ((32, 48), (32, 60)), ((4, 32), (16, 32)),
                 ((48, 32), (60, 32))):
        p.drawLine(QPointF(*a), QPointF(*b))
    _dot(p, 32, 32, c, 5)


def _draw_check(p, c):
    _line(p, c, 6)
    p.drawPolyline(_poly((10, 34), (25, 49), (54, 16)))


def _draw_save(p, c):
    _line(p, c, 4.5)
    path = QPainterPath(QPointF(10, 10))
    for x, y in ((46, 10), (54, 18), (54, 54), (10, 54)):
        path.lineTo(x, y)
    path.closeSubpath()
    p.drawPath(path)
    p.drawRect(QRectF(20, 10, 22, 13))
    p.drawRect(QRectF(18, 35, 28, 19))


def _draw_folder(p, c):
    _line(p, c, 4.5)
    path = QPainterPath(QPointF(6, 50))
    for x, y in ((6, 14), (24, 14), (30, 20), (58, 20), (58, 50)):
        path.lineTo(x, y)
    path.closeSubpath()
    p.drawPath(path)
    p.drawLine(QPointF(6, 28), QPointF(58, 28))


def _triangle(p, c, tip_x, direction):
    p.setPen(_pen(c, 2.5))
    p.setBrush(QBrush(c))
    back = tip_x - direction * 20
    p.drawPolygon(_poly((tip_x, 32), (back, 16), (back, 48)))


def _draw_left(p, c):
    _triangle(p, c, 20, -1)


def _draw_right(p, c):
    _triangle(p, c, 44, 1)


def _draw_left2(p, c):
    _triangle(p, c, 8, -1)
    _triangle(p, c, 30, -1)


def _draw_right2(p, c):
    _triangle(p, c, 34, 1)
    _triangle(p, c, 56, 1)


def _draw_key(p, c):
    _line(p, c)
    p.drawEllipse(QPointF(20, 42), 12, 12)
    p.drawLine(QPointF(29, 33), QPointF(56, 6))
    p.drawLine(QPointF(46, 16), QPointF(54, 24))
    p.drawLine(QPointF(39, 23), QPointF(45, 29))


def _draw_download(p, c):
    _line(p, c)
    p.drawLine(QPointF(32, 6), QPointF(32, 40))
    p.drawPolyline(_poly((18, 27), (32, 41), (46, 27)))
    p.drawPolyline(_poly((8, 44), (8, 56), (56, 56), (56, 44)))


def _draw_info(p, c):
    _line(p, c)
    p.drawEllipse(QPointF(32, 32), 25, 25)
    p.drawLine(QPointF(32, 29), QPointF(32, 46))
    _dot(p, 32, 19, c, 3.5)


def _draw_drop(p, c):
    _line(p, c, 4.5)
    path = QPainterPath(QPointF(32, 6))
    path.cubicTo(32, 6, 12, 30, 12, 40)
    path.cubicTo(12, 51, 21, 58, 32, 58)
    path.cubicTo(43, 58, 52, 51, 52, 40)
    path.cubicTo(52, 30, 32, 6, 32, 6)
    p.drawPath(path)


_DRAW = {
    "refresh": _draw_refresh, "plug": _draw_plug, "unplug": _draw_unplug, "play": _draw_play,
    "pause": _draw_pause, "stop": _draw_stop, "home": _draw_home, "power": _draw_power,
    "flash": _draw_flash, "target": _draw_target, "check": _draw_check, "save": _draw_save,
    "folder": _draw_folder, "left": _draw_left, "right": _draw_right, "left2": _draw_left2,
    "right2": _draw_right2, "key": _draw_key, "download": _draw_download, "info": _draw_info,
    "drop": _draw_drop,
}
_cache: dict[tuple[str, str], QIcon] = {}


def ui(name: str, color: str = BUTTON_FG) -> QIcon:
    """Small line icon for buttons and menus, e.g. ui("refresh"), ui("stop", theme.DANGER).
    Qt derives the dimmed disabled look from it."""
    key = (name, color)
    if key not in _cache:
        draw = _DRAW[name]
        _cache[key] = _icon(lambda p: draw(p, QColor(color)))
    return _cache[key]


def set_icon(button, name: str, color: str = BUTTON_FG):
    """Give a QPushButton / QToolButton an icon; returns the button (chainable)."""
    button.setIcon(ui(name, color))
    return button
