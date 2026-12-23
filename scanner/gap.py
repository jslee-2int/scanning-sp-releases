"""Fiber facet - air gap - sample Fabry-Perot analysis (no GUI, no device code).

The fiber end face (glass, n_fiber) and the sample surface form a low-finesse etalon whose
cavity is the air gap d.  The reflected light carries fringes

    I(lambda) ~ S(lambda) * [1 + V cos(4 pi d / lambda + phi)]

so the gap follows from the fringe spacing  d_lambda = lambda^2 / (2 d), and in the other
direction a Z scan with steps well below lambda/2 shows one intensity period per lambda/2
of gap.  This module loads / saves gap scans (a folder of per-position spectrum CSVs, the
format the spectrum panel writes, with the stage Z position as the last number of the file
name), estimates the gap of every spectrum and relates it to the Z position.
"""
from __future__ import annotations

import csv
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

LASER_NM = 785.0
N_FIBER = 1.4504           # silica core near 785 nm
MIN_GAP_UM = 20.0          # below this the fringe is not separable from the spectral envelope
_NAME_RE = re.compile(r"spectrum(-?\d+(?:\.\d+)?)\.csv$", re.IGNORECASE)


# -- data ---------------------------------------------------------------------------
@dataclass
class GapScan:
    z_mm: np.ndarray                 # stage Z of every spectrum, ascending
    wavelengths: np.ndarray          # nm
    spectra: np.ndarray              # [n, pixel]
    meta: dict = field(default_factory=dict)

    @property
    def n(self) -> int:
        return len(self.z_mm)

    def band_signal(self, center: float, half: float, metric: str = "mean") -> np.ndarray:
        idx = np.nonzero(np.abs(self.wavelengths - center) <= half)[0]
        if idx.size == 0:
            idx = np.array([int(np.argmin(np.abs(self.wavelengths - center)))])
        seg = self.spectra[:, idx]
        return seg.max(axis=1) if metric == "max" else seg.mean(axis=1)

    def save(self, folder: Path, integration_ms: float | None = None) -> Path:
        """One CSV per position, named <stamp>_spectrum<z>.csv (readable by load_folder and
        by the View tab's spectrum viewer), plus params.json."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        for z, y in zip(self.z_mm, self.spectra):
            lines = ["# Model,Scanning SP gap scan", f"# Z (mm),{z:.6f}",
                     f"# Timestamp,{time.strftime('%Y-%m-%d %H:%M:%S')}"]
            if integration_ms is not None:
                lines.append(f"# Integration Time (ms),{integration_ms:g}")
            lines.append("Pixel,Wavelength (nm),Intensity (counts)")
            lines += [f"{i},{w:.4f},{v:.3f}" for i, (w, v) in enumerate(zip(self.wavelengths, y))]
            (folder / f"{stamp}_spectrum{z:.4f}.csv").write_text("\n".join(lines) + "\n",
                                                                 encoding="utf-8")
        (folder / "params.json").write_text(
            json.dumps({"z_mm": self.z_mm.tolist(), **self.meta}, indent=2),
            encoding="utf-8")
        return folder


def read_spectrum_csv(path: Path) -> tuple[np.ndarray, np.ndarray, dict]:
    meta: dict[str, str] = {}
    wl, val = [], []
    x_col, y_col, header = 0, 1, False
    with Path(path).open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.reader(f):
            if not row:
                continue
            first = row[0].strip()
            if first.startswith("#"):
                if len(row) > 1:
                    meta[first.lstrip("#").strip()] = row[1].strip()
                continue
            if not header:
                names = [c.strip().lower() for c in row]
                x_col = next((i for i, n in enumerate(names) if "wavelength" in n), 0)
                y_col = next((i for i, n in enumerate(names)
                              if "intensity" in n or "counts" in n), 1)
                header = True
                continue
            try:
                wl.append(float(row[x_col]))
                val.append(float(row[y_col]))
            except (ValueError, IndexError):
                continue
    if len(wl) < 8:
        raise ValueError(f"{Path(path).name}: spectrum has too few points")
    return np.asarray(wl), np.asarray(val), meta


def load_folder(folder: Path) -> GapScan:
    """Load every `*spectrum<z>.csv` of a folder (z in mm, from the file name)."""
    items = []
    for p in Path(folder).glob("*.csv"):
        m = _NAME_RE.search(p.name)
        if m:
            items.append((float(m.group(1)), p))
    if len(items) < 2:
        raise ValueError("폴더에 '…spectrum<Z>.csv' 형식의 파일이 2개 이상 있어야 합니다.")
    items.sort()
    wl0, spectra, meta = None, [], {}
    for z, p in items:
        wl, y, m = read_spectrum_csv(p)
        if wl0 is None:
            wl0, meta = wl, m
        elif len(wl) != len(wl0):
            raise ValueError(f"{p.name}: 픽셀 수가 다른 파일과 다릅니다.")
        spectra.append(y)
    return GapScan(np.array([z for z, _ in items]), wl0, np.vstack(spectra),
                   {k: v for k, v in meta.items() if k in ("Model", "Serial",
                                                          "Integration Time (ms)")})


# -- Fabry-Perot model ----------------------------------------------------------------
def fp_reflectance(wl_nm, gap_um: float, r_sample: float, n_fiber: float = N_FIBER,
                   phase: float = 0.0):
    """Reflectance seen from the fiber: fiber facet / air gap / sample (intensity
    reflectance r_sample of the sample surface).  Airy sum with multiple reflections."""
    wl = np.asarray(wl_nm, dtype=float)
    r1 = (n_fiber - 1.0) / (n_fiber + 1.0)
    r2 = -np.sqrt(max(r_sample, 0.0))                     # air -> sample
    delta = 4 * np.pi * gap_um * 1e3 / wl + phase         # round trip phase
    e = np.exp(1j * delta)
    r = r1 + (1 - r1 ** 2) * r2 * e / (1 + r1 * r2 * e)
    return np.abs(r) ** 2


def fringe_visibility(r_sample: float, n_fiber: float = N_FIBER) -> float:
    """Two-beam visibility (Imax - Imin) / (Imax + Imin) of the fringes."""
    r1 = (n_fiber - 1.0) / (n_fiber + 1.0)
    a, b = r1 ** 2, (1 - r1 ** 2) ** 2 * r_sample
    return float(2 * np.sqrt(a * b) / (a + b)) if a + b > 0 else 0.0


def spectral_period_nm(wl_nm: float, gap_um: float) -> float:
    """Fringe spacing in wavelength for a given gap (n_air = 1)."""
    return wl_nm ** 2 / (2 * gap_um * 1e3)


def z_period_nm(wl_nm: float = LASER_NM) -> float:
    """Gap change (nm) for one intensity period when Z is scanned: lambda / 2."""
    return wl_nm / 2


# -- fringe analysis of one spectrum --------------------------------------------------
@dataclass
class FringeResult:
    gap_um: float | None
    snr: float = 0.0
    amplitude: float = 0.0           # counts, fitted cosine amplitude
    wl_period_nm: float | None = None
    fit: np.ndarray | None = None    # fitted fringe (cos + offset) on the spectrum's pixels
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.gap_um is not None


def _detrend(y: np.ndarray, width: int) -> np.ndarray:
    width = max(3, width | 1)
    pad = width // 2
    ypad = np.pad(y, pad, mode="edge")
    base = np.convolve(ypad, np.ones(width) / width, mode="valid")
    return y - base


def analyze_fringes(wl: np.ndarray, y: np.ndarray, min_gap_um: float = MIN_GAP_UM,
                    max_gap_um: float | None = None, snr_min: float = 8.0) -> FringeResult:
    """Estimate the gap from spectral fringes: FFT of the detrended spectrum on a uniform
    1/lambda axis (peak position = optical path 2d), then a least-squares cosine fit to
    refine d.  Gaps above the pixel-sampling limit alias; max_gap_um defaults to 90 % of
    that limit."""
    wl = np.asarray(wl, dtype=float)
    y = np.asarray(y, dtype=float)
    order = np.argsort(wl)
    wl, y = wl[order], y[order]
    k = 1e3 / wl[::-1]                      # 1/um, ascending
    yk = y[::-1]
    n = len(k)
    kk = np.linspace(k[0], k[-1], n)
    dk = kk[1] - kk[0]
    uniform = np.interp(kk, k, yk)
    detr = _detrend(uniform, max(5, n // 12))  # remove slow envelope
    nyq_gap = 1 / (4 * dk)                  # OPD = 2d <= 1/(2 dk)
    max_gap = min(max_gap_um or np.inf, 0.9 * nyq_gap)
    nfft = 8 * n
    spec = np.abs(np.fft.rfft(detr * np.hanning(n), nfft))
    opd = np.fft.rfftfreq(nfft, dk)         # um
    gap_axis = opd / 2
    sel = (gap_axis >= min_gap_um) & (gap_axis <= max_gap)
    if sel.sum() < 4:
        return FringeResult(None, reason="분석 가능한 gap 범위가 없습니다.")
    band = spec[sel]
    j = int(np.argmax(band))
    noise = float(np.median(band)) + 1e-12
    snr = float(band[j] / noise)
    g0 = float(gap_axis[sel][j])
    if snr < snr_min:
        return FringeResult(None, snr=snr, reason=f"fringe 없음 (SNR {snr:.1f} < {snr_min:g})")

    def lsq(g: float):
        phase = 4 * np.pi * g * kk
        a = np.column_stack([np.cos(phase), np.sin(phase), np.ones(n)])
        coef, *_ = np.linalg.lstsq(a, uniform, rcond=None)
        res = uniform - a @ coef
        return float(res @ res), coef

    step = 1 / (2 * (kk[-1] - kk[0]))       # about half an FFT bin in gap
    grid = np.linspace(g0 - step, g0 + step, 41)
    best = min(grid, key=lambda g: lsq(g)[0])
    _, coef = lsq(best)
    amp = float(np.hypot(coef[0], coef[1]))
    phase_px = 4 * np.pi * best * (1e3 / wl)
    fit = coef[0] * np.cos(phase_px) + coef[1] * np.sin(phase_px) + coef[2]
    centre = float(np.median(wl))
    return FringeResult(best, snr, amp, spectral_period_nm(centre, best), fit)


# -- gap vs stage position ---------------------------------------------------------------
@dataclass
class GapLine:
    slope_um_per_mm: float
    contact_z_mm: float              # Z where the fitted gap is 0
    rms_um: float
    n: int


def fit_gap_vs_z(z_mm, gap_um) -> GapLine | None:
    z, g = np.asarray(z_mm, float), np.asarray(gap_um, float)
    ok = np.isfinite(g)
    if ok.sum() < 2 or np.ptp(z[ok]) == 0:
        return None
    b, a = np.polyfit(z[ok], g[ok], 1)
    res = g[ok] - (a + b * z[ok])
    contact = -a / b if abs(b) > 1e-9 else float("nan")
    return GapLine(float(b), float(contact), float(np.sqrt(np.mean(res ** 2))), int(ok.sum()))


def z_fringe(z_mm, signal, wl_nm: float = LASER_NM) -> tuple[float, float] | None:
    """Intensity period along Z (nm of gap change per period) and its fringe strength
    (FFT peak / median).  Needs steps below lambda/4 or the period aliases; None when the
    scan is too coarse or too short."""
    z = np.asarray(z_mm, float) * 1e6        # nm
    s = np.asarray(signal, float)
    ok = np.isfinite(s)
    z, s = z[ok], s[ok]
    if len(z) < 16:
        return None
    step = float(np.median(np.diff(z)))
    if step <= 0 or step > wl_nm / 4:
        return None
    zz = np.arange(z[0], z[-1], step)
    s = np.interp(zz, z, s)
    s = s - np.polyval(np.polyfit(zz, s, 2), zz)
    spec = np.abs(np.fft.rfft(s * np.hanning(len(s)), 8 * len(s)))
    f = np.fft.rfftfreq(8 * len(s), step)    # 1/nm
    lo = f > 1 / (wl_nm * 4)
    j = int(np.argmax(np.where(lo, spec, 0)))
    if f[j] <= 0:
        return None
    return 1 / float(f[j]), float(spec[j] / (np.median(spec[lo]) + 1e-12))
