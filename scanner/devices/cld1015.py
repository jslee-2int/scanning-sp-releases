"""Thorlabs CLD1015 compact laser diode driver + TEC controller (USBTMC / SCPI through VISA).

Commands follow the CLD101x operation manual, chapter 4 (SCPI): LD output = OUTPut1,
LD source = SOURce1, LD current/voltage sense = SENSe3/SENSe4, TEC output = OUTPut2, TEC source
= SOURce2, temperature sense = SENSe2.  Needs a VISA runtime (NI-VISA / the Thorlabs driver
package) and `pyvisa`.

Safety rules of this module:
  * connecting only reads; it never changes the instrument's state,
  * the LD current setpoint is limited to the instrument's own current limit (the limit is
    read, never raised from here),
  * close() switches the LD output off first (the TEC is left as it is).
"""
from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field

VID_PID = "0x1313::0x804F"

# STATus:MEASurement:CONDition bits (manual 4.3.3)
MEAS_BITS = {
    0: "키잠금(Keylock) 보호 동작",
    1: "LD 출력 컴플라이언스 전압 도달",
    2: "인터락(Interlock) 동작",
    3: "LD 전류 한계 도달",
    7: "TEC 전류 한계 도달",
    8: "온도 보호 동작",
    9: "온도 윈도우 이탈",
    10: "온도 센서 이상",
    11: "TEC 컴플라이언스 전압 도달",
    13: "소켓 연결 이상 (소켓 없음/알 수 없음)",
    14: "장비 과열",
}


class LaserError(RuntimeError):
    pass


@dataclass
class LaserState:
    ld_on: bool = False
    tec_on: bool = False
    ld_current: float = 0.0          # A, measured
    ld_voltage: float = 0.0          # V, measured
    temperature: float = float("nan")  # °C, measured
    tec_current: float = 0.0         # A
    meas_condition: int = 0
    ld_setpoint: float = 0.0         # A
    temp_setpoint: float = float("nan")
    errors: list[str] = field(default_factory=list)

    @property
    def warnings(self) -> list[str]:
        return [text for bit, text in MEAS_BITS.items() if self.meas_condition >> bit & 1]


@dataclass
class Limits:
    current_limit: float = 0.0       # A, the instrument's LD current limit (setpoint maximum)
    current_max: float = 0.0         # A, hardware maximum
    temp_min: float = 10.0           # °C, TEC setpoint range
    temp_max: float = 50.0
    mode: str = "CURR"               # LD source function
    tec_mode: str = "TEMP"
    idn: str = ""


def list_resources() -> list[str]:
    """VISA resource names of connected CLD101x units."""
    try:
        import pyvisa
        rm = pyvisa.ResourceManager()
        return [r for r in rm.list_resources() if VID_PID.lower() in r.lower()]
    except Exception:
        return []


class Cld1015:
    TIMEOUT_MS = 2000

    def __init__(self, resource: str):
        try:
            import pyvisa
        except ImportError as e:
            raise LaserError("pyvisa가 설치되어 있지 않습니다.") from e
        try:
            self._rm = pyvisa.ResourceManager()
            self.inst = self._rm.open_resource(resource)
        except Exception as e:
            raise LaserError(f"VISA 연결 실패: {e}") from e
        self.inst.timeout = self.TIMEOUT_MS
        self.resource = resource
        self.limits = Limits()
        self._closed = False
        try:
            self.limits.idn = self.query("*IDN?")
            if "CLD1" not in self.limits.idn:
                raise LaserError(f"CLD101x가 아닙니다: {self.limits.idn}")
            self.refresh_limits()
        except Exception:
            self.close(leave_ld=True)
            raise

    # -- low level -----------------------------------------------------------------
    def query(self, cmd: str) -> str:
        try:
            return self.inst.query(cmd).strip()
        except Exception as e:
            raise LaserError(f"{cmd}: {e}") from e

    def write(self, cmd: str) -> None:
        try:
            self.inst.write(cmd)
        except Exception as e:
            raise LaserError(f"{cmd}: {e}") from e

    def fquery(self, cmd: str) -> float:
        return float(self.query(cmd))

    def error_queue(self) -> list[str]:
        out = []
        for _ in range(10):
            e = self.query("SYSTem:ERRor?")
            if e.startswith("+0") or e.startswith("0"):
                break
            out.append(e)
        return out

    # -- information -----------------------------------------------------------------
    def refresh_limits(self) -> Limits:
        lim = self.limits
        lim.current_limit = self.fquery("SOURce1:CURRent:LIMit:AMPLitude?")
        lim.current_max = self.fquery("SOURce1:CURRent:LIMit:AMPLitude? MAX")
        lim.temp_min = self.fquery("SOURce2:TEMPerature:SPOint? MIN")
        lim.temp_max = self.fquery("SOURce2:TEMPerature:SPOint? MAX")
        lim.mode = self.query("SOURce1:FUNCtion:MODE?")
        lim.tec_mode = self.query("SOURce2:FUNCtion:MODE?")
        return lim

    def read_state(self, with_setpoints: bool = False) -> LaserState:
        s = LaserState()
        s.ld_on = self.query("OUTPut1:STATe?") == "1"
        s.tec_on = self.query("OUTPut2:STATe?") == "1"
        s.ld_current = self.fquery("SENSe3:CURRent:DC:DATA?")
        s.ld_voltage = self.fquery("SENSe4:VOLTage:DC:DATA?")
        s.temperature = self.fquery("SENSe2:TEMPerature:DATA?")
        s.tec_current = self.fquery("SOURce2:CURRent:DATA?")
        s.meas_condition = int(float(self.query("STATus:MEASurement:CONDition?")))
        if with_setpoints:
            s.ld_setpoint = self.fquery("SOURce1:CURRent:LEVel:IMMediate:AMPLitude?")
            s.temp_setpoint = self.fquery("SOURce2:TEMPerature:SPOint?")
        return s

    # -- control ---------------------------------------------------------------------
    def set_current(self, amps: float) -> None:
        """LD current setpoint (A), never above the instrument's own limit."""
        self.refresh_limits()
        if self.limits.mode != "CURR":
            raise LaserError("LD가 전류 모드가 아닙니다 (장비의 소스 모드: "
                             f"{self.limits.mode}).")
        if not math.isfinite(amps) or amps < 0:
            raise LaserError("전류는 0 이상이어야 합니다.")
        if amps > self.limits.current_limit + 1e-9:
            raise LaserError(f"설정 전류 {amps:.4f} A가 장비의 전류 한계 "
                             f"{self.limits.current_limit:.4f} A보다 큽니다.")
        self.write(f"SOURce1:CURRent:LEVel:IMMediate:AMPLitude {amps:.6f}")
        self._check_errors()

    def write_current(self, amps: float) -> None:
        """Fast current setpoint write for ramps: clamped to the cached instrument limit, no
        read-back (set_current() does the full check; errors are read after the ramp)."""
        amps = min(max(amps, 0.0), self.limits.current_limit)
        self.write(f"SOURce1:CURRent:LEVel:IMMediate:AMPLitude {amps:.6f}")

    def ramp_off_blocking(self, seconds: float = 3.0, tick_s: float = 0.1) -> None:
        """Lower the LD current linearly to 0 in `seconds`, then switch the output off. Used when
        the program disconnects / exits with the laser on (blocks for `seconds`)."""
        start = self.fquery("SENSe3:CURRent:DC:DATA?")
        t0 = time.monotonic()
        while True:
            f = min(1.0, (time.monotonic() - t0) / seconds)
            self.write_current(start * (1.0 - f))
            if f >= 1.0:
                break
            time.sleep(tick_s)
        self.write("OUTPut1:STATe 0")

    def set_ld_output(self, on: bool) -> None:
        self.write(f"OUTPut1:STATe {1 if on else 0}")
        self._check_errors()

    def set_tec_output(self, on: bool) -> None:
        self.write(f"OUTPut2:STATe {1 if on else 0}")
        self._check_errors()

    def set_temperature(self, celsius: float) -> None:
        self.refresh_limits()
        lim = self.limits
        if not (lim.temp_min <= celsius <= lim.temp_max):
            raise LaserError(f"온도 설정은 {lim.temp_min:g}~{lim.temp_max:g} °C 범위여야 합니다.")
        if self.query("UNIT:TEMPerature?").upper() not in ("CEL", "C", "CELS", "CELSIUS"):
            self.write("UNIT:TEMPerature CEL")
        self.write(f"SOURce2:TEMPerature:SPOint {celsius:.3f}")
        self._check_errors()

    def _check_errors(self) -> None:
        errors = self.error_queue()
        if errors:
            raise LaserError("장비 오류: " + "; ".join(errors))

    def close(self, leave_ld: bool = False) -> None:
        """Release the instrument. The LD output is switched off first (leave_ld=True skips
        that, used when the connection attempt itself failed)."""
        if self._closed:
            return
        self._closed = True
        try:
            if not leave_ld:
                try:
                    self.inst.write("OUTPut1:STATe 0")
                except Exception:
                    pass
            self.inst.close()
        finally:
            try:
                self._rm.close()
            except Exception:
                pass


class SimCld1015:
    """Simulated CLD1015 for testing the GUI without hardware."""
    resource = "SIM::CLD1015"

    def __init__(self, resource: str = "SIM::CLD1015"):
        self.limits = Limits(current_limit=0.41, current_max=1.515, idn="Thorlabs,CLD1015,SIM,2.3.0")
        self._ld_on = False
        self._tec_on = False
        self._i_set = 0.0
        self._t_set = 25.0
        self._t = 32.0
        self._t0 = time.monotonic()
        self.writes: list[str] = []

    def read_state(self, with_setpoints: bool = False) -> LaserState:
        now = time.monotonic()
        dt, self._t0 = now - self._t0, now
        target = self._t_set if self._tec_on else 32.0
        self._t += (target - self._t) * min(1.0, dt / 8.0)
        s = LaserState(ld_on=self._ld_on, tec_on=self._tec_on)
        s.ld_current = self._i_set if self._ld_on else 0.0
        s.ld_current += random.gauss(0, 1e-4) if self._ld_on else 0.0
        s.ld_voltage = 1.6 + 2.0 * s.ld_current if self._ld_on else 0.0
        s.temperature = self._t + random.gauss(0, 0.005)
        s.tec_current = (self._t - self._t_set) * 0.12 if self._tec_on else 0.0
        s.ld_setpoint, s.temp_setpoint = self._i_set, self._t_set
        s.meas_condition = 0 if self._tec_on and abs(self._t - self._t_set) < 0.3 else 1 << 9
        return s

    def refresh_limits(self) -> Limits:
        return self.limits

    def set_current(self, amps: float) -> None:
        if not math.isfinite(amps) or amps < 0:
            raise LaserError("전류는 0 이상이어야 합니다.")
        if amps > self.limits.current_limit + 1e-9:
            raise LaserError(f"설정 전류 {amps:.4f} A가 장비의 전류 한계 "
                             f"{self.limits.current_limit:.4f} A보다 큽니다.")
        self._i_set = amps
        self.writes.append(f"I {amps}")

    def write_current(self, amps: float) -> None:
        self._i_set = min(max(amps, 0.0), self.limits.current_limit)

    def ramp_off_blocking(self, seconds: float = 3.0, tick_s: float = 0.1) -> None:
        self._i_set, self._ld_on = 0.0, False
        self.writes.append("ramp off")

    def set_ld_output(self, on: bool) -> None:
        self._ld_on = on
        self.writes.append(f"LD {on}")

    def set_tec_output(self, on: bool) -> None:
        self._tec_on = on
        self.writes.append(f"TEC {on}")

    def set_temperature(self, celsius: float) -> None:
        if not (self.limits.temp_min <= celsius <= self.limits.temp_max):
            raise LaserError(f"온도 설정은 {self.limits.temp_min:g}~{self.limits.temp_max:g} °C "
                             "범위여야 합니다.")
        self._t_set = celsius
        self.writes.append(f"T {celsius}")

    def close(self, leave_ld: bool = False) -> None:
        if not leave_ld:
            self._ld_on = False
            self.writes.append("close: LD off")
