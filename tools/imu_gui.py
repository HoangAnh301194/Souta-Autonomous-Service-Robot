#!/usr/bin/env python3
"""Simple live GUI for ROS 2 IMU orientation and XYZ measurements."""

import argparse
import math
import sys
import time
from collections import deque

import rclpy
from rclpy.node import Node
from sensor_msgs.msg import Imu

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication, QLabel, QMainWindow, QVBoxLayout, QWidget

import matplotlib

matplotlib.use("Qt5Agg")
from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg
from matplotlib.figure import Figure


class ImuSubscriber(Node):
    def __init__(self, topic):
        super().__init__("imu_gui")
        self.message = None
        self.samples = deque()
        self.last_received = None
        self.subscription = self.create_subscription(Imu, topic, self.on_message, 50)

    def on_message(self, message):
        now = time.monotonic()
        self.message = message
        self.last_received = now
        self.samples.append(now)
        while self.samples and now - self.samples[0] > 2.0:
            self.samples.popleft()

    def frequency(self):
        if len(self.samples) < 2:
            return 0.0
        duration = self.samples[-1] - self.samples[0]
        return (len(self.samples) - 1) / duration if duration > 0 else 0.0


def orientation_axes(orientation):
    w, x, y, z = orientation.w, orientation.x, orientation.y, orientation.z
    norm = math.sqrt(w * w + x * x + y * y + z * z)
    if not math.isfinite(norm) or norm < 1e-6:
        return None
    w, x, y, z = (value / norm for value in (w, x, y, z))
    axes = (
        (1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y)),
        (2 * (x * y - w * z), 1 - 2 * (x * x + z * z), 2 * (y * z + w * x)),
        (2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)),
    )
    return axes


def euler_degrees(orientation):
    w, x, y, z = orientation.w, orientation.x, orientation.y, orientation.z
    norm = math.sqrt(w * w + x * x + y * y + z * z)
    if not math.isfinite(norm) or norm < 1e-6:
        return None
    w, x, y, z = (value / norm for value in (w, x, y, z))
    roll = math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y))
    pitch = math.asin(max(-1.0, min(1.0, 2 * (w * y - z * x))))
    yaw = math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))
    return tuple(math.degrees(angle) for angle in (roll, pitch, yaw))


class ImuWindow(QMainWindow):
    def __init__(self, node, refresh_hz):
        super().__init__()
        self.node = node
        self.setWindowTitle("BNO055 IMU Axes")
        self.resize(760, 700)

        container = QWidget()
        layout = QVBoxLayout(container)
        self.status = QLabel("Waiting for /imu/data")
        self.status.setStyleSheet("font-size: 15px; font-weight: 600")
        layout.addWidget(self.status)

        self.values = QLabel("Orientation: --\nGyroscope XYZ: --\nAccelerometer XYZ: --")
        self.values.setStyleSheet("font-family: monospace; font-size: 14px; padding: 6px")
        layout.addWidget(self.values)

        self.figure = Figure(figsize=(7, 5), tight_layout=True)
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.axes = self.figure.add_subplot(111, projection="3d")
        self._setup_axes()
        layout.addWidget(self.canvas, stretch=1)
        self.setCentralWidget(container)

        self.ros_timer = QTimer(self)
        self.ros_timer.timeout.connect(lambda: rclpy.spin_once(self.node, timeout_sec=0.0))
        self.ros_timer.start(2)

        self.refresh_timer = QTimer(self)
        self.refresh_timer.timeout.connect(self.refresh)
        self.refresh_timer.start(max(50, round(1000 / refresh_hz)))

    def _setup_axes(self):
        self.axes.set_title("Orientation axes (X red, Y green, Z blue)")
        self.axes.set_xlim(-1, 1)
        self.axes.set_ylim(-1, 1)
        self.axes.set_zlim(-1, 1)
        self.axes.set_xlabel("X")
        self.axes.set_ylabel("Y")
        self.axes.set_zlabel("Z")
        self.axes.set_box_aspect((1, 1, 1))
        self.axes.view_init(elev=25, azim=35)

    def refresh(self):
        now = time.monotonic()
        connected = self.node.last_received is not None and now - self.node.last_received < 0.5
        state = "CONNECTED" if connected else "WAITING / DISCONNECTED"
        self.status.setText(f"{state} | {self.node.frequency():.1f} Hz | Calibration: not in /imu/data")
        message = self.node.message
        if not connected or message is None:
            return

        orientation = message.orientation
        euler = euler_degrees(orientation)
        if euler is None:
            orientation_text = "Orientation invalid (zero quaternion)"
        else:
            orientation_text = (
                f"Roll/Pitch/Yaw: {euler[0]:.1f}, {euler[1]:.1f}, {euler[2]:.1f} deg"
            )
        gyro = message.angular_velocity
        accel = message.linear_acceleration
        self.values.setText(
            f"{orientation_text}\n"
            f"Gyroscope XYZ: {gyro.x:.3f}, {gyro.y:.3f}, {gyro.z:.3f} rad/s\n"
            f"Accelerometer XYZ: {accel.x:.2f}, {accel.y:.2f}, {accel.z:.2f} m/s^2"
        )

        vectors = orientation_axes(orientation)
        self.axes.cla()
        self._setup_axes()
        if vectors is not None:
            colors = ("#c7473a", "#39875b", "#3973a8")
            labels = ("X", "Y", "Z")
            for vector, color, label in zip(vectors, colors, labels):
                self.axes.quiver(0, 0, 0, *vector, color=color, linewidth=3,
                                 arrow_length_ratio=0.18, label=label)
            self.axes.legend(loc="upper left")
        self.canvas.draw_idle()

    def closeEvent(self, event):
        self.ros_timer.stop()
        self.refresh_timer.stop()
        event.accept()


def main():
    parser = argparse.ArgumentParser(description="Show live ROS 2 IMU axes")
    parser.add_argument("--topic", default="/imu/data")
    parser.add_argument("--refresh-hz", type=float, default=10.0)
    args = parser.parse_args()
    if args.refresh_hz <= 0:
        parser.error("--refresh-hz must be greater than zero")

    rclpy.init()
    node = ImuSubscriber(args.topic)
    app = QApplication(sys.argv)
    window = ImuWindow(node, args.refresh_hz)
    window.show()
    try:
        result = app.exec_()
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    return result


if __name__ == "__main__":
    raise SystemExit(main())