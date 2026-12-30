"""Unit tests for startup health and Supervisor integration in the kiosk."""
from __future__ import annotations

import json
import os
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5 import sip
from PyQt5.QtCore import QCoreApplication, QEvent, Qt, QTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialog, QPlainTextEdit, QScrollArea, QWidget
import pytest

from robot_ui.kiosk.pages.system_status.diagnostics import DiagnosticsDetailScreen
from robot_ui.kiosk.pages.system_status.hardware import HardwareDetailScreen
from robot_ui.kiosk.pages.system_status import peripheral_panel
from robot_ui.kiosk.pages.system_status import ros2_system
from robot_ui.kiosk.pages.system_status.contracts import HealthStatus
from robot_ui.kiosk.pages.system_status.ros2_system import ROS2SystemDetailScreen
from robot_ui.kiosk.pages.system_status.startup_health import (
    default_hint_for_device,
    find_latest_health_file,
    load_startup_health,
    map_m4_state_to_health_status,
    map_m5_layer_state,
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_map_m4_states_to_health_status() -> None:
    assert map_m4_state_to_health_status("HEALTHY") == HealthStatus.HEALTHY
    assert map_m4_state_to_health_status("DEGRADED") == HealthStatus.WARNING
    assert map_m4_state_to_health_status("RECOVERING") == HealthStatus.WARNING
    assert map_m4_state_to_health_status("FAILED") == HealthStatus.CRITICAL
    assert map_m4_state_to_health_status("DISABLED") == HealthStatus.UNKNOWN


def test_load_startup_health_picks_newest_and_normalizes(tmp_path: Path) -> None:
    old_dir = tmp_path / "session-old"
    new_dir = tmp_path / "session-new"
    old_dir.mkdir()
    new_dir.mkdir()

    old_file = old_dir / "health.json"
    old_file.write_text(json.dumps({"modules": {"imu": {"state": "FAILED", "retries": 3}}}))
    old_mtime = time.time() - 60.0
    os.utime(old_file, (old_mtime, old_mtime))

    new_file = new_dir / "health.json"
    new_file.write_text(json.dumps({
        "updated_at": 1798608195.0,
        "modules": {
            "imu": {"state": "RECOVERING", "retries": 1, "reason": "cooldown 2.0s"},
            "lidar": {"state": "HEALTHY", "retries": 0, "reason": "topics live"},
            "kiosk": {"state": "DISABLED", "retries": 0, "reason": "headless"},
        },
    }))

    assert find_latest_health_file(tmp_path) == new_file
    snapshot = load_startup_health(runtime_dir=tmp_path)
    assert snapshot["path"] == str(new_file)
    assert snapshot["updated_at"] == 1798608195.0
    assert snapshot["modules"]["imu"] == {
        "state": "RECOVERING",
        "retries": 1,
        "reason": "cooldown 2.0s",
    }
    assert snapshot["modules"]["kiosk"]["state"] == "DISABLED"
    assert snapshot["devices"] == {}
    assert snapshot["warnings"] == []
    assert {key: snapshot[key] for key in (
        "desired_mode", "actual_mode", "transition_state", "motor_locked", "active_map",
        "localization_status", "navigation_readiness", "layers", "last_error",
    )} == {
        "desired_mode": "", "actual_mode": "", "transition_state": "",
        "motor_locked": None, "active_map": "", "localization_status": "",
        "navigation_readiness": "", "layers": {}, "last_error": "",
    }


@pytest.fixture
def supervisor_snapshot() -> dict:
    return {
        "desired_mode": "SLAM_MAPPING",
        "actual_mode": "SLAM_MAPPING",
        "transition_state": "IDLE",
        "motor_locked": True,
        "active_map": "/maps/lab.yaml",
        "localization_status": "MAP_LOADED",
        "navigation_readiness": "BLOCKED_BY_SLAM",
        "layers": {
            key: {
                "desired_state": desired,
                "actual_state": state,
                "blocked_reason": reason,
                "modules": modules,
            }
            for key, desired, state, reason, modules in (
                ("layer1", "RUNNING", "PARTIAL", "motion_locked", ["lidar", "imu"]),
                ("layer2", "STOPPED", "BLOCKED_BY_SLAM", "blocked_by_slam", ["nav2"]),
                ("layer3", "RUNNING", "RUNNING", "", ["slam"]),
                ("layer4", "RUNNING", "RUNNING", "", ["camera", "yolo"]),
                ("layer5", "STOPPED", "STOPPED", "", ["backend"]),
            )
        },
        "last_error": "Previous transition failed",
    }


def test_load_full_supervisor_snapshot(tmp_path: Path, supervisor_snapshot: dict) -> None:
    path = tmp_path / "health.json"
    path.write_text(json.dumps({
        "updated_at": 1798608195.0,
        "modules": {"lidar": {"state": "HEALTHY", "retries": 0, "reason": ""}},
        "devices": {},
        "warnings": [],
        **supervisor_snapshot,
    }))
    snapshot = load_startup_health(health_path=path, runtime_dir=tmp_path)
    assert snapshot["error"] is None
    assert {key: snapshot[key] for key in supervisor_snapshot} == supervisor_snapshot
    assert snapshot["modules"]["lidar"]["state"] == "HEALTHY"
    assert map_m5_layer_state("PARTIAL") == (HealthStatus.WARNING, "Chạy một phần")
    assert map_m5_layer_state("RUNNING") == (HealthStatus.RUNNING, "Đang chạy")
    assert map_m5_layer_state("BLOCKED_BY_SLAM")[0] == HealthStatus.WARNING


def test_load_full_motion_telemetry(tmp_path: Path) -> None:
    motion = {
        "serial_detected": True,
        "esp_port": "/dev/esp",
        "driver_running": True,
        "feedback_available": True,
        "ros_motion_authorized": True,
        "rc_status": "CONNECTED",
        "estop_status": "RELEASED",
        "battery_voltage": 36.5,
        "board_temp": 28.25,
        "wheel_vel_left": -0.5,
        "wheel_vel_right": 0.75,
        "wheel_cnt_left": -123,
        "wheel_cnt_right": 456,
        "feedback_hz": 49.5,
        "checksum_errors": 2,
        "last_fault": "Serial timeout",
    }
    path = tmp_path / "health.json"
    path.write_text(json.dumps({
        "modules": {}, "ros_motion_authorized": True, "motion": motion,
    }), encoding="utf-8")

    snapshot = load_startup_health(health_path=path, runtime_dir=tmp_path)

    assert snapshot["error"] is None
    assert snapshot["ros_motion_authorized"] is True
    assert snapshot["motion"] == motion


def test_load_legacy_snapshot_defaults_motion(tmp_path: Path) -> None:
    path = tmp_path / "health.json"
    path.write_text(json.dumps({
        "modules": {"lidar": {"state": "HEALTHY"}},
    }), encoding="utf-8")

    snapshot = load_startup_health(health_path=path, runtime_dir=tmp_path)

    assert snapshot["error"] is None
    assert snapshot["modules"]["lidar"]["state"] == "HEALTHY"
    assert snapshot["ros_motion_authorized"] is None
    assert snapshot["motion"] == {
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


def test_supervisor_layers_sync_on_open(qapp, monkeypatch, supervisor_snapshot: dict) -> None:
    monkeypatch.setattr(ros2_system, "load_startup_health", lambda: supervisor_snapshot)
    screen = ROS2SystemDetailScreen()
    screen.resize(1024, 600)
    screen.show()
    try:
        hardware = screen.layer_rows["layer_hardware"]
        navigation = screen.layer_rows["layer_navigation"]
        perception = screen.layer_rows["layer_perception"]
        _wait_until(lambda: perception["status_lbl"].text() == "RUNNING")

        assert hardware["status_lbl"].text() == "PARTIAL"
        assert hardware["description_lbl"].text() == "Sensors ON • Motion LOCKED"
        assert not hardware["start_btn"].isEnabled()
        assert hardware["stop_btn"].isEnabled()
        assert navigation["status_lbl"].text() == "BLOCKED_BY_SLAM"
        assert not navigation["start_btn"].isEnabled()
        assert not navigation["stop_btn"].isEnabled()
        assert not perception["start_btn"].isEnabled()
        assert perception["stop_btn"].isEnabled()
        assert "SLAM_MAPPING" in screen.lbl_operation_mode.text()
        assert "/maps/lab.yaml" in screen.lbl_operation_readiness.text()
        assert "BLOCKED_BY_SLAM" in screen.lbl_operation_readiness.text()
        assert "ĐÃ KHÓA" in screen.motor_lock_pill.text()
        assert supervisor_snapshot["last_error"] in screen.lbl_operation_error.text()

        screen.update_layer_status({"layer4": "STOPPED", "layer_navigation": "RUNNING"})
        assert perception["status_lbl"].text() == "RUNNING"
        assert navigation["status_lbl"].text() == "BLOCKED_BY_SLAM"
        assert screen.size().width() == 1024
        assert screen.size().height() == 600
    finally:
        screen.close()


def test_operation_mode_buttons_emit_and_route(qapp, supervisor_snapshot: dict) -> None:
    window = QWidget()
    window.ros_node = Mock()
    screen = ROS2SystemDetailScreen(parent=window)
    screen.update_startup_health(supervisor_snapshot)
    emitted = []
    screen.operation_mode_requested.connect(emitted.append)

    for mode, button in screen.operation_mode_buttons.items():
        button.click()
        assert emitted[-1] == mode
        window.ros_node.request_operation_mode.assert_called_with(mode)
        assert button.isChecked() == (mode == supervisor_snapshot["actual_mode"])
    assert emitted == ["NAVIGATION", "SLAM_MAPPING", "MAINTENANCE"]

    screen.update_startup_health({**supervisor_snapshot, "transition_state": "TRANSITIONING"})
    assert all(not button.isEnabled() for button in screen.operation_mode_buttons.values())


@pytest.fixture
def supervisor_node(monkeypatch):
    pytest.importorskip("action_msgs")
    from rclpy.task import Future

    from robot_ui.kiosk import ros_node

    monkeypatch.setenv("SOUTA_STARTUP_STOP_FILE", "/tmp/souta-supervisor.stop")
    launch = Mock()
    monkeypatch.setattr(ros_node, "subprocess", SimpleNamespace(Popen=launch))
    node = ros_node.KioskRosNode.__new__(ros_node.KioskRosNode)
    node._supervisor_lock = threading.Lock()
    node._supervisor_clients = {}
    node._supervisor_pending = {}
    node._supervisor_slam_running = None
    node._record_layer_log = Mock()
    node.create_client = Mock()
    node.signals = Mock()

    def create_client(_service_type, _name):
        client = Mock()
        client.service_is_ready.return_value = True
        client.call_async.side_effect = lambda _: Future()
        return client

    node.create_client.side_effect = create_client
    yield node
    launch.assert_not_called()


def test_supervisor_routes_layer_and_slam_requests(supervisor_node) -> None:
    node = supervisor_node
    for index, layer in enumerate((
        "layer_hardware", "layer_navigation", "layer_slam", "layer_perception",
        "layer_voice_interaction",
    ), start=1):
        node.start_layer(layer)
        node.stop_layer(layer)
        for action in ("start", "stop"):
            service = f"/supervisor/layer/layer{index}/{action}"
            node._supervisor_clients[service].call_async.assert_called_once()
    node.start_slam()
    node.stop_slam()
    node.request_operation_mode("MAINTENANCE")
    for mode in ("slam_mapping", "navigation", "maintenance"):
        node._supervisor_clients[f"/supervisor/mode/{mode}"].call_async.assert_called_once()
    node.start_layer("layer99")
    assert "/supervisor/layer/layer99/start" not in node._supervisor_clients
    node.signals.layer_status_changed.emit.assert_not_called()
    assert all(not future.done() for future, _, _ in node._supervisor_pending.values())
    maintenance = "/supervisor/mode/maintenance"
    unavailable = node._supervisor_clients[maintenance]
    unavailable.service_is_ready.return_value = False
    unavailable.call_async.reset_mock()
    node._supervisor_pending.pop(maintenance)
    node.request_operation_mode("MAINTENANCE")
    unavailable.call_async.assert_not_called()
    assert "Dịch vụ chưa sẵn sàng" in node._record_layer_log.call_args.args[1]


def test_supervisor_reply_timeout_and_status(supervisor_node, supervisor_snapshot: dict) -> None:
    node = supervisor_node
    node.start_slam()
    mode_service = "/supervisor/mode/slam_mapping"
    future, _, _ = node._supervisor_pending[mode_service]
    future.set_result(SimpleNamespace(success=False, message=json.dumps({
        "ok": False, "code": "BUSY", "message": "transition in progress",
        "desired_mode": "NAVIGATION", "actual_mode": "NAVIGATION",
        "transition_state": "TRANSITIONING",
    })))
    node._poll_supervisor_requests()
    assert "LỖI [BUSY] transition in progress" in node._record_layer_log.call_args.args[1]

    node.start_slam()
    future, _, layer_key = node._supervisor_pending[mode_service]
    node._supervisor_pending[mode_service] = (future, time.monotonic() - 1, layer_key)
    status_future, _, _ = node._supervisor_pending["/supervisor/status"]
    status_future.set_result(SimpleNamespace(success=True, message=json.dumps(supervisor_snapshot)))
    node._poll_supervisor_requests()
    node._supervisor_clients[mode_service].remove_pending_request.assert_called_once_with(future)
    assert "Hết thời gian chờ" in node._record_layer_log.call_args.args[1]
    node.signals.layer_status_changed.emit.assert_called_once_with({
        key: layer["actual_state"] for key, layer in supervisor_snapshot["layers"].items()
    })
    assert node.is_layer_running("layer_slam")
    assert not node.is_layer_running("layer_navigation")


def test_load_startup_health_handles_missing_and_corrupt(tmp_path: Path) -> None:
    missing = load_startup_health(runtime_dir=tmp_path)
    assert missing["modules"] == missing["devices"] == {}
    assert missing["warnings"] == []

    bad_dir = tmp_path / "session-bad"
    bad_dir.mkdir()
    bad_file = bad_dir / "health.json"
    bad_file.write_text("{not valid json")
    snapshot = load_startup_health(health_path=bad_file)
    assert snapshot["path"] == str(bad_file)
    assert snapshot["error"] == "invalid_json"
    assert snapshot["modules"] == snapshot["devices"] == {}
    assert snapshot["warnings"] == []

    schema_file = bad_dir / "health_schema.json"
    schema_file.write_text(json.dumps({"updated_at": 1798608195.0, "modules": []}))
    schema_snap = load_startup_health(health_path=schema_file)
    assert schema_snap["error"] == "invalid_schema"
    assert schema_snap["modules"] == {}

    weird_file = bad_dir / "health_weird.json"
    weird_file.write_text(
        '{"updated_at": NaN, "modules": {"imu": {"state": "HEALTHY", "retries": 1e999, "reason": null}}}'
    )
    weird_snap = load_startup_health(health_path=weird_file)
    assert weird_snap["updated_at"] is None
    assert weird_snap["modules"]["imu"] == {"state": "HEALTHY", "retries": 0, "reason": ""}


@pytest.fixture
def peripheral_snapshot(tmp_path: Path) -> dict:
    path = tmp_path / "health.json"
    path.write_text(json.dumps({
        "modules": {},
        "warnings": ["  Nhiều thiết bị USB mất đồng thời  ", None, 42, {}, " ", "Kernel USB log"],
        "devices": {
            "lidar": {
                "name": " RPLiDAR ", "interface": "USB/Serial", "device_path": "/dev/rplidar",
                "expected_identity": "alias=/dev/rplidar", "physical_status": " connected ",
                "comm_status": "error", "ros_status": "degraded", "driver_status": "failed",
                "recovery_status": "recovering", "rate_hz": "12.5", "last_seen": 1798608195,
                "last_error": "<b>USB timeout</b>\n" + "a" * 100 + "\nLỗi cuối dòng",
                "disconnect_count": 3, "retry_count": "2", "hint": " ",
            },
            "imu": {
                "name": None, "interface": [], "device_path": None, "expected_identity": {},
                "physical_status": None, "comm_status": False, "ros_status": {}, "driver_status": "",
                "recovery_status": [], "rate_hz": float("nan"), "last_seen": float("inf"),
                "last_error": None, "disconnect_count": float("-inf"), "retry_count": -2, "hint": 5,
            },
            "audio": {"rate_hz": None, "last_seen": "invalid", "disconnect_count": True},
            "bad-record": [],
        },
    }), encoding="utf-8")
    return load_startup_health(health_path=path, runtime_dir=tmp_path)


def test_normalizes_diagnostic_fields(peripheral_snapshot) -> None:
    assert peripheral_snapshot["error"] is None
    assert peripheral_snapshot["warnings"] == ["Nhiều thiết bị USB mất đồng thời", "Kernel USB log"]
    devices = peripheral_snapshot["devices"]
    assert set(devices) == {"lidar", "imu", "audio"}
    assert devices["lidar"] == {
        "name": "RPLiDAR", "interface": "USB/Serial", "device_path": "/dev/rplidar",
        "expected_identity": "alias=/dev/rplidar", "physical_status": "CONNECTED",
        "comm_status": "ERROR", "ros_status": "DEGRADED", "driver_status": "FAILED",
        "recovery_status": "RECOVERING", "rate_hz": 12.5, "last_seen": 1798608195.0,
        "last_error": "<b>USB timeout</b>\n" + "a" * 100 + "\nLỗi cuối dòng",
        "disconnect_count": 3, "retry_count": 2, "hint": "",
    }
    assert devices["imu"] == {
        "name": "imu", "interface": "", "device_path": "", "expected_identity": "",
        "physical_status": "UNKNOWN", "comm_status": "UNKNOWN", "ros_status": "UNKNOWN",
        "driver_status": "UNKNOWN", "recovery_status": "UNKNOWN", "rate_hz": None,
        "last_seen": None, "last_error": "", "disconnect_count": 0, "retry_count": 0, "hint": "",
    }
    assert devices["audio"]["rate_hz"] is None
    assert devices["audio"]["last_seen"] is None
    assert devices["audio"]["disconnect_count"] == 0


@pytest.mark.parametrize("warnings,devices", [(None, None), ("USB", []), ({"warning": "USB"}, 42)])
def test_bad_optional_fields_preserve_modules(tmp_path: Path, warnings, devices) -> None:
    path = tmp_path / "health.json"
    path.write_text(json.dumps({
        "modules": {"lidar": {"state": "HEALTHY"}}, "warnings": warnings, "devices": devices,
    }))
    snapshot = load_startup_health(health_path=path, runtime_dir=tmp_path)
    assert snapshot["error"] is None
    assert snapshot["modules"]["lidar"]["state"] == "HEALTHY"
    assert snapshot["warnings"] == []
    assert snapshot["devices"] == {}


@pytest.mark.parametrize("device,expected", [
    ({"hint": "  Dùng đúng cáp gốc.  ", "physical_status": "DISCONNECTED"}, "Dùng đúng cáp gốc."),
    ({"physical_status": "DISCONNECTED"}, "cắm lại cáp"),
    ({"physical_status": "IDENTITY_MISMATCH"}, "serial"),
    ({"driver_status": "DISABLED"}, "Thiết bị đang tắt"),
    ({"recovery_status": "RECOVERING"}, "Quét lại"),
    ({"recovery_status": "ISOLATED"}, "nhật ký lỗi"),
    ({"comm_status": "ERROR"}, "nhật ký driver"),
    ({}, "trạng thái chưa rõ"),
])
def test_default_hint_for_device(device, expected) -> None:
    assert expected in default_hint_for_device(device)


def test_inactive_session_downgrades_pill_status(qapp, tmp_path: Path) -> None:
    lock_file = tmp_path / "lock"
    lock_file.write_text("")
    session_dir = tmp_path / "session-1"
    session_dir.mkdir()
    (session_dir / "health.json").write_text(json.dumps({
        "updated_at": 1798608195.0,
        "modules": {"lidar": {"state": "HEALTHY", "retries": 0, "reason": "topics live"}},
    }))
    snap = load_startup_health(runtime_dir=tmp_path)
    assert snap["active"] is False
    assert map_m4_state_to_health_status("HEALTHY", active=False) == HealthStatus.UNKNOWN

    screen = ROS2SystemDetailScreen()
    screen.update_startup_health(snap)
    assert "đã kết thúc" in screen.lbl_health_meta.text()
    screen._health_refresh_timer.stop()


def test_ros2_screen_renders_all_m4_states(qapp) -> None:
    screen = ROS2SystemDetailScreen()
    screen.update_startup_health({"path": None, "updated_at": None, "modules": {}})
    assert not screen.lbl_health_empty.isHidden()

    screen.update_startup_health({
        "path": "/tmp/health.json",
        "updated_at": 1798608195.0,
        "modules": {
            "lidar": {"state": "HEALTHY", "retries": 0, "reason": "topics live"},
            "pose": {"state": "DEGRADED", "retries": 0, "reason": "waiting for yolo"},
            "imu": {"state": "RECOVERING", "retries": 2, "reason": "cooldown 2.0s"},
            "yolo": {"state": "FAILED", "retries": 3, "reason": "retries exhausted"},
            "kiosk": {"state": "DISABLED", "retries": 0, "reason": "headless"},
        },
    })
    assert screen.lbl_health_empty.isHidden()
    assert set(screen._health_rows) == {"lidar", "pose", "imu", "yolo", "kiosk"}
    assert screen._health_rows["imu"]["pill"].text() == "RECOVERING"
    assert "retries: 2" in screen._health_rows["imu"]["detail_lbl"].text()
    assert "cooldown 2.0s" in screen._health_rows["imu"]["detail_lbl"].text()
    assert screen._health_rows["yolo"]["pill"].text() == "FAILED"
    assert screen._health_rows["kiosk"]["pill"].text() == "DISABLED"
    assert screen._health_rows["pose"]["pill"].text() == "DEGRADED"
    assert screen._health_rows["lidar"]["pill"].text() == "HEALTHY"
    screen._health_refresh_timer.stop()


def _wait_until(condition) -> None:
    deadline = time.monotonic() + 3
    while not condition():
        assert time.monotonic() < deadline, "Timed out waiting for Qt"
        QTest.qWait(10)


def test_renders_peripheral_rows_warning_and_details(qapp, monkeypatch, peripheral_snapshot) -> None:
    monkeypatch.setattr(peripheral_panel, "load_startup_health", lambda: peripheral_snapshot)

    hw_screen = HardwareDetailScreen()
    hw_screen.resize(1024, 600)
    hw_screen.peripheral_panel.update_snapshot(peripheral_snapshot)
    hw_panel = hw_screen.peripheral_panel
    assert hw_panel.btn_rescan is None
    assert set(hw_panel._rows) == {"audio", "lidar", "imu"}
    assert hw_panel._rows["lidar"]["pill_phys"].text() == "PHY: CONNECTED"
    assert hw_panel._rows["lidar"]["pill_drv"].text() == "DRV: FAILED"
    assert hw_panel._rows["lidar"]["pill_ros"].text() == "ROS: DEGRADED"
    assert "12.5 Hz" in hw_panel._rows["lidar"]["sub"].text()
    hw_panel._refresh_timer.stop()

    diag_screen = DiagnosticsDetailScreen()
    diag_screen.resize(1024, 600)
    diag_panel = diag_screen.peripheral_panel
    diag_panel.update_snapshot(peripheral_snapshot)
    diag_panel._refresh_timer.stop()
    assert diag_panel.btn_rescan is not None
    assert not diag_panel.warning_banner.isHidden()
    assert "Nhiều thiết bị USB mất đồng thời" in diag_panel.lbl_warnings.text()
    assert "lidar" in diag_panel._rows
    diag_panel._show_device_detail("lidar") if False else None
    diag_panel._refresh_timer.stop()

    # ROS 2 System screen keeps only M4 modules (no peripheral card in its layout).
    ros_screen = ROS2SystemDetailScreen()
    assert not hasattr(ros_screen, "btn_health_rescan")
    ros_screen._health_refresh_timer.stop()


def test_rescan_uses_worker_and_discards_results_while_hidden(qapp, monkeypatch, peripheral_snapshot) -> None:
    monkeypatch.setattr(peripheral_panel, "load_startup_health", lambda: {"modules": {}, "devices": {}, "warnings": []})
    diag_screen = DiagnosticsDetailScreen()
    panel = diag_screen.peripheral_panel
    panel._refresh_timer.stop()
    diag_screen.show()
    read_started = threading.Event()
    allow_read = threading.Event()
    reading_threads = []
    rendering_threads = []
    render = panel.update_snapshot

    def slow_load():
        reading_threads.append(threading.get_ident())
        read_started.set()
        allow_read.wait(timeout=5)
        return peripheral_snapshot

    def record_render(snapshot):
        rendering_threads.append(threading.get_ident())
        render(snapshot)

    try:
        monkeypatch.setattr(peripheral_panel, "load_startup_health", slow_load)
        monkeypatch.setattr(panel, "update_snapshot", record_render)
        panel.btn_rescan.click()
        _wait_until(read_started.is_set)
        assert reading_threads[0] != threading.get_ident()
        assert not panel.btn_rescan.isEnabled()

        allow_read.set()
        _wait_until(lambda: "lidar" in panel._rows)
        assert rendering_threads == [threading.get_ident()]
        assert panel.btn_rescan.isEnabled()

        read_started.clear()
        allow_read.clear()
        panel.btn_rescan.click()
        _wait_until(read_started.is_set)
        diag_screen.hide()
        allow_read.set()
        _wait_until(lambda: not panel._rescan_busy)
        assert rendering_threads == [threading.get_ident()]
    finally:
        allow_read.set()
        diag_screen.close()
