"""Wasatch Photonics spectrometer (the one ENLIGHTEN drives) via the Wasatch.PY driver.

Uses the same libusb0 driver ENLIGHTEN installs, so the two programs can't use the
spectrometer at the same time. The wasatch package is installed with --no-deps (its
declared deps pull in IDS/Ocean/BLE SDKs we don't need); only pyusb + crcmod are required.
"""
from __future__ import annotations

import logging

import numpy as np

WASATCH_VID = 0x24AA
WASATCH_PIDS = (0x1000, 0x2000, 0x4000)  # FX2 (silicon), FX2 (InGaAs), ARM

logging.getLogger("wasatch").setLevel(logging.WARNING)  # very chatty at INFO


def _find_devices() -> list:
    import usb.backend.libusb0
    import usb.core
    devs = usb.core.find(find_all=True, idVendor=WASATCH_VID,
                         backend=usb.backend.libusb0.get_backend())
    return [d for d in devs if d.idProduct in WASATCH_PIDS]


def list_spectrometers() -> int:
    return len(_find_devices())


class WasatchSpectrometer:
    def __init__(self):
        self.fid = None
        self.wavelengths = np.empty(0)
        self.model = ""
        self.serial = ""

    @property
    def is_open(self) -> bool:
        return self.fid is not None

    def open(self, index: int = 0) -> str:
        from wasatch.DeviceID import DeviceID
        from wasatch.FeatureIdentificationDevice import FeatureIdentificationDevice

        devs = _find_devices()
        if index >= len(devs):
            raise RuntimeError("분광기를 찾을 수 없습니다.")
        fid = FeatureIdentificationDevice(device_id=DeviceID(device=devs[index]),
                                          message_queue=None)
        resp = fid.connect()
        if not resp.data:
            raise RuntimeError(resp.error_msg or "연결 실패 (ENLIGHTEN이 실행 중인지 확인)")
        s = fid.settings
        s.update_wavecal()  # connect() leaves wavelengths in pixel space
        self.wavelengths = np.asarray(s.wavelengths, dtype=float)
        self.model, self.serial = s.eeprom.model, s.eeprom.serial_number
        self.fid = fid
        return f"{self.model} (SN {self.serial})"

    def close(self) -> None:
        if self.fid is not None:
            try:
                self.fid.disconnect()
            finally:
                self.fid = None

    def integration_range_ms(self) -> tuple[int, int]:
        e = self.fid.settings.eeprom
        return int(e.min_integration_time_ms), int(e.max_integration_time_ms)

    def integration_ms(self) -> int:
        return int(self.fid.settings.state.integration_time_ms)

    def set_integration_ms(self, ms: int) -> None:
        self.fid.set_integration_time_ms(int(ms))

    def read(self) -> np.ndarray | None:
        """One spectrum in counts (len = pixels), or None if the read returned nothing."""
        data = self.fid.get_line()
        if hasattr(data, "data"):  # SpectrometerResponse (error / timeout path)
            data = data.data
        if not data:
            return None
        return np.asarray(data, dtype=float)
