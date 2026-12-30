# M5.1 — Unified Robot Supervisor & Operation Mode Management

> Branch: `feature/system-packaging` · Baseline: `817d89d` (`v1.0.0-m4`) · Runtime commits: `24c1bb6`, `f5970d1`  
> Platform: Jetson Orin Nano, Ubuntu 22.04, ROS 2 Humble · Safety: **motor-locked** (no Hoverboard/ESP32 drive bridge, no Nav2 motor actuation)

## 1. Kiến trúc trước và sau M5.1

- **Trước M5.1:** `souta-robot.service` → `deploy/robot_startup.py` quản lý sensor/perception/backend/kiosk, còn Kiosk UI (`ros_node.py`) chỉ chặn launch trùng qua `SOUTA_STARTUP_STOP_FILE` hoặc tự gọi `ros2 launch` độc lập khi chạy standalone.
- **Sau M5.1:** `deploy/robot_startup.py` là **owner duy nhất** của toàn bộ lifecycle ROS 2. Kiosk gửi lệnh bất đồng bộ qua dịch vụ `std_srvs/srv/Trigger` dưới `/supervisor/*` và đồng bộ trạng thái thực tế từ `health.json` / `/supervisor/status`.

## 2. Mapping 5 Layer & System Core

| Nhóm | Stage nội bộ | Launch / Executable | Ghi chú M5.1 |
| --- | --- | --- | --- |
| **System Core** | `kiosk`, `backend` (`enable_mission:=false`) | `robot_ui/kiosk.launch.py`, `robot_bringup/backend.launch.py` | Luôn giữ sống; `layer5/stop` trả `CORE_PROTECTED` |
| **Layer 1 — Hardware** | `lidar`, `imu` | `layer1_bringup/layer1.launch.py sensor_only:=true`, `bno055_imu/bnoneko` | `PARTIAL` (`motion_locked`: Hoverboard/ESP offline) |
| **Layer 2 — Localization & Nav** | `localization` | `mo_hinh/real_localization_nav2.launch.py` | Không bật motor actuation trong M5.1 (`BLOCKED_BY_SLAM` / `MAP_NOT_CONFIGURED` / `MOTION_LOCKED`) |
| **Layer 3 — SLAM Mapping** | `slam` | `mo_hinh/real_slam.launch.py use_rviz:=false` | Tái sử dụng LiDAR/RF2O đang chạy, không launch lại hardware |
| **Layer 4 — Perception** | `cameras`, `front-obstacles`, `rear-obstacles`, `yolo`, `pose` | `three_astra.launch.py`, `dual_camera_obstacles.launch.py`, `ai_perception.launch.py`, `hand_wave_detection.launch.py` | Giữ nguyên late discovery & recovery M4 |
| **Layer 5 — Mission Control** | `backend` | `robot_bringup/backend.launch.py enable_mission:=false` | `PARTIAL` (`motion_locked`: nhóm mission bị khóa) |

## 3. Dependency Graph

```text
souta-robot.service
  └── robot_startup.py (Supervisor + Diagnostics + /supervisor/*)
        ├── System Core: kiosk, backend (support)
        ├── Layer 1 (Sensors): lidar (/scan, /odom), imu (/imu/data)   [Motion HW: LOCKED]
        ├── Layer 4 (Perception): cameras -> front/rear obstacles, yolo -> pose
        ├── Layer 3 (SLAM_MAPPING): slam (/map, map->odom)  [requires lidar]
        └── Layer 2 (NAVIGATION): localization               [LOCKED in M5.1]
```

## 4. Operation Mode State Machine

- `NAVIGATION` (mặc định Product Mode): Giữ L1 sensors + L4 perception + System Core; dừng `slam` nếu đang chạy; kiểm tra default map từ `--default-map` / `SOUTA_DEFAULT_MAP` / `~/.config/souta/supervisor_map.json` (không tự chọn map ngẫu nhiên, không tự bật SLAM).
- `SLAM_MAPPING`: Dừng L2 nếu có, xác minh `lidar` đang chạy, khởi chạy `slam` và theo dõi `/map`. Nếu thất bại → rollback sạch `slam`, đặt `desired_mode=actual_mode=MAINTENANCE`, `transition_state=FAILED`.
- `MAINTENANCE`: Giữ System Core & Kiosk, dừng `slam`/`localization`, cho phép Admin/Dev start/stop/restart từng Layer hợp lệ.

## 5. ROS 2 Services & Telemetry Mới

- **Services (`std_srvs/srv/Trigger` trên node `souta_startup_readiness`):**
  - `/supervisor/status` → JSON trạng thái đầy đủ
  - `/supervisor/mode/navigation`, `/supervisor/mode/slam_mapping`, `/supervisor/mode/maintenance`
  - `/supervisor/layer/<layer1..layer5>/{start,stop,restart}`
- **`health.json` (tương thích ngược M4):** Giữ nguyên `updated_at`, `modules`, `devices`, `warnings`; bổ sung `desired_mode`, `actual_mode`, `transition_state`, `motor_locked`, `active_map`, `localization_status`, `navigation_readiness`, `layers`, `last_error`.

## 6. Hướng dẫn Admin (Kiosk)

- Mở **System Status → ROS 2 System & Tiến Trình**:
  - Card **Operation Mode** hiển thị chế độ mong muốn/thực tế, bản đồ, định vị, trạng thái motor lock và 3 nút `NAVIGATION` / `SLAM_MAPPING` / `MAINTENANCE`.
  - 5 dòng Layer phản ánh trực tiếp trạng thái từ Supervisor (ví dụ L1 `PARTIAL / motion_locked`, L4 `RUNNING`, L2 `BLOCKED_BY_SLAM`).
- **Tạo/Quét bản đồ:** Bấm `SLAM_MAPPING` (Supervisor tự giữ L1/L4 và bật `slam_toolbox`). Khi xong bấm `NAVIGATION` để dừng `slam_toolbox` sạch.

## 7. Hướng dẫn Developer

- Kiểm tra trạng thái: `ros2 service call /supervisor/status std_srvs/srv/Trigger "{}"`
- Chuyển mode qua CLI: `ros2 service call /supervisor/mode/slam_mapping std_srvs/srv/Trigger "{}"`
- Debug từng Layer khi cần: `ros2 service call /supervisor/layer/layer4/restart std_srvs/srv/Trigger "{}"`
- Dùng `./deploy/mode.sh developer` nếu cần mở Ubuntu Desktop/RViz2/GUI V3 (nhớ kiểm tra `souta-robot.service` trước để tránh tranh chấp phần cứng).

## 8. Kết quả kiểm thử

### PC (Unit / Mock / Build)
- `deploy/tests` (`unittest discover`): **48/48 PASS** (bao gồm 20 bài `test_supervisor_modes.py`, M4 `test_robot_startup.py`, `test_device_diagnostics.py`).
- `deploy/tests/test_systemd.sh`: **11/11 PASS**.
- `robot_ui` offscreen tests (`test_kiosk_startup_health.py` + `test_kiosk_system_status_redesign.py` với ROS sourced): **29/29 PASS**.
- `colcon build --packages-select robot_ui --symlink-install`: **PASS (1.36s)**.
- *Ghi chú pre-existing:* `test_scenario_14_apply_localization_map_passes_map_graph` trong `test_kiosk_performance_optimization.py` fail từ baseline `HEAD` (`817d89d`) do test double `DummyRosNode` thiếu `_startup_owns_layers`.

### Orin Runtime (Motor-locked, `f5970d1`)
- Deployment qua `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 bash deploy/deploy_update.sh --health-timeout 90`: **PASS** (selective build `robot_ui` `4.08s`, `14/14` wakeup tests `1.59s`, `souta-robot.service` active/enabled, `workspace=MATCH`).
- 9/9 modules `HEALTHY`, 19/19 `/supervisor/*` services hoạt động, `motor_locked=True`, không có tiến trình Hoverboard/ESP32.
- `/scan` (1 publisher: `scan_to_scan_filter_chain`), `/odom` (1 publisher: `rf2o_laser_odometry`, 1 PID duy nhất), `/cmd_vel` (1 publisher: `robot_ui_kiosk_process`, không có subscriber motor).
- **3 chu kỳ chuyển mode thực tế:**
  - Cycle 1: `NAV → SLAM` **7.02s** (`/map` pub=1, `slam_toolbox`=1, `layer2=BLOCKED_BY_SLAM`); `layer5/stop` giữ sống `backend` + `kiosk`; `layer2/start` bị chặn; `SLAM → NAV` **0.50s** (`slam_toolbox`=0).
  - Cycle 2: `NAV → SLAM` **5.52s**; `SLAM → NAV` **0.50s**.
  - Cycle 3: `NAV → SLAM` **7.02s**; `SLAM → NAV` **0.50s**.
- RAM trước/sau 3 chu kỳ: `2977 → 2986 MiB / 7619 MiB` (**+9 MiB**); load avg `3.44 → 3.22`.

## 9. Các lỗi đã phát hiện & sửa qua Cross-Review Codex CLI

1. **Duplicate start trên stage `DEGRADED`:** Guard `_start_stage_managed()` giờ kiểm tra mọi process đang sống trong `self.children` và xóa `recovery_queue`/`waiting_reconnect`.
2. **Recovery bật lại stage đã tắt:** `layer3/stop` luôn hủy retry queued; `_restore_dependents()` và `supervise()` bỏ qua mọi stage trong `manually_stopped`.
3. **`layer5/stop` tắt nhầm System Core:** Bảo vệ `backend.launch.py` (`CORE_PROTECTED`) khi chưa tách riêng process mission.
4. **Fallback `SLAM_MAPPING` lỗi vẫn kẹt `desired_mode=SLAM_MAPPING`:** Reset cả `desired_mode` và `actual_mode` về `MAINTENANCE`.
5. **`layer3/restart` bị dính `NO_OP`:** Reset `actual_mode` trước khi restart `slam`.
6. **Chặn command trùng trong queue:** Reject `BUSY` nếu queue chưa rỗng hoặc đang `TRANSITIONING`.
7. **`stop()` pop handle trước khi kill xong:** Chỉ `pop` sau khi `stop_group()` hoàn tất.
8. **`startup_health.py` thiếu state `"STOPPED"`:** Đã thêm vào `VALID_M4_STATES`.

## 10. Phân loại tổng kết

- **PASS:** Supervisor core, `/supervisor/*` Trigger API (19 services), `health.json` M5 schema, Kiosk Operation Mode card & layer sync, cross-review fixes, PC tests (48/48 + 11/11 + 29/29), Orin `deploy_update.sh`, 3× real `NAV ↔ SLAM` cycles, zero orphan `slam_toolbox`, System Core protection, motor-locked invariant.
- **WARN:** `ros2 node list` có warning DDS discovery thoáng qua với `/rf2o_laser_odometry` nhưng `ps aux` và `ros2 topic info -v /odom` xác nhận chỉ có đúng 1 tiến trình/publisher. `test_scenario_14` trong `test_kiosk_performance_optimization.py` là lỗi test-double tồn tại từ baseline `817d89d`.
- **DEFERRED TO M5.2+:** Kích hoạt Hoverboard/ESP32 drive bridge, AMCL/Nav2 motion actuation thực tế, kiểm thử lưu/load map bằng di chuyển robot vật lý, tách process mission ra khỏi `backend.launch.py`, và nghiệm thu Initial Pose trên sàn thật.
