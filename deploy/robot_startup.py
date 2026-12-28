"""Start the existing Souta launch files in a motor-locked session."""

import argparse
import fcntl
import math
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time

from hardware_preflight import CAMERA_ROLES, DEFAULT_SERIALS, preflight


DEPTH = {role: f"/{role}_camera/depth/image_raw" for role in CAMERA_ROLES}
CAMERA_INFO = {role: f"/{role}_camera/depth/camera_info" for role in ("front", "rear")}
RGB = "/ai_camera/color/image_raw"
OBSTACLE = {"front": "/scan_obstacles", "rear": "/rear_scan_obstacle"}
TRACKING = "/yolo/tracking"
POSE = "/pose/wave_detected"
STATUS = "/robot_status"
IMU = "/imu/data"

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
        from nav_msgs.msg import Odometry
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
            TRACKING: (DetectionArray, lambda _: True),
            STATUS: (RobotStatus, lambda _: True),
        }
        self.qos = qos_profile_sensor_data
        self.received = {}
        self.subscriptions = {}

    def watch(self, topics):
        for topic in topics:
            if topic in self.subscriptions:
                continue
            msg_type, validate = self.types[topic]

            def receive(message, topic=topic, validate=validate):
                if validate(message):
                    self.received[topic] = time.monotonic()

            self.subscriptions[topic] = self.node.create_subscription(
                msg_type, topic, receive, self.qos,
            )

    def tick(self):
        self.spin(self.node, timeout_sec=0.15)

    def live(self, topics, max_age=3.0):
        now = time.monotonic()
        return {topic for topic in topics if now - self.received.get(topic, -float("inf")) <= max_age}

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
        self.stopping = False
        self.dependencies = {}
        self.serial_ports = {}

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
        process = self.children.pop(stage, None)
        if process is not None:
            stop_group(process)
            report("STOP", stage)

    def launch_ready(self, stage, package, filename, topics, *, executable=False, **arguments):
        self.readiness.watch(topics)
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

    def bring_up(self, esp, lidar, cameras):
        self.serial_ports = {
            "SOUTA_STARTUP_ESP_PORT": esp["path"] if esp else "",
            "SOUTA_STARTUP_LIDAR_PORT": lidar["path"] if lidar else "",
        }
        if not self.args.headless and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            self.launch("kiosk", "robot_ui", "kiosk.launch.py", auto_start_9router="false")
        else:
            report("SKIP", "Kiosk: headless or display unavailable.")

        if lidar:
            lidar_ready = self.launch_ready(
                "lidar", "layer1_bringup", "layer1.launch.py", ["/scan", "/odom"],
                sensor_only="true", enable_imu="false", enable_lidar="true",
                lidar_port=lidar["path"], rf2o_odom_topic="/odom",
            )
            if lidar_ready:
                self.dependencies["lidar"] = lidar_ready
        else:
            report("SKIP", "LiDAR and RF2O odometry: no verified LiDAR port.")

        if self.args.enable_imu:
            imu_ready = self.launch_ready(
                "imu", "bno055_imu", "bnoneko", [IMU], executable=True,
            )
            if imu_ready:
                self.dependencies["imu"] = imu_ready
        else:
            report("SKIP", "BNO055 IMU: pass --enable-imu to probe I2C and require /imu/data.")

        present = cameras.get("present", {})
        inputs = []
        for role in present:
            inputs.append(DEPTH[role])
            if role in CAMERA_INFO:
                inputs.append(CAMERA_INFO[role])
        if cameras.get("rgb"):
            inputs.append(RGB)
        ready_cameras = set()
        if inputs:
            ready_cameras = self.launch_ready(
                "cameras", "mo_hinh", "three_astra.launch.py", inputs,
                **{f"{role}_serial": serial for role, serial in zip(CAMERA_ROLES, self.args.serials)},
                **{f"enable_{role}": enabled(role in present) for role in CAMERA_ROLES},
                enable_ai_rgb=enabled(bool(cameras.get("rgb"))), strict_rgb_identity="true",
            )
            if ready_cameras:
                self.dependencies["cameras"] = ready_cameras

        for role, filename in (("front", "cam_truoc.yaml"), ("rear", "cam_sau.yaml")):
            config = self.workspace / "my_map" / filename
            required = {DEPTH[role], CAMERA_INFO[role]}
            if required <= ready_cameras and required <= self.readiness.live(required) and config.is_file():
                readiness = self.launch_ready(
                    f"{role}-obstacles", "depth_obstacle_detector", "dual_camera_obstacles.launch.py",
                    [OBSTACLE[role]], enable_front=enabled(role == "front"),
                    enable_rear=enabled(role == "rear"), enable_debug="false", use_sim_time="false",
                    front_config=str(self.workspace / "my_map" / "cam_truoc.yaml"),
                    rear_config=str(self.workspace / "my_map" / "cam_sau.yaml"),
                )
                if readiness:
                    self.dependencies[f"{role}-obstacles"] = required | readiness
            else:
                report("SKIP", f"{role} obstacle detector: camera data or calibration missing.")

        engine = self.workspace / "yolo11n.engine"
        pose_model = self.workspace / "src/HandWaveDetection_Pose/models/rtmpose-s.onnx"
        if RGB in ready_cameras and self.readiness.live({RGB}) and engine.is_file():
            tracking = self.launch_ready(
                "yolo", "robot_bringup", "ai_perception.launch.py", [TRACKING],
                enable_cameras="false", enable_obstacle_detectors="false",
                enable_pose="false", yolo_model=str(engine), yolo_start_delay="0.0",
            )
            if tracking:
                self.dependencies["yolo"] = {RGB, TRACKING}
            if tracking and self.readiness.live({RGB, TRACKING}) == {RGB, TRACKING} and pose_model.is_file():
                pose = self.launch_ready(
                    "pose", "hand_wave_detection", "hand_wave_detection.launch.py", [POSE],
                    device="cpu", rtmpose_model=str(pose_model), detector_model=str(engine),
                )
                if pose:
                    self.dependencies["pose"] = {RGB, TRACKING, POSE}
            else:
                report("SKIP", "RTMPose: verified tracking or local model missing.")
        else:
            report("SKIP", "YOLO and RTMPose: verified RGB data or local TensorRT engine missing.")

        backend_ready = self.launch_ready(
            "backend", "robot_bringup", "backend.launch.py", [STATUS],
            enable_mission="false",
        )
        if backend_ready:
            self.dependencies["backend"] = backend_ready
        has_drive = "Hoverboard held offline by M3" if esp else "no verified ESP/drive device"
        report("LOCKED", f"Navigation not ready: {has_drive}. Base controller and mission services are offline.")

    def supervise(self):
        while self.children and not self.should_stop():
            self.readiness.tick()
            for stage, process in reversed(list(self.children.items())):
                if process.poll() is not None:
                    report("FAIL", f"{stage} exited ({process.returncode}).")
                    if stage == "kiosk":
                        self.requested_stop()
                    self.stop(stage)
                    continue
                required = self.dependencies.get(stage, set())
                if required - self.readiness.live(required):
                    report("FAIL", f"{stage}: input or output went stale; stopping this module.")
                    self.stop(stage)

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
    parser.add_argument("--esp-port", help="Optional stable ESP or Hoverboard serial alias or by-id/by-path link.")
    parser.add_argument("--lidar-port", help="Stable LiDAR serial alias or by-id/by-path link.")
    for role, serial in zip(CAMERA_ROLES, DEFAULT_SERIALS):
        parser.add_argument(f"--{role}-serial", default=serial)
    args = parser.parse_args()
    args.serials = tuple(getattr(args, f"{role}_serial").strip() for role in CAMERA_ROLES)
    if not all(args.serials) or len(set(args.serials)) != len(CAMERA_ROLES):
        parser.error("Astra serials must be nonempty and unique.")
    if not 0 < args.timeout < float("inf"):
        parser.error("--timeout must be a finite positive number.")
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
