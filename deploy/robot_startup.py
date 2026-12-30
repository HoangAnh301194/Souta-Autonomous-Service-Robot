"""Start the existing Souta launch files in a motor-locked session."""

import argparse
from collections import deque
import fcntl
import json
import math
import os
from pathlib import Path
import queue
import signal
import subprocess
import tempfile
import time

from device_diagnostics import DeviceDiagnostics, DEVICE_HINTS, probe_kernel_usb_status
from hardware_preflight import CAMERA_ROLES, DEFAULT_SERIALS, preflight


DEPTH = {role: f"/{role}_camera/depth/image_raw" for role in CAMERA_ROLES}
CAMERA_INFO = {role: f"/{role}_camera/depth/camera_info" for role in ("front", "rear")}
RGB = "/ai_camera/color/image_raw"
OBSTACLE = {"front": "/scan_obstacles", "rear": "/rear_scan_obstacle"}
TRACKING = "/yolo/tracking"
POSE = "/pose/wave_detected"
PERSON_DIST = "/mission/person_distance_preview"
STATUS = "/robot_status"
IMU = "/imu/data"
MAP = "/map"

# Event topics publish irregularly and must not be flagged stale by silence.
EVENT_TOPICS = frozenset({PERSON_DIST})

# Module health states (M4.1 / Cold Boot USB Recovery).
STATE_HEALTHY = "HEALTHY"
STATE_DEGRADED = "DEGRADED"
STATE_RECOVERING = "RECOVERING"
STATE_FAILED = "FAILED"
STATE_DISABLED = "DISABLED"
STATE_MISSING = "MISSING"

# Operation Modes & Transition States (M5.1 Unified Robot Supervisor).
MODE_NAVIGATION = "NAVIGATION"
MODE_SLAM_MAPPING = "SLAM_MAPPING"
MODE_MAINTENANCE = "MAINTENANCE"
VALID_MODES = (MODE_NAVIGATION, MODE_SLAM_MAPPING, MODE_MAINTENANCE)

TRANSITION_IDLE = "IDLE"
TRANSITION_TRANSITIONING = "TRANSITIONING"
TRANSITION_FAILED = "FAILED"

LOC_MAP_NOT_CONFIGURED = "MAP_NOT_CONFIGURED"
LOC_MAP_LOADED = "MAP_LOADED"
LOC_WAITING_INITIAL_POSE = "WAITING_INITIAL_POSE"
LOC_LOCALIZING = "LOCALIZING"
LOC_LOCALIZATION_READY = "LOCALIZATION_READY"
LOC_LOCALIZATION_FAILED = "LOCALIZATION_FAILED"

NAV_MOTION_LOCKED = "MOTION_LOCKED"
NAV_MAP_NOT_CONFIGURED = "MAP_NOT_CONFIGURED"
NAV_BLOCKED_BY_SLAM = "BLOCKED_BY_SLAM"
NAV_SENSORS_MISSING = "SENSORS_MISSING"
NAV_NOT_READY = "NAVIGATION_NOT_READY"

LAYER_MODULES = {
    "layer1": ("lidar", "imu", "motion"),
    "layer1a": ("lidar", "imu"),
    "layer1b": ("motion",),
    "layer2": ("localization",),
    "layer3": ("slam",),
    "layer4": ("cameras", "front-obstacles", "rear-obstacles", "yolo", "pose", "person-depth"),
    "layer5": ("backend",),
}
LAYER_STOP_ORDER = {
    "layer1": ("motion", "imu", "lidar"),
    "layer1a": ("imu", "lidar"),
    "layer1b": ("motion",),
    "layer2": ("localization",),
    "layer3": ("slam",),
    "layer4": ("pose", "person-depth", "yolo", "rear-obstacles", "front-obstacles", "cameras"),
    "layer5": ("backend",),
}
LAYER_START_ORDER = {
    "layer1": ("lidar", "imu"),
    "layer1a": ("lidar", "imu"),
    "layer1b": ("motion",),
    "layer2": ("localization",),
    "layer3": ("slam",),
    "layer4": ("cameras", "front-obstacles", "rear-obstacles", "yolo", "pose", "person-depth"),
    "layer5": ("backend",),
}

# Ordered downstream dependents restarted when an upstream stage recovers (M4.2).
STAGE_DEPENDENTS = {
    "cameras": ("front-obstacles", "rear-obstacles", "yolo", "pose"),
    "yolo": ("pose",),
}

# Hardware and application nodes which must not be duplicated by this session.
OWNED_NODE_NAMES = {
    "amcl", "audio_player_node", "bno055", "bno055_publisher_node", "bt_navigator",
    "config_manager_node", "controller_manager", "controller_server", "esp_bridge",
    "ekf_filter_node", "front_depth_obstacle_detector", "hand_wave_detection",
    "mission_controller_node", "navigation_manager_node", "rear_depth_obstacle_detector",
    "resilient_camera_node", "rf2o_laser_odometry", "robot_state_publisher",
    "robot_ui_kiosk_process", "scan_to_scan_filter_chain", "sllidar_node", "usb_cam",
    "slam_toolbox", "system_monitor_node", "tracking_node", "yolo_node",
}
CAMERA_NAMESPACES = {f"/{role}_camera" for role in CAMERA_ROLES}


def report(level, message):
    print(f"[{level}] {message}", flush=True)


def enabled(value):
    return "true" if value else "false"


def default_map_config_path():
    """Return persistent JSON config path storing the default map YAML."""
    return Path.home() / ".config" / "souta" / "supervisor_map.json"


def _parse_map_image_field(yaml_path):
    """Extract the 'image' field from a map YAML file without hard requiring PyYAML."""
    text = yaml_path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore
        data = yaml.safe_load(text)
        if not isinstance(data, dict):
            return None, "map YAML root is not a mapping"
        image = data.get("image")
        if not isinstance(image, str) or not image.strip():
            return None, "map YAML missing 'image' field"
        return image.strip(), ""
    except ImportError:
        for raw_line in text.splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if line.startswith("image:"):
                val = line.split(":", 1)[1].strip().strip("'\"")
                if val:
                    return val, ""
        return None, "map YAML missing 'image' field"
    except Exception as exc:
        return None, f"invalid map YAML: {exc}"


def validate_map_yaml(map_yaml_path):
    """Validate a ROS map YAML and its referenced image file.

    Returns (ok, resolved_yaml_path_or_empty, error_reason).
    """
    if not map_yaml_path:
        return False, "", "no default map configured"
    raw = Path(str(map_yaml_path)).expanduser()
    if not raw.is_file():
        return False, "", f"map YAML not found: {raw}"
    try:
        image_ref, err = _parse_map_image_field(raw)
    except OSError as exc:
        return False, "", f"could not read map YAML: {exc}"
    if err:
        return False, "", err
    image_path = Path(image_ref).expanduser()
    if not image_path.is_absolute():
        image_path = raw.parent / image_path
    try:
        if not image_path.is_file() or image_path.stat().st_size <= 0:
            return False, "", f"map image missing or empty: {image_path}"
    except OSError as exc:
        return False, "", f"could not inspect map image: {exc}"
    return True, str(raw.resolve()), ""


def load_configured_default_map(args=None, config_path=None):
    """Load configured default map path from CLI, env, or persistent JSON config.

    Never picks a random map from disk.
    """
    candidate = getattr(args, "default_map", None) if args is not None else None
    if not candidate:
        candidate = os.environ.get("SOUTA_DEFAULT_MAP", "").strip() or None
    if candidate:
        return candidate
    cfg = Path(config_path) if config_path is not None else default_map_config_path()
    if not cfg.is_file():
        return None
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
        val = data.get("default_map") if isinstance(data, dict) else None
        return str(val).strip() if isinstance(val, str) and val.strip() else None
    except (OSError, ValueError):
        return None


def save_configured_default_map(map_yaml_path, config_path=None):
    """Validate and persist default map YAML path atomically."""
    ok, resolved, err = validate_map_yaml(map_yaml_path)
    if not ok:
        return False, "", err
    cfg = Path(config_path) if config_path is not None else default_map_config_path()
    cfg.parent.mkdir(parents=True, exist_ok=True)
    tmp = cfg.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps({"default_map": resolved}, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, cfg)
    except OSError as exc:
        return False, "", f"could not save default map config: {exc}"
    return True, resolved, ""


def stop_group(process):
    # ROS launch handles INT first. Escalation is restricted to the group we own.
    for sig, timeout in ((signal.SIGINT, 8), (signal.SIGTERM, 3), (signal.SIGKILL, 1)):
        try:
            if sig == signal.SIGINT:
                process.send_signal(sig)
            else:
                os.killpg(process.pid, sig)
        except ProcessLookupError:
            break
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            process.poll()
            try:
                os.killpg(process.pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            continue
        break
    return process.wait(timeout=1)


class Readiness:
    def __init__(self, node):
        from nav_msgs.msg import OccupancyGrid, Odometry
        from rclpy.qos import qos_profile_sensor_data
        from robot_interfaces.msg import RobotStatus
        from sensor_msgs.msg import CameraInfo, Image, LaserScan
        from sensor_msgs.msg import Imu
        from std_msgs.msg import Bool
        from yolo_msgs.msg import DetectionArray
        import rclpy

        self.node = node
        self.spin = rclpy.spin_once
        self.types = {
            **{topic: (Image, lambda msg: msg.width > 0 and msg.height > 0 and bool(msg.data))
               for topic in (*DEPTH.values(), RGB)},
            POSE: (Bool, lambda _: True),
            **{topic: (CameraInfo, lambda msg: msg.width > 0 and msg.height > 0)
               for topic in CAMERA_INFO.values()},
            IMU: (Imu, lambda msg: (
                msg.header.frame_id == "imu_link"
                and all(math.isfinite(value) for value in (
                    msg.orientation.w, msg.orientation.x,
                    msg.orientation.y, msg.orientation.z,
                    msg.angular_velocity.x, msg.angular_velocity.y,
                    msg.angular_velocity.z, msg.linear_acceleration.x,
                    msg.linear_acceleration.y, msg.linear_acceleration.z,
                ))
                and math.sqrt(
                    msg.orientation.w ** 2 + msg.orientation.x ** 2
                    + msg.orientation.y ** 2 + msg.orientation.z ** 2
                ) > 0.5
            )),
            **{topic: (LaserScan, lambda msg: bool(msg.ranges))
               for topic in ("/scan", *OBSTACLE.values())},
            "/odom": (Odometry, lambda msg: bool(msg.header.frame_id and msg.child_frame_id)),
            MAP: (OccupancyGrid, lambda msg: (
                msg.info.width > 0 and msg.info.height > 0 and bool(msg.data)
            )),
            TRACKING: (DetectionArray, lambda _: True),
            STATUS: (RobotStatus, lambda _: True),
        }
        self.qos = qos_profile_sensor_data
        self.received = {}
        self.samples = {}
        self.subscriptions = {}

    def watch(self, topics):
        for topic in topics:
            if topic in self.subscriptions:
                continue
            msg_type, validate = self.types[topic]

            def receive(message, topic=topic, validate=validate):
                if validate(message):
                    now = time.monotonic()
                    self.received[topic] = now
                    bucket = self.samples.setdefault(topic, deque(maxlen=20))
                    bucket.append(now)

            self.subscriptions[topic] = self.node.create_subscription(
                msg_type, topic, receive, self.qos,
            )

    def tick(self):
        self.spin(self.node, timeout_sec=0.15)

    def reset(self, topics):
        for topic in topics:
            self.received.pop(topic, None)
            self.samples.pop(topic, None)

    def rates(self, max_age=3.0):
        now = time.monotonic()
        result = {}
        for topic, bucket in self.samples.items():
            if not bucket or now - bucket[-1] > max_age:
                result[topic] = 0.0
            elif len(bucket) >= 2 and bucket[-1] > bucket[0]:
                result[topic] = (len(bucket) - 1) / (bucket[-1] - bucket[0])
        return result

    def live(self, topics, max_age=3.0, event_topics=EVENT_TOPICS):
        now = time.monotonic()
        return {
            topic for topic in topics
            if topic in event_topics or now - self.received.get(topic, -float("inf")) <= max_age
        }

    def conflicts(self):
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            active = [
                f"{namespace.rstrip('/')}/{name}"
                for name, namespace in self.node.get_node_names_and_namespaces()
                if name in OWNED_NODE_NAMES or namespace in CAMERA_NAMESPACES
            ]
            active.extend(f"{topic} already has a publisher" for topic in self.types
                          if self.node.count_publishers(topic))
            if active:
                return sorted(set(active))
            self.tick()
        return []


class Startup:
    def __init__(self, workspace, logs, readiness, args):
        self.workspace = workspace
        self.logs = logs
        self.readiness = readiness
        self.args = args
        self.children = {}
        self.stop_file = logs / "stop"
        self.health_file = logs / "health.json"
        self.stopping = False
        self.dependencies = {}
        self.specs = {}
        self.serial_ports = {}
        self.module_status = {}
        self.event_topics = set(EVENT_TOPICS)
        self.recovery_queue = {}
        self.suspended_dependents = {}
        self.max_retries = max(0, int(getattr(args, "max_retries", 3)))
        self.recovery_cooldown = max(0.0, float(getattr(args, "recovery_cooldown", 2.0)))
        self.retry_reset_after = max(self.recovery_cooldown * 3.0, 10.0)
        self.topic_owners = {}
        self.healthy_since = {}
        self.diagnostics = None
        self.waiting_reconnect = {}
        self._missing_camera_devices = set()
        self._last_health_flush = -float("inf")
        self._device_topic_map = {
            "astra_front": DEPTH["front"],
            "astra_rear": DEPTH["rear"],
            "astra_ai": DEPTH["ai"],
            "ai_rgb": RGB,
            "lidar": "/scan",
            "bno055": IMU,
        }
        # M5.1 Unified Robot Supervisor state.
        self.desired_mode = MODE_NAVIGATION
        self.actual_mode = MODE_NAVIGATION
        self.transition_state = TRANSITION_IDLE
        self.motor_locked = True
        self.active_map = ""
        self.localization_status = LOC_MAP_NOT_CONFIGURED
        self.navigation_readiness = NAV_MAP_NOT_CONFIGURED
        self.last_error = ""
        self.manually_stopped = set()
        self.ros_motion_authorized = False
        self.motion_telemetry = {
            "serial_detected": False,
            "esp_port": "",
            "driver_running": False,
            "feedback_available": False,
            "ros_motion_authorized": False,
            "rc_status": "UNKNOWN_NO_FIRMWARE_TELEMETRY",
            "estop_status": "UNKNOWN_NO_FIRMWARE_TELEMETRY",
            "battery_voltage": None,
            "board_temp": None,
            "wheel_vel_left": None,
            "wheel_vel_right": None,
            "wheel_cnt_left": None,
            "wheel_cnt_right": None,
            "feedback_hz": None,
            "checksum_errors": 0,
            "last_fault": "",
        }
        self.map_config_path = getattr(args, "map_config_path", None)
        self._command_queue = queue.Queue()
        self._supervisor_services = []
        self._init_map_state()

    def set_state(self, stage, state, reason="", retries=None):
        entry = self.module_status.get(stage)
        now = time.monotonic()
        if retries is None:
            retries = entry["retries"] if entry else 0
        changed = (
            entry is None
            or entry["state"] != state
            or entry["reason"] != reason
            or entry["retries"] != retries
        )
        self.module_status[stage] = {
            "state": state,
            "reason": reason,
            "retries": retries,
            "last_change": now if changed else entry["last_change"],
        }
        if changed:
            previous = entry["state"] if entry else "NEW"
            suffix = f" ({reason})" if reason else ""
            report("STATE", f"{stage}: {previous} -> {state} [retries={retries}/{self.max_retries}]{suffix}")
            self._write_health()

    def _init_map_state(self):
        candidate = load_configured_default_map(self.args, self.map_config_path)
        if not candidate:
            self.active_map = ""
            self.localization_status = LOC_MAP_NOT_CONFIGURED
            self.navigation_readiness = NAV_MAP_NOT_CONFIGURED
            return
        ok, resolved, err = validate_map_yaml(candidate)
        if ok:
            self.active_map = resolved
            self.localization_status = LOC_MAP_LOADED
            self.navigation_readiness = NAV_MOTION_LOCKED
        else:
            self.active_map = ""
            self.localization_status = LOC_MAP_NOT_CONFIGURED
            self.navigation_readiness = NAV_MAP_NOT_CONFIGURED
            self.last_error = f"default_map_invalid: {err}"
            report("WARN", f"Default map invalid ({err}); staying motor-locked without SLAM.")

    def _is_stage_running(self, stage):
        info = self.module_status.get(stage)
        if not info:
            return False
        return info["state"] in (STATE_HEALTHY, STATE_DEGRADED) and stage in self.children

    def _update_nav_readiness(self):
        if self.desired_mode == MODE_SLAM_MAPPING or "slam" in self.children:
            self.navigation_readiness = NAV_BLOCKED_BY_SLAM
            return
        lidar_state = self.module_status.get("lidar", {}).get("state", STATE_MISSING)
        if lidar_state in (STATE_MISSING, STATE_FAILED, STATE_DISABLED):
            self.navigation_readiness = NAV_SENSORS_MISSING
            return
        if not self.active_map:
            self.navigation_readiness = NAV_MAP_NOT_CONFIGURED
            return
        if self.motor_locked:
            self.navigation_readiness = NAV_MOTION_LOCKED
            return
        self.navigation_readiness = NAV_NOT_READY

    def layer_status_snapshot(self):
        layers = {}
        slam_running = "slam" in self.children or self.module_status.get("slam", {}).get("state") == STATE_HEALTHY
        for layer_id, stages in LAYER_MODULES.items():
            states = {s: self.module_status.get(s, {}).get("state", "STOPPED") for s in stages}
            blocked_reason = ""
            desired = "STOPPED"
            actual = "STOPPED"

            if layer_id in ("layer1", "layer1a"):
                sensor_stages = ("lidar", "imu")
                active_states = [states[s] for s in sensor_stages if states[s] != STATE_DISABLED]
                if any(s in self.children for s in sensor_stages) or any(st == STATE_HEALTHY for st in active_states):
                    actual = "PARTIAL"
                    desired = "RUNNING"
                    blocked_reason = "motion_locked" if layer_id == "layer1" else ""
                    if layer_id == "layer1a":
                        actual = "RUNNING" if all(st == STATE_HEALTHY for st in active_states) else "PARTIAL"
                elif any(st == STATE_RECOVERING for st in active_states):
                    actual = STATE_RECOVERING
                    desired = "RUNNING"
                elif active_states and all(st == STATE_MISSING for st in active_states):
                    actual = STATE_MISSING
                    desired = "RUNNING"
                elif active_states and all(st == STATE_FAILED for st in active_states):
                    actual = STATE_FAILED
                    desired = "RUNNING"
                elif all(s in self.manually_stopped for s in sensor_stages):
                    actual = "STOPPED"
                    desired = "STOPPED"
                else:
                    actual = "STOPPED"
                    desired = "STOPPED"
            elif layer_id == "layer1b":
                st = states.get("motion", STATE_DISABLED)
                if st == STATE_HEALTHY and not self.motor_locked:
                    actual = "RUNNING"
                    desired = "RUNNING"
                elif st == STATE_HEALTHY:
                    actual = "PARTIAL"
                    desired = "RUNNING"
                    blocked_reason = "motion_locked"
                elif st in (STATE_RECOVERING, STATE_DEGRADED, STATE_FAILED, STATE_MISSING):
                    actual = st
                    desired = "RUNNING"
                else:
                    actual = STATE_DISABLED if self.motor_locked else "STOPPED"
                    desired = "STOPPED"
                    blocked_reason = "motion_locked" if self.motor_locked else ""
            elif layer_id == "layer2":
                if slam_running or self.desired_mode == MODE_SLAM_MAPPING:
                    actual = "BLOCKED_BY_SLAM"
                    desired = "STOPPED"
                    blocked_reason = "blocked_by_slam"
                elif not self.active_map:
                    actual = "STOPPED"
                    desired = "STOPPED"
                    blocked_reason = "map_not_configured"
                elif self.motor_locked:
                    actual = "STOPPED"
                    desired = "STOPPED"
                    blocked_reason = "motion_locked"
            elif layer_id == "layer3":
                st = states.get("slam", "STOPPED")
                if st == STATE_HEALTHY:
                    actual = "RUNNING"
                    desired = "RUNNING"
                elif st in (STATE_RECOVERING, STATE_DEGRADED, STATE_FAILED, STATE_MISSING):
                    actual = st
                    desired = "RUNNING" if self.desired_mode == MODE_SLAM_MAPPING else "STOPPED"
                else:
                    actual = "STOPPED"
                    desired = "STOPPED"
            elif layer_id == "layer4":
                enabled_stages = [s for s in stages if states[s] != STATE_DISABLED]
                if not enabled_stages:
                    actual = STATE_DISABLED
                    desired = "STOPPED"
                elif all(states[s] == STATE_HEALTHY for s in enabled_stages):
                    actual = "RUNNING"
                    desired = "RUNNING"
                elif any(states[s] == STATE_RECOVERING for s in enabled_stages):
                    actual = STATE_RECOVERING
                    desired = "RUNNING"
                elif any(states[s] in (STATE_HEALTHY, STATE_DEGRADED) for s in enabled_stages):
                    actual = "PARTIAL"
                    desired = "RUNNING"
                elif all(s in self.manually_stopped for s in enabled_stages):
                    actual = "STOPPED"
                    desired = "STOPPED"
                elif all(states[s] == STATE_MISSING for s in enabled_stages):
                    actual = STATE_MISSING
                    desired = "RUNNING"
                else:
                    actual = STATE_FAILED
                    desired = "RUNNING"
            elif layer_id == "layer5":
                st = states.get("backend", "STOPPED")
                if st == STATE_HEALTHY:
                    actual = "PARTIAL"
                    desired = "RUNNING"
                    blocked_reason = "motion_locked"
                elif st in (STATE_RECOVERING, STATE_DEGRADED, STATE_FAILED, STATE_MISSING):
                    actual = st
                    desired = "RUNNING"
                else:
                    actual = "STOPPED"
                    desired = "STOPPED"

            layers[layer_id] = {
                "desired_state": desired,
                "actual_state": actual,
                "blocked_reason": blocked_reason,
                "modules": list(stages),
            }
        return layers

    def _sync_motion_telemetry(self, esp=None):
        self.motion_telemetry["serial_detected"] = bool(esp and esp.get("path"))
        self.motion_telemetry["esp_port"] = esp["path"] if esp else ""
        self.motion_telemetry["driver_running"] = "motion" in self.children
        self.motion_telemetry["ros_motion_authorized"] = bool(
            self.ros_motion_authorized and not self.motor_locked
        )

    def supervisor_status_payload(self):
        self._update_nav_readiness()
        self.motion_telemetry["driver_running"] = "motion" in self.children
        self.motion_telemetry["ros_motion_authorized"] = bool(
            self.ros_motion_authorized and not self.motor_locked
        )
        return {
            "desired_mode": self.desired_mode,
            "actual_mode": self.actual_mode,
            "transition_state": self.transition_state,
            "motor_locked": self.motor_locked,
            "ros_motion_authorized": self.motion_telemetry["ros_motion_authorized"],
            "motion": dict(self.motion_telemetry),
            "active_map": self.active_map,
            "localization_status": self.localization_status,
            "navigation_readiness": self.navigation_readiness,
            "layers": self.layer_status_snapshot(),
            "last_error": self.last_error,
        }

    def _write_health(self):
        if not self.logs.is_dir():
            return
        self._update_nav_readiness()
        self.motion_telemetry["driver_running"] = "motion" in self.children
        self.motion_telemetry["ros_motion_authorized"] = bool(
            self.ros_motion_authorized and not self.motor_locked
        )
        payload = {
            "updated_at": time.time(),
            "desired_mode": self.desired_mode,
            "actual_mode": self.actual_mode,
            "transition_state": self.transition_state,
            "motor_locked": self.motor_locked,
            "ros_motion_authorized": self.motion_telemetry["ros_motion_authorized"],
            "motion": dict(self.motion_telemetry),
            "active_map": self.active_map,
            "localization_status": self.localization_status,
            "navigation_readiness": self.navigation_readiness,
            "layers": self.layer_status_snapshot(),
            "last_error": self.last_error,
            "modules": {
                stage: {
                    "state": info["state"],
                    "reason": info["reason"],
                    "retries": info["retries"],
                }
                for stage, info in self.module_status.items()
            },
        }
        if self.diagnostics is not None:
            rates = self.readiness.rates() if hasattr(self.readiness, "rates") else {}
            if not isinstance(rates, dict):
                rates = {}
            self.diagnostics.sync_runtime(self.module_status, rates, self._device_topic_map)
            devices, warnings = self.diagnostics.snapshot()
            payload["devices"] = devices
            payload["warnings"] = warnings
        tmp = self.health_file.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
            os.replace(tmp, self.health_file)
            self._last_health_flush = time.monotonic()
        except OSError as exc:
            report("WARN", f"Could not write health snapshot: {exc}")

    def _action_reply(self, ok, code, message):
        return {
            "ok": bool(ok),
            "code": str(code),
            "message": str(message),
            "desired_mode": self.desired_mode,
            "actual_mode": self.actual_mode,
            "transition_state": self.transition_state,
        }

    def _stop_stage_managed(self, stage, reason="stopped by supervisor"):
        self.manually_stopped.add(stage)
        self.recovery_queue.pop(stage, None)
        self.waiting_reconnect.pop(stage, None)
        self.suspended_dependents.pop(stage, None)
        self.healthy_since.pop(stage, None)
        if stage in self.children:
            self.stop(stage)
        self.set_state(stage, "STOPPED", reason, retries=0)

    def _start_stage_managed(self, stage):
        if stage in self.children:
            proc = self.children[stage]
            if proc is not None and (proc.poll() is None):
                return True, "ALREADY_RUNNING", f"{stage} already running"
        if stage not in self.specs:
            return False, "NO_SPEC", f"no launch spec for {stage}"
        self.manually_stopped.discard(stage)
        self.recovery_queue.pop(stage, None)
        self.waiting_reconnect.pop(stage, None)
        spec = self.specs[stage]
        if spec["topics"]:
            self.set_state(stage, STATE_RECOVERING, "starting by supervisor", retries=0)
            ready = self.launch_ready(
                stage, spec["package"], spec["filename"], spec["topics"],
                executable=spec["executable"], **spec["arguments"],
            )
            if ready == set(spec["topics"]):
                self.dependencies[stage] = spec["required"] | ready
                self.set_state(stage, STATE_HEALTHY, "started by supervisor", retries=0)
                self.healthy_since[stage] = time.monotonic()
                return True, "STARTED", f"{stage} started"
            if ready:
                self.dependencies[stage] = spec["required"] | ready
                self.set_state(stage, STATE_DEGRADED, "partial topics live", retries=0)
                self.healthy_since[stage] = time.monotonic()
                return True, "PARTIAL", f"{stage} started with partial topics"
            self.set_state(stage, STATE_FAILED, "start readiness failed", retries=0)
            return False, "START_FAILED", f"{stage} failed readiness check"
        proc = self.launch(stage, spec["package"], spec["filename"], **spec["arguments"])
        if proc is not None and proc.poll() is None:
            self.set_state(stage, STATE_HEALTHY, "process started", retries=0)
            self.healthy_since[stage] = time.monotonic()
            return True, "STARTED", f"{stage} started"
        self.set_state(stage, STATE_FAILED, "process failed to start", retries=0)
        return False, "START_FAILED", f"{stage} failed to start"

    def set_operation_mode(self, mode):
        target = str(mode).upper().strip()
        if target not in VALID_MODES:
            return self._action_reply(False, "INVALID_MODE", f"unknown mode: {mode}")
        if self.transition_state == TRANSITION_TRANSITIONING:
            return self._action_reply(False, "BUSY", "another transition is in progress")
        if (
            target == self.actual_mode
            and self.transition_state == TRANSITION_IDLE
            and (target != MODE_SLAM_MAPPING or "slam" in self.children)
        ):
            return self._action_reply(True, "NO_OP", f"already in {target}")

        self.desired_mode = target
        self.transition_state = TRANSITION_TRANSITIONING
        self.last_error = ""
        self._write_health()

        try:
            if target == MODE_SLAM_MAPPING:
                # Ensure no conflicting localization/navigation stack runs alongside SLAM.
                self._stop_stage_managed("localization", "stopped for SLAM_MAPPING")
                if "slam" not in self.specs:
                    self._record_spec(
                        "slam", "mo_hinh", "real_slam.launch.py",
                        [MAP], {"/scan", "/odom", MAP},
                        use_rviz="false", use_sim_time="false",
                    )
                if not self._is_stage_running("lidar"):
                    ok = False
                    code = "SENSORS_MISSING"
                    msg = "LiDAR/odometry not running; cannot enter SLAM_MAPPING"
                else:
                    ok, code, msg = self._start_stage_managed("slam")
                if ok:
                    self.actual_mode = MODE_SLAM_MAPPING
                    self.transition_state = TRANSITION_IDLE
                    self._write_health()
                    return self._action_reply(True, "MODE_CHANGED", "entered SLAM_MAPPING")
                # Safe fallback: keep System Core & Kiosk alive, do not leave dual modes.
                self._stop_stage_managed("slam", "rolled back after failed SLAM transition")
                self.last_error = msg
                self.desired_mode = MODE_MAINTENANCE
                self.actual_mode = MODE_MAINTENANCE
                self.transition_state = TRANSITION_FAILED
                self._write_health()
                return self._action_reply(False, code, msg)

            if target == MODE_NAVIGATION:
                self._stop_stage_managed("slam", "stopped for NAVIGATION")
                self._init_map_state()
                self.actual_mode = MODE_NAVIGATION
                self.transition_state = TRANSITION_IDLE
                self._write_health()
                note = (
                    "entered NAVIGATION (motor locked)"
                    if self.active_map
                    else "entered NAVIGATION (map not configured)"
                )
                return self._action_reply(True, "MODE_CHANGED", note)

            # MODE_MAINTENANCE
            self._stop_stage_managed("slam", "stopped for MAINTENANCE")
            self._stop_stage_managed("localization", "stopped for MAINTENANCE")
            self.actual_mode = MODE_MAINTENANCE
            self.transition_state = TRANSITION_IDLE
            self._write_health()
            return self._action_reply(True, "MODE_CHANGED", "entered MAINTENANCE")
        except Exception as exc:
            self._stop_stage_managed("slam", "transition exception")
            self._stop_stage_managed("localization", "transition exception")
            self.last_error = str(exc)
            self.desired_mode = MODE_MAINTENANCE
            self.actual_mode = MODE_MAINTENANCE
            self.transition_state = TRANSITION_FAILED
            self._write_health()
            return self._action_reply(False, "TRANSITION_ERROR", str(exc))

    def layer_action(self, layer_id, action):
        layer_id = str(layer_id).lower().strip()
        action = str(action).lower().strip()
        if layer_id not in LAYER_MODULES:
            return self._action_reply(False, "INVALID_LAYER", f"unknown layer: {layer_id}")
        if action not in ("start", "stop", "restart"):
            return self._action_reply(False, "INVALID_ACTION", f"unknown action: {action}")
        if self.transition_state == TRANSITION_TRANSITIONING:
            return self._action_reply(False, "BUSY", "another transition is in progress")

        if layer_id == "layer1b" and action in ("start", "restart"):
            if self.motor_locked:
                return self._action_reply(
                    False, "MOTION_LOCKED",
                    "Layer 1B (Hoverboard motion) is locked in M5.2B; unlock requires M5.2C approval",
                )
            if not self.motion_telemetry.get("serial_detected"):
                return self._action_reply(False, "ESP_MISSING", "no verified ESP32/Hoverboard serial port")

        if layer_id == "layer2":
            if action == "stop":
                self._stop_stage_managed("localization", "stopped by supervisor")
                self._write_health()
                return self._action_reply(True, "STOPPED", "layer2 stopped")
            if self.desired_mode == MODE_SLAM_MAPPING or "slam" in self.children:
                return self._action_reply(False, "BLOCKED_BY_SLAM", "stop SLAM before starting layer2")
            if not self.active_map:
                return self._action_reply(False, "MAP_NOT_CONFIGURED", "configure default map first")
            return self._action_reply(False, "MOTION_LOCKED", "layer2 actuation locked in M5.1")

        if layer_id == "layer3":
            if action == "stop":
                was_active = (
                    "slam" in self.children
                    or "slam" in self.recovery_queue
                    or "slam" in self.waiting_reconnect
                    or self.module_status.get("slam", {}).get("state") in (
                        STATE_HEALTHY, STATE_DEGRADED, STATE_RECOVERING,
                    )
                )
                self._stop_stage_managed("slam", "stopped by supervisor")
                if self.actual_mode == MODE_SLAM_MAPPING:
                    self.actual_mode = MODE_MAINTENANCE
                    self.desired_mode = MODE_MAINTENANCE
                self._write_health()
                if not was_active:
                    return self._action_reply(True, "ALREADY_STOPPED", "layer3 already stopped")
                return self._action_reply(True, "STOPPED", "layer3 stopped")
            if action == "restart":
                self._stop_stage_managed("slam", "restarting layer3")
                self.actual_mode = MODE_MAINTENANCE
            return self.set_operation_mode(MODE_SLAM_MAPPING)

        if layer_id == "layer5" and action == "stop":
            # backend.launch.py bundles System Core (config_manager, system_monitor)
            # with enable_mission:=false; preserve System Core in M5.1.
            self._write_health()
            return self._action_reply(
                True, "CORE_PROTECTED",
                "System Core preserved; mission task group already locked offline",
            )

        if action == "stop":
            stopped_any = False
            for stage in LAYER_STOP_ORDER[layer_id]:
                if stage in self.children or self.module_status.get(stage, {}).get("state") in (
                    STATE_HEALTHY, STATE_DEGRADED, STATE_RECOVERING,
                ):
                    self._stop_stage_managed(stage, f"stopped via {layer_id}")
                    stopped_any = True
                else:
                    self.manually_stopped.add(stage)
                    self.recovery_queue.pop(stage, None)
                    self.waiting_reconnect.pop(stage, None)
            self._write_health()
            if stopped_any:
                return self._action_reply(True, "STOPPED", f"{layer_id} stopped (System Core preserved)")
            return self._action_reply(True, "ALREADY_STOPPED", f"{layer_id} already stopped")

        if action == "restart":
            for stage in LAYER_STOP_ORDER[layer_id]:
                if stage in self.children:
                    self._stop_stage_managed(stage, f"restarting {layer_id}")

        started_any = False
        already_all = True
        errors = []
        for stage in LAYER_START_ORDER[layer_id]:
            if stage not in self.specs:
                continue
            if self.module_status.get(stage, {}).get("state") == STATE_DISABLED:
                continue
            if stage in self.children and self.module_status.get(stage, {}).get("state") == STATE_HEALTHY:
                continue
            already_all = False
            ok, _, msg = self._start_stage_managed(stage)
            if ok:
                started_any = True
            else:
                errors.append(msg)
        self._write_health()
        if errors:
            self.last_error = "; ".join(errors)
            return self._action_reply(False, "PARTIAL_OR_FAILED", self.last_error)
        if already_all:
            return self._action_reply(True, "ALREADY_RUNNING", f"{layer_id} already running")
        if started_any:
            return self._action_reply(True, "STARTED", f"{layer_id} started")
        return self._action_reply(False, "NO_AVAILABLE_STAGES", f"no runnable stages for {layer_id}")

    def register_supervisor_services(self, node):
        """Expose /supervisor/* std_srvs/srv/Trigger control endpoints on node."""
        from std_srvs.srv import Trigger

        def make_status_cb():
            def _cb(_req, resp):
                resp.success = True
                resp.message = json.dumps(self.supervisor_status_payload(), sort_keys=True)
                return resp
            return _cb

        def make_enqueue_cb(op_name, target, action=None):
            def _cb(_req, resp):
                if (
                    self.transition_state == TRANSITION_TRANSITIONING
                    or not self._command_queue.empty()
                ):
                    resp.success = False
                    resp.message = json.dumps(self._action_reply(False, "BUSY", "transition in progress"))
                    return resp
                self._command_queue.put((op_name, target, action))
                resp.success = True
                resp.message = json.dumps(
                    self._action_reply(True, "ACCEPTED", f"queued {op_name}:{target}:{action or ''}"),
                )
                return resp
            return _cb

        self._supervisor_services.append(node.create_service(Trigger, "/supervisor/status", make_status_cb()))
        for mode in VALID_MODES:
            srv_name = f"/supervisor/mode/{mode.lower()}"
            self._supervisor_services.append(
                node.create_service(Trigger, srv_name, make_enqueue_cb("mode", mode)),
            )
        for layer_id in LAYER_MODULES:
            for action in ("start", "stop", "restart"):
                srv_name = f"/supervisor/layer/{layer_id}/{action}"
                self._supervisor_services.append(
                    node.create_service(Trigger, srv_name, make_enqueue_cb("layer", layer_id, action)),
                )
        report("INFO", "Registered /supervisor/* Trigger control services.")

    def _drain_commands(self):
        while not self._command_queue.empty() and not self.should_stop():
            try:
                op_name, target, action = self._command_queue.get_nowait()
            except queue.Empty:
                break
            if op_name == "mode":
                res = self.set_operation_mode(target)
                report("INFO" if res["ok"] else "WARN", f"Mode {target}: {res['code']} ({res['message']})")
            elif op_name == "layer":
                res = self.layer_action(target, action)
                report("INFO" if res["ok"] else "WARN", f"Layer {target}/{action}: {res['code']} ({res['message']})")

    def health_summary(self):
        return {stage: dict(info) for stage, info in self.module_status.items()}

    def _check_live(self, topics):
        checked = set(topics) - self.event_topics
        if not checked:
            return set(topics)
        try:
            live = self.readiness.live(checked)
        except TypeError:
            live = self.readiness.live(checked)
        return live | (set(topics) & self.event_topics)

    def _record_spec(self, stage, package, filename, topics, required, *, executable=False, **arguments):
        outputs = set(topics)
        self.specs[stage] = {
            "package": package,
            "filename": filename,
            "topics": list(topics),
            "outputs": outputs,
            "required": set(required),
            "executable": executable,
            "arguments": dict(arguments),
        }
        for topic in outputs:
            self.topic_owners[topic] = stage

    def _required_devices_for_stage(self, stage):
        if stage != "cameras":
            return None
        spec = self.specs.get("cameras", {})
        args = spec.get("arguments", {})
        req = []
        for role in ("front", "rear", "ai"):
            if args.get(f"enable_{role}") == "true":
                req.append(f"astra_{role}")
        if args.get("enable_ai_rgb") == "true":
            req.append("ai_rgb")
        return tuple(req)

    def _upstream_pending(self, stage):
        for upstream, deps in STAGE_DEPENDENTS.items():
            if stage in deps and (upstream in self.waiting_reconnect or upstream in self.recovery_queue):
                return True
        return False

    def _fault_owner(self, stage, missing_topics):
        # Prefer recovering the upstream publisher stage over flapping its dependents.
        for topic in sorted(missing_topics):
            owner = self.topic_owners.get(topic)
            if owner and owner != stage and owner in self.specs:
                return owner
        return stage

    def requested_stop(self, *_):
        self.stopping = True

    def should_stop(self):
        return self.stopping or self.stop_file.exists()

    def spawn(self, stage, command):
        if self.should_stop():
            return None
        log_file = self.logs / f"{stage}.log"
        env = {**os.environ, **self.serial_ports, "SOUTA_STARTUP_STOP_FILE": str(self.stop_file)}
        if stage in {"yolo", "pose"}:
            # Ultralytics otherwise blocks startup while probing DNS on offline robots.
            env["YOLO_OFFLINE"] = "true"
        with log_file.open("w") as output:
            process = subprocess.Popen(
                command, cwd=self.workspace, env=env,
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        self.children[stage] = process
        report("START", f"{stage}; log {log_file}")
        return process

    def launch(self, stage, package, filename, **arguments):
        command = ["ros2", "launch", package, filename]
        command.extend(f"{key}:={value}" for key, value in arguments.items())
        return self.spawn(stage, command)

    def launch_executable(self, stage, package, executable):
        return self.spawn(stage, ["ros2", "run", package, executable])

    def stop(self, stage):
        process = self.children.get(stage)
        if process is not None:
            stop_group(process)
            self.children.pop(stage, None)
            report("STOP", stage)

    def launch_ready(self, stage, package, filename, topics, *, executable=False, **arguments):
        self.readiness.watch(topics)
        if hasattr(self.readiness, "reset"):
            self.readiness.reset(topics)
        process = (self.launch_executable(stage, package, filename) if executable
                   else self.launch(stage, package, filename, **arguments))
        if process is None:
            return set()
        deadline = time.monotonic() + self.args.timeout
        ready = set()
        while not self.should_stop() and time.monotonic() < deadline and process.poll() is None:
            self.readiness.tick()
            ready = self.readiness.live(topics)
            if ready == set(topics):
                break
        if process.poll() is not None:
            ready = set()
        for topic in topics:
            report("PASS" if topic in ready else "FAIL",
                   f"{stage}: {topic}" if topic in ready else f"{stage}: no live data on {topic}")
        if not ready:
            self.stop(stage)
        return ready

    def _camera_topics_for_args(self, camera_args):
        topics = []
        for role in CAMERA_ROLES:
            if camera_args.get(f"enable_{role}") == "true":
                topics.append(DEPTH[role])
                if role in CAMERA_INFO:
                    topics.append(CAMERA_INFO[role])
        if camera_args.get("enable_ai_rgb") == "true":
            topics.append(RGB)
        return topics

    def _check_late_discovery(self):
        if self.diagnostics is None:
            return
        devices, _ = self.diagnostics.snapshot()
        # 1. Partial Astra cold-boot recovery: expand camera_args when a missing role appears.
        if self._missing_camera_devices and "cameras" in self.specs:
            newly_found = []
            for dev_key in sorted(self._missing_camera_devices):
                info = devices.get(dev_key, {})
                if info.get("physical_status") == "CONNECTED":
                    if dev_key == "ai_rgb":
                        if devices.get("astra_ai", {}).get("physical_status") != "CONNECTED":
                            continue
                    newly_found.append(dev_key)
            if newly_found:
                spec = self.specs["cameras"]
                for dev_key in newly_found:
                    self._missing_camera_devices.discard(dev_key)
                    if dev_key == "ai_rgb":
                        spec["arguments"]["enable_ai_rgb"] = "true"
                    elif dev_key.startswith("astra_"):
                        role = dev_key.removeprefix("astra_")
                        spec["arguments"][f"enable_{role}"] = "true"
                new_topics = self._camera_topics_for_args(spec["arguments"])
                spec["topics"] = list(new_topics)
                spec["outputs"] = set(new_topics)
                spec["required"] = set(new_topics)
                for topic in new_topics:
                    self.topic_owners[topic] = "cameras"
                report("INFO", f"Late discovery: cameras detected ({', '.join(newly_found)}); scheduling camera refresh.")
                self.waiting_reconnect.pop("cameras", None)
                self._schedule_recovery("cameras", f"late discovery: {', '.join(newly_found)}")

    def bring_up(self, esp, lidar, cameras):
        if self.diagnostics is None:
            self.diagnostics = DeviceDiagnostics(
                camera_serials=tuple(self.args.serials),
                lidar_port=getattr(self.args, "lidar_port", None),
                esp_port=getattr(self.args, "esp_port", None),
                imu_enabled=bool(getattr(self.args, "enable_imu", False)),
                kernel_checker=probe_kernel_usb_status,
            )
            self.diagnostics.seed_from_preflight(esp, lidar, cameras)
            self.diagnostics.poll(force=True)
        self.serial_ports = {
            "SOUTA_STARTUP_ESP_PORT": esp["path"] if esp else "",
            "SOUTA_STARTUP_LIDAR_PORT": lidar["path"] if lidar else "",
        }
        self._sync_motion_telemetry(esp)
        # Register Layer 1B motion spec (kept offline/DISABLED while motor_locked=True).
        motion_port = esp["path"] if esp else "/dev/hoverboard"
        self._record_spec(
            "motion", "mo_hinh", "real_motion_only.launch.py",
            [], set(),
            hoverboard_port=motion_port,
            cmd_vel_topic="/hoverboard/cmd_vel_in",
            odom_topic="/wheel/odom",
        )
        self.set_state(
            "motion", STATE_DISABLED,
            "motor-locked (Layer 1B offline; Hoverboard serial detected)"
            if esp else "motor-locked (Layer 1B offline; no ESP32 serial)",
            retries=0,
        )
        if not self.args.headless and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            process = self.launch("kiosk", "robot_ui", "kiosk.launch.py", auto_start_9router="false")
            self._record_spec("kiosk", "robot_ui", "kiosk.launch.py", [], set(), auto_start_9router="false")
            if process is not None:
                self.set_state("kiosk", STATE_HEALTHY, "process started", retries=0)
                self.healthy_since["kiosk"] = time.monotonic()
            else:
                self.set_state("kiosk", STATE_FAILED, "failed to start")
        else:
            self.set_state("kiosk", STATE_DISABLED, "headless or display unavailable", retries=0)
            report("SKIP", "Kiosk: headless or display unavailable.")

        if lidar:
            lidar_ready = self.launch_ready(
                "lidar", "layer1_bringup", "layer1.launch.py", ["/scan", "/odom"],
                sensor_only="true", enable_imu="false", enable_lidar="true",
                lidar_port=lidar["path"], rf2o_odom_topic="/odom",
            )
            self._record_spec(
                "lidar", "layer1_bringup", "layer1.launch.py", ["/scan", "/odom"], {"/scan", "/odom"},
                sensor_only="true", enable_imu="false", enable_lidar="true",
                lidar_port=lidar["path"], rf2o_odom_topic="/odom",
            )
            if lidar_ready:
                self.dependencies["lidar"] = lidar_ready
                self.set_state("lidar", STATE_HEALTHY, "topics live", retries=0)
                self.healthy_since["lidar"] = time.monotonic()
            else:
                self.set_state("lidar", STATE_RECOVERING, "initial readiness failed; scheduling retry", retries=1)
                self.recovery_queue["lidar"] = time.monotonic() + self.recovery_cooldown
        else:
            fallback_lidar = getattr(self.args, "lidar_port", None) or "/dev/rplidar"
            self._record_spec(
                "lidar", "layer1_bringup", "layer1.launch.py", ["/scan", "/odom"], {"/scan", "/odom"},
                sensor_only="true", enable_imu="false", enable_lidar="true",
                lidar_port=fallback_lidar, rf2o_odom_topic="/odom",
            )
            self.waiting_reconnect["lidar"] = ["lidar"]
            self.set_state("lidar", STATE_MISSING, "no verified LiDAR port at startup; waiting reconnect", retries=0)
            report("WAIT", "LiDAR and RF2O odometry: missing at startup; waiting for reconnect.")

        if self.args.enable_imu:
            imu_ready = self.launch_ready(
                "imu", "bno055_imu", "bnoneko", [IMU], executable=True,
            )
            self._record_spec("imu", "bno055_imu", "bnoneko", [IMU], {IMU}, executable=True)
            if imu_ready:
                self.dependencies["imu"] = imu_ready
                self.set_state("imu", STATE_HEALTHY, "topics live", retries=0)
                self.healthy_since["imu"] = time.monotonic()
            else:
                self.set_state("imu", STATE_FAILED, "initial readiness failed")
        else:
            self.set_state("imu", STATE_DISABLED, "disabled by flag (--enable-imu not passed)", retries=0)
            report("SKIP", "BNO055 IMU: pass --enable-imu to probe I2C and require /imu/data.")

        present = cameras.get("present", {})
        self._missing_camera_devices = {
            f"astra_{role}" for role in CAMERA_ROLES if role not in present
        }
        if not cameras.get("rgb"):
            self._missing_camera_devices.add("ai_rgb")

        camera_args = {
            **{f"{role}_serial": serial for role, serial in zip(CAMERA_ROLES, self.args.serials)},
            **{f"enable_{role}": enabled(role in present) for role in CAMERA_ROLES},
            "enable_ai_rgb": enabled(bool(cameras.get("rgb"))),
            "strict_rgb_identity": "true",
        }
        inputs = self._camera_topics_for_args(camera_args)
        ready_cameras = set()
        if inputs:
            ready_cameras = self.launch_ready(
                "cameras", "mo_hinh", "three_astra.launch.py", inputs, **camera_args,
            )
            self._record_spec("cameras", "mo_hinh", "three_astra.launch.py", inputs, inputs, **camera_args)
            if ready_cameras:
                self.dependencies["cameras"] = ready_cameras
                partial = bool(self._missing_camera_devices) or ready_cameras != set(inputs)
                state = STATE_DEGRADED if partial else STATE_HEALTHY
                if ready_cameras != set(inputs):
                    reason = "partial camera streams live"
                elif self._missing_camera_devices:
                    reason = f"missing cameras at startup: {', '.join(sorted(self._missing_camera_devices))}"
                else:
                    reason = "topics live"
                self.set_state("cameras", state, reason, retries=0)
                self.healthy_since["cameras"] = time.monotonic()
            else:
                self.set_state("cameras", STATE_FAILED, "initial readiness failed")
        else:
            self._record_spec("cameras", "mo_hinh", "three_astra.launch.py", [], set(), **camera_args)
            self.waiting_reconnect["cameras"] = sorted(self._missing_camera_devices)
            self.set_state("cameras", STATE_MISSING, "no verified cameras at startup; waiting reconnect", retries=0)

        for role, filename in (("front", "cam_truoc.yaml"), ("rear", "cam_sau.yaml")):
            stage = f"{role}-obstacles"
            config = self.workspace / "my_map" / filename
            required = {DEPTH[role], CAMERA_INFO[role]}
            obs_args = {
                "enable_front": enabled(role == "front"),
                "enable_rear": enabled(role == "rear"),
                "enable_debug": "false",
                "use_sim_time": "false",
                "front_config": str(self.workspace / "my_map" / "cam_truoc.yaml"),
                "rear_config": str(self.workspace / "my_map" / "cam_sau.yaml"),
            }
            if not config.is_file():
                self.set_state(stage, STATE_DISABLED, "calibration file missing", retries=0)
                report("SKIP", f"{role} obstacle detector: calibration file missing.")
                continue
            self._record_spec(
                stage, "depth_obstacle_detector", "dual_camera_obstacles.launch.py",
                [OBSTACLE[role]], required | {OBSTACLE[role]}, **obs_args,
            )
            if required <= ready_cameras and required <= self._check_live(required):
                readiness = self.launch_ready(
                    stage, "depth_obstacle_detector", "dual_camera_obstacles.launch.py",
                    [OBSTACLE[role]], **obs_args,
                )
                if readiness:
                    self.dependencies[stage] = required | readiness
                    self.set_state(stage, STATE_HEALTHY, "topics live", retries=0)
                    self.healthy_since[stage] = time.monotonic()
                else:
                    self.set_state(stage, STATE_RECOVERING, "initial readiness failed; scheduling retry", retries=1)
                    self.recovery_queue[stage] = time.monotonic() + self.recovery_cooldown
            else:
                self.waiting_reconnect[stage] = [f"astra_{role}"]
                self.set_state(stage, STATE_MISSING, f"astra_{role} missing at startup; waiting reconnect", retries=0)
                report("WAIT", f"{role} obstacle detector: waiting for astra_{role} reconnect.")

        engine = self.workspace / "yolo11n.engine"
        pose_model = self.workspace / "src/HandWaveDetection_Pose/models/rtmpose-s.onnx"
        if not engine.is_file():
            self.set_state("yolo", STATE_DISABLED, "local TensorRT engine missing", retries=0)
            self.set_state("pose", STATE_DISABLED, "YOLO disabled (engine missing)", retries=0)
            report("SKIP", "YOLO and RTMPose: local TensorRT engine missing.")
        else:
            yolo_args = {
                "enable_cameras": "false",
                "enable_obstacle_detectors": "false",
                "enable_pose": "false",
                "yolo_model": str(engine),
                "yolo_start_delay": "0.0",
            }
            self._record_spec(
                "yolo", "robot_bringup", "ai_perception.launch.py",
                [TRACKING], {RGB, TRACKING}, **yolo_args,
            )
            tracking = set()
            if RGB in ready_cameras and self._check_live({RGB}):
                tracking = self.launch_ready(
                    "yolo", "robot_bringup", "ai_perception.launch.py", [TRACKING], **yolo_args,
                )
                if tracking:
                    self.dependencies["yolo"] = {RGB, TRACKING}
                    self.set_state("yolo", STATE_HEALTHY, "topics live", retries=0)
                    self.healthy_since["yolo"] = time.monotonic()
                else:
                    self.set_state("yolo", STATE_FAILED, "initial readiness failed")
            else:
                self.waiting_reconnect["yolo"] = ["ai_rgb"]
                self.set_state("yolo", STATE_MISSING, "ai_rgb missing at startup; waiting reconnect", retries=0)
                report("WAIT", "YOLO: waiting for ai_rgb reconnect.")

            if not pose_model.is_file():
                self.set_state("pose", STATE_DISABLED, "local RTMPose model missing", retries=0)
                report("SKIP", "RTMPose: local model missing.")
            else:
                pose_args = {
                    "device": "cpu",
                    "rtmpose_model": str(pose_model),
                    "detector_model": str(engine),
                }
                self._record_spec(
                    "pose", "hand_wave_detection", "hand_wave_detection.launch.py",
                    [POSE], {RGB, TRACKING, POSE}, **pose_args,
                )
                if tracking and self._check_live({RGB, TRACKING}) == {RGB, TRACKING}:
                    pose = self.launch_ready(
                        "pose", "hand_wave_detection", "hand_wave_detection.launch.py", [POSE], **pose_args,
                    )
                    if pose:
                        self.dependencies["pose"] = {RGB, TRACKING, POSE}
                        self.set_state("pose", STATE_HEALTHY, "topics live", retries=0)
                        self.healthy_since["pose"] = time.monotonic()
                    else:
                        self.set_state("pose", STATE_FAILED, "initial readiness failed")
                else:
                    self.waiting_reconnect["pose"] = ["ai_rgb"]
                    self.set_state("pose", STATE_MISSING, "ai_rgb/yolo missing at startup; waiting reconnect", retries=0)
                    report("WAIT", "RTMPose: waiting for ai_rgb/yolo reconnect.")

            # Start rough person depth localizer when YOLO + AI depth are live.
            localizer_dir = self.workspace / "src/person_depth_localizer"
            if localizer_dir.is_dir():
                self._record_spec(
                    "person-depth", "person_depth_localizer", "rough_localizer",
                    [], {TRACKING, DEPTH["ai"]}, executable=True,
                )
                if tracking and DEPTH["ai"] in ready_cameras:
                    proc_pd = self.launch_executable("person-depth", "person_depth_localizer", "rough_localizer")
                    if proc_pd is not None:
                        self.set_state("person-depth", STATE_HEALTHY, "process started", retries=0)
                        self.healthy_since["person-depth"] = time.monotonic()
                    else:
                        self.set_state("person-depth", STATE_FAILED, "failed to start")
                else:
                    self.waiting_reconnect["person-depth"] = ["ai_rgb", "astra_ai"]
                    self.set_state("person-depth", STATE_MISSING, "waiting for yolo/astra_ai", retries=0)
            else:
                self.set_state("person-depth", STATE_DISABLED, "person_depth_localizer package absent", retries=0)

        backend_ready = self.launch_ready(
            "backend", "robot_bringup", "backend.launch.py", [STATUS],
            enable_mission="false",
        )
        self._record_spec(
            "backend", "robot_bringup", "backend.launch.py",
            [STATUS], {STATUS}, enable_mission="false",
        )
        if backend_ready:
            self.dependencies["backend"] = backend_ready
            self.set_state("backend", STATE_HEALTHY, "topics live", retries=0)
            self.healthy_since["backend"] = time.monotonic()
        else:
            self.set_state("backend", STATE_FAILED, "initial readiness failed")
        has_drive = "Hoverboard held offline by M3" if esp else "no verified ESP/drive device"
        report("LOCKED", f"Navigation not ready: {has_drive}. Base controller and mission services are offline.")

    def _schedule_recovery(self, stage, reason):
        # Never retry stages without a recorded spec (e.g. direct unit-test injection).
        if stage not in self.specs:
            self.set_state(stage, STATE_FAILED, f"{reason}; no restart spec")
            if stage in self.children:
                self.stop(stage)
            return

        if stage in self.manually_stopped:
            return
        if stage in self.recovery_queue or stage in self.waiting_reconnect:
            return

        # Stop affected running dependents first in reverse dependency order.
        dependents = [dep for dep in STAGE_DEPENDENTS.get(stage, ()) if dep in self.specs]
        suspended = list(self.suspended_dependents.get(stage, []))
        for dep in reversed(dependents):
            was_active = (
                dep in self.children
                or dep in self.recovery_queue
                or dep in self.waiting_reconnect
            )
            if dep in self.children:
                self.stop(dep)
            if was_active and dep not in suspended:
                suspended.append(dep)
            self.recovery_queue.pop(dep, None)
            self.waiting_reconnect.pop(dep, None)
            self.healthy_since.pop(dep, None)

        if stage in self.children:
            self.stop(stage)
        self.healthy_since.pop(stage, None)

        # Connection-aware check: do not burn retries when hardware is unplugged.
        if self.diagnostics is not None:
            phys_ok, missing_devices = self.diagnostics.is_stage_physically_ready(
                stage, self._required_devices_for_stage(stage),
            )
            if not phys_ok:
                if suspended:
                    self.suspended_dependents[stage] = suspended
                self.waiting_reconnect[stage] = missing_devices
                detail = f"{reason}; waiting for reconnect: {', '.join(missing_devices)}"
                self.set_state(stage, STATE_DEGRADED, detail)
                report("WAIT", f"{stage}: hardware disconnected ({', '.join(missing_devices)}); pausing retries.")
                for dep in suspended:
                    self.set_state(dep, STATE_DEGRADED, f"waiting for upstream {stage} reconnect")
                return

        entry = self.module_status.get(stage)
        retries = (entry["retries"] if entry else 0) + 1
        if retries > self.max_retries:
            self.recovery_queue.pop(stage, None)
            self.suspended_dependents.pop(stage, None)
            self.set_state(stage, STATE_FAILED, f"{reason}; retries exhausted", retries=retries - 1)
            report("FAIL", f"{stage}: isolated after {self.max_retries} failed recovery attempts.")
            for dep in suspended:
                self.set_state(dep, STATE_DEGRADED, f"upstream {stage} failed and isolated")
            return

        if suspended:
            self.suspended_dependents[stage] = suspended
        self.set_state(stage, STATE_RECOVERING, f"{reason}; cooldown {self.recovery_cooldown:.1f}s", retries=retries)
        for dep in suspended:
            self.set_state(dep, STATE_DEGRADED, f"waiting for upstream {stage} recovery")
        self.recovery_queue[stage] = time.monotonic() + self.recovery_cooldown

    def _attempt_recovery(self, stage):
        spec = self.specs[stage]
        entry = self.module_status.get(stage)
        retries = entry["retries"] if entry else 1
        if spec["topics"]:
            ready = self.launch_ready(
                stage, spec["package"], spec["filename"], spec["topics"],
                executable=spec["executable"], **spec["arguments"],
            )
            if ready == set(spec["topics"]):
                self.dependencies[stage] = spec["required"] | ready
                self.set_state(stage, STATE_HEALTHY, "recovered", retries=retries)
                self.healthy_since[stage] = time.monotonic()
                self._restore_dependents(stage)
                return
            if ready:
                # Partial readiness: keep running as DEGRADED unless retries exhausted.
                self.dependencies[stage] = spec["required"] | ready
                self.set_state(stage, STATE_DEGRADED, "partial topics live after recovery", retries=retries)
                self.healthy_since[stage] = time.monotonic()
                return
        else:
            process = self.launch(stage, spec["package"], spec["filename"], **spec["arguments"])
            if process is not None and process.poll() is None:
                self.set_state(stage, STATE_HEALTHY, "process restarted", retries=retries)
                self.healthy_since[stage] = time.monotonic()
                return

        if retries >= self.max_retries:
            self.set_state(stage, STATE_FAILED, "recovery readiness failed; retries exhausted", retries=retries)
            report("FAIL", f"{stage}: isolated after {self.max_retries} failed recovery attempts.")
            for dep in self.suspended_dependents.pop(stage, []):
                self.set_state(dep, STATE_DEGRADED, f"upstream {stage} failed and isolated")
            return
        next_retry = retries + 1
        self.set_state(
            stage, STATE_RECOVERING,
            f"recovery readiness failed; cooldown {self.recovery_cooldown:.1f}s",
            retries=next_retry,
        )
        self.recovery_queue[stage] = time.monotonic() + self.recovery_cooldown

    def _restore_dependents(self, stage):
        suspended = self.suspended_dependents.pop(stage, [])
        order = {dep: idx for idx, dep in enumerate(STAGE_DEPENDENTS.get(stage, ()))}
        for dep in sorted(suspended, key=lambda name: order.get(name, len(order))):
            if (
                dep in self.children
                or dep not in self.specs
                or dep in self.manually_stopped
                or self.should_stop()
            ):
                continue
            spec = self.specs[dep]
            inputs_only = spec["required"] - spec["outputs"]
            if inputs_only and inputs_only != self._check_live(inputs_only):
                self._schedule_recovery(dep, f"upstream {stage} missing required input")
                continue
            self.set_state(dep, STATE_RECOVERING, f"restarting after upstream {stage} recovered")
            ready = self.launch_ready(
                dep, spec["package"], spec["filename"], spec["topics"],
                executable=spec["executable"], **spec["arguments"],
            )
            if ready == set(spec["topics"]):
                self.dependencies[dep] = spec["required"] | ready
                self.set_state(dep, STATE_HEALTHY, "restored after upstream recovery")
                self.healthy_since[dep] = time.monotonic()
            else:
                self._schedule_recovery(dep, f"restore failed after {stage} recovery")

    def supervise(self):
        while (
            self.children or self.recovery_queue or self.waiting_reconnect or not self._command_queue.empty()
        ) and not self.should_stop():
            self.readiness.tick()
            self._drain_commands()
            now = time.monotonic()
            if self.diagnostics is not None:
                self.diagnostics.poll()
                self._check_late_discovery()
                for stage in list(self.waiting_reconnect):
                    if stage in self.manually_stopped or self._upstream_pending(stage):
                        continue
                    phys_ok, _ = self.diagnostics.is_stage_physically_ready(
                        stage, self._required_devices_for_stage(stage),
                    )
                    if stage == "cameras" and not self._required_devices_for_stage("cameras"):
                        # 0/3 cameras at cold boot: wait until at least one camera returns.
                        devs, _ = self.diagnostics.snapshot()
                        phys_ok = any(
                            devs.get(f"astra_{r}", {}).get("physical_status") == "CONNECTED"
                            for r in CAMERA_ROLES
                        )
                    if phys_ok:
                        self.waiting_reconnect.pop(stage, None)
                        if stage == "lidar":
                            devs, _ = self.diagnostics.snapshot()
                            new_port = devs.get("lidar", {}).get("device_path")
                            if new_port and stage in self.specs:
                                self.specs[stage]["arguments"]["lidar_port"] = new_port
                        elif stage == "cameras" and not self._required_devices_for_stage("cameras"):
                            self._check_late_discovery()
                            continue
                        entry = self.module_status.get(stage)
                        retries = (entry["retries"] if entry else 0) + 1
                        if retries > self.max_retries:
                            self.set_state(stage, STATE_FAILED, "reconnected but retries exhausted", retries=retries - 1)
                            continue
                        self.set_state(
                            stage, STATE_RECOVERING,
                            f"device reconnected; cooldown {self.recovery_cooldown:.1f}s",
                            retries=retries,
                        )
                        self.recovery_queue[stage] = now + self.recovery_cooldown
                if now - self._last_health_flush >= 5.0:
                    self._write_health()
            for stage, process in reversed(list(self.children.items())):
                if stage not in self.children:
                    continue
                if process.poll() is not None:
                    if stage == "kiosk" and process.returncode == 0:
                        kiosk_log = self.logs / "kiosk.log"
                        crashed_child = False
                        try:
                            if kiosk_log.is_file():
                                crashed_child = "process has died" in kiosk_log.read_text(encoding="utf-8", errors="ignore")
                        except OSError:
                            crashed_child = False
                        if not crashed_child:
                            report("INFO", "kiosk exited cleanly (0); marking DISABLED.")
                            self.stop(stage)
                            self.set_state(stage, STATE_DISABLED, "exited cleanly")
                            continue
                        report("FAIL", "kiosk launch exited (0) after child process died.")
                        self._schedule_recovery(stage, "kiosk child process crashed")
                        continue
                    report("FAIL", f"{stage} exited ({process.returncode}).")
                    self._schedule_recovery(stage, f"process exited ({process.returncode})")
                    continue
                required = self.dependencies.get(stage, set())
                missing = required - self._check_live(required)
                if missing:
                    owner = self._fault_owner(stage, missing)
                    report("FAIL", f"{stage}: stale topics {sorted(missing)}; handling owner {owner}.")
                    self._schedule_recovery(owner, f"stale topics: {', '.join(sorted(missing))}")
                    continue
                healthy_at = self.healthy_since.get(stage)
                entry = self.module_status.get(stage)
                if (healthy_at is not None and entry and entry["retries"] > 0
                        and entry["state"] == STATE_HEALTHY
                        and now - healthy_at >= self.retry_reset_after):
                    self.set_state(stage, STATE_HEALTHY, "stable", retries=0)

            for stage, due in list(self.recovery_queue.items()):
                if self.should_stop():
                    break
                if stage in self.manually_stopped:
                    self.recovery_queue.pop(stage, None)
                    continue
                if now >= due:
                    self.recovery_queue.pop(stage, None)
                    self._attempt_recovery(stage)

    def shutdown(self):
        stages = list(reversed(self.children))
        if "kiosk" in stages:
            stages.remove("kiosk")
            stages.insert(0, "kiosk")
        for stage in stages:
            try:
                self.stop(stage)
            except (OSError, subprocess.SubprocessError) as exc:
                report("FAIL", f"Shutdown {stage}: {exc}")


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--headless", action="store_true", help="Run the stack without the touchscreen kiosk.")
    parser.add_argument("--enable-imu", action="store_true", help="Start BNO055 and require live /imu/data.")
    parser.add_argument("--check", action="store_true", help="Probe identities and exit without launching nodes.")
    parser.add_argument("--timeout", type=float, default=18, help="Readiness timeout in seconds per launch.")
    parser.add_argument("--max-retries", type=int, default=3, help="Max auto-recovery retries per failed module.")
    parser.add_argument("--recovery-cooldown", type=float, default=2.0, help="Seconds to wait before restarting a failed module.")
    parser.add_argument("--esp-port", help="Optional stable ESP or Hoverboard serial alias or by-id/by-path link.")
    parser.add_argument("--lidar-port", help="Stable LiDAR serial alias or by-id/by-path link.")
    parser.add_argument("--default-map", help="Optional default map YAML path for NAVIGATION mode.")
    for role, serial in zip(CAMERA_ROLES, DEFAULT_SERIALS):
        parser.add_argument(f"--{role}-serial", default=serial)
    args = parser.parse_args()
    args.serials = tuple(getattr(args, f"{role}_serial").strip() for role in CAMERA_ROLES)
    if not all(args.serials) or len(set(args.serials)) != len(CAMERA_ROLES):
        parser.error("Astra serials must be nonempty and unique.")
    if not 0 < args.timeout < float("inf"):
        parser.error("--timeout must be a finite positive number.")
    if args.max_retries < 0:
        parser.error("--max-retries must be non-negative.")
    if not 0 <= args.recovery_cooldown < float("inf"):
        parser.error("--recovery-cooldown must be a finite non-negative number.")
    return args


def main():
    args = parse_args()
    import rclpy
    from rclpy.signals import SignalHandlerOptions

    workspace = Path(__file__).resolve().parent.parent
    runtime = Path(tempfile.gettempdir()) / f"souta-startup-{os.getuid()}"
    runtime.mkdir(mode=0o700, exist_ok=True)
    if runtime.is_symlink() or runtime.stat().st_uid != os.getuid() or runtime.stat().st_mode & 0o077:
        report("FAIL", f"Startup runtime directory is not private: {runtime}")
        return 1
    with (runtime / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            report("FAIL", "Another Souta startup session owns the hardware lock.")
            return 1
        rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
        node = rclpy.create_node("souta_startup_readiness")
        startup = None
        try:
            readiness = Readiness(node)
            existing = readiness.conflicts()
            if existing:
                report("FAIL", f"Stop the existing ROS stack before startup: {', '.join(existing)}")
                return 1
            logs = Path(tempfile.mkdtemp(prefix="session-", dir=runtime))
            startup = Startup(workspace, logs, readiness, args)
            startup.register_supervisor_services(node)
            for sig in (signal.SIGINT, signal.SIGTERM):
                signal.signal(sig, startup.requested_stop)
            esp, lidar, cameras = preflight(args)
            if args.check:
                report("LOCKED", "Navigation not ready: no base controller was started.")
                return 0 if lidar and len(cameras.get("present", {})) == 3 and cameras.get("rgb") else 2
            report("INFO", f"Motor-locked session; logs: {logs}")
            startup.bring_up(esp, lidar, cameras)
            if not startup.children and not startup.should_stop():
                return 1
            startup.supervise()
            return 0 if startup.should_stop() else 1
        except (OSError, subprocess.SubprocessError) as exc:
            report("FAIL", str(exc))
            return 1
        finally:
            if startup:
                startup.shutdown()
            node.destroy_node()
            rclpy.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
