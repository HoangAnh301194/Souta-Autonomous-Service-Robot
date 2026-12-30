"""Passive runtime hardware diagnostics for M4.1B/M4.2B (no device contention).

Checks physical connection, device identity, topology changes, and multi-USB drop
events using only sysfs, /dev symlinks, /proc/asound, and optional non-blocking
kernel-log inspection. Never opens TTYs, I2C buses, OpenNI handles, or ALSA PCM.
"""
from __future__ import annotations

from collections import deque
import os
from pathlib import Path
import stat
import subprocess
import time
from typing import Any, Callable, Optional


# Physical connection statuses (Layer 1).
PHYS_CONNECTED = "CONNECTED"
PHYS_DISCONNECTED = "DISCONNECTED"
PHYS_IDENTITY_MISMATCH = "IDENTITY_MISMATCH"
PHYS_DISABLED = "DISABLED"
PHYS_UNKNOWN = "UNKNOWN"

# Communication statuses (Layer 2).
COMM_OK = "OK"
COMM_ERROR = "ERROR"
COMM_WAITING = "WAITING"
COMM_DISABLED = "DISABLED"
COMM_UNKNOWN = "UNKNOWN"

# Multi-USB simultaneous loss window.
MULTI_USB_DROP_COUNT = 2
MULTI_USB_DROP_WINDOW_SEC = 5.0

# Mapping from each startup stage to its required physical device keys.
STAGE_REQUIRED_DEVICES: dict[str, tuple[str, ...]] = {
    "lidar": ("lidar",),
    "imu": ("bno055",),
    "cameras": ("astra_front", "astra_rear", "astra_ai"),
    "front-obstacles": ("astra_front",),
    "rear-obstacles": ("astra_rear",),
    "yolo": ("ai_rgb",),
    "pose": ("ai_rgb",),
}

# Remediation hints shown in Kiosk UI (Vietnamese, concise).
DEVICE_HINTS: dict[str, str] = {
    "disconnected": "Kiểm tra cáp USB/I2C và nguồn cấp thiết bị; hệ thống sẽ tự khôi phục khi cắm lại.",
    "identity_mismatch": "Sai serial hoặc nhận nhầm thiết bị; kiểm tra đúng cổng USB và alias udev.",
    "driver_crash": "Thiết bị vẫn kết nối nhưng driver dừng; hệ thống đang tự khởi động lại driver.",
    "stale_data": "Thiết bị còn kết nối nhưng ngừng gửi dữ liệu; kiểm tra driver, tải CPU/USB.",
    "retries_exhausted": "Đã hết số lần tự khôi phục; kiểm tra log chi tiết và cắm lại thiết bị trước khi bật lại.",
    "multi_usb_drop": "Nhiều thiết bị USB mất đồng thời: khả năng sự cố nguồn hoặc USB hub (chưa đo được dòng cấp thực tế).",
    "motor_locked": "Hoverboard/ESP32 đang giữ offline theo chế độ an toàn motor-locked (M1-M4).",
    "audio_busy": "Thiết bị âm thanh đang được tiến trình khác giữ (ví dụ PipeWire/PulseAudio).",
    "kernel_perm": "Không có quyền đọc kernel log (dmesg); không ảnh hưởng vận hành, có thể kiểm tra bằng sudo dmesg.",
}


def scan_usb_sysfs(sysfs_root: Optional[Path] = None) -> dict[str, dict[str, str]]:
    """Read USB device descriptors from sysfs without opening USB handles.

    Returns a mapping keyed by sysfs device name (e.g. ``1-1.2.2``) with
    ``idVendor``, ``idProduct``, ``serial``, ``product``, and ``path``.
    """
    root = sysfs_root if sysfs_root is not None else Path("/sys/bus/usb/devices")
    devices: dict[str, dict[str, str]] = {}
    if not root.is_dir():
        return devices
    try:
        entries = list(root.iterdir())
    except OSError:
        return devices

    for entry in entries:
        vid_file = entry / "idVendor"
        pid_file = entry / "idProduct"
        if not (vid_file.is_file() and pid_file.is_file()):
            continue
        try:
            vid = vid_file.read_text(encoding="utf-8", errors="ignore").strip().lower()
            pid = pid_file.read_text(encoding="utf-8", errors="ignore").strip().lower()
            serial_file = entry / "serial"
            serial = (
                serial_file.read_text(encoding="utf-8", errors="ignore").strip()
                if serial_file.is_file() else ""
            )
            product_file = entry / "product"
            product = (
                product_file.read_text(encoding="utf-8", errors="ignore").strip()
                if product_file.is_file() else ""
            )
        except OSError:
            continue
        devices[entry.name] = {
            "idVendor": vid,
            "idProduct": pid,
            "serial": serial,
            "product": product,
            "path": str(entry),
        }
    return devices


def check_serial_link(
    candidates: tuple[str, ...],
    expected_device: Optional[str] = None,
) -> dict[str, Any]:
    """Passively inspect serial symlink/alias existence without opening the TTY."""
    for name in candidates:
        path = Path(name)
        try:
            target = path.resolve(strict=True)
            st = target.stat()
            if not stat.S_ISCHR(st.st_mode):
                continue
            readable = os.access(target, os.R_OK | os.W_OK)
            if expected_device and str(target) != expected_device:
                return {
                    "physical_status": PHYS_CONNECTED,
                    "device_path": str(target),
                    "alias": str(path),
                    "accessible": readable,
                    "path_changed": True,
                }
            return {
                "physical_status": PHYS_CONNECTED,
                "device_path": str(target),
                "alias": str(path),
                "accessible": readable,
                "path_changed": False,
            }
        except OSError:
            continue
    return {
        "physical_status": PHYS_DISCONNECTED,
        "device_path": "",
        "alias": candidates[0] if candidates else "",
        "accessible": False,
        "path_changed": False,
    }


def check_i2c_device(bus_path: str = "/dev/i2c-7") -> dict[str, Any]:
    """Passively check I2C character device presence (no SMBus traffic)."""
    path = Path(bus_path)
    try:
        st = path.stat()
        if stat.S_ISCHR(st.st_mode) and os.access(path, os.R_OK | os.W_OK):
            return {"physical_status": PHYS_CONNECTED, "device_path": bus_path}
        return {
            "physical_status": PHYS_UNKNOWN,
            "device_path": bus_path,
            "last_error": f"No read/write permission on {bus_path}",
        }
    except OSError:
        return {
            "physical_status": PHYS_DISCONNECTED,
            "device_path": bus_path,
            "last_error": f"{bus_path} not present",
        }


def check_alsa_passive(asound_root: Optional[Path] = None) -> dict[str, Any]:
    """Passively inspect /proc/asound for audio capture/playback cards."""
    root = asound_root if asound_root is not None else Path("/proc/asound")
    cards_file = root / "cards"
    if not cards_file.is_file():
        return {"cards": [], "busy_capture": False, "status": PHYS_UNKNOWN}
    try:
        text = cards_file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return {"cards": [], "busy_capture": False, "status": PHYS_UNKNOWN}

    cards: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and stripped[0].isdigit() and "[" in stripped:
            cards.append(stripped)

    busy_capture = False
    for status_file in root.glob("card*/pcm*c/sub*/status"):
        try:
            content = status_file.read_text(encoding="utf-8", errors="ignore")
            if "state: RUNNING" in content or "owner_pid" in content:
                busy_capture = True
                break
        except OSError:
            continue

    return {
        "cards": cards,
        "busy_capture": busy_capture,
        "status": PHYS_CONNECTED if cards else PHYS_DISCONNECTED,
    }


def probe_kernel_usb_status(timeout: float = 1.0) -> dict[str, str]:
    """Attempt non-blocking read of recent USB events from dmesg without root."""
    try:
        result = subprocess.run(
            ["dmesg", "--ctime", "-T"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"status": "UNKNOWN", "detail": str(exc)}

    if result.returncode != 0:
        err = (result.stderr or "").strip().splitlines()
        msg = err[-1] if err else f"dmesg exited {result.returncode}"
        if "Operation not permitted" in msg or "Permission denied" in msg:
            return {"status": "WARN", "detail": DEVICE_HINTS["kernel_perm"]}
        return {"status": "UNKNOWN", "detail": msg}

    usb_lines = [
        line for line in result.stdout.splitlines()[-120:]
        if "usb" in line.lower() and any(
            token in line.lower() for token in ("disconnect", "reset", "over-current", "under-voltage")
        )
    ]
    if usb_lines:
        return {"status": "WARN", "detail": usb_lines[-1][:180]}
    return {"status": "OK", "detail": ""}


class DeviceDiagnostics:
    """Tracks physical connection, communication, and ROS state per peripheral."""

    def __init__(
        self,
        *,
        camera_serials: tuple[str, str, str] = ("17110310855", "17122514440", "17122611013"),
        lidar_port: Optional[str] = None,
        esp_port: Optional[str] = None,
        imu_enabled: bool = False,
        i2c_bus: str = "/dev/i2c-7",
        usb_scanner: Optional[Callable[[], dict[str, dict[str, str]]]] = None,
        serial_checker: Optional[Callable[..., dict[str, Any]]] = None,
        i2c_checker: Optional[Callable[[str], dict[str, Any]]] = None,
        alsa_checker: Optional[Callable[[], dict[str, Any]]] = None,
        kernel_checker: Optional[Callable[[], dict[str, str]]] = None,
        clock: Callable[[], float] = time.time,
        mono_clock: Callable[[], float] = time.monotonic,
        scan_interval_sec: float = 2.0,
    ) -> None:
        self.camera_serials = camera_serials
        self.lidar_candidates = (lidar_port,) if lidar_port else ("/dev/rplidar", "/dev/lidar")
        self.esp_candidates = (esp_port,) if esp_port else ("/dev/hoverboard", "/dev/esp32")
        self.imu_enabled = imu_enabled
        self.i2c_bus = i2c_bus
        self._usb_scanner = usb_scanner or scan_usb_sysfs
        self._serial_checker = serial_checker or check_serial_link
        self._i2c_checker = i2c_checker or check_i2c_device
        self._alsa_checker = alsa_checker or check_alsa_passive
        self._kernel_checker = kernel_checker
        self._clock = clock
        self._mono_clock = mono_clock
        self.scan_interval_sec = max(0.0, float(scan_interval_sec))

        self._last_scan_mono = -float("inf")
        self._last_kernel_mono = -float("inf")
        self.kernel_interval_sec = 30.0
        self._known_paths: dict[str, str] = {}
        self._last_physical: dict[str, str] = {}
        self._usb_drop_events: deque[tuple[float, str]] = deque(maxlen=32)
        self._expected_usb_paths: dict[str, str] = {}
        self._devices: dict[str, dict[str, Any]] = {}
        self._warnings: list[str] = []
        self._kernel_status: dict[str, str] = {"status": "UNKNOWN", "detail": ""}
        self._init_registry()

    def _init_registry(self) -> None:
        front_s, rear_s, ai_s = self.camera_serials
        defs = (
            ("astra_front", "Astra Front (Depth)", "USB/OpenNI", f"serial={front_s}", "/front_camera/depth/image_raw"),
            ("astra_rear", "Astra Rear (Depth)", "USB/OpenNI", f"serial={rear_s}", "/rear_camera/depth/image_raw"),
            ("astra_ai", "Astra AI (Depth)", "USB/OpenNI", f"serial={ai_s}", "/ai_camera/depth/image_raw"),
            ("ai_rgb", "Astra AI (RGB UVC)", "USB/UVC", f"paired_with={ai_s}", "/ai_camera/color/image_raw"),
            ("lidar", "RPLiDAR", "USB/Serial", "alias=/dev/rplidar", "/scan"),
            ("bno055", "BNO055 IMU", "I2C", f"{self.i2c_bus}:0x28", "/imu/data"),
            ("hoverboard", "Hoverboard / ESP32", "USB/Serial", "alias=/dev/hoverboard", ""),
            ("audio_mic", "Microphone (Astra/USB)", "ALSA Capture", "card=ASTRA/USB", ""),
            ("audio_speaker", "Speaker / HDMI Audio", "ALSA Playback", "card=APE/HDMI", ""),
        )
        for key, name, interface, expected, _ in defs:
            self._devices[key] = {
                "name": name,
                "interface": interface,
                "device_path": "",
                "expected_identity": expected,
                "physical_status": PHYS_UNKNOWN,
                "comm_status": COMM_UNKNOWN,
                "ros_status": "DISABLED" if key == "hoverboard" else "UNKNOWN",
                "driver_status": "DISABLED" if key == "hoverboard" else "UNKNOWN",
                "recovery_status": "IDLE",
                "rate_hz": None,
                "last_seen": None,
                "last_error": "",
                "disconnect_count": 0,
                "retry_count": 0,
                "hint": DEVICE_HINTS["motor_locked"] if key == "hoverboard" else "",
            }
        if not self.imu_enabled:
            self._devices["bno055"]["physical_status"] = PHYS_DISABLED
            self._devices["bno055"]["comm_status"] = COMM_DISABLED
            self._devices["bno055"]["ros_status"] = "DISABLED"
            self._devices["bno055"]["driver_status"] = "DISABLED"

    def seed_from_preflight(self, esp: Any, lidar: Any, cameras: dict[str, Any]) -> None:
        """Seed expected USB topology and serial targets from startup preflight."""
        present = (cameras or {}).get("present", {})
        for role in ("front", "rear", "ai"):
            key = f"astra_{role}"
            info = present.get(role)
            if isinstance(info, dict) and info.get("usb"):
                usb_path = str(info["usb"])
                self._expected_usb_paths[key] = usb_path
                self._devices[key]["device_path"] = usb_path
                self._devices[key]["physical_status"] = PHYS_CONNECTED
                self._devices[key]["last_seen"] = self._clock()
                self._last_physical[key] = PHYS_CONNECTED
            else:
                self._devices[key]["physical_status"] = PHYS_DISCONNECTED
                self._devices[key]["last_error"] = "Not detected during preflight"
                self._devices[key]["hint"] = DEVICE_HINTS["disconnected"]

        rgb_path = (cameras or {}).get("rgb")
        if rgb_path:
            self._devices["ai_rgb"]["device_path"] = str(rgb_path)
            self._devices["ai_rgb"]["physical_status"] = PHYS_CONNECTED
            self._devices["ai_rgb"]["last_seen"] = self._clock()
            self._last_physical["ai_rgb"] = PHYS_CONNECTED
        elif (cameras or {}).get("rgb_error"):
            self._devices["ai_rgb"]["physical_status"] = PHYS_IDENTITY_MISMATCH
            self._devices["ai_rgb"]["last_error"] = str(cameras["rgb_error"])
            self._devices["ai_rgb"]["hint"] = DEVICE_HINTS["identity_mismatch"]
        else:
            self._devices["ai_rgb"]["physical_status"] = PHYS_DISCONNECTED
            self._devices["ai_rgb"]["hint"] = DEVICE_HINTS["disconnected"]

        if isinstance(lidar, dict) and lidar.get("device"):
            self._known_paths["lidar"] = str(lidar["device"])
            self._devices["lidar"]["device_path"] = str(lidar["device"])
            self._devices["lidar"]["physical_status"] = PHYS_CONNECTED
            self._devices["lidar"]["last_seen"] = self._clock()
            self._last_physical["lidar"] = PHYS_CONNECTED
        else:
            self._devices["lidar"]["physical_status"] = PHYS_DISCONNECTED
            self._devices["lidar"]["hint"] = DEVICE_HINTS["disconnected"]

        if isinstance(esp, dict) and esp.get("device"):
            self._known_paths["hoverboard"] = str(esp["device"])
            self._devices["hoverboard"]["device_path"] = str(esp["device"])
            self._devices["hoverboard"]["physical_status"] = PHYS_CONNECTED
            self._devices["hoverboard"]["last_seen"] = self._clock()
            self._last_physical["hoverboard"] = PHYS_CONNECTED
        else:
            self._devices["hoverboard"]["physical_status"] = PHYS_DISCONNECTED

    def _record_transition(self, key: str, new_phys: str, path: str, now_wall: float, now_mono: float, is_usb: bool) -> None:
        entry = self._devices[key]
        prev_phys = self._last_physical.get(key)
        entry["physical_status"] = new_phys
        if path:
            old_path = entry["device_path"]
            if old_path and old_path != path and new_phys == PHYS_CONNECTED:
                entry["last_error"] = f"Device path changed: {old_path} -> {path}"
            entry["device_path"] = path

        if new_phys == PHYS_CONNECTED:
            entry["last_seen"] = now_wall
        elif prev_phys == PHYS_CONNECTED and new_phys == PHYS_DISCONNECTED:
            entry["disconnect_count"] = int(entry["disconnect_count"]) + 1
            if is_usb:
                self._usb_drop_events.append((now_mono, key))

        self._last_physical[key] = new_phys

    def poll(self, *, force: bool = False) -> None:
        """Perform a lightweight passive hardware scan if interval has elapsed."""
        now_mono = self._mono_clock()
        if not force and (now_mono - self._last_scan_mono) < self.scan_interval_sec:
            return
        self._last_scan_mono = now_mono
        now_wall = self._clock()
        warnings: list[str] = []

        # 1. USB sysfs scan for 3 Astra cameras (by topology path or VID/PID/serial).
        usb_devices = self._usb_scanner()
        for role in ("front", "rear", "ai"):
            key = f"astra_{role}"
            expected_path = self._expected_usb_paths.get(key, "")
            expected_name = Path(expected_path).name if expected_path else ""
            serial = self.camera_serials[("front", "rear", "ai").index(role)]

            matched_name = ""
            mismatch_reason = ""
            for dev_name, info in usb_devices.items():
                if info.get("idVendor") == "2bc5" and info.get("idProduct") == "0403":
                    if info.get("serial") == serial:
                        matched_name = dev_name
                        break
            if not matched_name and expected_name and expected_name in usb_devices:
                info = usb_devices[expected_name]
                if info.get("idVendor") == "2bc5" and info.get("idProduct") == "0403":
                    if not info.get("serial") or info.get("serial") == serial:
                        matched_name = expected_name
                    else:
                        mismatch_reason = (
                            f"Port {expected_name} has serial {info.get('serial')}, expected {serial}"
                        )
                else:
                    mismatch_reason = (
                        f"Port {expected_name} has unexpected VID:PID "
                        f"{info.get('idVendor')}:{info.get('idProduct')}"
                    )

            if matched_name:
                full_path = usb_devices[matched_name].get("path", f"/sys/bus/usb/devices/{matched_name}")
                self._record_transition(key, PHYS_CONNECTED, full_path, now_wall, now_mono, is_usb=True)
                self._expected_usb_paths[key] = full_path
            elif mismatch_reason:
                self._record_transition(key, PHYS_IDENTITY_MISMATCH, expected_path, now_wall, now_mono, is_usb=True)
                self._devices[key]["last_error"] = mismatch_reason
                self._devices[key]["hint"] = DEVICE_HINTS["identity_mismatch"]
            else:
                self._record_transition(key, PHYS_DISCONNECTED, "", now_wall, now_mono, is_usb=True)
                self._devices[key]["last_error"] = f"Astra {role} ({serial}) not present on USB"
                self._devices[key]["hint"] = DEVICE_HINTS["disconnected"]

        # 2. AI RGB UVC link check (passive /dev/v4l/by-path; shares Astra AI USB hub so is_usb=False).
        rgb_path = self._devices["ai_rgb"]["device_path"]
        if rgb_path and Path(rgb_path).exists():
            self._record_transition("ai_rgb", PHYS_CONNECTED, rgb_path, now_wall, now_mono, is_usb=False)
        elif self._devices["astra_ai"]["physical_status"] == PHYS_DISCONNECTED:
            self._record_transition("ai_rgb", PHYS_DISCONNECTED, rgb_path, now_wall, now_mono, is_usb=False)
            self._devices["ai_rgb"]["last_error"] = "AI Astra USB missing"
            self._devices["ai_rgb"]["hint"] = DEVICE_HINTS["disconnected"]
        else:
            if self._devices["ai_rgb"]["physical_status"] != PHYS_IDENTITY_MISMATCH:
                self._record_transition("ai_rgb", PHYS_DISCONNECTED, rgb_path, now_wall, now_mono, is_usb=False)
                self._devices["ai_rgb"]["last_error"] = "AI RGB V4L2 device missing"
                self._devices["ai_rgb"]["hint"] = DEVICE_HINTS["disconnected"]

        # 3. Serial devices (LiDAR + Hoverboard/ESP32 — passive symlink check only).
        lidar_res = self._serial_checker(self.lidar_candidates, self._known_paths.get("lidar"))
        self._record_transition(
            "lidar", lidar_res["physical_status"], lidar_res.get("device_path", ""),
            now_wall, now_mono, is_usb=True,
        )
        if lidar_res.get("path_changed"):
            self._known_paths["lidar"] = lidar_res["device_path"]
        if lidar_res["physical_status"] == PHYS_DISCONNECTED:
            self._devices["lidar"]["last_error"] = "LiDAR serial alias missing"
            self._devices["lidar"]["hint"] = DEVICE_HINTS["disconnected"]
        elif not lidar_res.get("accessible", True):
            self._devices["lidar"]["last_error"] = f"No R/W permission on {lidar_res.get('device_path')}"

        esp_res = self._serial_checker(self.esp_candidates, self._known_paths.get("hoverboard"))
        self._record_transition(
            "hoverboard", esp_res["physical_status"], esp_res.get("device_path", ""),
            now_wall, now_mono, is_usb=True,
        )
        self._devices["hoverboard"]["hint"] = DEVICE_HINTS["motor_locked"]
        self._devices["hoverboard"]["comm_status"] = COMM_DISABLED

        # 4. BNO055 I2C presence (passive stat check only).
        if self.imu_enabled:
            i2c_res = self._i2c_checker(self.i2c_bus)
            self._record_transition(
                "bno055", i2c_res["physical_status"], i2c_res.get("device_path", self.i2c_bus),
                now_wall, now_mono, is_usb=False,
            )
            if i2c_res.get("last_error"):
                self._devices["bno055"]["last_error"] = i2c_res["last_error"]
                self._devices["bno055"]["hint"] = DEVICE_HINTS["disconnected"]

        # 5. Passive ALSA audio check.
        alsa_res = self._alsa_checker()
        audio_phys = alsa_res.get("status", PHYS_UNKNOWN)
        card_count = len(alsa_res.get("cards", []))
        self._devices["audio_mic"]["physical_status"] = audio_phys
        self._devices["audio_mic"]["device_path"] = f"{card_count} ALSA card(s)"
        self._devices["audio_speaker"]["physical_status"] = audio_phys
        self._devices["audio_speaker"]["device_path"] = f"{card_count} ALSA card(s)"
        if alsa_res.get("busy_capture"):
            self._devices["audio_mic"]["comm_status"] = COMM_WAITING
            self._devices["audio_mic"]["hint"] = DEVICE_HINTS["audio_busy"]
        else:
            self._devices["audio_mic"]["comm_status"] = COMM_OK if audio_phys == PHYS_CONNECTED else COMM_UNKNOWN
        self._devices["audio_speaker"]["comm_status"] = COMM_OK if audio_phys == PHYS_CONNECTED else COMM_UNKNOWN

        # 6. Multi-USB simultaneous drop warning.
        recent_drops = {
            dev for ts, dev in self._usb_drop_events
            if now_mono - ts <= MULTI_USB_DROP_WINDOW_SEC
        }
        if len(recent_drops) >= MULTI_USB_DROP_COUNT:
            warnings.append(
                f"{DEVICE_HINTS['multi_usb_drop']} "
                f"({len(recent_drops)} thiết bị trong {int(MULTI_USB_DROP_WINDOW_SEC)}s: "
                f"{', '.join(sorted(recent_drops))})"
            )

        # 7. Optional non-blocking kernel USB event check (rate-limited, graceful without root).
        if self._kernel_checker is not None:
            if (now_mono - self._last_kernel_mono) >= self.kernel_interval_sec:
                self._last_kernel_mono = now_mono
                self._kernel_status = self._kernel_checker()
            if self._kernel_status.get("status") == "WARN" and self._kernel_status.get("detail"):
                warnings.append(f"Kernel USB log: {self._kernel_status['detail']}")

        self._warnings = warnings

    def is_stage_physically_ready(
        self,
        stage: str,
        required_override: Optional[tuple[str, ...]] = None,
    ) -> tuple[bool, list[str]]:
        """Check whether required physical devices for a stage are connected."""
        required = required_override if required_override is not None else STAGE_REQUIRED_DEVICES.get(stage, ())
        if not required:
            return True, []
        missing = [
            dev for dev in required
            if self._devices.get(dev, {}).get("physical_status") in (
                PHYS_DISCONNECTED, PHYS_IDENTITY_MISMATCH,
            )
        ]
        return not missing, missing

    def sync_runtime(
        self,
        module_status: dict[str, dict[str, Any]],
        topic_rates: dict[str, float],
        topic_map: dict[str, str],
    ) -> None:
        """Overlay Layer 2/3 ROS runtime statuses, Hz, and retries onto devices."""
        stage_for_device = {
            "lidar": "lidar",
            "bno055": "imu",
            "astra_front": "cameras",
            "astra_rear": "cameras",
            "astra_ai": "cameras",
            "ai_rgb": "cameras",
        }
        for dev_key, stage in stage_for_device.items():
            entry = self._devices[dev_key]
            phys = entry["physical_status"]
            mod = module_status.get(stage)
            if mod:
                state = str(mod.get("state", "UNKNOWN"))
                retries = int(mod.get("retries", 0))
                reason = str(mod.get("reason", ""))
                entry["retry_count"] = retries
                if phys in (PHYS_DISCONNECTED, PHYS_IDENTITY_MISMATCH):
                    entry["driver_status"] = "STOPPED" if state in ("DEGRADED", "FAILED", "RECOVERING") else state
                    entry["ros_status"] = "DISCONNECTED"
                    entry["comm_status"] = COMM_WAITING if state == "DEGRADED" else COMM_ERROR
                    entry["recovery_status"] = "WAITING_RECONNECT" if state == "DEGRADED" else state
                    entry["hint"] = DEVICE_HINTS["identity_mismatch" if phys == PHYS_IDENTITY_MISMATCH else "disconnected"]
                else:
                    entry["driver_status"] = state
                    entry["ros_status"] = state
                    if state == "RECOVERING":
                        entry["recovery_status"] = "RECOVERING"
                        entry["comm_status"] = COMM_WAITING
                        entry["hint"] = DEVICE_HINTS["driver_crash"]
                    elif state == "FAILED":
                        entry["recovery_status"] = "ISOLATED"
                        entry["comm_status"] = COMM_ERROR
                        if "retries exhausted" in reason:
                            entry["hint"] = DEVICE_HINTS["retries_exhausted"]
                        elif "stale" in reason:
                            entry["hint"] = DEVICE_HINTS["stale_data"]
                    elif state == "DISABLED":
                        entry["recovery_status"] = "DISABLED"
                        entry["comm_status"] = COMM_DISABLED
                        entry["hint"] = ""
                    elif state == "HEALTHY":
                        entry["recovery_status"] = "IDLE"
                        entry["comm_status"] = COMM_OK
                        entry["hint"] = ""
                    else:
                        entry["recovery_status"] = state
                        entry["comm_status"] = COMM_ERROR

            topic = topic_map.get(dev_key)
            if topic:
                if topic in topic_rates:
                    entry["rate_hz"] = round(float(topic_rates[topic]), 2)
                elif entry["rate_hz"] is not None:
                    entry["rate_hz"] = 0.0

    def snapshot(self) -> tuple[dict[str, dict[str, Any]], list[str]]:
        """Return shallow copies of current device diagnostics and warnings."""
        return (
            {key: dict(value) for key, value in self._devices.items()},
            list(self._warnings),
        )
