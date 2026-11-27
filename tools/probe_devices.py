"""List connected cameras and Thorlabs XA devices (no motion is commanded)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scanner.devices import thorlabs_xa as xa


def probe_stage():
    lib = xa.XaLibrary()
    lib.startup()
    try:
        print("XA API:", lib.api_version())
        devices = lib.list_devices()
        print(f"Thorlabs devices: {len(devices)}")
        for d in devices:
            print(f"  {d.device:>12} {d.part_number:8} type={d.device_type:<3} "
                  f"parent={d.parent or '-':>12} {d.description} [{d.transport}]")
        for d in devices:
            if d.parent:
                continue
            ctrl = xa.XaController(lib, d.device)
            try:
                for ax in ctrl.axes:
                    st = ax.status(wait_ms=1000)
                    print(f"  {ax.name}: product={ax.connected_product()!r} "
                          f"pos={st.position:.4f} {ax.unit_name} raw={st.raw_position} "
                          f"bits=0x{st.bits:08X} range={ax.travel_range()}")
                    try:
                        print(f"     velocity/accel={ax.get_velocity()} jog_step={ax.get_jog_step()} "
                              f"enabled={ax.is_enabled()}")
                    except xa.XaError as e:
                        print(f"     params error: {e}")
            finally:
                ctrl.close()
    finally:
        lib.shutdown()


def probe_camera():
    from scanner.devices.camera import list_cameras
    cams = list_cameras()
    print(f"Cameras: {len(cams)}")
    for c in cams:
        print("  ", c)


if __name__ == "__main__":
    for fn in (probe_stage, probe_camera):
        try:
            fn()
        except Exception as e:
            print(f"{fn.__name__} error: {e!r}")
