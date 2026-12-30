"""Unit tests for M4 health.json integration in Kiosk System Status."""
from __future__ import annotations

import json
import os
from pathlib import Path
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication
import pytest

from robot_ui.kiosk.pages.system_status.contracts import HealthStatus
from robot_ui.kiosk.pages.system_status.ros2_system import ROS2SystemDetailScreen
from robot_ui.kiosk.pages.system_status.startup_health import (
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


def test_load_startup_health_handles_missing_and_corrupt(tmp_path: Path) -> None:
    assert load_startup_health(runtime_dir=tmp_path)["modules"] == {}

    bad_dir = tmp_path / "session-bad"
    bad_dir.mkdir()
    bad_file = bad_dir / "health.json"
    bad_file.write_text("{not valid json")
    snapshot = load_startup_health(health_path=bad_file)
    assert snapshot["path"] == str(bad_file)
    assert snapshot["error"] == "invalid_json"
    assert snapshot["modules"] == {}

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
