# SOUTA deployment acceptance

- Current milestone: M4.1B + M4.2B + Cold Boot USB Recovery (motor-locked, Option A keeping `three_astra.launch.py`). Branch `feature/system-packaging`, baseline `a5c4c9a`. Regression tests and 10-minute Orin soak test PASS; physical USB unplug/replug, hub PPPS live verification, reboot test, Hoverboard/Nav2, and manual IMU calibration remain PENDING.
- Phase 1 headless PASS. Runtime baseline `fb8f7cf`; Astra reproducibility fix and Orin retest `b3b39a5`. Phase 2 headless PASS from baseline `0304603`; product retest at `2b8a46e`.
- Orin checkout: `~/souta-phase1.dQsr78`, `feature/system-packaging` at `8f42085` plus the tested fixes published in `fb8f7cf`. Existing `~/ros2_ws` retains its branch and local edits.
- Baseline: Ubuntu 22.04.5, Humble, Python 3.10.12, L4T R36.4.7, CUDA 12.6.68, TensorRT 10.3.0, torch 2.8.0 with CUDA, NumPy 1.26.4. NVMe free space 37 GiB and available RAM 5.7 GiB at capture.
- PASS: approved rosdep APT transaction (two packages, zero upgrades/removals), final rosdep simulation (no transactions), and two isolated dependency setup runs with `--skip-pip --no-build --no-validate`. ARM64 build and validation run separately.
- PASS: cv_bridge BGR8 round trip; OpenCV V4L2 backend; RTMPose-S on ONNX Runtime CPU; YOLO TensorRT on CUDA (four detections on the sample). Installed NumPy, OpenCV, torch, TensorRT, ONNX Runtime and Ultralytics versions match baseline. The existing pip metadata conflicts remain.
- PASS: Astra fresh clone and recursive submodule update from GitHub and Orbbec at `b3b39a5`. The submodule used no Git object alternates. Astra pins `f7e71d9ce806e788cb48d8580aac2c778fba4214`. Source and SDK trees match the prior pin apart from the launch XML, which is preserved byte-for-byte in `mo_hinh`. The clone stayed clean after two dependency setup runs. Build and post-build checks passed in `~/souta-parent-accept.x60eB1`. The installed launch was parsed with `--show-args` and the submodule stayed clean.
- DEFERRED TO PHASE 3/4: all peripheral and physical safety checks. SSH showed no matching robot process/service or holder of the hoverboard serial port. No robot launch or motor action was performed.
- PASS: 27 packages built on ARM64 in 7m58s and all 27 resolved from the isolated overlay; final validator exited 0 with 33 PASS, 6 WARN, 0 FAIL. Astra retest also built 27 packages in 8m16s with 33 PASS, 6 WARN, 0 FAIL. A local snapshot check verified 100 operational files. Astra retest logs: `/tmp/souta-astra-parent-audit.log`, `/tmp/souta-astra-github-fresh.log`, and `/tmp/souta-astra-parent-build.log`. Phase 2 coverage is recorded below. Logs: `/tmp/souta-orin-rosdep-apt.log`, `/tmp/souta-orin-setup-repeat.log`, `/tmp/souta-orin-build.log`, `/tmp/souta-orin-yolo.log`, `/tmp/souta-orin-ai-headless.log`, `/tmp/souta-orin-astra-repro.log`.

## Phase 1 checklist (24/25)

### Git & Baseline

- [x] Xác nhận branch và commit trên PC/Orin
- [x] Kiểm tra dirty working tree
- [x] Thu thập Ubuntu, ROS, Python, L4T
- [x] Thu thập CUDA, TensorRT, PyTorch
- [x] Thu thập OpenCV, NumPy, ONNX Runtime
- [x] Kiểm tra SSD và RAM
- [x] Bảo toàn dữ liệu local bằng checkout riêng

### Pre-install

- [ ] Xác minh robot đã dừng an toàn (physical check deferred to Phase 3/4)
- [x] Kiểm tra Git submodule
- [x] Chạy dry-run
- [x] Chạy validation trước setup
- [x] Review toàn bộ WARN/FAIL (overlay và 11 ROS package chưa có vì checkout chưa build; rosdep chưa cài; pin L4T còn trống; hai cảnh báo GPU; thiếu cấu hình LLM/voice, 9router và ba model trong checkout)
- [x] Xác nhận installation plan

### Installation

- [x] Cài đặt dependencies
- [x] Build workspace ARM64
- [x] Kiểm tra ROS package resolution
- [x] Kiểm tra Python runtime imports sau setup
- [x] Kiểm tra PyTorch CUDA sau setup
- [x] Kiểm tra TensorRT và OpenCV/GStreamer sau setup (headless inference and V4L2 backend; live frame capture deferred)

### Acceptance

- [x] Chạy setup lần thứ hai (dependency steps with preprovisioned pip; build separately)
- [x] Đối chiếu baseline trước/sau
- [x] Bổ sung Jetson version pin
- [x] Xác minh dữ liệu local không thay đổi (100 config, map and model files verified against the retest snapshot)
- [x] Cập nhật báo cáo nghiệm thu
- [x] Commit và push

## Phase 2 checklist (28/28)

### Implementation Review

- [x] Review update.sh, status.sh, rollback.sh
- [x] Kiểm tra state management
- [x] Kiểm tra package selection
- [x] Kiểm tra deployment lock
- [x] Chạy test suite hiện có

### Functional Testing

- [x] No new commit
- [x] Documentation-only update
- [x] Python package update
- [x] C++ package update
- [x] ROS interface và downstream
- [x] Package add/delete/rename
- [x] Dependency và submodule update
- [x] Dry-run

### Failure & Recovery

- [x] Dirty working tree
- [x] Network failure
- [x] Build failure
- [x] Interrupted deployment
- [x] Concurrent deployment
- [x] A → B fail → C
- [x] Partial build artifacts recovery
- [x] Rollback và validation
- [x] Bảo toàn dữ liệu local

### Jetson Acceptance

- [x] Update thực tế qua SSH
- [x] Đối chiếu selective build với incremental build (Orin median 9.57 s vs 34.94 s, 2 vs 27 packages)
- [x] Xác minh workspace sau update
- [x] Kiểm thử rollback an toàn (27 packages rebuilt at 2b8a46e; Astra f7e71d9)
- [x] Cập nhật báo cáo nghiệm thu
- [x] Commit và push

PC and Orin each passed 41 assertions and a real ROS/colcon fixture with
compiler failure, interface propagation, add/delete/rename and rollback.
The Orin product update, benchmark and clean rollback passed. Post-rollback
validation returned 34 PASS, 5 WARN, 0 FAIL. Package inventories and local
config, map and model checksums matched.
Logs: `/tmp/souta-phase2-pc-final-real.log`,
`/tmp/souta-phase2-orin-product-retest.log`,
`/tmp/souta-phase2-orin-product-final.log`, `/tmp/souta-phase2-orin-fixture.log`,
and `/tmp/souta-phase2-orin-integrity.log`.

## M3 startup status

- PASS: three startup/shutdown cycles and two-minute Orin soak with `--enable-imu`; no ROS nodes remained after shutdown.
- PASS: IMU 49.8–50.1 Hz, LiDAR 7.6–7.9 Hz, RF2O 7.4–7.9 Hz, three Astra depth streams 20.7–28.2 Hz, AI RGB 6.2–8.3 Hz, YOLO tracking 3.2–4.4 Hz, RTMPose wave status 3.2–4.2 Hz, backend about 2 Hz.
- PASS: no USB disconnect/reset or power event in privileged kernel log; mic PCM capture and low-volume playback call succeeded; X11 forwarding opened the existing IMU viewer.
- WARN: BNO055 read and publish correctly but calibrates `sys=0, gyro=3, accel=0, mag=0`; manual calibration remains pending. GPU GR3D remained 0% in the two-minute sample, so runtime GPU activity is unverified here.
- SKIP: RGB ROS streams for front/rear Astra (existing launch disables color); external USB hub delivered current cannot be measured from Orin; acoustic output not checked with a microphone.
- PENDING: Hoverboard controller and Nav2 motor test; no motor command was sent.
- Fixes from logs: run BNO055 via `ros2 run`; handle ROS external shutdown in BNO055 and hand-wave nodes; use continuous `/pose/wave_detected` for RTMPose readiness.
- Evidence and reproduction: [`M3_STARTUP.md`](M3_STARTUP.md); final telemetry `/tmp/souta-m3-soak-final-telemetry.log`.

## M4.1–M4.3 acceptance status (motor-locked)

- **M4.1 — Health Monitoring (`deploy/robot_startup.py`):** PASS. Reuses `robot_startup.py` readiness/supervisor (keeps `robot_system_monitor` focused on `/robot_status` without process control). Tracks `HEALTHY`, `DEGRADED`, `RECOVERING`, `FAILED`, `DISABLED` per stage and writes atomic `health.json`. Skipped/disabled modules report `DISABLED`; `EVENT_TOPICS` exemption prevents false stale faults on irregular event topics; clean kiosk exit (`0`) transitions to `DISABLED`.
- **M4.2 — Auto Recovery (`deploy/robot_startup.py`):** PASS. Restarts only the failed module and affected dependents (topological restore `cameras` → `yolo` → `pose`), waits for `--recovery-cooldown` (default `2.0s`), resets cached readiness timestamps before restart (`Readiness.reset()`), retries up to `--max-retries` (default `3`), resets retries after stability window, and isolates exhausted modules as `FAILED` while keeping unrelated stages alive. No global USB reset or motor enablement.
- **M4.3 — Systemd (`deploy/systemd/`):** PASS (reboot pending confirmation). Added `souta-robot.service`, `start-guarded.sh`, `install_service.sh`, `test_systemd.sh`, and [`M4_SYSTEMD.md`](M4_SYSTEMD.md). Reuses `.deploy/deploy.lock` and `.deploy/state.env` (`LAST_BUILD_STATUS`), checks ROS underlay/overlay, loads GNOME/GDM session env via `systemctl --user show-environment` for PyQt5, enforces single session (`start.lock` + launcher lock), uses `KillMode=control-group` / `TimeoutStopSec=25` / `SIGTERM`, and stays `disabled` unless `--enable` is passed.
- **Cross-review (Antigravity + Codex CLI):** Fixed 3 critical issues found in review (`supervise()` stale snapshot double-scheduling, `Readiness.reset()` old-timestamp pass, suspended dependent stranding) plus clean kiosk exit, `health.json` retry updates, and `"$@"` forwarding in `start-guarded.sh`.
- **Verification:**
  - PC: `py_compile` PASS, `test_robot_startup.py` **22/22 PASS**, `test_systemd.sh` PASS (`systemd-analyze verify` PASS), `shellcheck` PASS.
  - Orin (`orin@192.168.100.107`, `~/souta-parent-accept.x60eB1`, `~/ros2_ws` untouched): `test_robot_startup.py` **22/22 PASS**, `test_systemd.sh` PASS, `souta-robot.service` installed **`disabled`**.
  - Live service: duplicate `start` kept `MainPID=5585`; all 9 stages reached `HEALTHY`; `LOCKED` kept Hoverboard/base controller/mission offline.
  - Live sensor fault injection (`kill -9 bnoneko` PID `6451`): `imu: HEALTHY -> RECOVERING [retries=1/3] -> HEALTHY` (PID `6908`), later reset to `0/3` (`stable`); `sllidar_node` (`6372`), `yolo_node` (`6706`), `system_monitor_node` (`6843`) untouched.
  - Live AI fault injection (`kill -9 yolo_node` PID `6706`): detected stale `/yolo/tracking`, stopped `pose` + `yolo`, `yolo: HEALTHY -> RECOVERING [retries=1/3] -> HEALTHY` (PID `6974`), `pose: HEALTHY -> DEGRADED -> RECOVERING -> HEALTHY` (PID `7041`); `sllidar_node` (`6372`), `system_monitor_node` (`6843`), `bnoneko` (`6908`) untouched.
  - Lifecycle: `restart` moved `MainPID 5585 -> 7126` (`active`); `stop` returned `inactive`, `enabled=disabled`, lingering processes `NONE`.
- **Pending:** Orin reboot test (requires explicit user confirmation before rebooting) and enabling autostart only after acceptance.

## M4.1B + M4.2B acceptance status (Option A, motor-locked)

- **Design (Option A):** Kept `three_astra.launch.py` unchanged (avoids OpenNI semaphore mismatch with `device_num`). Added passive `deploy/device_diagnostics.py` (sysfs/symlink/`/proc/asound`, zero TTY/I²C/OpenNI/ALSA contention, `dmesg` rate-limited to 30s with non-root `WARN` fallback), integrated connection-aware recovery and per-topic Hz into `deploy/robot_startup.py` (`health.json` extended backward-compatibly with `"devices"` and `"warnings"`), and extended Kiosk Admin `System Status -> ROS 2 System` for `1024x600` (background `Quét lại` thread, Vietnamese hints, multi-USB warning banner, detail dialog).
- **Cross-review (Antigravity + Codex CLI):** Fixed enabled-camera recovery gate, dependent ordering when `waiting_reconnect`, `ai_rgb` sharing physical USB with `astra_ai` (avoids false multi-USB warning), `COMM_OK` suppression on disconnected devices, `rate_hz` reset to `0.0`, `dmesg` rate-limit (30s), and initial `poll(force=True)` after preflight.
- **PASS thực tế (PC & Orin `~/souta-parent-accept.x60eB1`, `~/ros2_ws` untouched):**
  - PC: `py_compile` PASS, `deploy/tests` **27/27 PASS**, `test_systemd.sh` PASS, `robot_ui` pytest **24/24 PASS**, `colcon build --packages-select robot_ui --symlink-install` PASS.
  - Orin: `colcon build robot_ui` PASS (`3.93s`), `deploy/tests` **27/27 PASS**, `test_systemd.sh` PASS, `robot_ui` pytest **24/24 PASS** (`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`).
  - Live `health.json`: `astra_front` `CONNECTED` (`24.81 Hz`), `astra_rear` `CONNECTED` (`21.23 Hz`), `astra_ai` `CONNECTED` (`27.13 Hz`), `ai_rgb` `CONNECTED` (`5.60 Hz`), `lidar` `CONNECTED` (`7.28 Hz`), `bno055` `CONNECTED` `/dev/i2c-7` (`48.43 Hz`), `hoverboard` `CONNECTED`/`DISABLED` (motor-locked), `audio_mic` `CONNECTED`/`WAITING` (busy capture detected passively), `audio_speaker` `CONNECTED`.
  - Live fault injection (`kill -9 bnoneko` PID `9439`): recovered to PID `9820` (`RECOVERING [retries=1/3] -> HEALTHY`), `sllidar_node` (`9360`) untouched; `kiosk.log` 0 errors; `stop` returned `inactive`, `enabled=disabled`, 0 lingering processes.
  - Supervisor overhead (56s sample during bring-up): `robot_startup.py` RSS `74.9 MB` (`0.9%` RAM), CPU `28.9%` (includes ROS image/depth readiness callbacks).
- **PASS giả lập (`deploy/tests/test_device_diagnostics.py`):** USB disconnect/reconnect with changed `devpath`, wrong serial `IDENTITY_MISMATCH`, multi-USB simultaneous drop warning (explicitly noting current is unmeasured), `dmesg` permission denied `WARN`, connection-aware wait-reconnect without burning retries.
- **WARN:** Non-root `dmesg` reports `Không có quyền đọc kernel log (dmesg)` (graceful, does not block operation); `audio_mic` capture currently held by another process (`WAITING`).
- **PENDING:** Physical USB unplug/replug test (requires user hands-on confirmation), Orin reboot test, live PPPS VBUS measurement, and Hoverboard/Nav2/manual IMU calibration.

## Cold Boot USB Recovery & 10-minute Orin soak test

- **Cold Boot USB Recovery (`deploy/robot_startup.py`, `src/robot_ui/.../startup_health.py`, `theme.py`):**
  - Added explicit `STATE_MISSING` distinguishing expected hardware absent at cold boot (`lidar`, 0/3 or 2/3 `cameras`, `{role}-obstacles` when YAML exists, `yolo`/`pose` when models exist) from intentionally `DISABLED` (`--headless`, IMU without `--enable-imu`, missing config/model, Hoverboard motor-locked).
  - Added `_check_late_discovery()`: records specs and keeps missing stages in `waiting_reconnect`; updates `lidar_port` or expands `camera_args` (`enable_<role>=true` / `enable_ai_rgb=true` + topics) when missing hardware arrives late, then restores dependents in topological order.
- **USB topology & PPPS audit (read-only on Orin, `/usr/sbin/uhubctl` present):**
  - Hub `1-1` (`05e3:0608`, external 3-Astra hub): `0x00e0` **Ganged** — CANNOT cut per-port VBUS.
  - Hub `1-2.1` (`214b:7250`): `0x00e0` **Ganged** — CANNOT cut per-port VBUS.
  - Hub `1-2` (`0bda:5489`, Touch/LiDAR/Hoverboard): descriptor declares `0x00a9` (`ppps`); **unverified** whether physical VBUS actually cuts (no power-cycle performed).
  - Internal camera hubs `1-1.1`, `1-1.2`, `1-1.3` (`05e3:0608`): descriptor declares `0x00ed` (`ppps`); **unverified** in hardware.
  - Empty USB 3.0 hub `2-1` (`0bda:0489`): descriptor declares `0x0009` (`ppps`); **unverified**.
- **AI RGB throttle fix (`src/mo_hinh/scripts/resilient_camera_node.py`):** Only enables software frame throttling when `actual_fps > target_fps * 1.2` (avoids dropping jittered 15 fps frames).
- **PASS thực tế:**
  - PC & Orin: `deploy/tests` **29/29 PASS** (includes cold-boot missing LiDAR & 2/3 Astra late discovery), `test_systemd.sh` PASS, `robot_ui` pytest **24/24 PASS**, `colcon build mo_hinh` PASS (`0.62s` PC / `0.44s` Orin).
  - **10-minute Orin soak (`/tmp/souta-m4-coldboot-soak.log`, `session-b0myaxb3`, `MainPID=11218`, `10m56s`):** All 9 modules stayed `HEALTHY`, `retries=0`, `disconnect_count=0`; `DMESG_USB=NO_USB_ERRORS`; `stop` returned `inactive`, `enabled=disabled`, `LINGERING=NONE`.
  - Steady rates during soak: `bno055` `49.1–50.3 Hz`, `lidar` `7.65–7.74 Hz`, `astra_front` `27.52–32.00 Hz`, `astra_rear` `26.90–31.56 Hz`, `astra_ai` `19.05–31.47 Hz`, `ai_rgb` `6.98–8.97 Hz`.
  - Overhead: `robot_startup.py` RSS `73.5 MB` (`0.9%` RAM, flat `+56 KB` over 5 min), CPU `40.5–41.0%`; system RAM `4057–4102 MB` used (`~3.2 GiB` available).
- **PASS giả lập:** Cold-boot missing LiDAR late discovery + port update; 2/3 Astra cold boot late discovery of 3rd camera updating `enable_rear=true` and topics.
