"""Headless test of the PL mapping with the simulator (no stage / spectrometer needed).

    .venv\\Scripts\\python.exe tools\\test_mapping.py [--show]

Runs the real MainWindow offscreen, scans the simulated dot-grid sample (XY + Z) through
MappingPanel / MapRunner and checks the spiral order, that every point was measured after the
stage settled (recorded position == target), the Z focus behaviour, the saved files, and that
STOP ALL ends a scan without returning to the origin. --show also saves a screenshot.
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # "µm" on a cp949 console

import numpy as np
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from scanner import mapping
from scanner.gui import mapping_panel, theme
from scanner.mapping import MapPlan

failures = []


def check(cond, text):
    print(("  ok   " if cond else "  FAIL ") + text)
    if not cond:
        failures.append(text)


# -- pure logic ---------------------------------------------------------------------------
print("plan / spiral")
plan = MapPlan(5.0, 5.0, 5.0, range_x_um=10, range_y_um=5, step_x_um=5, step_y_um=5)
pts = [(iy, ix) for _, iy, ix, *_ in plan.points()]
check(plan.shape == (1, 3, 5), f"shape {plan.shape} == (1, 3, 5)")
check(pts[0] == (1, 2), f"starts at grid center {pts[0]}")
check(pts[1:7] == [(1, 3), (2, 3), (2, 2), (2, 1), (1, 1), (0, 1)],
      "first points spiral outward")
check(len(pts) == 15 and len(set(pts)) == 15 and
      set(pts) == {(iy, ix) for iy in range(3) for ix in range(5)},
      "visits the same grid points exactly once")
check(list(MapPlan.offsets(12, 5)) == [-10, -5, 0, 5, 10], "offsets symmetric, include 0")
check(abs(plan.target("X", 10) - 5.010) < 1e-12, "10 µm offset -> +0.010 mm")
w = np.linspace(800, 900, 101)
idx = mapping.band_indices(w, 870, 2)
check(list(w[idx]) == [868, 869, 870, 871, 872], "band 870±2 nm selects 5 pixels")
spec = np.full(101, 100.0)
spec[idx] = 300
check(mapping.intensity(spec, idx, "mean", True) == 200, "mean minus median baseline")

# -- full GUI run with the simulator ---------------------------------------------------------
print("GUI scan (simulator)")
tmp = Path(tempfile.mkdtemp())
app = QApplication(sys.argv)
theme.apply(app)
from scanner.gui import main_window  # noqa: E402  (after QApplication)

# keep the test away from this PC's real settings: QSettings("org", "app") always uses the
# registry (setDefaultFormat/setPath don't affect that constructor), so swap the class used
# by the GUI modules for one that writes a throw-away INI file
_ini = str(tmp / "settings.ini")
from scanner.gui import camera_panel, spectrum_panel, stage_panel  # noqa: E402
for module in (main_window, mapping_panel, spectrum_panel, camera_panel, stage_panel):
    module.QSettings = lambda *_, **__: QSettings(_ini, QSettings.IniFormat)

main_window.CAPTURE_DIR = tmp / "captures"
answers = {"question": QMessageBox.Yes}
mapping_panel.QMessageBox.question = staticmethod(lambda *_, **__: answers["question"])
mapping_panel.QMessageBox.warning = staticmethod(lambda *a, **__: failures.append(f"warning: {a[2]}"))
win = main_window.MainWindow()
win.mapping.capture_dir = tmp / "captures"
win.resize(1600, 950)
win.show()
win.activate_view(main_window.VIEW_MAPPING)

m = win.mapping
m.simulate.setChecked(True)
m.range_x.setValue(30)
m.range_y.setValue(30)
m.step_x.setValue(10)
m.z_enabled.setChecked(True)
m.z_direction.setCurrentIndex(m.z_direction.findData(1))
m.range_z.setValue(20)
m.step_z.setValue(10)
m.settle.setValue(30)
m.return_home.setChecked(True)
order = []
result = {}


def run_first():
    m.start()
    check(m.running, "scan started")
    m.runner.point.connect(lambda iz, iy, ix, _value: order.append((iz, iy, ix)))
    m.runner.finished.connect(lambda s, t: result.update(status=s, text=t))


def after_first():
    data = m.data
    check(result.get("status") == "done", f"finished: {result}")
    nz, ny, nx = data.plan.shape
    check((nz, ny, nx) == (3, 7, 7), f"grid {nz}x{ny}x{nx} == 3x7x7")
    check(list(data.plan.zs) == [0, 10, 20], "scans only in the selected +Z direction")
    check(np.isfinite(data.values).all(), "every point measured")
    expected = [(iz, iy, ix) for iz, iy, ix, *_ in data.plan.points()]
    check(order == expected, "scan order follows the center-out spiral")
    check(order[0] == (0, 3, 3), f"starts at center XY on the starting Z layer {order[0]}")
    # recorded positions equal the targets -> spectra were taken after the stage settled
    err = 0.0
    for iz, z in enumerate(data.plan.zs):
        for iy, y in enumerate(data.plan.ys):
            for ix, x in enumerate(data.plan.xs):
                px, py, pz = data.positions[iz, iy, ix]
                err = max(err, abs(px - data.plan.target("X", x)), abs(py - data.plan.target("Y", y)),
                          abs(pz - data.plan.target("Z", z)))
    check(err < 1e-6, f"recorded position == target (max error {err * 1000:.4f} µm)")
    # dots every 20 µm: (0,0) on a dot, (10,10) between dots; best focus at z = +10 µm
    iz_best = int(np.argmax([np.nanmean(data.values[k]) for k in range(nz)]))
    check(data.plan.zs[iz_best] == 10, f"brightest slice z={data.plan.zs[iz_best]:+g} µm (focus +10)")
    on_dot = data.values[iz_best, 3, 3]
    between = data.values[iz_best, 4, 4]
    check(on_dot > 5 * max(between, 1), f"dot {on_dot:.0f} >> between dots {between:.0f}")
    folder = data.folder
    files = {p.name for p in folder.iterdir()}
    for name in ("params.json", "map.csv", "spectra.npy", "values.npy", "wavelengths.npy",
                 "heatmap.png", "map_z0_0um.csv"):
        check(name in files, f"saved {name}")
    meta = json.loads((folder / "params.json").read_text(encoding="utf-8"))
    check(meta["status"] == "done" and meta["points_done"] == 147, "params.json status/points")
    spectra = np.load(folder / "spectra.npy", mmap_mode="r")
    check(spectra.shape == (3, 7, 7, 1024), f"spectra.npy {spectra.shape}")
    check(len((folder / "map.csv").read_text().splitlines()) == 148, "map.csv has 147 rows")
    sim = m.sim.axes
    QTimer.singleShot(1500, lambda: check(abs(sim["X"].status().position - 5.0) < 1e-9,
                                          "returned to origin after the scan"))
    check(win.map_view.marker.data["x"][0] == 0 and win.map_view.marker.data["y"][0] == 0,
          "position marker back at the origin")
    if "--show" in sys.argv:
        win.map_view.slice_combo.setCurrentIndex(iz_best)
        win.map_view.contours.setChecked(True)
        win.map_view._show_spectrum(3, 3)
        win.map_view.sel = (3, 3)
        app.processEvents()
        out = Path(__file__).resolve().parents[1] / "captures" / "mapping_test.png"
        out.parent.mkdir(exist_ok=True)
        win.grab().save(str(out))
        print("  screenshot:", out)
    QTimer.singleShot(1800, run_stop_test)


def run_stop_test():
    print("STOP ALL during a scan")
    m.z_enabled.setChecked(False)
    m.range_x.setValue(40)
    result.clear()
    m.start()
    m.runner.finished.connect(lambda s, t: result.update(status=s, text=t))
    QTimer.singleShot(1200, lambda: (win.stage_panel.stop_all_btn.setEnabled(True),
                                     win.stage_panel.stop_all_btn.click()))
    QTimer.singleShot(1800, after_stop)


def after_stop():
    check(result.get("status") == "stopped", f"stopped: {result.get('status')}")
    pos = m.sim.axes["X"].status().position
    check(abs(pos - 5.0) > 1e-6, f"STOP ALL left the stage in place (X {pos:.4f} mm)")
    check(not m.running and m.start_btn.isEnabled(), "controls unlocked again")
    meta = json.loads((m.data.folder / "params.json").read_text(encoding="utf-8"))
    check(meta["status"] == "stopped" and 0 < meta["points_done"] < meta["points_total"],
          f"partial result saved ({meta['points_done']}/{meta['points_total']})")
    QTimer.singleShot(300, lambda: run_backlash(False))


# Simulated backlash shifts points reached in the negative direction; spiral order mixes
# directions within rows, so compare the average signal with correction on and off.
mean_signal = {}


def run_backlash(corrected: bool):
    print(f"backlash correction {'on' if corrected else 'off'}")
    m.backlash.setChecked(corrected)
    m.overshoot.setValue(10)
    m.range_x.setValue(40)
    m.range_y.setValue(40)
    m.step_x.setValue(20)
    m.return_home.setChecked(False)
    for ax in m.sim.axes.values():
        ax.place(5.0)  # same start for both runs
    m.start()
    legs = []
    axis = m.runner.axes["X"]
    real_move = axis.move_to
    axis.move_to = lambda pos, *a: (legs.append(pos), real_move(pos, *a))[1]

    def done():
        if m.running:
            QTimer.singleShot(200, done)
            return
        axis.move_to = real_move
        v = m.data.values[0]                       # [y, x], 5 x 5, all on dot centres
        mean_signal[corrected] = float(np.nanmean(v))
        print(f"  mean signal: {mean_signal[corrected]:.0f}")
        lo = m.data.plan.target("X", -40 - 10)
        check(abs(m.data.plan.origin_x - 5.0) < 1e-9, "scan started at X 5.0000 mm")
        if corrected:
            check(min(legs) >= lo - 1e-9 and any(abs(p - lo) < 1e-9 for p in legs),
                  f"overshoot legs reach X-50 µm and not beyond (min {min(legs):.4f})")
            check(mean_signal[True] > mean_signal[False] * 1.1,
                  "corrected: average signal improves over uncorrected")
            QTimer.singleShot(200, close_tests)
        else:
            QTimer.singleShot(300, lambda: run_backlash(True))
    QTimer.singleShot(500, done)


def close_tests():
    print("close confirmation")
    asked = []

    def fake_exec(box, answer):
        asked.append(box.text())
        return answer
    QMB = main_window.QMessageBox
    QMB.exec = lambda box: fake_exec(box, QMB.No)
    win.close()
    check(win.isVisible() and len(asked) == 1 and "종료할까요" in asked[-1], "취소 -> window stays open")
    m.start()  # simulated scan running -> the question mentions the scan
    win.close()
    check(win.isVisible() and "매핑 스캔이 진행 중" in asked[-1], "scan running -> asks about the scan")
    QMB.exec = lambda box: fake_exec(box, QMB.Yes)
    win.close()
    check(not win.isVisible() and not m.running, "종료 -> window closed, scan stopped")
    app.quit()


def wait_first():
    if m.running:
        QTimer.singleShot(200, wait_first)
    else:
        after_first()


QTimer.singleShot(300, run_first)
QTimer.singleShot(600, wait_first)
QTimer.singleShot(120_000, lambda: (failures.append("timeout"), app.quit()))
app.exec()
win.mapping.shutdown()
shutil.rmtree(tmp, ignore_errors=True)
print("\nFAILED: " + "; ".join(failures) if failures else "\nALL OK")
sys.exit(1 if failures else 0)
