"""Saved stage positions (정렬 시작 / 로딩) with fake moving axes (offscreen, no hardware).

    .venv\\Scripts\\python.exe tools\\test_positions.py [--shot]
"""
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv)
from scanner.devices.thorlabs_xa import StatusBit  # noqa: E402
from scanner.gui import stage_panel, theme  # noqa: E402

theme.apply(app)
_ini = str(Path(tempfile.mkdtemp()) / "s.ini")
stage_panel.QSettings = lambda *_, **__: QSettings(_ini, QSettings.IniFormat)
failures = []


def check(cond, text):
    print(("  ok   " if cond else "  FAIL ") + text)
    if not cond:
        failures.append(text)


log = []  # (axis, target) in command order


class FakeAxis:
    """Moves at 20 mm/s (a 1 mm move takes 50 ms + 50 ms settle)."""
    unit_name = "mm"

    def __init__(self, name, pos):
        self.name, self._from, self._to, self._t0, self._dur = name, pos, pos, 0.0, 0.0

    def _pos(self):
        f = 1.0 if self._dur <= 0 else min(1.0, (time.monotonic() - self._t0) / self._dur)
        return self._from + (self._to - self._from) * f

    def move_to(self, pos, wait_ms=0):
        log.append((self.name, round(pos, 6)))
        self._from, self._to, self._t0 = self._pos(), pos, time.monotonic()
        self._dur = abs(pos - self._from) / 20 + 0.05

    def stop(self, immediate=False):
        self._from = self._to = self._pos()
        self._dur = 0.0

    def status(self):
        moving = self._dur > 0 and time.monotonic() - self._t0 < self._dur
        bits = StatusBit.ENABLED | StatusBit.HOMED
        return SimpleNamespace(position=self._pos(), moving=moving, has=lambda b: bool(bits & b))

    def travel_range(self): return (0.0, 8.0)
    def connected_product(self): return "DRV208"
    def get_velocity(self): return (1.0, 1.0)
    def get_jog_step(self): return 0.05


def make_panel(axes):
    panel = stage_panel.StagePanel()
    panel.resize(400, 900)
    panel.show()
    panel.controller = SimpleNamespace(stop_all=lambda immediate=True: [a.stop() for a in axes.values()])
    for ax in axes.values():
        card = stage_panel.AxisCard(ax)
        panel.cards.append(card)
        panel.cards_box.addWidget(card)
    panel.timer.start(stage_panel.POLL_MS)
    return panel


axes = {"X": FakeAxis("X", 4.0), "Y": FakeAxis("Y", 4.0), "Z": FakeAxis("Z", 2.0)}
panel = make_panel(axes)
messages = []
panel.message.connect(messages.append)


def step1():
    print("save positions")
    check(panel.positions_box.isVisible(), "Positions section shown when connected")
    check(not panel.preset_widgets["align"][2].isEnabled(), "이동 disabled before saving")
    panel.save_preset("align", ask=False)  # at X 4, Y 4, Z 2
    for n, v in (("X", 1.0), ("Y", 6.0), ("Z", 0.5)):
        axes[n].move_to(v)
    QTimer.singleShot(600, step2)


def step2():
    panel.save_preset("load", ask=False)  # at X 1, Y 6, Z 0.5 (Z retracted)
    check(panel.preset("align") == {"X": 4.0, "Y": 4.0, "Z": 2.0}, f"align {panel.preset('align')}")
    check(panel.preset("load") == {"X": 1.0, "Y": 6.0, "Z": 0.5}, f"load {panel.preset('load')}")
    if "--shot" in sys.argv:
        out = Path(os.environ.get("TEMP", ".")) / "stage_positions.png"
        panel.grab().save(str(out))
        print("  screenshot:", out)
    print("move to 정렬 시작: X -> Y -> Z, one at a time, − moves overshoot")
    log.clear()
    check(panel.move_to_preset("align", ask=False), "move started")
    check(not panel.preset_widgets["load"][1].isEnabled(), "buttons locked while moving")
    QTimer.singleShot(2500, step3)


def step3():
    # from X1 Y6 Z0.5: X +3 (direct), Y -2 (overshoot 3.99 then 4), Z +1.5 (direct)
    expected = [("X", 4.0), ("Y", 3.99), ("Y", 4.0), ("Z", 2.0)]
    check(log == expected, f"order/legs {log}")
    pos = {n: round(a.status().position, 6) for n, a in axes.items()}
    check(pos == {"X": 4.0, "Y": 4.0, "Z": 2.0}, f"arrived {pos}")
    check(any("도착" in m for m in messages), "'도착' message")
    print("move to 로딩: Z first")
    log.clear()
    panel.move_to_preset("load", ask=False)
    QTimer.singleShot(2500, step4)


def step4():
    names = [n for n, _ in log]
    check(names[0] == "Z" and names.index("X") > names.index("Z") and names[-1] == "Y",
          f"로딩 order Z -> X -> Y: {names}")
    print("STOP ALL cancels")
    log.clear()
    panel.move_to_preset("align", ask=False)
    QTimer.singleShot(80, lambda: (panel.stop_all_btn.setEnabled(True), panel.stop_all_btn.click()))
    QTimer.singleShot(1200, step5)


def step5():
    check(len(log) == 1 and not panel.busy(), f"only the first axis was commanded ({log})")
    print("saved positions survive a restart")
    other = make_panel({"X": FakeAxis("X", 0.0)})
    QTimer.singleShot(300, lambda: (
        check("X 4.0000" in other.preset_widgets["align"][0].text(),
              f"new panel shows {other.preset_widgets['align'][0].text()!r}"),
        panel.set_locked(True),
        check(not panel.preset_widgets["align"][2].isEnabled(), "locked during a scan"),
        app.quit()))


QTimer.singleShot(400, step1)
QTimer.singleShot(30000, lambda: (failures.append("timeout"), app.quit()))
app.exec()
print("\nFAILED: " + "; ".join(failures) if failures else "\nALL OK")
sys.exit(1 if failures else 0)
