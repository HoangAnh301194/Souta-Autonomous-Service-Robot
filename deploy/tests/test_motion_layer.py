"""M5.2B mock/offline tests for Layer 1B motion integration and 26-byte protocol."""

import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from robot_startup import (
    CAMERA_INFO,
    DEPTH,
    MODE_NAVIGATION,
    MODE_SLAM_MAPPING,
    OBSTACLE,
    POSE,
    RGB,
    STATE_DISABLED,
    STATE_HEALTHY,
    TRACKING,
    MAP,
    Startup,
)


def pack_feedback(
    cmd1=0, cmd2=0, speed_r=0, speed_l=0, wheel_r=0, wheel_l=0,
    curr_l=-16, curr_r=-2, bat_v=3751, temp=286, cmd_led=0,
):
    start = 0xABCD
    words = (start, cmd1, cmd2, speed_r, speed_l, wheel_r, wheel_l, curr_l, curr_r, bat_v, temp, cmd_led)
    cksum = 0
    for w in words:
        cksum ^= (w & 0xFFFF)
    return struct.pack("<HhhhhhhhhhhHH", *words, cksum)


def parse_feedback(buf: bytes):
    if len(buf) != 26:
        return None, "short_frame"
    fields = struct.unpack("<HhhhhhhhhhhHH", buf)
    if fields[0] != 0xABCD:
        return None, "bad_header"
    calc = 0
    for w in fields[:-1]:
        calc ^= (w & 0xFFFF)
    if calc != fields[-1]:
        return None, "bad_checksum"
    return {
        "speed_r": fields[3],
        "speed_l": fields[4],
        "wheel_r": fields[5],
        "wheel_l": fields[6],
        "curr_l": fields[7] / 100.0,
        "curr_r": fields[8] / 100.0,
        "bat_v": fields[9] / 100.0,
        "temp_c": fields[10] / 10.0,
    }, ""


class MockSupervisor(Startup):
    def __init__(self, workspace, available):
        readiness = Mock()
        self.available = set(available)
        readiness.live.side_effect = lambda topics: set(topics) & self.available
        readiness.rates.return_value = {}
        super().__init__(
            workspace, workspace, readiness,
            SimpleNamespace(
                headless=True, enable_imu=False, serials=("f", "r", "a"),
                timeout=1.0, max_retries=2, recovery_cooldown=0.0,
                default_map=None, map_config_path=workspace / "map.json",
            ),
        )

    def launch_ready(self, stage, package, filename, topics, **kwargs):
        ready = set(topics) & self.available
        if ready:
            p = Mock()
            p.poll.return_value = None
            self.children[stage] = p
        return ready

    def stop(self, stage):
        self.children.pop(stage, None)


class MotionLayerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ws = Path(self.temp.name)
        (self.ws / "my_map").mkdir()
        (self.ws / "my_map/cam_truoc.yaml").touch()
        (self.ws / "my_map/cam_sau.yaml").touch()
        (self.ws / "yolo11n.engine").touch()
        pose = self.ws / "src/HandWaveDetection_Pose/models/rtmpose-s.onnx"
        pose.parent.mkdir(parents=True)
        pose.touch()
        self.topics = {
            *DEPTH.values(), *CAMERA_INFO.values(), *OBSTACLE.values(),
            RGB, TRACKING, POSE, "/scan", "/odom", "/robot_status", MAP,
        }
        self.cams = {"present": {r: {} for r in DEPTH}, "rgb": "/dev/video7"}

    def test_protocol_valid_corrupt_and_short_frames(self):
        frame = pack_feedback(speed_r=-50, speed_l=50, wheel_r=8990, wheel_l=10)
        parsed, err = parse_feedback(frame)
        self.assertEqual(err, "")
        self.assertAlmostEqual(parsed["bat_v"], 37.51)
        self.assertAlmostEqual(parsed["temp_c"], 28.6)
        self.assertEqual(parsed["speed_r"], -50)
        self.assertEqual(parsed["speed_l"], 50)

        bad = bytearray(frame)
        bad[-1] ^= 0x01
        self.assertEqual(parse_feedback(bytes(bad))[1], "bad_checksum")
        self.assertEqual(parse_feedback(frame[:10])[1], "short_frame")

    def test_hoverboard_off_preserves_sensors_and_kiosk(self):
        sup = MockSupervisor(self.ws, self.topics)
        with redirect_stdout(io.StringIO()):
            sup.bring_up(None, {"path": "/dev/rplidar"}, self.cams)
        self.assertEqual(sup.module_status["lidar"]["state"], STATE_HEALTHY)
        self.assertEqual(sup.module_status["motion"]["state"], STATE_DISABLED)
        st = sup.supervisor_status_payload()
        self.assertFalse(st["motion"]["serial_detected"])
        self.assertFalse(st["ros_motion_authorized"])
        self.assertEqual(st["motion"]["rc_status"], "UNKNOWN_NO_FIRMWARE_TELEMETRY")
        self.assertEqual(st["motion"]["estop_status"], "UNKNOWN_NO_FIRMWARE_TELEMETRY")
        self.assertEqual(st["layers"]["layer1a"]["actual_state"], "RUNNING")
        self.assertEqual(st["layers"]["layer1b"]["actual_state"], STATE_DISABLED)

    def test_serial_detected_does_not_authorize_motion(self):
        sup = MockSupervisor(self.ws, self.topics)
        with redirect_stdout(io.StringIO()):
            sup.bring_up({"path": "/dev/hoverboard"}, {"path": "/dev/rplidar"}, self.cams)
        st = sup.supervisor_status_payload()
        self.assertTrue(st["motion"]["serial_detected"])
        self.assertFalse(st["motion"]["feedback_available"])
        self.assertFalse(st["ros_motion_authorized"])
        self.assertTrue(st["motor_locked"])
        res = sup.layer_action("layer1b", "start")
        self.assertFalse(res["ok"])
        self.assertEqual(res["code"], "MOTION_LOCKED")

    def test_slam_mode_keeps_layer1a_and_does_not_start_layer1b(self):
        sup = MockSupervisor(self.ws, self.topics)
        with redirect_stdout(io.StringIO()):
            sup.bring_up({"path": "/dev/hoverboard"}, {"path": "/dev/rplidar"}, self.cams)
            res = sup.set_operation_mode(MODE_SLAM_MAPPING)
        self.assertTrue(res["ok"])
        self.assertIn("lidar", sup.children)
        self.assertNotIn("motion", sup.children)
        self.assertFalse(sup.ros_motion_authorized)
        self.assertEqual(sup.specs["motion"]["arguments"]["odom_topic"], "/wheel/odom")
        self.assertEqual(sup.specs["motion"]["arguments"]["cmd_vel_topic"], "/hoverboard/cmd_vel_in")
        with redirect_stdout(io.StringIO()):
            sup.set_operation_mode(MODE_NAVIGATION)
        self.assertFalse(sup.ros_motion_authorized)

    def test_health_json_persists_motion_telemetry_fields(self):
        sup = MockSupervisor(self.ws, self.topics)
        with redirect_stdout(io.StringIO()):
            sup.bring_up({"path": "/dev/hoverboard"}, {"path": "/dev/rplidar"}, self.cams)
        raw = json.loads(sup.health_file.read_text(encoding="utf-8"))
        self.assertIn("motion", raw)
        self.assertIn("ros_motion_authorized", raw)
        self.assertFalse(raw["ros_motion_authorized"])
        self.assertEqual(raw["layers"]["layer1b"]["blocked_reason"], "motion_locked")


if __name__ == "__main__":
    unittest.main()
