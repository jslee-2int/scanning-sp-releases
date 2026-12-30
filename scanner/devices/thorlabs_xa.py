"""Thorlabs XA native API (tlmc_xa_native.dll) ctypes binding.

Only the subset needed for stage control is bound. Struct layouts and enum
values follow tlmc_xa_native_api.h (v1.11, C mode, #pragma pack(1)).
"""
from __future__ import annotations

import ctypes
import os
import time
from ctypes import (POINTER, Structure, Union, byref, c_bool, c_char, c_char_p, c_double,
                    c_float, c_int16, c_int32, c_int64, c_longlong, c_uint, c_uint8,
                    c_uint16, c_uint32)
from dataclasses import dataclass

DEFAULT_DLL_DIR = r"C:\Program Files\Thorlabs XA\SDK\Native (C, C++)\Libraries\x64"

NO_WAIT = 0
INFINITE_WAIT = -1

# --- enums -----------------------------------------------------------------
RESULT_NAMES = {
    0: "Success", 1: "FunctionNotSupported", 2: "DeviceNotFound", 3: "DeviceNotSupported",
    4: "Timeout", 5: "Fail", 6: "InsufficientFirmware", 7: "AlreadyStarted",
    8: "StartRequired", 9: "AllocationError", 10: "InternalError", 11: "InvalidHandle",
    12: "InvalidArgument", 13: "ItemIsReadOnly", 14: "LoadParamsError", 15: "TransportError",
    16: "TransportClosed", 17: "TransportNotAvailable", 18: "SharingModeNotAvailable",
    19: "NotInitialized", 20: "NoFreeHandles", 21: "VerificationFailure", 22: "DataNotLoaded",
    23: "ConnectedProductNotSupported", 24: "SimulationCreationError",
    25: "ConnectedProductNotSet", 26: "CalibrationFileNotPresent", 27: "ConnectedProductUnknown",
}
SUCCESS = 0
ALREADY_STARTED = 7

OPERATING_MODE_DEFAULT = 0x00000100  # StatusPushedByController | SendEndOfMoveMessages

MOVE_ABSOLUTE = 0
MOVE_RELATIVE = 2
MOVE_CONTINUOUS_FORWARD = 4
MOVE_CONTINUOUS_REVERSE = 5
MOVE_JOG_FORWARD = 6
MOVE_JOG_REVERSE = 7

STOP_IMMEDIATE = 1
STOP_PROFILED = 2

ENABLED = 0x01
DISABLED = 0x02

SCALE_DISTANCE = 1
SCALE_VELOCITY = 2
SCALE_ACCELERATION = 3

UNIT_NAMES = {
    0: "", 1: "mm", 2: "deg", 3: "rad", 4: "cycles", 5: "µm", 6: "V", 7: "counts",
    20: "steps",
}

DEVICE_TYPE_UMCX_BASE = 20
DEVICE_TYPE_UMCX_BRUSHLESS_CH = 21
DEVICE_TYPE_UMCX_STEPPER_CH = 22


class StatusBit:
    CW_HARD_LIMIT = 0x00000001
    CCW_HARD_LIMIT = 0x00000002
    CW_SOFT_LIMIT = 0x00000004
    CCW_SOFT_LIMIT = 0x00000008
    MOVING_CW = 0x00000010
    MOVING_CCW = 0x00000020
    JOGGING_CW = 0x00000040
    JOGGING_CCW = 0x00000080
    CONNECTED = 0x00000100
    HOMING = 0x00000200
    HOMED = 0x00000400
    INITIALIZING = 0x00000800
    TRACKING = 0x00001000
    SETTLED = 0x00002000
    POSITION_ERROR = 0x00004000
    INSTRUMENT_ERROR = 0x00008000
    INTERLOCK = 0x00010000
    OVERTEMPERATURE = 0x00020000
    OVERCURRENT = 0x04000000
    POWER_OK = 0x10000000
    ACTIVE = 0x20000000
    ERROR = 0x40000000
    ENABLED = 0x80000000

    MOVING = MOVING_CW | MOVING_CCW | JOGGING_CW | JOGGING_CCW


# --- structs (pack 1) ------------------------------------------------------
class TLMC_Value(Union):
    _pack_ = 1
    _fields_ = [("int64Value", c_int64), ("boolValue", c_bool),
                ("string", c_char * 24), ("floatValue", c_float)]


class TLMC_ApiVersion(Structure):
    _pack_ = 1
    _fields_ = [("major", c_uint16), ("minor", c_uint16), ("patch", c_uint16),
                ("build", c_uint32), ("prereleaseLabel", c_char * 32),
                ("displayString", c_char * 64)]


class TLMC_DeviceInfo(Structure):
    _pack_ = 1
    _fields_ = [("deviceFamily", c_uint8), ("deviceType", c_uint32),
                ("partNumber", c_char * 8), ("device", c_char * 64),
                ("transport", c_char * 128), ("parentDevice", c_char * 64),
                ("deviceTypeDescription", c_char * 256)]


class TLMC_ConnectedProductInfo(Structure):
    _pack_ = 1
    _fields_ = [("productName", c_char * 64), ("partNumber", c_char * 16),
                ("axisType", c_uint16), ("movementType", c_uint16), ("unitType", c_uint16),
                ("distanceScaleFactor", c_double), ("velocityScaleFactor", c_double),
                ("accelerationScaleFactor", c_double), ("minPosition", c_double),
                ("maxPosition", c_double), ("maxVelocity", c_double),
                ("maxAcceleration", c_double)]


class TLMC_UniversalStatus(Structure):
    _pack_ = 1
    _fields_ = [("position", c_int32), ("velocity", c_int16), ("motorCurrent", c_int16),
                ("statusBits", c_uint32)]


class TLMC_UmcStatus(Structure):
    _pack_ = 1
    _fields_ = [("position", c_int32), ("encoderCount", c_int32), ("velocity", c_int16),
                ("motorCurrent", c_int16), ("statusBits", c_uint32)]


class TLMC_VelocityParams(Structure):
    _pack_ = 1
    _fields_ = [("minVelocity", c_uint32), ("acceleration", c_uint32),
                ("maxVelocity", c_uint32)]


class TLMC_JogParams(Structure):
    _pack_ = 1
    _fields_ = [("mode", c_uint16), ("stepSize", c_int32), ("minVelocity", c_uint32),
                ("acceleration", c_uint32), ("maxVelocity", c_uint32), ("stopMode", c_uint16)]


class XaError(RuntimeError):
    def __init__(self, func: str, code: int):
        self.func = func
        self.code = code
        super().__init__(f"{func} failed: {RESULT_NAMES.get(code, code)} ({code})")


def _s(raw: bytes) -> str:
    return raw.decode("latin-1", errors="replace").rstrip("\x00")


# --- library ---------------------------------------------------------------
_H = c_uint  # TLMC_DeviceHandle
_W = c_longlong  # maxWaitInMilliseconds

_PROTOTYPES = {
    "TLMC_GetApiVersion": [POINTER(TLMC_ApiVersion)],
    "TLMC_Startup": [c_char_p],
    "TLMC_Shutdown": [],
    "TLMC_CreateSimulation": [c_char_p],
    "TLMC_RemoveSimulation": [c_char_p],
    "TLMC_GetDeviceListItemCount": [POINTER(c_uint16)],
    "TLMC_GetDeviceListItems": [c_uint16, c_uint16, POINTER(TLMC_DeviceInfo), POINTER(c_uint16)],
    "TLMC_Open": [c_char_p, c_char_p, c_uint32, POINTER(_H)],
    "TLMC_Close": [_H],
    "TLMC_GetChannel": [_H, c_uint8, POINTER(_H)],
    "TLMC_GetDeviceInfo": [_H, POINTER(TLMC_DeviceInfo)],
    "TLMC_GetConnectedProduct": [_H, c_char_p, c_uint],
    "TLMC_GetConnectedProductInfo": [_H, POINTER(TLMC_ConnectedProductInfo)],
    "TLMC_Home": [_H, _W],
    "TLMC_Identify": [_H],
    "TLMC_Move": [_H, c_uint8, c_int32, _W],
    "TLMC_Stop": [_H, c_uint8, _W],
    "TLMC_ConvertFromDeviceToPhysical": [_H, c_uint16, c_int64, POINTER(c_double), POINTER(c_uint16)],
    "TLMC_ConvertFromPhysicalToDevice": [_H, c_uint16, c_uint16, c_double, POINTER(c_int64)],
    "TLMC_GetPreferredPhysicalUnit": [_H, c_uint16, POINTER(c_uint16)],
    "TLMC_GetEnableState": [_H, POINTER(c_uint8), _W],
    "TLMC_SetEnableState": [_H, c_uint8, _W],
    "TLMC_GetUniversalStatus": [_H, POINTER(TLMC_UniversalStatus), _W],
    "TLMC_GetUmcStatus": [_H, POINTER(TLMC_UmcStatus), _W],
    "TLMC_GetVelocityParams": [_H, POINTER(TLMC_VelocityParams), _W],
    "TLMC_SetVelocityParams": [_H, POINTER(TLMC_VelocityParams)],
    "TLMC_GetJogParams": [_H, POINTER(TLMC_JogParams), _W],
    "TLMC_SetJogParams": [_H, POINTER(TLMC_JogParams)],
}


def log(msg: str) -> None:
    """Append a timestamped line to %APPDATA%\\scaning_sp\\stage.log (connect / close trail, to
    diagnose a controller that is not released). Never raises."""
    try:
        path = os.path.join(os.environ.get("APPDATA", "."), "scaning_sp", "stage.log")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path) and os.path.getsize(path) > 200_000:
            os.replace(path, path + ".old")
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} pid={os.getpid()} {msg}\n")
    except OSError:
        pass


class XaLibrary:
    """Process-wide wrapper around tlmc_xa_native.dll (Startup/Shutdown)."""

    def __init__(self, dll_dir: str = DEFAULT_DLL_DIR):
        if os.path.isdir(dll_dir):
            self._dll_dir_handle = os.add_dll_directory(dll_dir)
            path = os.path.join(dll_dir, "tlmc_xa_native.dll")
        else:
            path = "tlmc_xa_native.dll"
        self._dll = ctypes.WinDLL(path)
        for name, argtypes in _PROTOTYPES.items():
            fn = getattr(self._dll, name)
            fn.argtypes = argtypes
            fn.restype = c_uint16
        self._started = False

    def call(self, name: str, *args, ok=(SUCCESS,)) -> int:
        code = getattr(self._dll, name)(*args)
        if code not in ok:
            raise XaError(name, code)
        return code

    def startup(self) -> None:
        if not self._started:
            self.call("TLMC_Startup", None, ok=(SUCCESS, ALREADY_STARTED))
            self._started = True

    def shutdown(self) -> None:
        if self._started:
            t = time.monotonic()
            code = self._dll.TLMC_Shutdown()
            self._started = False
            log(f"TLMC_Shutdown -> {code} ({time.monotonic() - t:.2f}s)")

    def api_version(self) -> str:
        v = TLMC_ApiVersion()
        self.call("TLMC_GetApiVersion", byref(v))
        return _s(v.displayString) or f"{v.major}.{v.minor}.{v.patch}"

    def create_simulation(self, description_json: str) -> None:
        self.call("TLMC_CreateSimulation", description_json.encode())

    def remove_simulation(self, description_json: str) -> None:
        self.call("TLMC_RemoveSimulation", description_json.encode())

    def list_devices(self) -> list["DeviceEntry"]:
        n = c_uint16()
        self.call("TLMC_GetDeviceListItemCount", byref(n))
        if n.value == 0:
            return []
        arr = (TLMC_DeviceInfo * n.value)()
        copied = c_uint16()
        self.call("TLMC_GetDeviceListItems", 0, n.value, arr, byref(copied))
        return [DeviceEntry.from_struct(d) for d in arr[:copied.value]]

    def open(self, device: str, transport: str | None = None,
             mode: int = OPERATING_MODE_DEFAULT) -> int:
        h = _H()
        self.call("TLMC_Open", device.encode(), transport.encode() if transport else None,
                  mode, byref(h))
        return h.value

    def close(self, handle: int) -> None:
        code = self._dll.TLMC_Close(handle)
        log(f"TLMC_Close({handle}) -> {code}")

    def get_channel(self, handle: int, channel: int) -> int:
        h = _H()
        self.call("TLMC_GetChannel", handle, channel, byref(h))
        return h.value


@dataclass
class DeviceEntry:
    device: str
    part_number: str
    device_type: int
    transport: str
    parent: str
    description: str

    @classmethod
    def from_struct(cls, d: TLMC_DeviceInfo) -> "DeviceEntry":
        return cls(_s(d.device), _s(d.partNumber), d.deviceType, _s(d.transport),
                   _s(d.parentDevice), _s(d.deviceTypeDescription))


@dataclass
class AxisStatus:
    position: float
    raw_position: int
    bits: int

    def has(self, bit: int) -> bool:
        return bool(self.bits & bit)

    @property
    def moving(self) -> bool:
        return self.has(StatusBit.MOVING) or self.has(StatusBit.HOMING)


class XaAxis:
    """One motion channel. All public values are in physical units (mm, mm/s, mm/s²)."""

    def __init__(self, lib: XaLibrary, handle: int, name: str):
        self.lib = lib
        self.h = handle
        self.name = name
        self.unit = self._preferred_unit()
        self._umc = True

    # -- unit conversion --------------------------------------------------
    def _preferred_unit(self) -> int:
        u = c_uint16()
        try:
            self.lib.call("TLMC_GetPreferredPhysicalUnit", self.h, SCALE_DISTANCE, byref(u))
            return u.value
        except XaError:
            return 7  # encoder counts: connected product not set

    @property
    def unit_name(self) -> str:
        return UNIT_NAMES.get(self.unit, "")

    def to_physical(self, scale: int, value: int) -> float:
        out, unit = c_double(), c_uint16()
        try:
            self.lib.call("TLMC_ConvertFromDeviceToPhysical", self.h, scale, value,
                          byref(out), byref(unit))
            return out.value
        except XaError:
            return float(value)

    def to_device(self, scale: int, value: float) -> int:
        out = c_int64()
        unit = self._preferred_unit_for(scale)
        try:
            self.lib.call("TLMC_ConvertFromPhysicalToDevice", self.h, scale, unit, value, byref(out))
            return int(out.value)
        except XaError:
            return int(round(value))

    def _preferred_unit_for(self, scale: int) -> int:
        u = c_uint16()
        try:
            self.lib.call("TLMC_GetPreferredPhysicalUnit", self.h, scale, byref(u))
            return u.value
        except XaError:
            return 0

    # -- info ---------------------------------------------------------------
    def connected_product(self) -> str:
        buf = ctypes.create_string_buffer(64)
        try:
            self.lib.call("TLMC_GetConnectedProduct", self.h, buf, len(buf))
            return _s(buf.value)
        except XaError:
            return ""

    def travel_range(self) -> tuple[float, float] | None:
        info = TLMC_ConnectedProductInfo()
        try:
            self.lib.call("TLMC_GetConnectedProductInfo", self.h, byref(info))
        except XaError:
            return None
        if info.maxPosition <= info.minPosition:
            return None
        lo, hi = float(info.minPosition), float(info.maxPosition)
        # The DRV208's 8 mm travel is centered on the application's zero. XA reports
        # the same span as 0..8 mm, so expose it to the GUI as -4..+4 mm.
        if self.connected_product() == "DRV208":
            center = (lo + hi) / 2
            return lo - center, hi - center
        return lo, hi

    # -- status ---------------------------------------------------------------
    def status(self, wait_ms: int = NO_WAIT) -> AxisStatus:
        # uMCx channels only support GetUmcStatus; other controllers use GetUniversalStatus
        if self._umc:
            st = TLMC_UmcStatus()
            fn = "TLMC_GetUmcStatus"
        else:
            st = TLMC_UniversalStatus()
            fn = "TLMC_GetUniversalStatus"
        try:
            self.lib.call(fn, self.h, byref(st), wait_ms)
        except XaError as e:
            if e.code != 1 or not self._umc:
                raise
            self._umc = False
            return self.status(wait_ms)
        return AxisStatus(self.to_physical(SCALE_DISTANCE, st.position), st.position,
                          st.statusBits)

    def is_enabled(self) -> bool:
        s = c_uint8()
        self.lib.call("TLMC_GetEnableState", self.h, byref(s), 1000)
        return s.value == ENABLED

    def set_enabled(self, enabled: bool) -> None:
        self.lib.call("TLMC_SetEnableState", self.h, ENABLED if enabled else DISABLED, 2000)

    # -- motion (non-blocking unless wait_ms given) ---------------------------
    def home(self, wait_ms: int = NO_WAIT) -> None:
        self.lib.call("TLMC_Home", self.h, wait_ms)

    def move_to(self, position: float, wait_ms: int = NO_WAIT) -> None:
        self.lib.call("TLMC_Move", self.h, MOVE_ABSOLUTE,
                      self.to_device(SCALE_DISTANCE, position), wait_ms)

    def move_by(self, distance: float, wait_ms: int = NO_WAIT) -> None:
        self.lib.call("TLMC_Move", self.h, MOVE_RELATIVE,
                      self.to_device(SCALE_DISTANCE, distance), wait_ms)

    def move_continuous(self, forward: bool) -> None:
        mode = MOVE_CONTINUOUS_FORWARD if forward else MOVE_CONTINUOUS_REVERSE
        self.lib.call("TLMC_Move", self.h, mode, 0, NO_WAIT)

    def jog(self, forward: bool, wait_ms: int = NO_WAIT) -> None:
        self.lib.call("TLMC_Move", self.h, MOVE_JOG_FORWARD if forward else MOVE_JOG_REVERSE,
                      0, wait_ms)

    def stop(self, immediate: bool = False) -> None:
        self.lib.call("TLMC_Stop", self.h, STOP_IMMEDIATE if immediate else STOP_PROFILED, NO_WAIT)

    def identify(self) -> None:
        self.lib.call("TLMC_Identify", self.h)

    # -- velocity / jog params --------------------------------------------------
    def get_velocity(self) -> tuple[float, float]:
        """Returns (max_velocity, acceleration)."""
        p = TLMC_VelocityParams()
        self.lib.call("TLMC_GetVelocityParams", self.h, byref(p), 2000)
        return (self.to_physical(SCALE_VELOCITY, p.maxVelocity),
                self.to_physical(SCALE_ACCELERATION, p.acceleration))

    def set_velocity(self, max_velocity: float, acceleration: float) -> None:
        p = TLMC_VelocityParams()
        self.lib.call("TLMC_GetVelocityParams", self.h, byref(p), 2000)
        p.maxVelocity = self.to_device(SCALE_VELOCITY, max_velocity)
        p.acceleration = self.to_device(SCALE_ACCELERATION, acceleration)
        self.lib.call("TLMC_SetVelocityParams", self.h, byref(p))

    def get_jog_step(self) -> float:
        p = TLMC_JogParams()
        self.lib.call("TLMC_GetJogParams", self.h, byref(p), 2000)
        return self.to_physical(SCALE_DISTANCE, p.stepSize)

    def set_jog_step(self, step: float) -> None:
        p = TLMC_JogParams()
        self.lib.call("TLMC_GetJogParams", self.h, byref(p), 2000)
        p.stepSize = self.to_device(SCALE_DISTANCE, step)
        p.mode = 0x0002  # single step
        self.lib.call("TLMC_SetJogParams", self.h, byref(p))


class XaController:
    """A Thorlabs controller (e.g. uMC3 base unit) and its channels.

    uMCx channels appear in the device list as separate devices whose parent is the
    base unit serial; each is opened directly (TLMC_GetChannel is rejected for uMCx).
    Channels are ordered by serial number unless `channel_serials` is given.
    """

    def __init__(self, lib: XaLibrary, device: str,
                 axis_names: tuple[str, ...] = ("X", "Y", "Z"),
                 channel_serials: list[str] | None = None):
        self.lib = lib
        self.device = device
        self.handle = lib.open(device)
        log(f"opened controller {device}")
        self.axes: list[XaAxis] = []
        if channel_serials is None:
            channel_serials = sorted(d.device for d in lib.list_devices() if d.parent == device)
        try:
            for i, serial in enumerate(channel_serials):
                name = axis_names[i] if i < len(axis_names) else f"CH{i + 1}"
                self.axes.append(XaAxis(lib, lib.open(serial), name))
            if not self.axes:
                # single-channel controller: the device handle itself is the axis
                self.axes.append(XaAxis(lib, self.handle, axis_names[0]))
        except XaError:
            self.close()
            raise

    def stop_all(self, immediate: bool = True) -> None:
        for ax in self.axes:
            try:
                ax.stop(immediate)
            except XaError:
                pass

    def close(self) -> None:
        """Release the controller: profiled stop of anything still moving, then close every
        channel handle and the base handle (each step on its own, so one failure cannot leave
        the others open)."""
        log(f"close controller {self.device}")
        for ax in self.axes:
            try:
                if ax.status().moving:
                    ax.stop(False)
            except Exception as e:
                log(f"stop {ax.name} before close: {e}")
        for ax in self.axes:
            if ax.h != self.handle:
                try:
                    self.lib.close(ax.h)
                except Exception as e:
                    log(f"close {ax.name}: {e}")
        self.axes.clear()
        try:
            self.lib.close(self.handle)
        except Exception as e:
            log(f"close base: {e}")
