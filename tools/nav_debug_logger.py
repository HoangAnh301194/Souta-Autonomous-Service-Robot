#!/usr/bin/env python3
"""Lightweight ROS 2 CSV logger for debugging navigation (cmd_vel, odom, amcl, imu, plan, scan)."""
import argparse
import csv
import math
import os
import time
from datetime import datetime

import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data, QoSProfile, ReliabilityPolicy, DurabilityPolicy
from geometry_msgs.msg import Twist, PoseWithCovarianceStamped
from nav_msgs.msg import Odometry, Path
from sensor_msgs.msg import Imu, LaserScan


def quat_to_yaw(q) -> float:
    siny_cosp = 2.0 * (q.w * q.z + q.x * q.y)
    cosy_cosp = 1.0 - 2.0 * (q.y * q.y + q.z * q.z)
    return math.atan2(siny_cosp, cosy_cosp)


class NavDebugLogger(Node):
    def __init__(self, out_path: str, rate_hz: float, imu_topic: str):
        super().__init__("nav_debug_logger")
        self.t0 = time.time()
        self.out_path = out_path
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        self.fh = open(out_path, "w", newline="", encoding="utf-8")
        self.writer = csv.writer(self.fh)
        self.writer.writerow([
            "wall_time", "elapsed_s",
            "cmd_vx", "cmd_vy", "cmd_wz", "cmd_count",
            "odom_x", "odom_y", "odom_yaw", "odom_vx", "odom_wz",
            "amcl_x", "amcl_y", "amcl_yaw",
            "imu_yaw", "imu_wz", "imu_ax", "imu_ay", "imu_az",
            "plan_poses", "scan_min_m",
        ])
        self.state = {
            "cmd_vx": "", "cmd_vy": "", "cmd_wz": "", "cmd_count": 0,
            "odom_x": "", "odom_y": "", "odom_yaw": "", "odom_vx": "", "odom_wz": "",
            "amcl_x": "", "amcl_y": "", "amcl_yaw": "",
            "imu_yaw": "", "imu_wz": "", "imu_ax": "", "imu_ay": "", "imu_az": "",
            "plan_poses": 0, "scan_min_m": "",
        }
        map_qos = QoSProfile(
            depth=1,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
            reliability=ReliabilityPolicy.RELIABLE,
        )
        self.create_subscription(Twist, "/cmd_vel", self._on_cmd, 10)
        self.create_subscription(Odometry, "/odom", self._on_odom, qos_profile_sensor_data)
        self.create_subscription(PoseWithCovarianceStamped, "/amcl_pose", self._on_amcl, map_qos)
        self.create_subscription(Imu, imu_topic, self._on_imu, qos_profile_sensor_data)
        self.create_subscription(Path, "/plan", self._on_plan, 10)
        self.create_subscription(LaserScan, "/scan", self._on_scan, qos_profile_sensor_data)
        self.timer = self.create_timer(1.0 / max(rate_hz, 1.0), self._flush_row)
        self.get_logger().info(f"Logging nav debug CSV to {out_path} at {rate_hz} Hz (imu={imu_topic})")

    def _on_cmd(self, m: Twist):
        self.state["cmd_vx"] = round(m.linear.x, 4)
        self.state["cmd_vy"] = round(m.linear.y, 4)
        self.state["cmd_wz"] = round(m.angular.z, 4)
        self.state["cmd_count"] += 1

    def _on_odom(self, m: Odometry):
        p = m.pose.pose.position
        self.state["odom_x"] = round(p.x, 4)
        self.state["odom_y"] = round(p.y, 4)
        self.state["odom_yaw"] = round(quat_to_yaw(m.pose.pose.orientation), 4)
        self.state["odom_vx"] = round(m.twist.twist.linear.x, 4)
        self.state["odom_wz"] = round(m.twist.twist.angular.z, 4)

    def _on_amcl(self, m: PoseWithCovarianceStamped):
        p = m.pose.pose.position
        self.state["amcl_x"] = round(p.x, 4)
        self.state["amcl_y"] = round(p.y, 4)
        self.state["amcl_yaw"] = round(quat_to_yaw(m.pose.pose.orientation), 4)

    def _on_imu(self, m: Imu):
        self.state["imu_yaw"] = round(quat_to_yaw(m.orientation), 4)
        self.state["imu_wz"] = round(m.angular_velocity.z, 4)
        self.state["imu_ax"] = round(m.linear_acceleration.x, 4)
        self.state["imu_ay"] = round(m.linear_acceleration.y, 4)
        self.state["imu_az"] = round(m.linear_acceleration.z, 4)

    def _on_plan(self, m: Path):
        self.state["plan_poses"] = len(m.poses)

    def _on_scan(self, m: LaserScan):
        vals = [r for r in m.ranges if r == r and m.range_min < r < m.range_max]
        self.state["scan_min_m"] = round(min(vals), 3) if vals else ""

    def _flush_row(self):
        now = time.time()
        s = self.state
        self.writer.writerow([
            datetime.fromtimestamp(now).isoformat(timespec="milliseconds"),
            round(now - self.t0, 3),
            s["cmd_vx"], s["cmd_vy"], s["cmd_wz"], s["cmd_count"],
            s["odom_x"], s["odom_y"], s["odom_yaw"], s["odom_vx"], s["odom_wz"],
            s["amcl_x"], s["amcl_y"], s["amcl_yaw"],
            s["imu_yaw"], s["imu_wz"], s["imu_ax"], s["imu_ay"], s["imu_az"],
            s["plan_poses"], s["scan_min_m"],
        ])
        self.fh.flush()

    def close(self):
        self.fh.close()


def main():
    ap = argparse.ArgumentParser()
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    ap.add_argument("--out", default=f"/home/orin/souta-parent-accept.x60eB1/log/nav_debug_{ts}/nav_debug.csv")
    ap.add_argument("--rate", type=float, default=10.0)
    ap.add_argument("--imu-topic", default="/imu/data")
    args = ap.parse_args()
    rclpy.init()
    node = NavDebugLogger(args.out, args.rate, args.imu_topic)
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.close()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
