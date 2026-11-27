"""Headless GUI smoke test: opens camera + stage (read-only), draws circles, then exits."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


from PySide6.QtCore import QPointF, QTimer
from PySide6.QtWidgets import QApplication

from scanner.gui.image_view import circle_from_3_points
from scanner.gui.main_window import MainWindow

app = QApplication(sys.argv)
win = MainWindow()
win.show()

win.stage_panel.connect_stage()
win.camera_panel.open_camera()


def check():
    print("stage axes:", [c.axis.name for c in win.stage_panel.cards])
    for c in win.stage_panel.cards:
        print(f"  {c.axis.name}: pos={c.pos_label.text()} "
              + " ".join(f"{k}={int(led.text() and led.styleSheet().find('#3a3a3a') < 0)}"
                         for k, led in c.leds.items()))
    f = win.camera_panel.last_frame
    print("camera frame:", None if f is None else f.shape, win.camera_panel.fps_label.text())

    v = win.view
    v.add_circle(QPointF(500, 400), 120)
    center, r = circle_from_3_points(QPointF(0, 100), QPointF(100, 0), QPointF(200, 100))
    print("3pt circle:", (center.x(), center.y()), r)
    v.add_circle(center, r)
    win.scale_spin.setValue(2.5)
    print("table rows:", win.circle_table.rowCount(),
          [win.circle_table.item(0, i).text() for i in range(5)])
    print("label:", v.circles[0].label.text())
    app.quit()


QTimer.singleShot(3000, check)
app.exec()
win.close_without_asking()  # no "종료할까요?" box in an unattended run
print("closed OK")
