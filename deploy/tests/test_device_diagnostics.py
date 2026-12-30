"""Fault-injection tests for M4.1B/M4.2B passive diagnostics and connection-aware recovery."""

import io
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from device_diagnostics import (
    COMM_WAITING,
    DeviceDiagnostics,
    PHYS_CONNECTED,
    PHYS_DISCONNECTED,
    PHYS_IDENTITY_MISMATCH,
    probe_kernel_usb_status,
)
from robot_startup import (
    IMU,
    STATE_DEGRADED,
    STATE_FAILED,
    STATE_HEALTHY,
    STATE_RECOVERING,
    Startup,
)


class DeviceDiagnosticsTests(unittest.TestCase):
    def test_usb_disconnect_and_reconnect_with_changed_devpath(self):
        clock = {"wall": 1000.0, "mono": 10.0}
        usb_state = {
            "1-1.2.2": {"idVendor": "2bc5", "idProduct": "0403", "serial": "17110310855", "path": "/sys/bus/usb/devices/1-1.2.2"},
        }
        diag = DeviceDiagnostics(
            camera_serials=("17110310855", "17122514440", "17122611013"),
            usb_scanner=lambda: dict(usb_state),
            serial_checker=lambda *_: {"physical_status": PHYS_DISCONNECTED, "device_path": "", "accessible": False, "path_changed": False},
            i2c_checker=lambda *_: {"physical_status": PHYS_CONNECTED, "device_path": "/dev/i2c-7"},
            alsa_checker=lambda: {"cards": ["card 2: Pro"], "busy_capture": True, "status": PHYS_CONNECTED},
            clock=lambda: clock["wall"],
            mono_clock=lambda: clock["mono"],
            scan_interval_sec=0.0,
        )
        diag.seed_from_preflight(
            None, None,
            {"present": {"front": {"usb": "/sys/bus/usb/devices/1-1.2.2"}}, "rgb": None},
        )
        diag.poll(force=True)
        devices, _ = diag.snapshot()
        self.assertEqual(devices["astra_front"]["physical_status"], PHYS_CONNECTED)
        self.assertEqual(devices["audio_mic"]["comm_status"], COMM_WAITING)

        # Disconnect front camera.
        usb_state.clear()
        clock["mono"] = 12.0
        diag.poll(force=True)
        devices, _ = diag.snapshot()
        self.assertEqual(devices["astra_front"]["physical_status"], PHYS_DISCONNECTED)
        self.assertEqual(devices["astra_front"]["disconnect_count"], 1)

        # Reconnect on a different USB path with the same serial.
        usb_state["1-1.4.2"] = {
            "idVendor": "2bc5", "idProduct": "0403", "serial": "17110310855",
            "path": "/sys/bus/usb/devices/1-1.4.2",
        }
        clock["mono"] = 14.0
        diag.poll(force=True)
        devices, _ = diag.snapshot()
        self.assertEqual(devices["astra_front"]["physical_status"], PHYS_CONNECTED)
        self.assertEqual(devices["astra_front"]["device_path"], "/sys/bus/usb/devices/1-1.4.2")
        self.assertIn("Device path changed", devices["astra_front"]["last_error"])

    def test_identity_mismatch_detected_on_same_usb_port(self):
        usb_state = {
            "1-1.2.2": {"idVendor": "2bc5", "idProduct": "0403", "serial": "99999999999", "path": "/sys/bus/usb/devices/1-1.2.2"},
        }
        diag = DeviceDiagnostics(
            camera_serials=("17110310855", "17122514440", "17122611013"),
            usb_scanner=lambda: dict(usb_state),
            serial_checker=lambda *_: {"physical_status": PHYS_DISCONNECTED, "device_path": "", "accessible": False, "path_changed": False},
            i2c_checker=lambda *_: {"physical_status": PHYS_CONNECTED, "device_path": "/dev/i2c-7"},
            alsa_checker=lambda: {"cards": [], "busy_capture": False, "status": PHYS_DISCONNECTED},
            scan_interval_sec=0.0,
        )
        diag.seed_from_preflight(
            None, None,
            {"present": {"front": {"usb": "/sys/bus/usb/devices/1-1.2.2"}}, "rgb": None},
        )
        diag.poll(force=True)
        devices, _ = diag.snapshot()
        self.assertEqual(devices["astra_front"]["physical_status"], PHYS_IDENTITY_MISMATCH)
        self.assertIn("99999999999", devices["astra_front"]["last_error"])

    def test_multi_usb_drop_emits_power_hub_warning_without_overclaiming(self):
        clock = {"wall": 1000.0, "mono": 10.0}
        usb_state = {
            "1-1.2.2": {"idVendor": "2bc5", "idProduct": "0403", "serial": "17110310855", "path": "/sys/bus/usb/devices/1-1.2.2"},
            "1-1.1.2": {"idVendor": "2bc5", "idProduct": "0403", "serial": "17122514440", "path": "/sys/bus/usb/devices/1-1.1.2"},
        }
        diag = DeviceDiagnostics(
            camera_serials=("17110310855", "17122514440", "17122611013"),
            usb_scanner=lambda: dict(usb_state),
            serial_checker=lambda *_: {"physical_status": PHYS_DISCONNECTED, "device_path": "", "accessible": False, "path_changed": False},
            i2c_checker=lambda *_: {"physical_status": PHYS_CONNECTED, "device_path": "/dev/i2c-7"},
            alsa_checker=lambda: {"cards": [], "busy_capture": False, "status": PHYS_DISCONNECTED},
            clock=lambda: clock["wall"],
            mono_clock=lambda: clock["mono"],
            scan_interval_sec=0.0,
        )
        diag.seed_from_preflight(
            None, None,
            {"present": {
                "front": {"usb": "/sys/bus/usb/devices/1-1.2.2"},
                "rear": {"usb": "/sys/bus/usb/devices/1-1.1.2"},
            }, "rgb": None},
        )
        diag.poll(force=True)
        usb_state.clear()
        clock["mono"] = 12.0
        diag.poll(force=True)
        _, warnings = diag.snapshot()
        self.assertTrue(any("chưa đo được dòng cấp thực tế" in w for w in warnings))

    def test_kernel_permission_denied_reports_warn_not_crash(self):
        fake = SimpleNamespace(returncode=1, stdout="", stderr="dmesg: read kernel buffer failed: Operation not permitted")
        with patch("device_diagnostics.subprocess.run", return_value=fake):
            res = probe_kernel_usb_status()
        self.assertEqual(res["status"], "WARN")
        self.assertIn("dmesg", res["detail"])

    def test_connection_aware_recovery_waits_for_reconnect_instead_of_burning_retries(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            readiness = Mock()
            readiness.live.side_effect = lambda topics: set() if topics == {IMU} else set(topics)
            readiness.rates.return_value = {}
            startup = Startup(
                workspace, workspace, readiness,
                SimpleNamespace(max_retries=3, recovery_cooldown=0.0),
            )
            i2c_state = {"present": False}
            startup.diagnostics = DeviceDiagnostics(
                imu_enabled=True,
                usb_scanner=lambda: {},
                serial_checker=lambda *_: {"physical_status": PHYS_DISCONNECTED, "device_path": "", "accessible": False, "path_changed": False},
                i2c_checker=lambda *_: {
                    "physical_status": PHYS_CONNECTED if i2c_state["present"] else PHYS_DISCONNECTED,
                    "device_path": "/dev/i2c-7",
                },
                alsa_checker=lambda: {"cards": [], "busy_capture": False, "status": PHYS_DISCONNECTED},
                scan_interval_sec=0.0,
            )
            startup.diagnostics.poll(force=True)

            imu_proc = Mock()
            imu_proc.poll.return_value = 1
            startup.children["imu"] = imu_proc
            startup.dependencies["imu"] = {IMU}
            startup._record_spec("imu", "bno055_imu", "bnoneko", [IMU], {IMU}, executable=True)
            startup.set_state("imu", STATE_HEALTHY, "topics live", retries=0)

            ticks = {"count": 0}

            def tick():
                ticks["count"] += 1
                if ticks["count"] == 2:
                    i2c_state["present"] = True
                elif ticks["count"] >= 5:
                    startup.stopping = True

            readiness.tick.side_effect = tick
            with patch.object(startup, "stop", side_effect=lambda s: startup.children.pop(s, None)), \
                    patch.object(startup, "launch_ready", return_value={IMU}) as launch_ready, \
                    redirect_stdout(io.StringIO()):
                startup.supervise()
            launch_ready.assert_called_once()
            self.assertEqual(startup.health_summary()["imu"]["state"], STATE_HEALTHY)
            self.assertEqual(startup.health_summary()["imu"]["retries"], 1)

    def test_cold_boot_missing_lidar_recovers_via_late_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            readiness = Mock()
            readiness.live.side_effect = lambda topics: set(topics)
            readiness.rates.return_value = {}
            startup = Startup(
                workspace, workspace, readiness,
                SimpleNamespace(
                    headless=True, enable_imu=False, serials=("f", "r", "a"),
                    timeout=1.0, max_retries=3, recovery_cooldown=0.0,
                ),
            )
            lidar_state = {"present": False, "path": "/dev/ttyUSB0"}
            startup.diagnostics = DeviceDiagnostics(
                camera_serials=("f", "r", "a"),
                usb_scanner=lambda: {},
                serial_checker=lambda cands, *_: {
                    "physical_status": PHYS_CONNECTED if (lidar_state["present"] and "/dev/rplidar" in cands) else PHYS_DISCONNECTED,
                    "device_path": lidar_state["path"] if lidar_state["present"] else "",
                    "accessible": True,
                    "path_changed": False,
                },
                i2c_checker=lambda *_: {"physical_status": PHYS_DISCONNECTED, "device_path": "/dev/i2c-7"},
                alsa_checker=lambda: {"cards": [], "busy_capture": False, "status": PHYS_DISCONNECTED},
                scan_interval_sec=0.0,
            )
            with redirect_stdout(io.StringIO()), \
                    patch.object(startup, "launch_ready", return_value={"/robot_status"}):
                startup.bring_up(None, None, {})
            self.assertEqual(startup.health_summary()["lidar"]["state"], "MISSING")
            self.assertIn("lidar", startup.waiting_reconnect)

            ticks = {"count": 0}

            def tick():
                ticks["count"] += 1
                if ticks["count"] == 1:
                    lidar_state["present"] = True
                elif ticks["count"] >= 4:
                    startup.stopping = True

            readiness.tick.side_effect = tick
            with patch.object(startup, "stop"), \
                    patch.object(startup, "launch_ready", return_value={"/scan", "/odom"}) as launch_ready, \
                    redirect_stdout(io.StringIO()):
                startup.supervise()
            launch_ready.assert_called_once()
            self.assertEqual(startup.specs["lidar"]["arguments"]["lidar_port"], "/dev/ttyUSB0")
            self.assertEqual(startup.health_summary()["lidar"]["state"], STATE_HEALTHY)

    def test_partial_astra_cold_boot_late_discovers_third_camera(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            readiness = Mock()
            readiness.live.side_effect = lambda topics: set(topics)
            readiness.rates.return_value = {}
            startup = Startup(
                workspace, workspace, readiness,
                SimpleNamespace(
                    headless=True, enable_imu=False, serials=("17110310855", "17122514440", "17122611013"),
                    timeout=1.0, max_retries=3, recovery_cooldown=0.0,
                ),
            )
            usb_state = {
                "1-1.2.2": {"idVendor": "2bc5", "idProduct": "0403", "serial": "17110310855", "path": "/sys/bus/usb/devices/1-1.2.2"},
                "1-1.3.2": {"idVendor": "2bc5", "idProduct": "0403", "serial": "17122611013", "path": "/sys/bus/usb/devices/1-1.3.2"},
            }
            startup.diagnostics = DeviceDiagnostics(
                camera_serials=("17110310855", "17122514440", "17122611013"),
                usb_scanner=lambda: dict(usb_state),
                serial_checker=lambda *_: {"physical_status": PHYS_DISCONNECTED, "device_path": "", "accessible": False, "path_changed": False},
                i2c_checker=lambda *_: {"physical_status": PHYS_DISCONNECTED, "device_path": "/dev/i2c-7"},
                alsa_checker=lambda: {"cards": [], "busy_capture": False, "status": PHYS_DISCONNECTED},
                scan_interval_sec=0.0,
            )
            with redirect_stdout(io.StringIO()), \
                    patch.object(startup, "launch_ready", return_value={"/front_camera/depth/image_raw", "/front_camera/depth/camera_info", "/ai_camera/depth/image_raw"}):
                startup.bring_up(
                    None, None,
                    {"present": {
                        "front": {"usb": "/sys/bus/usb/devices/1-1.2.2"},
                        "ai": {"usb": "/sys/bus/usb/devices/1-1.3.2"},
                    }, "rgb": None},
                )
            self.assertEqual(startup.health_summary()["cameras"]["state"], STATE_DEGRADED)
            self.assertEqual(startup.specs["cameras"]["arguments"]["enable_rear"], "false")
            self.assertIn("astra_rear", startup._missing_camera_devices)

            # Rear camera appears late.
            usb_state["1-1.1.2"] = {
                "idVendor": "2bc5", "idProduct": "0403", "serial": "17122514440",
                "path": "/sys/bus/usb/devices/1-1.1.2",
            }
            startup.diagnostics.poll(force=True)
            with patch.object(startup, "stop"), redirect_stdout(io.StringIO()):
                startup._check_late_discovery()
            self.assertEqual(startup.specs["cameras"]["arguments"]["enable_rear"], "true")
            self.assertNotIn("astra_rear", startup._missing_camera_devices)
            self.assertIn("/rear_camera/depth/image_raw", startup.specs["cameras"]["topics"])
            self.assertIn("cameras", startup.recovery_queue)


if __name__ == "__main__":
    unittest.main()
