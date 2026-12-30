"""Read-only loader for startup health.json and Supervisor telemetry."""
from __future__ import annotations

import fcntl
import json
import math
import os
from pathlib import Path
import tempfile
from typing import Any, Optional

from robot_ui.kiosk.pages.system_status.contracts import HealthStatus

VALID_M4_STATES = ("HEALTHY", "DEGRADED", "RECOVERING", "FAILED", "DISABLED", "MISSING", "STOPPED")
DEVICE_STATUS_FIELDS = (
    "physical_status", "comm_status", "ros_status", "driver_status", "recovery_status",
)
MODE_STATUS_FIELDS = (
    "desired_mode", "actual_mode", "transition_state", "localization_status",
    "navigation_readiness",
)
OPERATION_MODES = ("NAVIGATION", "SLAM_MAPPING", "MAINTENANCE")
LAYER_IDS = ("layer1", "layer2", "layer3", "layer4", "layer5")
_LAYER_PRESENTATION = {
    "RUNNING": (HealthStatus.RUNNING, "Đang chạy"),
    "PARTIAL": (HealthStatus.WARNING, "Chạy một phần"),
    "STOPPED": (HealthStatus.STOPPED, "Đã dừng"),
    "STARTING": (HealthStatus.WARNING, "Đang khởi động"),
    "STOPPING": (HealthStatus.WARNING, "Đang dừng"),
    "DEGRADED": (HealthStatus.WARNING, "Hoạt động hạn chế"),
    "RECOVERING": (HealthStatus.WARNING, "Đang khôi phục"),
    "FAILED": (HealthStatus.CRITICAL, "Lỗi"),
    "DISABLED": (HealthStatus.UNKNOWN, "Vô hiệu hóa"),
    "MISSING": (HealthStatus.WARNING, "Thiếu thiết bị"),
    "BLOCKED_BY_SLAM": (HealthStatus.WARNING, "Bị chặn bởi SLAM"),
    "MOTION_LOCKED": (HealthStatus.WARNING, "Đã khóa chuyển động"),
}


def default_runtime_dir() -> Path:
    """Return the private runtime directory created by deploy/robot_startup.py."""
    return Path(tempfile.gettempdir()) / f"souta-startup-{os.getuid()}"


def find_latest_health_file(runtime_dir: Optional[Path] = None) -> Optional[Path]:
    """Return the newest session health.json path, or None if unavailable."""
    base_dir = runtime_dir if runtime_dir is not None else default_runtime_dir()
    if not base_dir.is_dir():
        return None
    candidates = [path for path in base_dir.glob("session-*/health.json") if path.is_file()]
    if not candidates:
        return None
    try:
        return max(candidates, key=lambda path: path.stat().st_mtime)
    except OSError:
        return None


def is_startup_session_active(runtime_dir: Optional[Path] = None) -> Optional[bool]:
    """Check whether robot_startup.py currently holds its runtime lock.

    Returns True if active, False if lock file exists and is free, or None if unknown.
    """
    base_dir = runtime_dir if runtime_dir is not None else default_runtime_dir()
    lock_file = base_dir / "lock"
    if not lock_file.is_file():
        return None
    try:
        with lock_file.open("r", encoding="utf-8") as handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            finally:
                try:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            return False
    except OSError:
        return None


def map_m4_state_to_health_status(state: str, *, active: Optional[bool] = True) -> HealthStatus:
    """Map an M4 module state string to a Kiosk HealthStatus enum value."""
    if active is False:
        return HealthStatus.UNKNOWN
    normalized = str(state).upper().strip()
    if normalized == "HEALTHY":
        return HealthStatus.HEALTHY
    if normalized in ("DEGRADED", "RECOVERING", "MISSING"):
        return HealthStatus.WARNING
    if normalized == "FAILED":
        return HealthStatus.CRITICAL
    return HealthStatus.UNKNOWN


def _finite_float(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def map_m5_layer_state(state: str) -> tuple[HealthStatus, str]:
    """Return the health color and Vietnamese label for a layer state."""
    return _LAYER_PRESENTATION.get(
        _text(state).upper(), (HealthStatus.UNKNOWN, "Chưa rõ"),
    )


def normalize_supervisor_status(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize optional Supervisor fields from a file or service response."""
    status: dict[str, Any] = {
        field: _text(raw.get(field)).upper() for field in MODE_STATUS_FIELDS
    }
    status["active_map"] = _text(raw.get("active_map"))
    status["last_error"] = _text(raw.get("last_error"))
    motor_locked = raw.get("motor_locked")
    status["motor_locked"] = motor_locked if isinstance(motor_locked, bool) else None
    layers = {}
    raw_layers = raw.get("layers")
    if isinstance(raw_layers, dict):
        for layer_id in LAYER_IDS:
            info = raw_layers.get(layer_id)
            if not isinstance(info, dict):
                continue
            modules = info.get("modules")
            layers[layer_id] = {
                "desired_state": _text(info.get("desired_state")).upper(),
                "actual_state": _text(info.get("actual_state")).upper(),
                "blocked_reason": _text(info.get("blocked_reason")),
                "modules": (
                    [name for item in modules if (name := _text(item))]
                    if isinstance(modules, list) else []
                ),
            }
    status["layers"] = layers
    return status


def _device_count(value: Any) -> int:
    if type(value) is int:
        return max(0, value)
    return max(0, int(_finite_float(value) or 0))


def _normalize_motion_status(raw: dict[str, Any]) -> dict[str, Any]:
    authorized = raw.get("ros_motion_authorized")
    motion = raw.get("motion")
    if not isinstance(motion, dict):
        motion = {}

    unknown = "UNKNOWN_NO_FIRMWARE_TELEMETRY"
    left_count = motion.get("wheel_cnt_left")
    right_count = motion.get("wheel_cnt_right")
    return {
        "ros_motion_authorized": (
            authorized if isinstance(authorized, bool) else None
        ),
        "motion": {
            "serial_detected": motion.get("serial_detected") is True,
            "esp_port": _text(motion.get("esp_port")),
            "driver_running": motion.get("driver_running") is True,
            "feedback_available": motion.get("feedback_available") is True,
            "ros_motion_authorized": (
                motion.get("ros_motion_authorized") is True
            ),
            "rc_status": _text(motion.get("rc_status")) or unknown,
            "estop_status": _text(motion.get("estop_status")) or unknown,
            "battery_voltage": _finite_float(motion.get("battery_voltage")),
            "board_temp": _finite_float(motion.get("board_temp")),
            "wheel_vel_left": _finite_float(motion.get("wheel_vel_left")),
            "wheel_vel_right": _finite_float(motion.get("wheel_vel_right")),
            "wheel_cnt_left": left_count if type(left_count) is int else None,
            "wheel_cnt_right": (
                right_count if type(right_count) is int else None
            ),
            "feedback_hz": _finite_float(motion.get("feedback_hz")),
            "checksum_errors": _device_count(motion.get("checksum_errors")),
            "last_fault": _text(motion.get("last_fault")),
        },
    }


def _normalize_device(key: str, info: dict[str, Any]) -> dict[str, Any]:
    device = {
        field: _text(info.get(field))
        for field in ("interface", "device_path", "expected_identity", "hint")
    }
    device["name"] = _text(info.get("name")) or key
    for field in DEVICE_STATUS_FIELDS:
        device[field] = _text(info.get(field)).upper() or "UNKNOWN"
    device["rate_hz"] = _finite_float(info.get("rate_hz"))
    device["last_seen"] = _finite_float(info.get("last_seen"))
    last_error = info.get("last_error")
    device["last_error"] = last_error if isinstance(last_error, str) else ""
    device["disconnect_count"] = _device_count(info.get("disconnect_count"))
    device["retry_count"] = _device_count(info.get("retry_count"))
    return device


def default_hint_for_device(device: dict[str, Any]) -> str:
    """Return the supplied hint or a Vietnamese suggestion for the device state."""
    hint = _text(device.get("hint"))
    if hint:
        return hint
    physical = device.get("physical_status")
    comm = device.get("comm_status")
    driver = device.get("driver_status")
    ros = device.get("ros_status")
    recovery = device.get("recovery_status")
    if physical == "DISABLED" or driver == "DISABLED":
        return "Thiết bị đang tắt. Kiểm tra cấu hình nếu cần sử dụng."
    if physical == "IDENTITY_MISMATCH":
        return "Kiểm tra số serial, cổng kết nối và cấu hình udev của thiết bị."
    if physical == "DISCONNECTED":
        return "Kiểm tra nguồn cấp và cắm lại cáp kết nối của thiết bị."
    if recovery == "ISOLATED":
        return "Kiểm tra nhật ký lỗi và kết nối trước khi khởi động lại driver."
    if recovery == "RECOVERING" or driver == "RECOVERING":
        return "Chờ driver tự khôi phục rồi bấm Quét lại."
    if driver in ("DEGRADED", "FAILED") or comm == "ERROR" or ros in ("DEGRADED", "FAILED"):
        return "Kiểm tra nhật ký driver và luồng dữ liệu trên topic ROS 2."
    if physical == "CONNECTED" and comm == "OK":
        return "Kết nối ổn định, chưa cần thao tác."
    return "Bấm Quét lại và kiểm tra nhật ký nếu trạng thái chưa rõ."


def load_startup_health(
    health_path: Optional[Path] = None,
    runtime_dir: Optional[Path] = None,
) -> dict[str, Any]:
    """Load and normalize the latest M4 or M5 health.json snapshot.

    Returns a dictionary containing:
        - ``path``: Path string of the loaded file, or None.
        - ``updated_at``: Finite epoch float timestamp, or None.
        - ``active``: True if startup lock is held, False if ended, None if unknown.
        - ``error``: Optional short error string when JSON/schema is invalid.
        - ``modules``: Mapping of stage name to ``state``, ``retries``, ``reason``.
        - ``warnings``: List of non-empty warning strings.
        - ``devices``: Mapping of device ID to normalized peripheral diagnostics.
        - Optional operation mode, layer, and motion telemetry with defaults.
    """
    base_dir = runtime_dir if runtime_dir is not None else default_runtime_dir()
    active = is_startup_session_active(base_dir)
    target = health_path if health_path is not None else find_latest_health_file(base_dir)
    snapshot: dict[str, Any] = {
        "path": None, "updated_at": None, "active": active, "error": None,
        "modules": {}, "warnings": [], "devices": {},
        **normalize_supervisor_status({}),
        **_normalize_motion_status({}),
    }

    try:
        if target is None or not target.is_file():
            return snapshot
        snapshot["path"] = str(target)
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        snapshot["error"] = "invalid_json"
        return snapshot

    if not isinstance(raw, dict):
        snapshot["error"] = "invalid_schema"
        return snapshot

    snapshot.update(normalize_supervisor_status(raw))
    snapshot.update(_normalize_motion_status(raw))

    raw_warnings = raw.get("warnings")
    if isinstance(raw_warnings, list):
        snapshot["warnings"] = [warning for entry in raw_warnings if (warning := _text(entry))]
    raw_devices = raw.get("devices")
    if isinstance(raw_devices, dict):
        snapshot["devices"] = {
            key: _normalize_device(key, info)
            for key, info in raw_devices.items()
            if key.strip() and isinstance(info, dict)
        }

    raw_modules = raw.get("modules")
    if not isinstance(raw_modules, dict):
        snapshot["error"] = "invalid_schema"
        return snapshot

    modules: dict[str, dict[str, Any]] = {}
    for stage, info in raw_modules.items():
        if not isinstance(info, dict):
            continue
        state = str(info.get("state", "UNKNOWN")).upper().strip()
        if state not in VALID_M4_STATES:
            state = "UNKNOWN"
        retries_raw = info.get("retries", 0)
        try:
            retries_num = float(retries_raw) if retries_raw is not None else 0.0
            retries = int(retries_num) if math.isfinite(retries_num) else 0
        except (TypeError, ValueError, OverflowError):
            retries = 0
        reason_raw = info.get("reason")
        reason = "" if reason_raw is None else str(reason_raw).strip()
        modules[str(stage)] = {
            "state": state,
            "retries": max(0, retries),
            "reason": reason,
        }

    updated_at_raw = raw.get("updated_at")
    try:
        parsed_ts = float(updated_at_raw) if updated_at_raw is not None else None
        updated_at: Optional[float] = (
            parsed_ts if parsed_ts is not None and math.isfinite(parsed_ts) else None
        )
    except (TypeError, ValueError, OverflowError):
        updated_at = None

    snapshot["updated_at"] = updated_at
    snapshot["modules"] = modules
    return snapshot
