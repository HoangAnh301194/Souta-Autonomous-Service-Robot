# M5.2A — Motion, Firmware & Protocol Audit

> Branch: `feature/system-packaging` · Baseline: `aa9d998` (PC/GitHub), `f5970d1` (Orin runtime)  
> Hoverboard power: **OFF** during audit · Read-only inspection (no Serial opened, no motor command sent, no firmware flashed)  
> Split: **Codex CLI** (`firmware/esp32_bridge/`, `firmware/hoverboard_foc/`) · **Antigravity** (baseline, ROS 2 drivers, protocol capture check, `/cmd_vel`, P0–P3 safety audit)

## 1. Kiến trúc thực tế

```text
Jetson Orin Nano (ROS 2 Humble)
  ├── Layer 1A (Sensors, active): sllidar_node -> scan_filter -> /scan -> rf2o -> /odom + TF odom->base_footprint, bno055 -> /imu/data
  └── Layer 1B (Motion, M5.2):    controller_manager (hoverboard_driver) <-> USB Serial 115200 (CP2102, /dev/hoverboard)
                                                                                 |
                                                             ESP32 Safety Bridge (Serial2 GPIO16/17 <-> STM32 PA2/PA3)
                                                                 ^           ^
                                                E-stop (GPIO4) --+           +-- RC Receiver (CH1=GPIO22 steer, CH2=GPIO23 speed)
                                                                                 |
                                                             Hoverboard STM32 FOC (USART2, BLDC motors)
```

Ưu tiên điều khiển thực tế trong firmware ESP32: **1. E-stop (`GPIO4`) → 2. RC Override (`CH1/CH2`) → 3. Orin ROS 2 (`/cmd_vel`)**.

## 2. Driver được lựa chọn

- **Chính thức (M5.2):** `src/hoverboard-driver-humble/` (`hoverboard_driver/hoverboard_driver`, `ros2_control` plugin). Hỗ trợ binary `0xABCD` (26 B), `0xACDC` (IMU), `0xABCE` (kettle), warm-up handshake 1.5s, xóa `DTR/RTS` sau `open()`.
- **Legacy (không dùng):** `src/layer1_bringup/layer1_bringup/esp_bridge_node.py` dùng regex text UTF-8 (`readline()`), không tương thích binary `0xABCD`.

## 3. Protocol Compatibility (`SerialFeedback` 26 bytes & `SerialCommand` 8 bytes)

- Both frames are contiguous **little-endian 16-bit words**, zero padding.
- `SerialCommand` (8 B): `start:u16 (0xABCD)`, `steer:i16`, `speed:i16`, `checksum:u16 = start ^ steer ^ speed`.
- `SerialFeedback` (26 B): `start:u16`, `cmd1:i16`, `cmd2:i16`, `speedR_meas:i16`, `speedL_meas:i16`, `wheelR_cnt:i16`, `wheelL_cnt:i16`, `left_dc_curr:i16`, `right_dc_curr:i16`, `batVoltage:i16`, `boardTemp:i16`, `cmdLed:u16`, `checksum:u16`.
- Đối chiếu frame thực tế từ Orin (`cd ab 00 00 00 00 00 00 00 00 00 00 00 00 f0 ff fe ff a7 0e 1e 01 00 00 7a a4`):
  - `batVoltage = 3751` → **`37.51 V`**, `boardTemp = 286` → **`28.6 °C`**, `left_dc_curr = -16` (`-0.16 A`), `right_dc_curr = -2` (`-0.02 A`), `speedR/L = 0/0`, `wheelR/L_cnt = 0/0`.
  - XOR checksum: `0xA47A == 0xA47A` (**MATCH = True**).
- `wheelR_cnt` / `wheelL_cnt`: cumulative count, wrap modulo **9000** (`0..8999`), không tràn `int16`.

## 4. Bảng thông số 3 tầng

| Tầng | Thông số xác minh từ source |
| --- | --- |
| **Orin** (`hoverboard_controllers.yaml`, `hoverboard_driver.cpp`) | `update_rate=50 Hz`, `publish_rate=50 Hz`, `cmd_vel_timeout=0.5 s`, `wheel_radius=0.08255` (xacro ghi `0.0825`), `wheel_separation=0.43`, `max_velocity=1.0 m/s`, `max_angular=1.5 rad/s`, `open_loop=false`. `write()` tự gửi `SerialCommand` định kỳ sau activate (0,0 nếu chưa có `/cmd_vel`). |
| **ESP32** (`firmware/esp32_bridge/src/main.cpp`) | USB `115200 8N1`, `Serial2` (`GPIO16 RX / GPIO17 TX`) `115200 8N1`. `RC_CH1_PIN=22` (steer `±40`), `RC_CH2_PIN=23` (speed `±95`), `RC_DEADBAND=40 µs` quanh `1500 µs`, `RC_TIMEOUT_MS=250 ms`, `SAFETY_TIMEOUT_MS=200 ms`, E-stop `GPIO4` active-low (không debounce/re-arm). **Không gửi** `RC_ACTIVE`/`ESTOP`/`RC_AVAILABLE` lên Orin. |
| **STM32** (`firmware/hoverboard_foc/`) | `VARIANT_USART` (USART2), FOC closed-loop speed mode, input `−1000…+1000`, `R = speed − 0.5×steer`, `L = speed + 0.5×steer`, `pwmr = -cmdR`, `pwml = cmdL`. `SERIAL_TIMEOUT=160` (~`0.8 s` ở loop 5 ms). Timeout → `OPEN_MODE` giảm về 0 (không xóa `enable`). Giới hạn mặc định: `15 A motor / 17 A DC-link`. Không có electric-brake/standstill-hold. |

## 5. Đường đi `/cmd_vel` hiện có

- `src/robot_ui/robot_ui/kiosk/ros_node.py:140` (`self.cmd_vel_pub`)
- `src/gui_v3.py:294` (`self.cmd_vel_pub`)
- `src/robot_mission_control/robot_mission_control/mission_controller_node.py:75` (`self.pub_cmd_vel`)
- `src/mo_hinh/launch/real_hw_hoverboard.launch.py:120` (remap `/hoverboard_base_controller/cmd_vel_unstamped` → `/cmd_vel`)

## 6. Phân loại vấn đề P0 / P1 / P2 / P3

| Mức | Vấn đề | Vị trí |
| --- | --- | --- |
| **P0** | E-stop chỉ gửi 1 frame zero qua UART; mất frame → target cũ giữ ~0.8s (STM32 watchdog). | `firmware/esp32_bridge/src/main.cpp:326–335` |
| **P0** | RC vượt qua `motor_locked` của Supervisor; không có interlock bit trong frame `0xABCD`. | `firmware/esp32_bridge/src/main.cpp:70–76,326–355` |
| **P1** | ESP32 reset khi Hoverboard ON có thể giữ target cũ ~0.8s. CP2102 DTR/RTS chỉ xóa *sau* `open()`. | `hoverboard_driver.cpp:411–433` |
| **P1** | Nhả E-stop / trả RC neutral không gửi zero frame và không yêu cầu re-arm; mất 1 kênh RC có thể giữ giá trị kênh kia. | `firmware/esp32_bridge/src/main.cpp:107–133,298–369` |
| **P1** | `hoverboard_driver.cpp` dùng `abs()` khi tính `hw_velocities_` (mất dấu chiều quay bánh). | `hoverboard_driver.cpp:585–586` |
| **P1** | `real_hw_hoverboard.launch.py` launch trùng LiDAR/IMU/`robot_state_publisher` và remap `/odom` + `enable_odom_tf: true` trùng RF2O. | `real_hw_hoverboard.launch.py`, `hoverboard_controllers.yaml` |
| **P2** | Orin không nhận telemetry `RC_ACTIVE`/`ESTOP`/`RC_AVAILABLE` từ firmware. | `firmware/esp32_bridge/src/main.cpp:373–384` |
| **P2** | `write()` tính PID (lỗi truyền `hw_velocities_[left_wheel]` cho cả bánh phải) rồi bỏ `(void)pid_outputs;`; `parametersCallback` gán nhầm `f` vào `pid_config.p`; `on_encoder_update` có dead check `0.2s` và biến `static`. | `hoverboard_driver.cpp:216,662–668,732–742` |
| **P2** | `hoverboard_driver.ros2_control.xacro` khai báo trùng `device`, sai `wheel_radius` (`0.0825` vs `0.08255`), khác tên joint; `real_hw_hoverboard.launch.py` fallback `~/ros2_ws/...`. | `hoverboard_driver.ros2_control.xacro`, `real_hw_hoverboard.launch.py` |
| **P3** | `esp_bridge_node.py` là legacy text parser. | `src/layer1_bringup/layer1_bringup/esp_bridge_node.py` |

## 7. Cần xác minh trên phần cứng thật (M5.2C / M5.2D)

- Firmware thực tế đang nạp trên ESP32 & STM32 có khớp hoàn toàn với repo không.
- DTR/RTS auto-reset khi mở Serial bằng `hoverboard_driver`.
- Chiều quay thực tế của bánh trái/phải và dấu `speedR_meas`/`speedL_meas`/`wheelR_cnt`/`wheelL_cnt` khi đẩy nhẹ / điều khiển RC.
- Thời gian dừng thực tế khi ngắt lệnh hoặc kích hoạt E-stop (treo bánh).

## 8. Kế hoạch tối thiểu M5.2B

1. Tạo `src/mo_hinh/launch/real_motion_only.launch.py` tách riêng Layer 1B (chỉ `controller_manager` + spawner, không trùng Layer 1A, không fallback `~/ros2_ws`, remap wheel odom → `/wheel/odom`, `enable_odom_tf: false`).
2. Sửa bug tối thiểu trong `src/hoverboard-driver-humble/hardware/hoverboard_driver.cpp` (bỏ `abs()`, sửa `pid_config.f`, sửa `pids[1]` dùng `right_wheel`, sửa `on_encoder_update` dead check).
3. Tích hợp Layer 1B (`motion`) vào `deploy/robot_startup.py` tách biệt Layer 1A (sensor), mặc định **motor-locked** (`ros_motion_authorized=False`), thêm telemetry `motion` vào `health.json`.
4. Kiểm thử mock offline + `deploy_update.sh` lên Orin (Hoverboard **OFF**).
