"""PL mapping: spiral the stage around a start position, take a spectrum at every point and
map the intensity at one wavelength (default 870 nm, the GaAs room-temperature peak).

This module has no GUI and no device code: the scan plan / spiral order, the intensity
extraction, the on-disk result (MapData) and a simulator (stage + spectrometer + a dot-grid
sample) used for testing without hardware. The scan itself is driven by
scanner/gui/mapping_panel.py (MapRunner).
"""
from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

UM_PER_MM = 1000.0


def _spiral_indices(width: int, height: int):
    """Yield every grid cell once, starting at the center and spiraling outward."""
    x, y = width // 2, height // 2
    total = width * height
    visited = {(x, y)}
    yield y, x
    directions = ((1, 0), (0, 1), (-1, 0), (0, -1))  # +X, +Y, -X, -Y
    direction = 0
    length = 1
    while len(visited) < total:
        for _ in range(2):
            dx, dy = directions[direction % 4]
            for _ in range(length):
                x += dx
                y += dy
                if 0 <= x < width and 0 <= y < height and (x, y) not in visited:
                    visited.add((x, y))
                    yield y, x
                    if len(visited) == total:
                        return
            direction += 1
        length += 1


# -- plan ---------------------------------------------------------------------------
@dataclass
class MapPlan:
    """Scan parameters. Offsets/steps in µm relative to the origin; origin in stage units
    (mm for the DRV208 axes)."""
    origin_x: float
    origin_y: float
    origin_z: float | None
    range_x_um: float = 50.0          # scan -range .. +range around the origin
    range_y_um: float = 50.0
    step_x_um: float = 5.0
    step_y_um: float = 5.0
    z_enabled: bool = False
    range_z_um: float = 0.0
    step_z_um: float = 5.0
    wavelength_nm: float = 870.0
    band_nm: float = 2.0              # half width of the wavelength window
    metric: str = "mean"              # "mean" | "max" of the window
    settle_ms: int = 50
    return_to_origin: bool = True
    # backlash correction: every move in the − direction first goes this far past the target
    # and comes back, so all points are approached from the + side (0 = off). The DRV208 is
    # open loop (no encoder): reversing direction costs ~2.4 µm backlash, 5 µm bidirectional
    # repeatability, so negative-direction moves can overshoot and approach from +.
    overshoot_um: float = 10.0
    unit_per_um: float = 1 / UM_PER_MM  # stage units per µm (mm stage: 0.001)
    z_direction: int = 0  # -1 or +1 for new scans, 0 for saved symmetric plans

    @staticmethod
    def offsets(rng: float, step: float) -> np.ndarray:
        """-rng .. +rng in `step`s, symmetric around 0 (0 is always a point)."""
        if step <= 0:
            raise ValueError("step must be > 0")
        n = int(math.floor(rng / step + 1e-9))
        return np.arange(-n, n + 1) * step

    @property
    def xs(self) -> np.ndarray:
        return self.offsets(self.range_x_um, self.step_x_um)

    @property
    def ys(self) -> np.ndarray:
        return self.offsets(self.range_y_um, self.step_y_um)

    @property
    def zs(self) -> np.ndarray:
        if not self.z_enabled or self.origin_z is None:
            return np.zeros(1)
        offsets = self.offsets(self.range_z_um, self.step_z_um)
        if self.z_direction:
            offsets = offsets[len(offsets) // 2:]
            offsets[1:] *= self.z_direction
        return offsets

    @property
    def shape(self) -> tuple[int, int, int]:
        return len(self.zs), len(self.ys), len(self.xs)

    @property
    def total(self) -> int:
        nz, ny, nx = self.shape
        return nz * ny * nx

    def points(self):
        """(iz, iy, ix, z_um, y_um, x_um), starting at origin and spiraling outward in XY.
        With Z scanning, visit the origin layer first, then layers in increasing |Z|."""
        xs, ys, zs = self.xs, self.ys, self.zs
        xy_order = list(_spiral_indices(len(xs), len(ys)))
        z_order = sorted(range(len(zs)), key=lambda i: (abs(float(zs[i])), zs[i] < 0))
        for iz in z_order:
            z = zs[iz]
            for iy, ix in xy_order:
                yield iz, iy, ix, float(z), float(ys[iy]), float(xs[ix])

    def target(self, axis: str, offset_um: float) -> float:
        origin = {"X": self.origin_x, "Y": self.origin_y, "Z": self.origin_z}[axis]
        return origin + offset_um * self.unit_per_um

    def extent(self, axis: str) -> tuple[float, float]:
        """Lowest / highest stage position the scan visits on an axis (incl. the overshoot of
        the backlash correction below the lowest point)."""
        offs = {"X": self.xs, "Y": self.ys, "Z": self.zs}[axis]
        lo = float(offs.min()) - max(self.overshoot_um, 0.0)
        return self.target(axis, lo), self.target(axis, float(offs.max()))

    def estimate_s(self, integration_ms: float, move_s: float = 0.15) -> float:
        """Rough duration: per point a move, the settle time and ~1.5 exposures (the exposure
        running when the stage settles is discarded); backlash correction adds about half a
        move per point on average."""
        moves = 1.5 if self.overshoot_um > 0 else 1.0
        return self.total * (moves * move_s + self.settle_ms / 1000 + 1.5 * integration_ms / 1000)


# -- intensity ----------------------------------------------------------------------
def band_indices(wavelengths: np.ndarray, center: float, half: float) -> np.ndarray:
    idx = np.nonzero(np.abs(wavelengths - center) <= half)[0]
    if idx.size == 0:  # window narrower than a pixel: nearest pixel
        idx = np.array([int(np.argmin(np.abs(wavelengths - center)))])
    return idx


def intensity(spectrum: np.ndarray, idx: np.ndarray, metric: str = "mean") -> float:
    seg = spectrum[idx]
    value = float(seg.max() if metric == "max" else seg.mean())
    return value


# -- result ---------------------------------------------------------------------------
@dataclass
class MapData:
    """Scan result, written to `folder` while the scan runs:
    spectra.npy (memory-mapped, [z, y, x, pixel] float32), values in memory, and
    params.json / map.csv / map_z<k>.csv on save()."""
    plan: MapPlan
    wavelengths: np.ndarray
    folder: Path
    values: np.ndarray = field(init=False)     # [z, y, x] intensity, NaN = not measured
    positions: np.ndarray = field(init=False)  # [z, y, x, 3] measured stage position
    spectra: np.ndarray = field(init=False)
    started: str = field(init=False)
    done: int = 0

    def __post_init__(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        shape = self.plan.shape
        self.values = np.full(shape, np.nan)
        self.positions = np.full(shape + (3,), np.nan)
        self.spectra = np.lib.format.open_memmap(self.folder / "spectra.npy", mode="w+",
                                                 dtype=np.float32,
                                                 shape=shape + (len(self.wavelengths),))
        self.started = time.strftime("%Y-%m-%d %H:%M:%S")
        # written up front so a scan that never finishes (crash, power loss, killed program)
        # can still be reopened in the View tab, which rebuilds the values from spectra.npy
        np.save(self.folder / "wavelengths.npy", self.wavelengths)
        self._write_params("running")

    def record(self, iz: int, iy: int, ix: int, spectrum: np.ndarray, value: float,
               position: tuple[float, float, float]) -> None:
        self.values[iz, iy, ix] = value
        self.positions[iz, iy, ix] = position
        self.spectra[iz, iy, ix] = spectrum
        self.done += 1

    def _write_params(self, status: str, extra: dict | None = None) -> None:
        p = self.plan
        meta = {"status": status, "started": self.started,
                "finished": time.strftime("%Y-%m-%d %H:%M:%S"), "points_done": self.done,
                "points_total": p.total, "shape_zyx": list(p.shape), "scan_order": "spiral",
                "x_um": p.xs.tolist(), "y_um": p.ys.tolist(), "z_um": p.zs.tolist(),
                "plan": asdict(p), **(extra or {})}
        (self.folder / "params.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False),
                                                 encoding="utf-8")

    def save(self, status: str, extra: dict | None = None) -> Path:
        p = self.plan
        self.spectra.flush()
        np.save(self.folder / "wavelengths.npy", self.wavelengths)
        np.save(self.folder / "values.npy", self.values)
        self._write_params(status, extra)
        # long format: one line per measured point
        lines = ["z_um,y_um,x_um,x_stage,y_stage,z_stage,intensity"]
        for iz, z in enumerate(p.zs):
            for iy, y in enumerate(p.ys):
                for ix, x in enumerate(p.xs):
                    v = self.values[iz, iy, ix]
                    if np.isnan(v):
                        continue
                    px, py, pz = self.positions[iz, iy, ix]
                    lines.append(f"{z:g},{y:g},{x:g},{px:.6f},{py:.6f},"
                                 f"{'' if np.isnan(pz) else f'{pz:.6f}'},{v:.3f}")
        (self.folder / "map.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
        # one grid per Z slice (rows = Y from top = +Y, columns = X), easy to open in Excel
        for iz, z in enumerate(p.zs):
            rows = ["y_um \\ x_um," + ",".join(f"{x:g}" for x in p.xs)]
            for iy in range(len(p.ys) - 1, -1, -1):
                rows.append(f"{p.ys[iy]:g}," + ",".join(
                    "" if np.isnan(v) else f"{v:.3f}" for v in self.values[iz, iy]))
            (self.folder / f"map_z{iz}_{z:g}um.csv").write_text("\n".join(rows) + "\n",
                                                                  encoding="utf-8")
        return self.folder


# -- simulator ------------------------------------------------------------------------
class SimAxis:
    """Stand-in for scanner.devices.thorlabs_xa.XaAxis (positions in mm).

    Like the open-loop DRV208, status().position is the commanded position; the position the
    sample really is at (true_position) lags by `backlash` after a move in the − direction."""
    unit_name = "mm"

    def __init__(self, name: str, position: float, velocity: float = 2.0,
                 backlash: float = 0.0):
        self.name = name
        self.velocity = velocity
        self.backlash = backlash
        self._last_dir = 1
        self._start = self._target = position
        self._t0 = time.monotonic()
        self._duration = 0.0

    def true_position(self) -> float:
        return self._pos() + (self.backlash if self._last_dir < 0 else 0.0)

    def place(self, position: float) -> None:
        """Put the axis at `position` instantly, approached from the + side (tests)."""
        self._start = self._target = position
        self._duration = 0.0
        self._last_dir = 1

    def _pos(self) -> float:
        if self._duration <= 0:
            return self._target
        f = min(1.0, (time.monotonic() - self._t0) / self._duration)
        return self._start + (self._target - self._start) * f

    def travel_range(self):
        return (0.0, 13.0)

    def move_to(self, position: float, wait_ms: int = 0) -> None:
        self._start = self._pos()
        if position != self._start:
            self._last_dir = 1 if position > self._start else -1
        self._target = position
        self._t0 = time.monotonic()
        self._duration = abs(position - self._start) / self.velocity + 0.02

    def stop(self, immediate: bool = False) -> None:
        self._target = self._start = self._pos()
        self._duration = 0.0

    def status(self):
        pos = self._pos()
        moving = time.monotonic() - self._t0 < self._duration
        return _SimStatus(pos, moving)


@dataclass
class _SimStatus:
    position: float
    moving: bool


_DIGITS = {  # 3 x 5 bitmap font for the simulated position markers
    "0": "111101101101111", "1": "010110010010111", "2": "111001111100111",
    "3": "111001111001111", "4": "101101111001001", "5": "111100111001111",
    "6": "111100111101111", "7": "111001001001001", "8": "111101111101111",
    "9": "111101111001111",
}


class SimSample:
    """Dot grid (pitch 20 µm) with bright 2-digit position numbers every 100 µm, around the
    start position; PL peak at 870 nm; best focus 10 µm above the start Z."""

    def __init__(self, x0: float, y0: float, z0: float, seed: int = 1):
        self.x0, self.y0, self.z0 = x0, y0, z0
        self.rng = np.random.default_rng(seed)
        self.wavelengths = np.linspace(760.0, 980.0, 1024)

    def brightness(self, x_mm: float, y_mm: float, z_mm: float) -> float:
        x = (x_mm - self.x0) * UM_PER_MM
        y = (y_mm - self.y0) * UM_PER_MM
        pitch, r = 20.0, 3.0
        dx = (x + pitch / 2) % pitch - pitch / 2
        dy = (y + pitch / 2) % pitch - pitch / 2
        b = math.exp(-(dx * dx + dy * dy) / (2 * r * r))
        # numbers: cell (i, j) of 100 µm shows "ij" in the cell's upper-left corner
        cx, cy = math.floor(x / 100), math.floor(y / 100)
        u, v = x - cx * 100 - 8, (cy * 100 + 100 - 8) - y  # µm into the marker, v downwards
        if 0 <= u < 14 and 0 <= v < 10:
            digit = f"{abs(cx) % 10}{abs(cy) % 10}"[int(u // 7)]
            col, row = int((u % 7) // 2), int(v // 2)
            if col < 3 and row < 5 and _DIGITS[digit][row * 3 + col] == "1":
                b = max(b, 2.5)
        focus = math.exp(-((z_mm - self.z0) * UM_PER_MM - 10) ** 2 / (2 * 15 ** 2))
        return b * focus

    def spectrum(self, x_mm: float, y_mm: float, z_mm: float) -> np.ndarray:
        w = self.wavelengths
        amp = 4000 * self.brightness(x_mm, y_mm, z_mm)
        peak = amp * np.exp(-((w - 870.0) ** 2) / (2 * 11.0 ** 2))
        return (600 + peak + self.rng.normal(0, 25, w.size)).astype(float)
