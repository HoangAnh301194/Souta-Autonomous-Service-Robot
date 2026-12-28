"""Headless startup contracts. No physical device or production launch is opened."""

import io
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hardware_preflight
from robot_startup import CAMERA_INFO, DEPTH, IMU, POSE, RGB, TRACKING, Startup, stop_group


class FakeStartup(Startup):
    def __init__(self, workspace, available):
        super().__init__(workspace, workspace, Mock(), SimpleNamespace(
            headless=True, enable_imu=False,
            serials=("front", "rear", "ai"), timeout=1.0,
        ))
        self.available = set(available)
        self.readiness.live.side_effect = lambda topics: set(topics) & self.available
        self.calls = []

    def launch_ready(self, stage, package, filename, topics, **kwargs):
        self.calls.append((stage, package, filename, topics, kwargs))
        return set(topics) & self.available


class StartupTests(unittest.TestCase):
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

    def bring_up(self, startup, esp, lidar, cameras):
        with redirect_stdout(io.StringIO()) as log:
            startup.bring_up(esp, lidar, cameras)
        return log.getvalue()

    def test_full_perception_without_imu_or_motor(self):
        ready = {*DEPTH.values(), *CAMERA_INFO.values(), RGB, TRACKING, POSE, "/scan", "/odom"}
        startup = FakeStartup(self.workspace, ready)
        text = self.bring_up(startup, None, {"path": "/dev/rplidar"}, self.cameras)
        stages = [call[0] for call in startup.calls]
        self.assertEqual(stages, ["lidar", "cameras", "front-obstacles", "rear-obstacles",
                                  "yolo", "pose", "backend"])
        self.assertEqual(startup.calls[0][-1]["sensor_only"], "true")
        self.assertEqual(startup.calls[0][-1]["enable_imu"], "false")
        self.assertEqual(startup.calls[-1][-1]["enable_mission"], "false")
        self.assertIn("Navigation not ready", text)
        self.assertEqual(startup.dependencies["pose"], {RGB, TRACKING, POSE})

    def test_enabled_imu_is_an_isolated_stage(self):
        ready = {IMU, "/scan", "/odom"}
        startup = FakeStartup(self.workspace, ready)
        startup.args.enable_imu = True
        self.bring_up(startup, None, {"path": "/dev/rplidar"}, {})
        self.assertEqual([call[0] for call in startup.calls], ["lidar", "imu", "backend"])
        self.assertEqual(startup.calls[1][1:3], ("bno055_imu", "bnoneko"))
        self.assertTrue(startup.calls[1][-1]["executable"])
        self.assertEqual(startup.dependencies["imu"], {IMU})

    def test_missing_imu_does_not_stop_other_stages(self):
        startup = FakeStartup(self.workspace, {"/scan", "/odom"})
        startup.args.enable_imu = True
        text = self.bring_up(startup, None, {"path": "/dev/rplidar"}, {})
        self.assertIn("Navigation not ready", text)
        self.assertEqual([call[0] for call in startup.calls], ["lidar", "imu", "backend"])

    def test_absent_and_unready_inputs_are_isolated(self):
        startup = FakeStartup(self.workspace, {DEPTH["front"], CAMERA_INFO["front"], RGB})
        self.bring_up(startup, {"path": "/dev/hoverboard"}, None, self.cameras)
        self.assertEqual([call[0] for call in startup.calls], ["cameras", "front-obstacles", "yolo", "backend"])
        self.assertEqual(startup.calls[1][-1]["enable_rear"], "false")
        self.assertEqual(startup.calls[2][-1]["enable_pose"], "false")

    def test_ambiguous_rgb_preserves_ai_depth_without_yolo(self):
        startup = FakeStartup(self.workspace, {DEPTH["ai"]})
        self.bring_up(startup, None, None, {"present": {"ai": {}}, "rgb": None})
        self.assertEqual([call[0] for call in startup.calls], ["cameras", "backend"])
        self.assertEqual(startup.calls[0][-1]["enable_ai"], "true")
        self.assertEqual(startup.calls[0][-1]["enable_ai_rgb"], "false")
        self.assertEqual(startup.calls[0][-1]["strict_rgb_identity"], "true")

    def test_no_peripherals_preserves_backend(self):
        startup = FakeStartup(self.workspace, set())
        self.bring_up(startup, None, None, {})
        self.assertEqual([call[0] for call in startup.calls], ["backend"])

    def test_missing_data_times_out_and_reaps_only_its_stage(self):
        readiness = Mock()
        readiness.live.return_value = set()
        startup = Startup(self.workspace, self.workspace, readiness,
                          SimpleNamespace(timeout=1.0))
        child = Mock()
        child.poll.return_value = None
        startup.launch = Mock(return_value=child)
        startup.stop = Mock()
        with patch("robot_startup.time.monotonic", side_effect=[10, 10, 12]):
            with redirect_stdout(io.StringIO()) as log:
                result = startup.launch_ready("camera", "mock", "mock", [RGB])
        self.assertEqual(result, set())
        self.assertIn("no live data", log.getvalue())
        startup.stop.assert_called_once_with("camera")

    def test_stale_input_quarantines_dependent_stage(self):
        readiness = Mock()
        readiness.live.return_value = {TRACKING}
        startup = Startup(self.workspace, self.workspace, readiness, SimpleNamespace())
        child = Mock()
        child.poll.return_value = None
        startup.children["yolo"] = child
        startup.dependencies["yolo"] = {RGB, TRACKING}
        with patch("robot_startup.stop_group") as stop, redirect_stdout(io.StringIO()):
            startup.supervise()
        stop.assert_called_once_with(child)

    def test_stale_imu_stops_only_imu_stage(self):
        readiness = Mock()
        readiness.live.side_effect = lambda topics: set() if topics == {IMU} else set(topics)
        startup = Startup(self.workspace, self.workspace, readiness, SimpleNamespace())
        children = {stage: Mock() for stage in ("lidar", "imu", "backend")}
        for process in children.values():
            process.poll.return_value = None
        startup.children = children
        startup.dependencies = {"lidar": {"/scan"}, "imu": {IMU},
                                "backend": {"/robot_status"}}
        def stop_stage(stage):
            startup.children.pop(stage, None)
            startup.stopping = True
        with patch.object(startup, "stop", side_effect=stop_stage) as stop, \
                redirect_stdout(io.StringIO()):
            startup.supervise()
        stop.assert_called_once_with("imu")


    def test_group_shutdown_leaves_unrelated_process_alive(self):
        sleeper = [sys.executable, "-c", "import time; time.sleep(60)"]
        owned = subprocess.Popen(sleeper, start_new_session=True)
        unrelated = subprocess.Popen(sleeper, start_new_session=True)
        try:
            self.assertEqual(stop_group(owned), -signal.SIGINT)
            self.assertIsNone(unrelated.poll())
        finally:
            for child in (owned, unrelated):
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=5)

    def test_ai_stages_disable_ultralytics_network_probe(self):
        startup = Startup(self.workspace, self.workspace, Mock(), SimpleNamespace())
        with patch("robot_startup.subprocess.Popen") as popen:
            startup.launch("yolo", "mock", "mock")
            yolo_env = popen.call_args.kwargs["env"]
            startup.launch("pose", "mock", "mock")
            pose_env = popen.call_args.kwargs["env"]
            startup.launch("backend", "mock", "mock")
            backend_env = popen.call_args.kwargs["env"]
        self.assertEqual(yolo_env["YOLO_OFFLINE"], "true")
        self.assertEqual(pose_env["YOLO_OFFLINE"], "true")
        self.assertNotIn("YOLO_OFFLINE", backend_env)

    def test_executable_stage_uses_ros2_run(self):
        startup = Startup(self.workspace, self.workspace, Mock(), SimpleNamespace())
        with patch("robot_startup.subprocess.Popen") as popen:
            startup.launch_executable("imu", "bno055_imu", "bnoneko")
        self.assertEqual(popen.call_args.args[0], ["ros2", "run", "bno055_imu", "bnoneko"])

    def test_shutdown_closes_kiosk_before_backend_dependencies(self):
        startup = Startup(self.workspace, self.workspace, Mock(), SimpleNamespace())
        startup.children = {stage: Mock() for stage in ("kiosk", "lidar", "backend")}
        with patch("robot_startup.stop_group"), patch.object(startup, "stop", wraps=startup.stop) as stop:
            startup.shutdown()
        self.assertEqual([call.args[0] for call in stop.call_args_list],
                         ["kiosk", "backend", "lidar"])

    def test_serial_alias_collision_blocks_lidar(self):
        args = SimpleNamespace(esp_port=None, lidar_port=None, serials=("f", "r", "a"))
        identity = {"path": "/dev/hoverboard", "device": "/dev/ttyUSB0"}
        with patch.object(hardware_preflight, "serial_identity", return_value=identity), \
             patch.object(hardware_preflight, "bounded_probe", return_value={}), \
             redirect_stdout(io.StringIO()):
            esp, lidar, _ = hardware_preflight.preflight(args)
        self.assertIsNone(esp)
        self.assertIsNone(lidar)


if __name__ == "__main__":
    unittest.main()
