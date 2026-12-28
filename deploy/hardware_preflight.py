"""Bounded identity probes used by the headless and touchscreen startup paths."""

import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import sys


CAMERA_ROLES = ("front", "rear", "ai")
DEFAULT_SERIALS = ("17110310855", "17122514440", "17122611013")


def serial_identity(paths):
    """Accept known aliases and explicit stable links without opening a TTY."""
    matches = {}
    for name in paths:
        path = Path(name)
        stable = path.parent in (Path("/dev/serial/by-id"), Path("/dev/serial/by-path"))
        alias = str(path) in ("/dev/esp32", "/dev/hoverboard", "/dev/rplidar", "/dev/lidar")
        try:
            target = path.resolve(strict=True)
            if not (stable or alias) or not path.is_symlink() or not stat.S_ISCHR(target.stat().st_mode):
                continue
            if not os.access(target, os.R_OK | os.W_OK):
                continue
            matches[target] = str(path)
        except OSError:
            continue
    if len(matches) != 1:
        return None
    target, alias = next(iter(matches.items()))
    identity = {"path": alias, "device": str(target)}
    try:
        query = subprocess.run(
            ["udevadm", "info", "--query=property", "--name", alias],
            capture_output=True, text=True, check=True, timeout=2,
        )
        for line in query.stdout.splitlines():
            key, _, value = line.partition("=")
            if key in ("ID_PATH", "ID_SERIAL"):
                identity[key] = value
    except (OSError, subprocess.SubprocessError):
        pass
    return identity


def read_cameras(serials):
    from ament_index_python.packages import get_package_share_directory

    sys.path.insert(0, str(Path(get_package_share_directory("mo_hinh")) / "launch"))
    import _astra_serial_resolver as astra

    devices = astra.enumerate_openni_devices()
    usb = astra._usb_devices(Path("/sys/bus/usb/devices"))
    present = {}
    for role, serial in zip(CAMERA_ROLES, serials):
        matches = [device for device in devices if device.serial == serial]
        if len(matches) == 1:
            device = matches[0]
            topology = usb.get((device.usb_bus, device.usb_device))
            if topology:
                present[role] = {"serial": serial, "uri": device.uri, "usb": str(topology)}
    result = {"present": present, "rgb": None}
    if "ai" in present:
        try:
            rgb, report = astra.resolve_video_from_serial(
                ai_serial=serials[2],
                required_serials=[identity["serial"] for identity in present.values()],
                openni_devices=devices,
            )
            stable = astra.stable_video_path(rgb)
            if not stable:
                result["rgb_error"] = f"{rgb} lacks a stable /dev/v4l/by-path link"
            elif stat.S_ISCHR(Path(stable).stat().st_mode) and os.access(stable, os.R_OK | os.W_OK):
                result.update(rgb=stable, pairing=report)
            else:
                result["rgb_error"] = f"Cannot access {stable}"
        except (astra.CameraIdentityError, OSError) as exc:
            result["rgb_error"] = str(exc)
    return result


def bounded_probe(kind, serials=()):
    try:
        result = subprocess.run(
            [sys.executable, __file__, kind, *serials], capture_output=True,
            text=True, timeout=10, check=True,
        )
        return json.loads(result.stdout.splitlines()[-1])
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout).strip().splitlines()
        return {"error": detail[-1] if detail else f"exit {exc.returncode}"}
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError) as exc:
        return {"error": str(exc)}


def preflight(args):
    esp = serial_identity([args.esp_port] if args.esp_port else ["/dev/esp32", "/dev/hoverboard"])
    lidar = serial_identity([args.lidar_port] if args.lidar_port else ["/dev/rplidar", "/dev/lidar"])
    if esp and lidar and esp["device"] == lidar["device"]:
        print("[FAIL] ESP/drive and LiDAR resolve to the same serial device.", flush=True)
        esp = lidar = None
    cameras = bounded_probe("camera", args.serials)
    for label, identity in (("ESP/drive (optional)", esp), ("LiDAR", lidar)):
        available = identity is not None and "error" not in identity
        status = "PASS" if available else ("SKIP" if label.startswith("ESP") else "FAIL")
        print(f"[{status}] {label}: {identity or 'missing, ambiguous or inaccessible'}",
              flush=True)
    if "error" in cameras:
        print(f"[FAIL] OpenNI: {cameras['error']}", flush=True)
    for role, serial in zip(CAMERA_ROLES, args.serials):
        identity = cameras.get("present", {}).get(role)
        print(f"[{'PASS' if identity else 'FAIL'}] Astra {role}: {identity or f'{serial} missing or ambiguous'}",
              flush=True)
    print(f"[{'PASS' if cameras.get('rgb') else 'FAIL'}] AI RGB: "
          f"{cameras.get('pairing') or cameras.get('rgb_error', 'no verified USB pair')}", flush=True)
    print("[INFO] USB topology reports identity and port placement; verify hub power separately.", flush=True)
    if getattr(args, "enable_imu", False):
        print("[INFO] BNO055 enabled; the driver will verify I2C and live sensor data.", flush=True)
    else:
        print("[SKIP] BNO055 IMU: pass --enable-imu to probe the installed sensor.", flush=True)
    return esp, lidar, cameras


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("probe", choices=("camera",))
    parser.add_argument("serials", nargs="*")
    arguments = parser.parse_args()
    print(json.dumps(read_cameras(arguments.serials)))
