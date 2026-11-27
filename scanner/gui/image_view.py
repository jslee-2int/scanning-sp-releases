"""Zoomable image view with circle drawing / measurement tools."""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QImage, QPainter, QPainterPath, QPainterPathStroker,
                           QPen, QPixmap)
from PySide6.QtWidgets import (QGraphicsEllipseItem, QGraphicsItem, QGraphicsLineItem,
                               QGraphicsPixmapItem, QGraphicsScene, QGraphicsSimpleTextItem,
                               QGraphicsView)

from scanner.gui import theme

TOOL_SELECT = "select"
TOOL_CIRCLE_DRAG = "circle_drag"    # press at center, drag to radius
TOOL_CIRCLE_3PT = "circle_3pt"      # click three points on the circumference

CIRCLE_COLORS = ["#00e5ff", "#ffea00", "#ff4081", "#76ff03", "#ff9100", "#e040fb"]


def frame_to_qimage(frame: np.ndarray) -> QImage:
    h, w = frame.shape[:2]
    if frame.ndim == 2 or frame.shape[2] == 1:
        return QImage(frame.data, w, h, frame.strides[0], QImage.Format_Grayscale8).copy()
    return QImage(frame.data, w, h, frame.strides[0], QImage.Format_BGR888).copy()


def circle_from_3_points(p1: QPointF, p2: QPointF, p3: QPointF) -> tuple[QPointF, float] | None:
    ax, ay, bx, by, cx, cy = p1.x(), p1.y(), p2.x(), p2.y(), p3.x(), p3.y()
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-9:
        return None  # collinear
    a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
    ux = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
    uy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
    return QPointF(ux, uy), math.hypot(ax - ux, ay - uy)


class CircleItem(QGraphicsEllipseItem):
    """Movable circle; drag the rim to resize. Position = center in image pixels."""

    RIM_TOLERANCE_PX = 8  # in screen pixels

    def __init__(self, view: "ImageView", index: int, center: QPointF, radius: float):
        super().__init__()
        self.view = view
        self.index = index
        self.color = QColor(CIRCLE_COLORS[(index - 1) % len(CIRCLE_COLORS)])
        pen = QPen(self.color, 2)
        pen.setCosmetic(True)
        self.setPen(pen)
        self.setBrush(Qt.NoBrush)
        self.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIsSelectable
                      | QGraphicsItem.ItemSendsGeometryChanges)
        self.setAcceptHoverEvents(True)

        self._cross = []
        for _ in range(2):
            line = QGraphicsLineItem(self)
            line.setPen(pen)
            self._cross.append(line)
        self.label = QGraphicsSimpleTextItem(self)
        self.label.setBrush(QBrush(self.color))
        self.label.setFlag(QGraphicsItem.ItemIgnoresTransformations)
        self._resizing = False

        self.setPos(center)
        self.set_radius(radius)

    @property
    def radius(self) -> float:
        return self.rect().width() / 2

    @property
    def center(self) -> QPointF:
        return self.pos()

    def set_radius(self, r: float) -> None:
        r = max(r, 1.0)
        self.setRect(QRectF(-r, -r, 2 * r, 2 * r))
        c = min(r * 0.15, 10.0)
        self._cross[0].setLine(-c, 0, c, 0)
        self._cross[1].setLine(0, -c, 0, c)
        self.update_label()

    def update_label(self) -> None:
        self.label.setText(self.view.describe_circle(self))
        self.label.setPos(self.radius * 0.72, -self.radius * 0.72)
        self.view.circles_changed.emit()

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionHasChanged:
            self.update_label()
        return super().itemChange(change, value)

    def _px(self) -> float:
        """One screen pixel in image pixels at the current zoom."""
        return 1.0 / max(self.view.transform().m11(), 1e-6)

    def _marker_radius(self) -> float:
        # keep the center grab zone inside the rim zone so small circles stay resizable
        c = max(self.radius * 0.15, 6.0 * self._px())
        return max(min(c, self.radius - self.RIM_TOLERANCE_PX * self._px()), 0.0)

    def zoom_changed(self) -> None:
        self.prepareGeometryChange()  # hit zones are defined in screen pixels

    def boundingRect(self) -> QRectF:
        r = self.radius + (self.RIM_TOLERANCE_PX + 2) * self._px()
        return QRectF(-r, -r, 2 * r, 2 * r)

    def _on_rim(self, scene_pos: QPointF) -> bool:
        d = math.hypot(scene_pos.x() - self.pos().x(), scene_pos.y() - self.pos().y())
        tol = self.RIM_TOLERANCE_PX * self._px()
        return abs(d - self.radius) <= tol and d > self._marker_radius()

    def hoverMoveEvent(self, event):
        self.setCursor(Qt.SizeFDiagCursor if self._on_rim(event.scenePos()) else Qt.SizeAllCursor)
        super().hoverMoveEvent(event)

    def mousePressEvent(self, event):
        self._resizing = event.button() == Qt.LeftButton and self._on_rim(event.scenePos())
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._resizing:
            p = event.scenePos()
            self.set_radius(math.hypot(p.x() - self.pos().x(), p.y() - self.pos().y()))
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._resizing = False
        super().mouseReleaseEvent(event)

    def shape(self):
        # only the rim and the center marker are clickable, so the image under it stays usable
        path = QPainterPath()
        path.addEllipse(self.rect())
        stroker = QPainterPathStroker()
        stroker.setWidth(2 * self.RIM_TOLERANCE_PX * self._px())
        out = stroker.createStroke(path)
        c = max(self.radius * 0.15, 6.0 * self._px())
        out.addEllipse(QPointF(0, 0), c, c)
        return out


class ImageView(QGraphicsView):
    mouse_moved = Signal(float, float)       # image pixel coordinates
    circles_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.Antialiasing)
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setDragMode(QGraphicsView.RubberBandDrag)
        self.setMouseTracking(True)
        self.setBackgroundBrush(QColor(theme.CARD))
        self.setFrameShape(QGraphicsView.NoFrame)

        self.pixmap_item = QGraphicsPixmapItem()
        self.pixmap_item.setZValue(-10)
        self.scene().addItem(self.pixmap_item)

        self.crosshair = [QGraphicsLineItem(), QGraphicsLineItem()]
        pen = QPen(QColor(255, 0, 0, 160), 1, Qt.DashLine)
        pen.setCosmetic(True)
        for line in self.crosshair:
            line.setPen(pen)
            line.setZValue(-5)
            line.setVisible(False)
            self.scene().addItem(line)

        self.tool = TOOL_SELECT
        self.um_per_px = 0.0  # 0 = uncalibrated
        self.circles: list[CircleItem] = []
        self._next_index = 1
        self._drawing: CircleItem | None = None
        self._points: list[QPointF] = []
        self._point_marks: list[QGraphicsEllipseItem] = []
        self._pan_start = None
        self._first_frame = True
        self._auto_fit = True

    # -- image ----------------------------------------------------------------
    def set_frame(self, frame: np.ndarray) -> None:
        img = frame_to_qimage(frame)
        self.pixmap_item.setPixmap(QPixmap.fromImage(img))
        rect = QRectF(0, 0, img.width(), img.height())
        if self.sceneRect() != rect:
            self.setSceneRect(rect)
            self._update_crosshair()
        if self._first_frame and self.isVisible():  # fitting a hidden view uses a bogus size
            self._first_frame = False
            self.fit()

    def fit(self) -> None:
        """Fit the image to the view; stays fitted on resize until the user zooms."""
        self._auto_fit = True
        if not self.pixmap_item.pixmap().isNull():
            self.fitInView(self.pixmap_item, Qt.KeepAspectRatio)
            self._zoom_changed()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._auto_fit:
            self.fit()

    def _zoom_changed(self) -> None:
        for c in self.circles:
            c.zoom_changed()

    def set_crosshair(self, on: bool) -> None:
        for line in self.crosshair:
            line.setVisible(on)
        self._update_crosshair()

    def _update_crosshair(self) -> None:
        r = self.sceneRect()
        self.crosshair[0].setLine(r.left(), r.center().y(), r.right(), r.center().y())
        self.crosshair[1].setLine(r.center().x(), r.top(), r.center().x(), r.bottom())

    # -- tools ------------------------------------------------------------------
    def set_tool(self, tool: str) -> None:
        self.tool = tool
        self._cancel_points()
        self.setDragMode(QGraphicsView.RubberBandDrag if tool == TOOL_SELECT
                         else QGraphicsView.NoDrag)
        self.viewport().setCursor(Qt.ArrowCursor if tool == TOOL_SELECT else Qt.CrossCursor)

    def set_scale(self, um_per_px: float) -> None:
        self.um_per_px = um_per_px
        for c in self.circles:
            c.update_label()

    def describe_circle(self, c: CircleItem) -> str:
        d_px = 2 * c.radius
        text = f"#{c.index}  Ø {d_px:.1f}px"
        if self.um_per_px > 0:
            text += f" ({d_px * self.um_per_px:.2f}µm)"
        return text

    def add_circle(self, center: QPointF, radius: float) -> CircleItem:
        c = CircleItem(self, self._next_index, center, radius)
        self._next_index += 1
        self.scene().addItem(c)
        self.circles.append(c)
        self.circles_changed.emit()
        return c

    def delete_selected(self) -> None:
        for c in [c for c in self.circles if c.isSelected()]:
            self.remove_circle(c)

    def remove_circle(self, c: CircleItem) -> None:
        self.circles.remove(c)
        self.scene().removeItem(c)
        self.circles_changed.emit()

    def clear_circles(self) -> None:
        for c in list(self.circles):
            self.scene().removeItem(c)
        self.circles.clear()
        self._next_index = 1
        self.circles_changed.emit()

    def _cancel_points(self) -> None:
        for m in self._point_marks:
            self.scene().removeItem(m)
        self._point_marks.clear()
        self._points.clear()
        if self._drawing is not None:
            self.remove_circle(self._drawing)
            self._drawing = None

    def _add_point_mark(self, p: QPointF) -> None:
        r = 4 / max(self.transform().m11(), 1e-6)
        pen = QPen(QColor("#ffffff"), 1)
        pen.setCosmetic(True)
        m = self.scene().addEllipse(p.x() - r, p.y() - r, 2 * r, 2 * r, pen, QBrush(QColor("#ff1744")))
        self._point_marks.append(m)

    # -- mouse ------------------------------------------------------------------
    def wheelEvent(self, event):
        factor = 1.25 if event.angleDelta().y() > 0 else 1 / 1.25
        self.scale(factor, factor)
        self._auto_fit = False
        self._zoom_changed()

    def mousePressEvent(self, event):
        if event.button() in (Qt.MiddleButton, Qt.RightButton):
            self._pan_start = event.position()
            self.viewport().setCursor(Qt.ClosedHandCursor)
            return
        p = self.mapToScene(event.position().toPoint())
        if event.button() == Qt.LeftButton and self.tool == TOOL_CIRCLE_DRAG:
            self._drawing = self.add_circle(p, 1.0)
            return
        if event.button() == Qt.LeftButton and self.tool == TOOL_CIRCLE_3PT:
            self._points.append(p)
            self._add_point_mark(p)
            if len(self._points) == 3:
                res = circle_from_3_points(*self._points)
                self._cancel_points()
                if res is not None:
                    self.add_circle(*res)
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        p = self.mapToScene(event.position().toPoint())
        self.mouse_moved.emit(p.x(), p.y())
        if self._pan_start is not None:
            delta = event.position() - self._pan_start
            self._pan_start = event.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - int(delta.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(delta.y()))
            return
        if self._drawing is not None:
            c = self._drawing.pos()
            self._drawing.set_radius(math.hypot(p.x() - c.x(), p.y() - c.y()))
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._pan_start is not None and event.button() in (Qt.MiddleButton, Qt.RightButton):
            self._pan_start = None
            self.viewport().setCursor(Qt.ArrowCursor if self.tool == TOOL_SELECT else Qt.CrossCursor)
            return
        if self._drawing is not None:
            c = self._drawing
            self._drawing = None
            if c.radius < 2:  # a click without drag
                self.remove_circle(c)
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.delete_selected()
        elif event.key() == Qt.Key_Escape:
            self._cancel_points()
            self.scene().clearSelection()
        else:
            super().keyPressEvent(event)
