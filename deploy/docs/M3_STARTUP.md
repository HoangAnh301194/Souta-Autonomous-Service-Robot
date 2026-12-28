# M3 — one-command startup acceptance

## Scope and result

The candidate is based on `8320b83` on `feature/system-packaging`. Startup is
accepted for the sensor, perception, backend and kiosk path with the base
controller held offline. Full Hoverboard motion and Navigation acceptance is
deferred until it is explicitly authorized and can be tested with the drive
mechanically secured. No motor command was sent in this acceptance.

`./deploy/start.sh` owns one ROS session, checks for duplicate ROS publishers,
probes stable USB identities, waits for live data before starting consumers,
and stops only its child process groups. `--headless` omits the kiosk while
keeping the sensor/perception path. `--check` probes devices and exits without
starting launch files. Missing optional ESP/drive or IMU does not block the
backend; missing LiDAR or a camera isolates only dependent stages. Navigation
and mission services remain disabled in every M3 startup mode.

## Orin evidence

Target: `orin@192.168.100.107`, isolated checkout
`~/souta-parent-accept.x60eB1`, ROS 2 Humble, ARM64. The operational
`~/ros2_ws` was not changed.

Commands:

```bash
./deploy/start.sh --check
./deploy/start.sh --timeout 22
```

For the kiosk run, the active X11 session was supplied with `DISPLAY=:0` and
its existing Xauthority file. The run reached live `/scan` and `/odom`, all
three Astra depth streams, AI RGB, front/rear obstacle outputs, YOLO tracking,
RTMPose debug output and `/robot_status`. Kiosk connected to backend status.
The log reported `Navigation not ready`; no base controller, mission service,
or Hoverboard launch ran. SIGINT stopped the kiosk first and then the owned
launches. No ROS nodes or M3 launch processes remained afterward.

The initial real run exposed two issues. Ultralytics performed a blocking DNS
online check at import on this network, so the startup now sets
`YOLO_OFFLINE=true` only for the YOLO and pose child processes. Qt received
SIGINT as `KeyboardInterrupt` and left a worker running, so managed kiosk
shutdown now closes the window before ROS teardown. Retest passed with clean
Qt exit and empty ROS graph after shutdown.

ARM64 build evidence:

- Five packages (`layer1_bringup`, `mo_hinh`, `depth_obstacle_detector`,
  `robot_bringup`, `robot_ui`) built in 11.1 seconds in the isolated checkout.
- After the shutdown fix, `robot_ui` rebuilt successfully in 5.1 seconds.
- Startup tests: PC 10/10; Orin 10/10. Astra resolver tests: PC 8/8; Orin 8/8.
- Six modified launch files parsed with `ros2 launch ... --show-args`.
- Full Orin startup log: `/tmp/souta-m3-startup-final.log`; owned stage logs
  are under `/tmp/souta-startup-1000/session-q4mrisgp/`.

The isolated checkout has placeholder LLM configuration, so the kiosk warned
that the API key is missing. Chat/voice service behavior was not accepted.
Kiosk startup and its ROS connection were observed in logs; no pixel-level UI
review was performed. USB enumeration verified device identity and topology,
not the electrical power margin of the hub.

## Hardware policy and BNO055 audit

The BNO055 is not fitted. `enable_imu:=false` is explicit and absence is not a
startup failure. The driver in `src/bno055_imu/bno055_imu/bno0555.py` uses
Adafruit Blinka `board.SCL`/`board.SDA` with `busio.I2C`, then constructs
`BNO055_I2C` without an address override (default `0x28`). On this Orin image,
Blinka maps that pair to `/dev/i2c-7`. The carrier-board header is J12: SDA pin
3, SCL pin 5, and GND pin 6. Use 3.3 V logic and follow the fitted breakout's
power requirements. No sensor was present, so no I2C transaction was attempted.

References: [Orin Nano carrier board specification, J12](https://developer.nvidia.com/downloads/assets/embedded/secure/jetson/orin_nano/docs/jetson_orin_nano_devkit_carrier_board_specification_sp.pdf#page=25), [NVIDIA Orin I2C bus mapping discussion](https://forums.developer.nvidia.com/t/i2c-bus-number-changed-unexpectedly-on-jetson-orin-nano/326222).

## Reproduction

Build the five packages above in an isolated ARM64 checkout, source Humble and
the workspace overlay, and run the test commands above. For an actual sensor
run, set the X11 environment only when kiosk display testing is intended. Keep
the Hoverboard disconnected from the startup path; do not run Nav2 or enable
the base controller for this acceptance.

Do not use the current validation checkout's placeholder LLM environment as
production configuration. The inference models in this checkout are local
symlinks into existing Orin paths and were not copied or upgraded.
