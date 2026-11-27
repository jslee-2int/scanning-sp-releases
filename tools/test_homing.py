"""Stage homing prompt / sequence with fake axes (offscreen, no hardware).

    .venv\\Scripts\\python.exe tools\\test_homing.py
"""
import os
import sys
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
import tempfile  # noqa: E402
_ini = str(Path(tempfile.mkdtemp()) / "s.ini")
stage_panel.QSettings = lambda *_, **__: QSettings(_ini, QSettings.IniFormat)
failures = []
moving_log = []  # number of axes homing at each poll


def check(cond, text):
    print(("  ok   " if cond else "  FAIL ") + text)
    if not cond:
        failures.append(text)


class FakeAxis:
    """Homing takes 0.8 s and ends HOMED."""
    unit_name = "mm"

    def __init__(self, name, homed=False):
        self.name, self.homed, self.t_home = name, homed, None
        self.home_calls = 0

    def _homing(self):
        if self.t_home is None:
            return False
        if time.monotonic() - self.t_home >= 0.8:
            self.t_home, self.homed = None, True
            return False
        return True

    def home(self, wait_ms=0):
        self.home_calls += 1
        self.t_home = time.monotonic()

    def stop(self, immediate=False):
        self.t_home = None

    def status(self):
        homing = self._homing()
        bits = StatusBit.ENABLED | (StatusBit.HOMED if self.homed else 0) | \
            (StatusBit.HOMING if homing else 0)
        return SimpleNamespace(position=0.0, moving=homing, has=lambda b: bool(bits & b))

    def travel_range(self): return (0.0, 8.0)
    def connected_product(self): return "DRV208"
    def get_velocity(self): return (1.0, 1.0)
    def get_jog_step(self): return 0.05


panel = stage_panel.StagePanel()
panel.resize(400, 800)
panel.show()
messages = []
panel.message.connect(messages.append)
axes = {n: FakeAxis(n, homed=(n == "Y")) for n in "XYZ"}
panel.controller = SimpleNamespace(stop_all=lambda immediate=True: [a.stop() for a in axes.values()])
for ax in axes.values():
    card = stage_panel.AxisCard(ax)
    card.error.connect(panel.message)
    panel.cards.append(card)
    panel.cards_box.addWidget(card)
panel.timer.start(stage_panel.POLL_MS)
answer = {"v": False}
stage_panel.confirm_homing = lambda parent, names: (answer.update(asked=names), answer["v"])[1]
original_poll = panel._poll


def poll_and_log():
    original_poll()
    moving_log.append(sum(1 for a in axes.values() if a.t_home is not None))


panel.timer.timeout.disconnect()
panel.timer.timeout.connect(poll_and_log)


def step1():
    print("not homed -> banner, '나중에' does nothing")
    check(panel.unhomed_axes() == ["X", "Z"], f"unhomed {panel.unhomed_axes()}")
    check(panel.home_banner.isVisible() and "X, Z" in panel.home_label.text(), "banner lists X, Z")
    if "--shot" in sys.argv:
        out = Path(os.environ.get("TEMP", ".")) / "stage_home_banner.png"
        panel.grab().save(str(out))
        print("  screenshot:", out)
    panel.home_unhomed(ask=True)
    check(answer.get("asked") == ["X", "Z"], "asked about X, Z")
    check(all(a.home_calls == 0 for a in axes.values()), "'나중에': no axis moved")
    print("'지금 Home' -> one axis at a time")
    answer["v"] = True
    panel.home_all_btn.click()
    QTimer.singleShot(2600, step2)


def step2():
    check(axes["X"].home_calls == 1 and axes["Z"].home_calls == 1 and axes["Y"].home_calls == 0,
          "X and Z homed once, Y (already homed) left alone")
    check(max(moving_log) == 1, f"never two axes homing at once (max {max(moving_log)})")
    check(not panel.unhomed_axes() and not panel.home_banner.isVisible(), "banner gone when homed")
    check(any("Home 완료" == m for m in messages), "'Home 완료' message")
    print("STOP ALL cancels the queue")
    for n in "XZ":
        axes[n].homed = False
    QTimer.singleShot(300, step3)


def step3():
    panel.home_unhomed(ask=False)
    QTimer.singleShot(300, lambda: (panel.stop_all_btn.setEnabled(True), panel.stop_all_btn.click()))
    QTimer.singleShot(1500, step4)


def step4():
    check(axes["X"].home_calls == 2 and axes["Z"].home_calls == 1,
          "Z never started after STOP ALL")
    check(panel._home_current is None and not panel._home_queue, "queue cleared")
    check(panel.home_banner.isVisible() and panel.home_all_btn.isEnabled(),
          "banner back with Home… enabled")
    panel.set_locked(True)
    check(not panel.home_all_btn.isEnabled() and not panel.home_unhomed(ask=False),
          "locked (mapping scan): Home… disabled")
    panel.set_locked(False)
    app.quit()


QTimer.singleShot(400, step1)
QTimer.singleShot(20000, lambda: (failures.append("timeout"), app.quit()))
app.exec()
print("\nFAILED: " + "; ".join(failures) if failures else "\nALL OK")
sys.exit(1 if failures else 0)
