"""M5.1 Unified Robot Supervisor & Operation Mode unit tests (headless/mocked)."""

import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from robot_startup import (
    DEPTH,
    CAMERA_INFO,
    IMU,
    LOC_MAP_LOADED,
    LOC_MAP_NOT_CONFIGURED,
    MAP,
    MODE_MAINTENANCE,
    MODE_NAVIGATION,
    MODE_SLAM_MAPPING,
    NAV_BLOCKED_BY_SLAM,
    NAV_MAP_NOT_CONFIGURED,
    NAV_MOTION_LOCKED,
    NAV_SENSORS_MISSING,
    OBSTACLE,
    POSE,
    RGB,
    STATE_DISABLED,
    STATE_FAILED,
    STATE_HEALTHY,
    STATE_MISSING,
    TRACKING,
    TRANSITION_FAILED,
    TRANSITION_IDLE,
    Startup,
    load_configured_default_map,
    save_configured_default_map,
    validate_map_yaml,
)


class MockedSupervisor(Startup):
    def __init__(self, workspace, available=None, **extra_args):
        defaults = dict(
            headless=True,
            enable_imu=False,
            serials=("front", "rear", "ai"),
            timeout=1.0,
            max_retries=2,
            recovery_cooldown=0.0,
            default_map=None,
            map_config_path=workspace / "supervisor_map.json",
        )
        defaults.update(extra_args)
        readiness = Mock()
        self.available = set(available or ())
        readiness.live.side_effect = lambda topics: set(topics) & self.available
        readiness.rates.return_value = {}
        super().__init__(workspace, workspace, readiness, SimpleNamespace(**defaults))
        self.launch_calls = []

    def launch_ready(self, stage, package, filename, topics, **kwargs):
        self.launch_calls.append((stage, package, filename, list(topics), kwargs))
        ready = set(topics) & self.available
        if ready:
            proc = Mock()
            proc.poll.return_value = None
            self.children[stage] = proc
        return ready

    def stop(self, stage):
        self.children.pop(stage, None)


def create_valid_map(directory: Path, name: str = "office"):
    img = directory / f"{name}.pgm"
    img.write_bytes(b"P5\n2 2\n255\n\x00\xff\x00\xff")
    yaml_file = directory / f"{name}.yaml"
    yaml_file.write_text(f"image: {name}.pgm\nresolution: 0.05\norigin: [0.0, 0.0, 0.0]\n", encoding="utf-8")
    return yaml_file, img


class SupervisorModeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name)
        (self.workspace / "my_map").mkdir()
        (self.workspace / "my_map/cam_truoc.yaml").touch()
        (self.workspace / "my_map/cam_sau.yaml").touch()
        (self.workspace / "yolo11n.engine").touch()
        pose = self.workspace / "src/HandWaveDetection_Pose/models/rtmpose-s.onnx"
        pose.parent.mkdir(parents=True)
        pose.touch()
        self.cameras = {"present": {role: {} for role in DEPTH}, "rgb": "/dev/video7"}
        self.full_topics = {
            *DEPTH.values(), *CAMERA_INFO.values(), *OBSTACLE.values(), RGB,
            TRACKING, POSE, "/scan", "/odom", "/robot_status", MAP,
        }

    def bring_up(self, sup, esp=None, lidar=None, cameras=None):
        with redirect_stdout(io.StringIO()):
            sup.bring_up(esp, lidar, cameras if cameras is not None else {})

    def test_01_default_mode_is_navigation_motor_locked(self):
        yaml_file, _ = create_valid_map(self.workspace / "my_map")
        sup = MockedSupervisor(self.workspace, self.full_topics, default_map=str(yaml_file))
        self.bring_up(sup, {"path": "/dev/hoverboard"}, {"path": "/dev/rplidar"}, self.cameras)
        status = sup.supervisor_status_payload()
        self.assertEqual(status["desired_mode"], MODE_NAVIGATION)
        self.assertEqual(status["actual_mode"], MODE_NAVIGATION)
        self.assertTrue(status["motor_locked"])
        self.assertEqual(status["localization_status"], LOC_MAP_LOADED)
        self.assertEqual(status["navigation_readiness"], NAV_MOTION_LOCKED)
        self.assertEqual(status["layers"]["layer1"]["actual_state"], "PARTIAL")
        self.assertEqual(status["layers"]["layer1"]["blocked_reason"], "motion_locked")
        self.assertEqual(status["layers"]["layer4"]["actual_state"], "RUNNING")
        self.assertEqual(status["layers"]["layer5"]["actual_state"], "PARTIAL")

    def test_02_missing_default_map_does_not_crash_or_start_slam(self):
        sup = MockedSupervisor(self.workspace, self.full_topics)
        self.bring_up(sup, None, {"path": "/dev/rplidar"}, self.cameras)
        status = sup.supervisor_status_payload()
        self.assertEqual(status["active_map"], "")
        self.assertEqual(status["localization_status"], LOC_MAP_NOT_CONFIGURED)
        self.assertEqual(status["navigation_readiness"], NAV_MAP_NOT_CONFIGURED)
        self.assertNotIn("slam", sup.children)

    def test_03_invalid_map_yaml_or_missing_image_rejected(self):
        bad_yaml = self.workspace / "my_map/broken.yaml"
        bad_yaml.write_text("image: does_not_exist.pgm\nresolution: 0.05\n", encoding="utf-8")
        ok, resolved, err = validate_map_yaml(bad_yaml)
        self.assertFalse(ok)
        self.assertEqual(resolved, "")
        self.assertIn("missing or empty", err)

        no_img_yaml = self.workspace / "my_map/no_img.yaml"
        no_img_yaml.write_text("resolution: 0.05\n", encoding="utf-8")
        ok2, _, err2 = validate_map_yaml(no_img_yaml)
        self.assertFalse(ok2)
        self.assertIn("image", err2)

    def test_04_start_running_layer_is_idempotent(self):
        sup = MockedSupervisor(self.workspace, self.full_topics)
        self.bring_up(sup, None, {"path": "/dev/rplidar"}, self.cameras)
        before_calls = len(sup.launch_calls)
        res = sup.layer_action("layer4", "start")
        self.assertTrue(res["ok"])
        self.assertEqual(res["code"], "ALREADY_RUNNING")
        self.assertEqual(len(sup.launch_calls), before_calls)

    def test_05_stop_stopped_layer_is_idempotent(self):
        sup = MockedSupervisor(self.workspace, self.full_topics)
        self.bring_up(sup, None, {"path": "/dev/rplidar"}, self.cameras)
        res = sup.layer_action("layer3", "stop")
        self.assertTrue(res["ok"])
        self.assertEqual(res["code"], "ALREADY_STOPPED")

    def test_06_rapid_mode_requests_reject_when_busy(self):
        sup = MockedSupervisor(self.workspace, self.full_topics)
        sup.transition_state = "TRANSITIONING"
        res = sup.set_operation_mode(MODE_SLAM_MAPPING)
        self.assertFalse(res["ok"])
        self.assertEqual(res["code"], "BUSY")

    def test_07_and_08_navigation_slam_round_trip(self):
        yaml_file, _ = create_valid_map(self.workspace / "my_map")
        sup = MockedSupervisor(self.workspace, self.full_topics, default_map=str(yaml_file))
        self.bring_up(sup, None, {"path": "/dev/rplidar"}, self.cameras)

        with redirect_stdout(io.StringIO()):
            res_slam = sup.set_operation_mode(MODE_SLAM_MAPPING)
        self.assertTrue(res_slam["ok"])
        self.assertEqual(sup.actual_mode, MODE_SLAM_MAPPING)
        self.assertIn("slam", sup.children)
        st = sup.supervisor_status_payload()
        self.assertEqual(st["layers"]["layer2"]["actual_state"], "BLOCKED_BY_SLAM")
        self.assertEqual(st["layers"]["layer3"]["actual_state"], "RUNNING")
        self.assertEqual(st["navigation_readiness"], NAV_BLOCKED_BY_SLAM)

        blocked_l2 = sup.layer_action("layer2", "start")
        self.assertFalse(blocked_l2["ok"])
        self.assertEqual(blocked_l2["code"], "BLOCKED_BY_SLAM")

        with redirect_stdout(io.StringIO()):
            res_nav = sup.set_operation_mode(MODE_NAVIGATION)
        self.assertTrue(res_nav["ok"])
        self.assertEqual(sup.actual_mode, MODE_NAVIGATION)
        self.assertNotIn("slam", sup.children)
        self.assertIn("slam", sup.manually_stopped)
        self.assertEqual(sup.transition_state, TRANSITION_IDLE)

    def test_09_failed_slam_transition_falls_back_safely_to_maintenance(self):
        sup = MockedSupervisor(self.workspace, self.full_topics - {MAP})
        self.bring_up(sup, None, {"path": "/dev/rplidar"}, self.cameras)
        with redirect_stdout(io.StringIO()):
            res = sup.set_operation_mode(MODE_SLAM_MAPPING)
        self.assertFalse(res["ok"])
        self.assertEqual(sup.actual_mode, MODE_MAINTENANCE)
        self.assertEqual(sup.transition_state, TRANSITION_FAILED)
        self.assertNotIn("slam", sup.children)
        self.assertTrue(sup.motor_locked)

    def test_10_slam_without_lidar_rejected_cleanly(self):
        sup = MockedSupervisor(self.workspace, self.full_topics)
        self.bring_up(sup, None, None, self.cameras)
        with redirect_stdout(io.StringIO()):
            res = sup.set_operation_mode(MODE_SLAM_MAPPING)
        self.assertFalse(res["ok"])
        self.assertEqual(res["code"], "SENSORS_MISSING")
        self.assertEqual(sup.actual_mode, MODE_MAINTENANCE)
        self.assertEqual(sup.supervisor_status_payload()["navigation_readiness"], NAV_SENSORS_MISSING)

    def test_11_auto_recovery_does_not_restart_manually_stopped_module(self):
        sup = MockedSupervisor(self.workspace, self.full_topics)
        self.bring_up(sup, None, {"path": "/dev/rplidar"}, self.cameras)
        sup.layer_action("layer4", "stop")
        self.assertIn("yolo", sup.manually_stopped)
        sup._schedule_recovery("yolo", "simulated crash")
        self.assertNotIn("yolo", sup.recovery_queue)

    def test_12_layer5_stop_preserves_kiosk_and_system_core(self):
        sup = MockedSupervisor(self.workspace, self.full_topics)
        self.bring_up(sup, None, {"path": "/dev/rplidar"}, self.cameras)
        kiosk_mock = Mock()
        kiosk_mock.poll.return_value = None
        sup.children["kiosk"] = kiosk_mock
        sup.set_state("kiosk", STATE_HEALTHY, "running", retries=0)
        res = sup.layer_action("layer5", "stop")
        self.assertTrue(res["ok"])
        self.assertEqual(res["code"], "CORE_PROTECTED")
        self.assertIn("backend", sup.children)
        self.assertIn("kiosk", sup.children)

    def test_17_degraded_live_stage_not_duplicated_on_start(self):
        sup = MockedSupervisor(self.workspace, self.full_topics)
        self.bring_up(sup, None, {"path": "/dev/rplidar"}, self.cameras)
        orig_proc = sup.children["cameras"]
        sup.set_state("cameras", "DEGRADED", "partial streams", retries=0)
        before_calls = len(sup.launch_calls)
        res = sup.layer_action("layer4", "start")
        self.assertTrue(res["ok"])
        self.assertIs(sup.children["cameras"], orig_proc)
        self.assertEqual(len(sup.launch_calls), before_calls)

    def test_18_layer3_stop_cancels_queued_recovery(self):
        sup = MockedSupervisor(self.workspace, self.full_topics)
        self.bring_up(sup, None, {"path": "/dev/rplidar"}, self.cameras)
        sup.recovery_queue["slam"] = 999999.0
        sup.set_state("slam", "RECOVERING", "cooldown", retries=1)
        res = sup.layer_action("layer3", "stop")
        self.assertTrue(res["ok"])
        self.assertEqual(res["code"], "STOPPED")
        self.assertNotIn("slam", sup.recovery_queue)
        self.assertIn("slam", sup.manually_stopped)

    def test_19_layer3_restart_actually_relaunches_slam(self):
        sup = MockedSupervisor(self.workspace, self.full_topics)
        self.bring_up(sup, None, {"path": "/dev/rplidar"}, self.cameras)
        with redirect_stdout(io.StringIO()):
            sup.set_operation_mode(MODE_SLAM_MAPPING)
            old_proc = sup.children["slam"]
            res = sup.layer_action("layer3", "restart")
        self.assertTrue(res["ok"])
        self.assertEqual(sup.actual_mode, MODE_SLAM_MAPPING)
        self.assertIn("slam", sup.children)
        self.assertIsNot(sup.children["slam"], old_proc)

    def test_20_restore_dependents_skips_manually_stopped(self):
        sup = MockedSupervisor(self.workspace, self.full_topics)
        self.bring_up(sup, None, {"path": "/dev/rplidar"}, self.cameras)
        sup.children.pop("pose", None)
        sup.suspended_dependents["yolo"] = ["pose"]
        sup.manually_stopped.add("pose")
        before_calls = len(sup.launch_calls)
        sup._restore_dependents("yolo")
        self.assertNotIn("pose", sup.children)
        self.assertEqual(len(sup.launch_calls), before_calls)

    def test_13_missing_lidar_marks_missing_not_failed(self):
        sup = MockedSupervisor(self.workspace, self.full_topics)
        self.bring_up(sup, None, None, self.cameras)
        self.assertEqual(sup.module_status["lidar"]["state"], STATE_MISSING)
        self.assertEqual(sup.supervisor_status_payload()["layers"]["layer1"]["actual_state"], STATE_MISSING)

    def test_14_health_json_includes_m4_and_m5_fields(self):
        yaml_file, _ = create_valid_map(self.workspace / "my_map")
        sup = MockedSupervisor(self.workspace, self.full_topics, default_map=str(yaml_file))
        self.bring_up(sup, None, {"path": "/dev/rplidar"}, self.cameras)
        raw = json.loads(sup.health_file.read_text(encoding="utf-8"))
        for key in (
            "updated_at", "modules", "desired_mode", "actual_mode",
            "transition_state", "motor_locked", "active_map",
            "localization_status", "navigation_readiness", "layers", "last_error",
        ):
            self.assertIn(key, raw)
        self.assertTrue(raw["motor_locked"])
        self.assertEqual(raw["active_map"], str(yaml_file.resolve()))

    def test_15_default_map_persistence(self):
        yaml_file, _ = create_valid_map(self.workspace / "my_map", "lab_saved")
        cfg = self.workspace / "cfg/supervisor_map.json"
        ok, resolved, err = save_configured_default_map(yaml_file, config_path=cfg)
        self.assertTrue(ok, err)
        self.assertEqual(load_configured_default_map(config_path=cfg), resolved)

    def test_16_layer2_start_respects_motor_lock(self):
        yaml_file, _ = create_valid_map(self.workspace / "my_map")
        sup = MockedSupervisor(self.workspace, self.full_topics, default_map=str(yaml_file))
        self.bring_up(sup, None, {"path": "/dev/rplidar"}, self.cameras)
        res = sup.layer_action("layer2", "start")
        self.assertFalse(res["ok"])
        self.assertEqual(res["code"], "MOTION_LOCKED")


if __name__ == "__main__":
    unittest.main()
