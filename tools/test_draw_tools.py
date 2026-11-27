"""Headless test of ImageView drawing tools with simulated mouse input (no hardware)."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from scanner.gui.image_view import TOOL_CIRCLE_3PT, TOOL_CIRCLE_DRAG, TOOL_SELECT, ImageView

app = QApplication(sys.argv)
v = ImageView()
v.resize(1000, 600)
v.show()
v.set_frame(np.zeros((1080, 1920, 3), np.uint8))
QTest.qWait(50)
v.fit()
vp = v.viewport()


def vpt(x, y) -> QPoint:
    return v.mapFromScene(QPointF(x, y))


def drag(a, b, steps=10):
    QTest.mousePress(vp, Qt.LeftButton, Qt.NoModifier, a)
    for i in range(1, steps + 1):
        p = a + (b - a) * i / steps
        QTest.mouseMove(vp, p)
    QTest.mouseRelease(vp, Qt.LeftButton, Qt.NoModifier, b)


print("scale:", v.transform().m11())

v.set_tool(TOOL_CIRCLE_DRAG)
drag(vpt(500, 500), vpt(700, 500))
print("drag circle:", [(c.center.x(), c.center.y(), c.radius) for c in v.circles])

v.set_tool(TOOL_CIRCLE_3PT)
for x, y in ((1200, 500), (1400, 300), (1600, 500)):
    QTest.mouseClick(vp, Qt.LeftButton, Qt.NoModifier, vpt(x, y))
print("3pt circle:", [(round(c.center.x()), round(c.center.y()), round(c.radius)) for c in v.circles])

v.set_tool(TOOL_SELECT)
c = v.circles[0]
# move by dragging the center marker
drag(vpt(500, 500), vpt(550, 550))
print("after move:", c.center.x(), c.center.y(), c.radius)
# resize by dragging rim (outer side of rim, just outside radius)
cx, cy, r = c.center.x(), c.center.y(), c.radius
drag(vpt(cx + r + 6, cy), vpt(cx + r + 100, cy))
print("after resize (outer rim):", c.center.x(), c.center.y(), c.radius)
cx, cy, r = c.center.x(), c.center.y(), c.radius
drag(vpt(cx + r - 6, cy), vpt(cx + r - 50, cy))
print("after resize (inner rim):", c.center.x(), c.center.y(), c.radius)
