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
from robot_startup import (
    CAMERA_INFO,
    DEPTH,
    IMU,
    POSE,
    RGB,
    STATE_DEGRADED,
    STATE_DISABLED,
    STATE_FAILED,
    STATE_HEALTHY,
    STATE_MISSING,
    STATE_RECOVERING,
    TRACKING,
    Startup,
    stop_group,
)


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

    def test_disabled_modules_are_marked_disabled_not_failed(self):
        startup = FakeStartup(self.workspace, {"/scan", "/odom"})
        self.bring_up(startup, None, {"path": "/dev/rplidar"}, {})
        summary = startup.health_summary()
        self.assertEqual(summary["kiosk"]["state"], STATE_DISABLED)
        self.assertEqual(summary["imu"]["state"], STATE_DISABLED)
        self.assertEqual(summary["cameras"]["state"], STATE_MISSING)
        self.assertEqual(summary["yolo"]["state"], STATE_MISSING)
        self.assertEqual(summary["pose"]["state"], STATE_MISSING)
        self.assertEqual(summary["lidar"]["state"], STATE_HEALTHY)

    def test_event_topic_silence_does_not_trigger_stale_fault(self):
        readiness = Mock()
        readiness.live.return_value = set()
        startup = Startup(
            self.workspace, self.workspace, readiness,
            SimpleNamespace(max_retries=3, recovery_cooldown=0.0),
        )
        startup.event_topics.add("/user/button_event")
        child = Mock()
        child.poll.return_value = None
        startup.children["backend"] = child
        startup.dependencies["backend"] = {"/user/button_event"}
        startup.set_state("backend", STATE_HEALTHY, "topics live", retries=0)

        def stop_after_tick():
            startup.stopping = True

        readiness.tick.side_effect = stop_after_tick
        with patch.object(startup, "stop") as stop, redirect_stdout(io.StringIO()):
            startup.supervise()
        stop.assert_not_called()
        readiness.live.assert_not_called()
        self.assertEqual(startup.health_summary()["backend"]["state"], STATE_HEALTHY)

    def test_process_crash_recovers_only_failed_module(self):
        readiness = Mock()
        readiness.live.side_effect = lambda topics: set(topics)
        startup = Startup(
            self.workspace, self.workspace, readiness,
            SimpleNamespace(max_retries=3, recovery_cooldown=0.0),
        )
        imu_proc = Mock()
        imu_proc.poll.return_value = 1
        lidar_proc = Mock()
        lidar_proc.poll.return_value = None
        recovered_imu = Mock()
        recovered_imu.poll.return_value = None
        startup.children = {"lidar": lidar_proc, "imu": imu_proc}
        startup.dependencies = {"lidar": {"/scan"}, "imu": {IMU}}
        startup._record_spec("lidar", "layer1_bringup", "layer1.launch.py", ["/scan"], {"/scan"})
        startup._record_spec("imu", "bno055_imu", "bnoneko", [IMU], {IMU}, executable=True)
        startup.set_state("lidar", STATE_HEALTHY, "topics live", retries=0)
        startup.set_state("imu", STATE_HEALTHY, "topics live", retries=0)

        def fake_launch_ready(stage, *args, **kwargs):
            startup.children[stage] = recovered_imu
            return {IMU}

        ticks = {"count": 0}

        def tick():
            ticks["count"] += 1
            if ticks["count"] >= 3:
                startup.stopping = True

        readiness.tick.side_effect = tick
        with patch.object(startup, "stop", side_effect=lambda s: startup.children.pop(s, None)) as stop, \
                patch.object(startup, "launch_ready", side_effect=fake_launch_ready) as launch_ready, \
                redirect_stdout(io.StringIO()):
            startup.supervise()
        stop.assert_called_once_with("imu")
        launch_ready.assert_called_once()
        self.assertEqual(startup.health_summary()["imu"]["state"], STATE_HEALTHY)
        self.assertEqual(startup.health_summary()["imu"]["retries"], 1)
        self.assertEqual(startup.health_summary()["lidar"]["state"], STATE_HEALTHY)

    def test_exhausted_retries_isolate_module_and_keep_others_alive(self):
        readiness = Mock()
        readiness.live.side_effect = lambda topics: set() if topics == {IMU} else set(topics)
        startup = Startup(
            self.workspace, self.workspace, readiness,
            SimpleNamespace(max_retries=3, recovery_cooldown=0.0),
        )
        imu_proc = Mock()
        imu_proc.poll.return_value = None
        lidar_proc = Mock()
        lidar_proc.poll.return_value = None
        startup.children = {"lidar": lidar_proc, "imu": imu_proc}
        startup.dependencies = {"lidar": {"/scan"}, "imu": {IMU}}
        startup._record_spec("lidar", "layer1_bringup", "layer1.launch.py", ["/scan"], {"/scan"})
        startup._record_spec("imu", "bno055_imu", "bnoneko", [IMU], {IMU}, executable=True)
        startup.set_state("lidar", STATE_HEALTHY, "topics live", retries=0)
        startup.set_state("imu", STATE_HEALTHY, "topics live", retries=0)

        ticks = {"count": 0}

        def tick():
            ticks["count"] += 1
            if ticks["count"] >= 6:
                startup.stopping = True

        readiness.tick.side_effect = tick
        with patch.object(startup, "stop", side_effect=lambda s: startup.children.pop(s, None)), \
                patch.object(startup, "launch_ready", return_value=set()) as launch_ready, \
                redirect_stdout(io.StringIO()):
            startup.supervise()
        self.assertEqual(launch_ready.call_count, 3)
        self.assertEqual(startup.health_summary()["imu"]["state"], STATE_FAILED)
        self.assertEqual(startup.health_summary()["imu"]["retries"], 3)
        self.assertEqual(startup.health_summary()["lidar"]["state"], STATE_HEALTHY)
        self.assertIn("lidar", startup.children)
        self.assertNotIn("imu", startup.children)

    def test_upstream_stale_restarts_dependent_stages(self):
        readiness = Mock()
        state = {"rgb_live": False}

        def live(topics):
            result = set(topics)
            if not state["rgb_live"]:
                result.discard(RGB)
            return result

        readiness.live.side_effect = live
        startup = Startup(
            self.workspace, self.workspace, readiness,
            SimpleNamespace(max_retries=3, recovery_cooldown=0.0),
        )
        for stage in ("cameras", "yolo", "pose"):
            proc = Mock()
            proc.poll.return_value = None
            startup.children[stage] = proc
        startup.dependencies = {
            "cameras": {RGB},
            "yolo": {RGB, TRACKING},
            "pose": {RGB, TRACKING, POSE},
        }
        startup._record_spec("cameras", "mo_hinh", "three_astra.launch.py", [RGB], {RGB})
        startup._record_spec("yolo", "robot_bringup", "ai_perception.launch.py", [TRACKING], {RGB, TRACKING})
        startup._record_spec("pose", "hand_wave_detection", "hand_wave_detection.launch.py", [POSE], {RGB, TRACKING, POSE})
        for stage in ("cameras", "yolo", "pose"):
            startup.set_state(stage, STATE_HEALTHY, "topics live", retries=0)

        def fake_launch_ready(stage, *args, **kwargs):
            state["rgb_live"] = True
            proc = Mock()
            proc.poll.return_value = None
            startup.children[stage] = proc
            return {
                "cameras": {RGB},
                "yolo": {TRACKING},
                "pose": {POSE},
            }[stage]

        ticks = {"count": 0}

        def tick():
            ticks["count"] += 1
            if ticks["count"] >= 3:
                startup.stopping = True

        stopped = []

        def stop(stage):
            stopped.append(stage)
            startup.children.pop(stage, None)

        readiness.tick.side_effect = tick
        with patch.object(startup, "stop", side_effect=stop), \
                patch.object(startup, "launch_ready", side_effect=fake_launch_ready) as launch_ready, \
                redirect_stdout(io.StringIO()):
            startup.supervise()
        self.assertEqual(stopped, ["pose", "yolo", "cameras"])
        self.assertEqual([call.args[0] for call in launch_ready.call_args_list],
                         ["cameras", "yolo", "pose"])
        self.assertEqual(startup.health_summary()["cameras"]["state"], STATE_HEALTHY)
        self.assertEqual(startup.health_summary()["cameras"]["retries"], 1)
        self.assertEqual(startup.health_summary()["yolo"]["state"], STATE_HEALTHY)
        self.assertEqual(startup.health_summary()["pose"]["state"], STATE_HEALTHY)

    def test_recovery_waits_for_cooldown_before_restart(self):
        readiness = Mock()
        readiness.live.side_effect = lambda topics: set() if topics == {IMU} else set(topics)
        startup = Startup(
            self.workspace, self.workspace, readiness,
            SimpleNamespace(max_retries=3, recovery_cooldown=5.0),
        )
        imu_proc = Mock()
        imu_proc.poll.return_value = 1
        startup.children = {"imu": imu_proc}
        startup.dependencies = {"imu": {IMU}}
        startup._record_spec("imu", "bno055_imu", "bnoneko", [IMU], {IMU}, executable=True)
        startup.set_state("imu", STATE_HEALTHY, "topics live", retries=0)

        clock = {"now": 100.0}
        ticks = {"count": 0}
        launch_times = []

        def fake_launch_ready(*args, **kwargs):
            launch_times.append(clock["now"])
            return {IMU}

        def tick():
            ticks["count"] += 1
            if ticks["count"] == 2:
                clock["now"] = 102.0
            elif ticks["count"] == 3:
                clock["now"] = 106.0
            elif ticks["count"] >= 4:
                startup.stopping = True

        readiness.tick.side_effect = tick
        with patch("robot_startup.time.monotonic", side_effect=lambda: clock["now"]), \
                patch.object(startup, "stop", side_effect=lambda s: startup.children.pop(s, None)), \
                patch.object(startup, "launch_ready", side_effect=fake_launch_ready) as launch_ready, \
                redirect_stdout(io.StringIO()):
            startup.supervise()
        launch_ready.assert_called_once()
        self.assertEqual(launch_times, [106.0])
        self.assertEqual(startup.health_summary()["imu"]["state"], STATE_HEALTHY)

    def test_clean_kiosk_exit_marks_disabled_without_restart(self):
        readiness = Mock()
        readiness.live.side_effect = lambda topics: set(topics)
        startup = Startup(
            self.workspace, self.workspace, readiness,
            SimpleNamespace(max_retries=3, recovery_cooldown=0.0),
        )
        kiosk_proc = Mock()
        kiosk_proc.poll.return_value = 0
        kiosk_proc.returncode = 0
        lidar_proc = Mock()
        lidar_proc.poll.return_value = None
        startup.children = {"lidar": lidar_proc, "kiosk": kiosk_proc}
        startup.dependencies = {"lidar": {"/scan"}}
        startup._record_spec("kiosk", "robot_ui", "kiosk.launch.py", [], set())
        startup._record_spec("lidar", "layer1_bringup", "layer1.launch.py", ["/scan"], {"/scan"})
        startup.set_state("kiosk", STATE_HEALTHY, "process started", retries=0)
        startup.set_state("lidar", STATE_HEALTHY, "topics live", retries=0)

        readiness.tick.side_effect = lambda: setattr(startup, "stopping", True)
        with patch.object(startup, "stop", side_effect=lambda s: startup.children.pop(s, None)), \
                patch.object(startup, "launch") as launch, \
                redirect_stdout(io.StringIO()):
            startup.supervise()
        launch.assert_not_called()
        self.assertEqual(startup.health_summary()["kiosk"]["state"], STATE_DISABLED)
        self.assertEqual(startup.health_summary()["lidar"]["state"], STATE_HEALTHY)

    def test_recovering_state_and_health_json_written(self):
        startup = Startup(
            self.workspace, self.workspace, Mock(),
            SimpleNamespace(max_retries=3, recovery_cooldown=5.0),
        )
        startup.children["imu"] = Mock()
        startup._record_spec("imu", "bno055_imu", "bnoneko", [IMU], {IMU}, executable=True)
        startup.set_state("imu", STATE_HEALTHY, "topics live", retries=0)
        with patch.object(startup, "stop", side_effect=lambda s: startup.children.pop(s, None)), \
                redirect_stdout(io.StringIO()):
            startup._schedule_recovery("imu", "stale /imu/data")
        self.assertEqual(startup.health_summary()["imu"]["state"], STATE_RECOVERING)
        self.assertTrue(startup.health_file.is_file())
        content = startup.health_file.read_text()
        self.assertIn(STATE_RECOVERING, content)
        self.assertEqual(startup.health_summary()["imu"]["retries"], 1)


if __name__ == "__main__":
    unittest.main()
