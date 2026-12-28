# M3 — one-command startup acceptance

## Scope and result

The IMU follow-up is based on `584bcdc` on `feature/system-packaging`. Sensor,
perception, backend and kiosk startup passed on Orin with the base controller
held offline. Full Hoverboard motion and Navigation acceptance remains
deferred. No motor command was sent.

`./deploy/start.sh` owns one ROS session, checks for duplicate ROS publishers,
probes stable USB identities, waits for live data before starting consumers,
and stops only its child process groups. `--enable-imu` starts the BNO055 with
`ros2 run` and requires valid `/imu/data`; IMU failure is isolated from the
other stages. `--headless` omits the kiosk. `--check` exits without launching
ROS nodes. Navigation and mission services remain disabled.

## Orin evidence

Target: `orin@192.168.100.107`, isolated checkout
`~/souta-parent-accept.x60eB1`, ROS 2 Humble, ARM64. The operational
`~/ros2_ws` was not changed.

Command used for the three startup/shutdown cycles and the final two-minute
soak:

```bash
./deploy/start.sh --enable-imu \
  --lidar-port /dev/serial/by-path/platform-3610000.usb-usb-0:2.3:1.0-port0 \
  --timeout 22
```

Three repeated starts reached readiness, exited with code 0, and left an empty
ROS graph. Their logs exposed shutdown exceptions in BNO055 and hand-wave;
after those fixes, the final two-minute soak exited with code 0, no M3 ROS
nodes left, and all tracked inputs live.
The status stayed `Navigation not ready`; no controller, mission service, or
Hoverboard launch ran. Kiosk was run under the existing Orin X11 session.
`ssh -Y` forwarding opened the existing IMU viewer on the PC; its ROS node
subscribed during the IMU test.

Measured rolling rates during the final soak:

| Device or output | Result | Measured rate |
| --- | --- | ---: |
| BNO055 `/imu/data` | PASS, finite quaternion/gyro/acceleration | 49.8–50.1 Hz |
| RPLidar `/scan` | PASS | 7.6–7.9 Hz |
| RF2O `/odom` | PASS | 7.4–7.9 Hz |
| Front Astra depth | PASS, serial 17110310855 | 24.4–27.8 Hz |
| Rear Astra depth | PASS, serial 17122514440 | 20.7–25.1 Hz |
| AI Astra depth | PASS, serial 17122611013 | 25.0–28.2 Hz |
| AI Astra RGB `/ai_camera/color/image_raw` | PASS | 6.2–8.3 Hz |
| Front/rear Astra RGB ROS topics | SKIP; launch explicitly disables these color streams | — |
| Front/rear obstacle outputs | PASS | 11.4–13.3 / 11.0–12.7 Hz |
| YOLO tracking | PASS | 3.2–4.4 Hz |
| RTMPose `/pose/wave_detected` | PASS | 3.2–4.2 Hz |
| Backend `/robot_status` | PASS | about 2 Hz |

All three Astra serials mapped to their expected USB branches. RGB UVC paths
resolved to video2 (front), video0 (rear), and video4 (AI). Depth is enabled
for all three; only AI RGB is enabled by this existing launch configuration.
Audio capture from the AI Astra mic produced 1.9 seconds of nonzero PCM (RMS
152, peak 3678); a 0.5-second low-volume test tone was accepted by the HDMI
sink. Acoustic output was not measured at a microphone.

USB descriptors report 500 mA maximum per Astra. No disconnect, reset,
overcurrent, or undervoltage event appeared in privileged `dmesg` during the
soak. Orin does not expose the external hub's delivered current here, so the
electrical power margin remains unverified.

Soak telemetry from `tegrastats` (5-second samples): CPU core utilization
3–80%, RAM 1.75–3.98 GiB of 7.62 GiB, GR3D 0% in these samples, temperatures
47.3–49.8 °C. Topic telemetry had zero invalid IMU samples and no stale topic
windows. GPU utilization was not observed in this capture; this does not
change the existing Phase 1 TensorRT sample result.

Orin evidence fixed the startup call for the BNO055 executable (`ros2 run`,
not `ros2 launch`) and made the driver handle ROS Humble's
`ExternalShutdownException` without a second shutdown. Hand-wave cleanup now
checks `rclpy.ok()` before shutdown after SIGINT. Pose readiness tracks the
continuously published `/pose/wave_detected` status rather than conditional
debug images. Existing Ultralytics offline and Qt shutdown fixes remain.

ARM64 build evidence:

- Five packages (`layer1_bringup`, `mo_hinh`, `depth_obstacle_detector`,
  `robot_bringup`, `robot_ui`) built in 11.1 seconds in the isolated checkout.
- After the shutdown fix, `robot_ui` rebuilt successfully in 5.1 seconds.
- Startup tests: PC 14/14; Orin 14/14. Astra resolver tests: PC 8/8; Orin 8/8.
- `bno055_imu` and `hand_wave_detection` built on ARM64 after evidence-based
  shutdown fixes.
- Six modified launch files parsed with `ros2 launch ... --show-args`.
- Final logs: `/tmp/souta-m3-soak-final-startup.log`,
  `/tmp/souta-m3-soak-final-telemetry.log`,
  `/tmp/souta-m3-soak-final-tegrastats.log`, and the three
  `/tmp/souta-m3-imu-final-cycle-*.log` files.

The isolated checkout has placeholder LLM configuration, so the kiosk warned
that the API key is missing. Chat/voice service behavior was not accepted.
Kiosk startup and its ROS connection were observed in logs; no pixel-level UI
review was performed. USB enumeration verified device identity and topology,
not the electrical power margin of the hub.

## Hardware policy and BNO055 status

The installed BNO055 connected through Blinka on `/dev/i2c-7` (default
address `0x28`). `/imu/data` ran at 50 Hz with valid quaternion, gyro and
acceleration values. Calibration was `sys=0, gyro=3, accel=0, mag=0` in the
observed static mounting. Full calibration is **PENDING manual calibration**;
this acceptance did not move the robot or change sensor algorithms. For the
carrier header, J12 uses SDA pin 3, SCL pin 5 and GND pin 6. Use 3.3 V logic
and the breakout's specified power input.

References: [Orin Nano carrier board specification, J12](https://developer.nvidia.com/downloads/assets/embedded/secure/jetson/orin_nano/docs/jetson_orin_nano_devkit_carrier_board_specification_sp.pdf#page=25), [NVIDIA Orin I2C bus mapping discussion](https://forums.developer.nvidia.com/t/i2c-bus-number-changed-unexpectedly-on-jetson-orin-nano/326222).

## Reproduction

Build `bno055_imu` and `hand_wave_detection` in the isolated ARM64 checkout,
source Humble and the overlay, then run the command above with the verified
LiDAR by-path. Set the Orin X11 environment for kiosk testing. Keep the
Hoverboard out of the startup path; do not run Nav2 or enable the base
controller for this acceptance.

Do not use the current validation checkout's placeholder LLM environment as
production configuration. The inference models in this checkout are local
symlinks into existing Orin paths and were not copied or upgraded.
