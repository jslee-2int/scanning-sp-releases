"""Settings survive a restart (offscreen, fake camera / stage, throw-away settings file).

    .venv\\Scripts\\python.exe tools\\test_settings.py
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

app = QApplication(sys.argv)
from scanner.gui import (camera_panel, main_window, mapping_panel, spectrum_panel,  # noqa: E402
                         stage_panel, theme)

theme.apply(app)
tmp = Path(tempfile.mkdtemp())
ini = str(tmp / "settings.ini")
for module in (main_window, mapping_panel, spectrum_panel, camera_panel, stage_panel):
    module.QSettings = lambda *_, **__: QSettings(ini, QSettings.IniFormat)
failures = []


def check(cond, text):
    print(("  ok   " if cond else "  FAIL ") + text)
    if not cond:
        failures.append(text)


def new_window():
    w = main_window.MainWindow()
    w.resize(1400, 900)
    w.show()
    return w


class FakeCamera:
    """HuaTengCamera stand-in: comes up with its own defaults like after a power cycle."""
    is_open = True
    def __init__(self): self.ae, self.exp_us, self.g = True, 30000.0, 1.0
    def exposure_range(self): return 10.0, 1_000_000.0
    def gain_range(self): return 1.0, 16.0
    def exposure(self): return self.exp_us
    def set_exposure(self, us): self.exp_us = us
    def auto_exposure(self): return self.ae
    def set_auto_exposure(self, on): self.ae = on
    def gain(self): return self.g
    def set_gain(self, g): self.g = g
    def close(self): self.is_open = False


class FakeAxis:
    unit_name = "mm"
    def __init__(self, name): self.name, self.v, self.a = name, 1.0, 1.0
    def travel_range(self): return (0.0, 8.0)
    def connected_product(self): return "DRV208"
    def get_velocity(self): return (self.v, self.a)
    def set_velocity(self, v, a): self.v, self.a = v, a
    def get_jog_step(self): return 0.05
    def status(self): return SimpleNamespace(position=0.0, moving=False, has=lambda b: True)


def add_card(win, axis):
    card = stage_panel.AxisCard(axis)
    card.error.connect(win.stage_panel.message)
    card.restore_saved()
    return card


# -- first session: change things ------------------------------------------------------
print("first session")
w1 = new_window()
w1.scale_spin.setValue(0.85)
cross =[a for a in w1.findChildren(type(w1.save_actions[0])) if a.text() == "Crosshair"][0]
cross.setChecked(True)
mv = w1.map_view
mv.flip_y.setChecked(True)
mv.contours.setChecked(True)
mv.hi_pct.setValue(98.0)
w1.mapping.range_x.setValue(25)
w1.spectrum_panel.integration.setValue(250)

cam = w1.camera_panel
cam.camera = FakeCamera()
cam._load_params()
cam._set_controls_enabled(True)
cam.auto_exp.setChecked(False)
cam.exposure.setValue(12.5)
cam.gain.setValue(2.4)

x = FakeAxis("X")
card = add_card(w1, x)
card.step.setValue(0.003)
card.vel.setValue(0.5)
card.acc.setValue(0.8)
card.vel_btn.click()
check((x.v, x.a) == (0.5, 0.8), "Apply sets the controller velocity")
w1.close_without_asking()

# -- second session: everything back ---------------------------------------------------
print("second session")
w2 = new_window()
check(abs(w2.scale_spin.value() - 0.85) < 1e-9 and abs(w2.view.um_per_px - 0.85) < 1e-9,
      "scale 0.85 µm/px restored (and applied to the view)")
cross2 = [a for a in w2.findChildren(type(w2.save_actions[0])) if a.text() == "Crosshair"][0]
check(cross2.isChecked() and w2.view.crosshair[0].isVisible(), "crosshair restored")
mv2 = w2.map_view
check(mv2.flip_y.isChecked() and mv2.contours.isChecked() and mv2.hi_pct.value() == 98.0,
      "mapping view options restored")
check(w2.mapping.range_x.value() == 25, "mapping scan range restored")
check(w2.spectrum_panel.integration.value() == 250, "integration time restored")

cam2 = w2.camera_panel
fresh = FakeCamera()  # powered up with defaults again
cam2.camera = fresh
cam2._apply_saved()
cam2._load_params()
check(fresh.ae is False and abs(fresh.exp_us - 12500) < 1e-6 and abs(fresh.g - 2.4) < 1e-9,
      f"camera: auto off, 12.5 ms, gain 2.4 re-applied ({fresh.ae}, {fresh.exp_us}, {fresh.g})")
check(not cam2.auto_exp.isChecked() and cam2.exposure.value() == 12.5, "camera controls show it")

x2 = FakeAxis("X")  # controller power-cycled: 1.0 / 1.0 again
card2 = add_card(w2, x2)
check(abs(card2.step.value() - 0.003) < 1e-9, "stage X step 3 µm restored")
check((x2.v, x2.a) == (0.5, 0.8) and card2.vel.value() == 0.5,
      "stage X velocity/accel re-applied to the controller")
y2 = FakeAxis("Y")
card3 = add_card(w2, y2)
check((y2.v, y2.a) == (1.0, 1.0) and abs(card3.step.value() - 0.05) < 1e-9,
      "axis without saved values keeps the controller's")
w2.close_without_asking()

shutil.rmtree(tmp, ignore_errors=True)
print("\nFAILED: " + "; ".join(failures) if failures else "\nALL OK")
sys.exit(1 if failures else 0)
