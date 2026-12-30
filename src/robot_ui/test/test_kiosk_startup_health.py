"""Unit tests for M4 health.json integration in Kiosk System Status."""
from __future__ import annotations

import json
import os
from pathlib import Path
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5 import sip
from PyQt5.QtCore import QCoreApplication, QEvent, Qt, QTimer
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QDialog, QPlainTextEdit, QScrollArea
import pytest

from robot_ui.kiosk.pages.system_status import ros2_system
from robot_ui.kiosk.pages.system_status.contracts import HealthStatus
from robot_ui.kiosk.pages.system_status.ros2_system import ROS2SystemDetailScreen
from robot_ui.kiosk.pages.system_status.startup_health import (
    default_hint_for_device,
    find_latest_health_file,
    load_startup_health,
    map_m4_state_to_health_status,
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
    monkeypatch.setattr(ros2_system, "load_startup_health", lambda: peripheral_snapshot)
    screen = ROS2SystemDetailScreen()
    screen.resize(1024, 600)
    screen.show()
    screen._health_refresh_timer.stop()
    try:
        _wait_until(lambda: bool(screen._device_rows))
        assert screen.lbl_health_empty.isVisible()
        assert screen.lbl_peripheral_warnings.isVisible()
        assert "Nhiều thiết bị USB mất đồng thời" in screen.lbl_peripheral_warnings.text()
        assert "Kernel USB log" in screen.lbl_peripheral_warnings.text()
        row = screen._device_rows["lidar"]
        assert row["identity"].text() == "RPLiDAR  ·  USB/Serial  ·  /dev/rplidar"
        assert {pill.text().split(" · ")[1] for pill in row["pills"].values()} == {
            "CONNECTED", "ERROR", "FAILED", "DEGRADED", "RECOVERING",
        }
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(1798608195))
        for value in ("12.50 Hz", stamp, "Mất kết nối: 3", "Thử lại: 2"):
            assert value in row["metrics"].text()
        assert "Tần số: —" in screen._device_rows["imu"]["metrics"].text()
        assert row["error"].textFormat() == Qt.PlainText
        assert "<b>USB timeout</b>" in row["error"].text()
        assert row["error"].text().endswith("…")
        assert "Lỗi cuối dòng" not in row["error"].text()
        assert row["detail_button"].height() >= 44
        scroll = screen.findChild(QScrollArea)
        assert scroll.widget().width() <= scroll.viewport().width()
        assert screen.size().width() == 1024

        row["detail_button"].click()
        dialog = screen.findChild(QDialog)
        assert dialog.isVisible()
        detail_text = dialog.findChild(QPlainTextEdit).toPlainText()
        assert peripheral_snapshot["devices"]["lidar"]["last_error"] in detail_text
        assert "Định danh mong đợi: alias=/dev/rplidar" in detail_text
        assert "Chờ driver tự khôi phục rồi bấm Quét lại." in detail_text
        dialog.accept()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        assert sip.isdeleted(dialog)

        screen.update_startup_health(peripheral_snapshot)
        assert screen._device_rows["lidar"]["frame"] is row["frame"]
        screen.update_startup_health({"modules": {}})
        assert not screen._device_rows
        assert not screen.lbl_peripheral_warnings.isVisible()
        assert screen.lbl_peripheral_empty.isVisible()
        assert screen._device_rows_layout.count() == 0
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        assert sip.isdeleted(row["frame"])
    finally:
        screen.close()


def test_rescan_uses_worker_and_discards_results_while_hidden(qapp, monkeypatch, peripheral_snapshot) -> None:
    monkeypatch.setattr(ros2_system, "load_startup_health", lambda: {"modules": {}})
    screen = ROS2SystemDetailScreen()
    screen.show()
    screen._health_refresh_timer.stop()
    read_started = threading.Event()
    allow_read = threading.Event()
    reading_threads = []
    rendering_threads = []
    render = screen.update_startup_health

    def slow_load():
        reading_threads.append(threading.get_ident())
        read_started.set()
        allow_read.wait(timeout=5)
        return peripheral_snapshot

    def record_render(snapshot):
        rendering_threads.append(threading.get_ident())
        render(snapshot)

    try:
        _wait_until(lambda: screen.btn_health_rescan.isEnabled())
        monkeypatch.setattr(ros2_system, "load_startup_health", slow_load)
        monkeypatch.setattr(screen, "update_startup_health", record_render)
        screen.btn_health_rescan.click()
        _wait_until(read_started.is_set)
        assert len(reading_threads) == 1
        assert reading_threads[0] != threading.get_ident()
        assert not screen.btn_health_rescan.isEnabled()
        serviced_events = []
        QTimer.singleShot(0, lambda: serviced_events.append(True))
        _wait_until(lambda: bool(serviced_events))
        assert not screen._device_rows
        screen.refresh_startup_health()

        allow_read.set()
        _wait_until(lambda: "lidar" in screen._device_rows)
        assert len(reading_threads) == 1
        assert rendering_threads == [threading.get_ident()]
        assert screen.btn_health_rescan.isEnabled()

        read_started.clear()
        allow_read.clear()
        screen.btn_health_rescan.click()
        _wait_until(read_started.is_set)
        screen.hide()
        allow_read.set()
        _wait_until(lambda: not screen._health_scan_in_progress)
        assert rendering_threads == [threading.get_ident()]
        assert not screen._health_refresh_timer.isActive()

        screen.show()
        screen._health_refresh_timer.stop()
        _wait_until(lambda: screen.btn_health_rescan.isEnabled())
        assert len(reading_threads) == 3
        assert rendering_threads == [threading.get_ident()] * 2
    finally:
        allow_read.set()
        screen.close()
