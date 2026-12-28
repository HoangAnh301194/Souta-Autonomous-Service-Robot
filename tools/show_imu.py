#!/usr/bin/env python3
"""Print live sensor_msgs/Imu values from a ROS 2 topic."""

import argparse
import math
import time
from collections import deque

import rclpy
from rclpy.node import Node
from sensor_msgs.msg import Imu


class ImuViewer(Node):
    def __init__(self, topic):
        super().__init__("show_imu")
        self.samples = deque()
        self.last_message = None
        self.message_count = 0
        self.subscription = self.create_subscription(Imu, topic, self.on_message, 10)

    def on_message(self, message):
        now = time.monotonic()
        self.samples.append(now)
        self.last_message = message
        self.message_count += 1

    def frequency(self):
        now = time.monotonic()
        while self.samples and now - self.samples[0] > 2.0:
            self.samples.popleft()
        if len(self.samples) < 2:
            return 0.0
        duration = self.samples[-1] - self.samples[0]
        return (len(self.samples) - 1) / duration if duration > 0 else 0.0


def euler_degrees(orientation):
    w, x, y, z = orientation.w, orientation.x, orientation.y, orientation.z
    quaternion_norm = math.sqrt(w * w + x * x + y * y + z * z)
    if not math.isfinite(quaternion_norm) or quaternion_norm < 1e-6:
        return None

    w, x, y, z = (value / quaternion_norm for value in (w, x, y, z))
    roll = math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y))
    pitch_value = max(-1.0, min(1.0, 2 * (w * y - z * x)))
    pitch = math.asin(pitch_value)
    yaw = math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))
    return tuple(math.degrees(angle) for angle in (roll, pitch, yaw))


def print_sample(viewer):
    message = viewer.last_message
    if message is None or time.monotonic() - viewer.samples[-1] > 1.0:
        print("Waiting for /imu/data ...", flush=True)
        return

    orientation = message.orientation
    euler = euler_degrees(orientation)
    angular = message.angular_velocity
    acceleration = message.linear_acceleration
    if euler is None:
        angles = "orientation invalid (zero quaternion)"
    else:
        angles = f"RPY deg=({euler[0]:7.2f}, {euler[1]:7.2f}, {euler[2]:7.2f})"

    print(
        f"{viewer.frequency():5.1f} Hz | "
        f"quat wxyz=({orientation.w: .4f}, {orientation.x: .4f}, "
        f"{orientation.y: .4f}, {orientation.z: .4f}) | {angles} | "
        f"gyro rad/s=({angular.x: .3f}, {angular.y: .3f}, {angular.z: .3f}) | "
        f"accel m/s^2=({acceleration.x: .2f}, {acceleration.y: .2f}, "
        f"{acceleration.z: .2f})",
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description="Print live ROS 2 IMU data")
    parser.add_argument("--topic", default="/imu/data", help="IMU topic (default: /imu/data)")
    parser.add_argument("--display-hz", type=float, default=5.0,
                        help="Console refresh rate, independent of sensor rate (default: 5 Hz)")
    args = parser.parse_args()
    if args.display_hz <= 0:
        parser.error("--display-hz must be greater than zero")

    rclpy.init()
    viewer = ImuViewer(args.topic)
    print(f"Listening to {args.topic}; Ctrl+C to stop", flush=True)
    next_display = time.monotonic()
    try:
        while rclpy.ok():
            rclpy.spin_once(viewer, timeout_sec=0.001)
            now = time.monotonic()
            if now >= next_display:
                print_sample(viewer)
                next_display = now + 1.0 / args.display_hz
    except KeyboardInterrupt:
        pass
    finally:
        viewer.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()