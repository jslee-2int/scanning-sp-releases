"""Capture README UI screenshots with synthetic data and no device connections.

    .venv\\Scripts\\python.exe tools\\make_screenshots.py

Writes the main, spectrum, and mapping views to docs/screenshots. No activation,
startup, camera, stage, or spectrometer dialogs are shown; no hardware is opened or moved.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PySide6.QtCore import QSettings, QPointF, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "docs" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)

from scanner.gui import theme  # noqa: E402
from scanner.gui import camera_panel, main_window, mapping_panel, spectrum_panel, stage_panel  # noqa: E402
from scanner.gui.main_window import ICON_PATH, MainWindow, VIEW_CAMERA, VIEW_MAPPING, VIEW_SPECTRUM  # noqa: E402
from scanner.mapping import MapPlan  # noqa: E402


def synthetic_camera() -> np.ndarray:
    h, w = 1080, 1920
    yy, xx = np.mgrid[:h, :w]
    image = np.full((h, w), 112.0)
    image += 18 * np.sin(xx / 38) * np.cos(yy / 51)
    rng = np.random.default_rng(2417)
    image += rng.normal(0, 3.0, (h, w))
    for x, y, radius, intensity in ((960, 540, 310, 36), (390, 770, 82, 28),
                                    (1450, 800, 114, 32)):
        r2 = (xx - x) ** 2 + (yy - y) ** 2
        image -= intensity * np.exp(-r2 / (2 * radius**2))
    return np.repeat(np.clip(image, 0, 255).astype(np.uint8)[:, :, None], 3, axis=2)


def prepare_mapping(win: MainWindow) -> None:
    plan = MapPlan(0.0, 0.0, None, range_x_um=40, range_y_um=40,
                   step_x_um=10, step_y_um=10, wavelength_nm=870, band_nm=2)
    wavelengths = np.linspace(750, 950, 1024)
    x, y = np.meshgrid(plan.xs, plan.ys)
    vals = 40 + 1200 * np.exp(-((x - 10) ** 2 + (y + 10) ** 2) / (2 * 13**2))
    vals += 850 * np.exp(-((x + 20) ** 2 + (y - 20) ** 2) / (2 * 10**2))
    values = vals[np.newaxis, :, :]
    peak = 250 + 5200 * np.exp(-0.5 * ((wavelengths - 870) / 4.8) ** 2)
    spectra = np.broadcast_to(peak, plan.shape + (len(wavelengths),)).copy()
    win.map_view.set_data(SimpleNamespace(plan=plan, wavelengths=wavelengths,
                                          values=values, spectra=spectra))
    win.map_view.set_marker(0, 0)
    win.map_view.sel = (4, 5)
    win.map_view._show_spectrum(4, 5)
    win.map_view.contours.setChecked(True)
    win.mapping.simulate.setChecked(True)
    win.mapping.range_x.setValue(40)
    win.mapping.range_y.setValue(40)
    win.mapping.step_x.setValue(10)


def prepare_spectrum(win: MainWindow) -> None:
    panel = win.spectrum_panel
    x = np.linspace(750, 950, 1024)
    background = 160 + 0.06 * (x - 750)
    signal = background + 4300 * np.exp(-0.5 * ((x - 870.4) / 4.8) ** 2)
    panel.spec.wavelengths = x
    panel.spec.model = "Sample spectrum"
    panel.device_label.setText("Sample spectrum (demo data)")
    panel.range_label.setText("750.0 – 950.0 nm (1024 px)")
    panel.background_spectrum = np.array(background, copy=True)
    panel.subtract_background.setEnabled(True)
    panel.subtract_background.setChecked(True)
    panel.background_status.setText("Background: loaded (demo)")
    panel._on_spectrum(signal, 0.0)
    panel.analysis_enabled.setChecked(True)


def main() -> int:
    app = QApplication(sys.argv)
    theme.apply(app)
    app.setWindowIcon(QIcon(str(ICON_PATH)))
    app.setQuitOnLastWindowClosed(False)

    # Keep screenshots deterministic and away from this PC's saved window/device settings.
    settings_dir = tempfile.TemporaryDirectory(prefix="scanning-sp-screenshots-")
    ini_path = str(Path(settings_dir.name) / "settings.ini")
    for module in (main_window, mapping_panel, spectrum_panel, camera_panel, stage_panel):
        module.QSettings = lambda *_, **__: QSettings(ini_path, QSettings.IniFormat)

    win = MainWindow()
    win.resize(1600, 950)
    win.h_split.setSizes([280, 1000, 320])
    win.v_split.setSizes([780, 170])
    win.set_secondary_visible(False)
    win.set_panel_visible(False)

    win.view.set_frame(synthetic_camera())
    win.view.fit()
    win.scale_spin.setValue(0.85)
    win.view.add_circle(QPointF(960, 540), 324)
    win.view.add_circle(QPointF(384, 778), 86)
    win.view.add_circle(QPointF(1459, 799), 119)
    win.view.set_crosshair(True)
    win.activate_view(VIEW_CAMERA)

    prepare_spectrum(win)
    prepare_mapping(win)
    win.show()
    app.processEvents()

    def capture() -> None:
        win.activate_view(VIEW_CAMERA)
        win.view.fit()
        app.processEvents()
        win.grab().save(str(OUT / "main.png"))
        win.activate_view(VIEW_SPECTRUM)
        win.side_bar.widget(1).sections[-1].set_expanded(True)
        win.side_bar.setMinimumWidth(420)
        win.h_split.setSizes([420, 1130, 0])
        app.processEvents()
        win.grab().save(str(OUT / "spectrum.png"))
        win.activate_view(VIEW_MAPPING)
        win.side_bar.setMinimumWidth(240)
        win.h_split.setSizes([300, 1250, 0])
        app.processEvents()
        win.grab().save(str(OUT / "mapping.png"))
        print("Updated", OUT / "main.png")
        print("Updated", OUT / "spectrum.png")
        print("Updated", OUT / "mapping.png")
        win._device_timer.stop()
        win._confirmed_close = True
        win.close()
        app.quit()

    QTimer.singleShot(300, capture)
    app.exec()
    settings_dir.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
