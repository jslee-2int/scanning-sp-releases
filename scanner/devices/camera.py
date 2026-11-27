"""HuaTengVision (MVCAMSDK) camera wrapper returning numpy frames."""
from __future__ import annotations

import platform
import threading

import numpy as np

from scanner.vendor import mvsdk


def list_cameras() -> list[str]:
    return [f"{d.GetFriendlyName()} ({d.GetPortType()}, SN {d.GetSn()})"
            for d in mvsdk.CameraEnumerateDevice()]


class HuaTengCamera:
    def __init__(self):
        self.h = 0
        self.mono = False
        self.width = 0
        self.height = 0
        self._buf = 0
        self._lock = threading.Lock()

    @property
    def is_open(self) -> bool:
        return self.h != 0

    def open(self, index: int = 0) -> str:
        devs = mvsdk.CameraEnumerateDevice()
        if index >= len(devs):
            raise RuntimeError("카메라를 찾을 수 없습니다.")
        info = devs[index]
        self.h = mvsdk.CameraInit(info, -1, -1)
        cap = mvsdk.CameraGetCapability(self.h)
        self.mono = cap.sIspCapacity.bMonoSensor != 0
        mvsdk.CameraSetIspOutFormat(
            self.h, mvsdk.CAMERA_MEDIA_TYPE_MONO8 if self.mono else mvsdk.CAMERA_MEDIA_TYPE_BGR8)
        mvsdk.CameraSetTriggerMode(self.h, 0)  # continuous
        size = cap.sResolutionRange.iWidthMax * cap.sResolutionRange.iHeightMax * (1 if self.mono else 3)
        self._buf = mvsdk.CameraAlignMalloc(size, 16)
        mvsdk.CameraPlay(self.h)
        return info.GetFriendlyName()

    def close(self) -> None:
        with self._lock:
            if self.h:
                mvsdk.CameraUnInit(self.h)
                self.h = 0
            if self._buf:
                mvsdk.CameraAlignFree(self._buf)
                self._buf = 0

    def grab(self, timeout_ms: int = 200) -> np.ndarray | None:
        """Returns a BGR (or mono) frame copy, or None on timeout."""
        with self._lock:
            if not self.h:
                return None
            try:
                raw, head = mvsdk.CameraGetImageBuffer(self.h, timeout_ms)
            except mvsdk.CameraException as e:
                if e.error_code == mvsdk.CAMERA_STATUS_TIME_OUT:
                    return None
                raise
            try:
                mvsdk.CameraImageProcess(self.h, raw, self._buf, head)
            finally:
                mvsdk.CameraReleaseImageBuffer(self.h, raw)
            if platform.system() == "Windows":
                mvsdk.CameraFlipFrameBuffer(self._buf, head, 1)
            data = (mvsdk.c_ubyte * head.uBytes).from_address(self._buf)
            ch = 1 if head.uiMediaType == mvsdk.CAMERA_MEDIA_TYPE_MONO8 else 3
            frame = np.frombuffer(data, dtype=np.uint8).reshape(head.iHeight, head.iWidth, ch).copy()
            self.height, self.width = head.iHeight, head.iWidth
            return frame

    # -- exposure / gain (exposure in microseconds) -------------------------
    def exposure_range(self) -> tuple[float, float]:
        lo, hi, _ = mvsdk.CameraGetExposureTimeRange(self.h)
        return lo, hi

    def exposure(self) -> float:
        return mvsdk.CameraGetExposureTime(self.h)

    def set_exposure(self, us: float) -> None:
        mvsdk.CameraSetExposureTime(self.h, us)

    def auto_exposure(self) -> bool:
        return bool(mvsdk.CameraGetAeState(self.h))

    def set_auto_exposure(self, on: bool) -> None:
        mvsdk.CameraSetAeState(self.h, 1 if on else 0)

    def gain_range(self) -> tuple[float, float]:
        lo, hi, _ = mvsdk.CameraGetAnalogGainXRange(self.h)
        return lo, hi

    def gain(self) -> float:
        return mvsdk.CameraGetAnalogGainX(self.h)

    def set_gain(self, gain: float) -> None:
        mvsdk.CameraSetAnalogGainX(self.h, gain)

    def white_balance_once(self) -> None:
        if not self.mono:
            mvsdk.CameraSetOnceWB(self.h)
