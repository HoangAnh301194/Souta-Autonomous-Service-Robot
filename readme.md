# Souta Autonomous Service Robot (ROS 2 Humble)

Hệ thống phần mềm robot dịch vụ tự hành Souta (PTIT): điều hướng tự hành (Nav2 / SLAM Toolbox), nhận diện người & vẫy tay (3 Camera Astra Pro + YOLO11 TensorRT + RTMPose), backend nhiệm vụ (Behavior Tree) và giao diện Kiosk cảm ứng (PyQt5 + Voice/LLM/RAG).

- **Nhánh làm việc chính:** `main` 
- **Môi trường mục tiêu:** Ubuntu 22.04, ROS 2 Humble, Python 3.10.

---

## 1. Setup & Build Workspace

Mọi dependencies hệ thống, gói ROS 2, thư viện Python và git submodules đã được gom trong thư mục [`deploy/`](deploy/).

```bash
export WS="$(git rev-parse --show-toplevel 2>/dev/null || echo $PWD)"
cd "$WS"

# 1. Xem trước các bước và gói còn thiếu (không cài thật)
./deploy/setup.sh --dry-run --skip-sim --skip-opencv-pip

# 2. Cài đặt trên Jetson Orin (bỏ Gazebo, giữ OpenCV/GStreamer hệ thống)
./deploy/setup.sh --skip-sim --skip-opencv-pip

# 3. Cài đặt trên PC / Laptop dev (có Gazebo & RViz)
./deploy/setup.sh
```

> **Lưu ý:** `setup.sh` chỉ **kiểm tra tương thích** JetPack / CUDA / TensorRT theo [`deploy/dependencies/jetson_versions.env`](deploy/dependencies/jetson_versions.env), không tự động nâng cấp.

Sau khi build, source môi trường ở mỗi terminal mới:

```bash
source /opt/ros/humble/setup.bash
source "$WS/install/setup.bash"
```

---

## 2. Quick Start

### A. Vận hành Robot thật (4 terminal)

```bash
# Terminal 1 — Hardware & Odometry
ros2 launch mo_hinh real_odom.launch.py odom_source:=esp

# Terminal 2 — Localization & Nav2 (AMCL)
ros2 launch mo_hinh real_localization_nav2.launch.py \
  localization_mode:=amcl use_sim_time:=false use_rviz:=false

# Terminal 3 — Robot Backend
ros2 launch robot_bringup backend.launch.py

# Terminal 4 — Kiosk UI (Jetson fullscreen)
ros2 launch robot_ui kiosk.launch.py
```

Trên Laptop / PC dev, mở UI dạng cửa sổ:

```bash
ros2 launch robot_ui kiosk.launch.py windowed:=true hide_cursor:=false
```

### B. AI Pipeline (3 Camera + YOLO11 TensorRT + RTMPose)

```bash
# Cách 1: Chạy 1 script duy nhất
bash start_person_following.sh

# Cách 2: Chạy rời từng launch (tham số mặc định)
ros2 launch mo_hinh three_astra.launch.py
ros2 launch yolo_bringup yolo.launch.py
ros2 launch hand_wave_detection hand_wave_detection.launch.py
```

### C. Mô phỏng Gazebo

```bash
ros2 launch mo_hinh virtual_robot_gazebo.launch.py
ros2 launch mo_hinh virtual_slam.launch.py
```

---

## 3. Quy tắc an toàn & Dừng khẩn cấp

- Robot thật luôn dùng `use_sim_time:=false`.
- Không chạy đồng thời AMCL và SLAM Toolbox Localization.
- Không chạy hai nguồn TF `odom -> base_footprint` cùng lúc.
- Không hard-code đường dẫn `/home/orin/ros2_ws` — dùng `$WS` hoặc package-share path.
- Sau khi di chuyển thư mục workspace, xoá `build/`, `install/`, `log/` cũ rồi build lại.

**Phanh dừng khẩn cấp (giữ node chạy):**

```bash
ros2 topic pub --once /cmd_vel geometry_msgs/msg/Twist \
  "{linear: {x: 0.0, y: 0.0, z: 0.0}, angular: {x: 0.0, y: 0.0, z: 0.0}}"
ros2 service call /mission/emergency_stop std_srvs/srv/Trigger "{}"
```

**Dừng sạch toàn bộ hệ thống (ROS 2, Kiosk, 9router, camera, cảm biến):**

```bash
cd "$WS" && ./kill_all.sh
```

---

## 4. Tài liệu chi tiết

| Chủ đề | File |
| :--- | :--- |
| Cài đặt & quản lý dependencies | [`deploy/setup.sh`](deploy/setup.sh), [`deploy/dependencies/`](deploy/dependencies/) |
| Giao diện Kiosk UI, Voice & LLM/9router | [`src/robot_ui/README.md`](src/robot_ui/README.md) |
| AI Pipeline (3 Astra, YOLO11 TensorRT, RTMPose) | [`docs/ai_pipeline.md`](docs/ai_pipeline.md) |
| Backend, SLAM, Localization & Nav2 | [`docs/backend_and_nav.md`](docs/backend_and_nav.md) |
| Tự động nhận diện cổng serial | [`docs/serial_autodetect.md`](docs/serial_autodetect.md) |
| Systemd, Health Monitoring & Nghiệm thu M4 | [`deploy/docs/M4_SYSTEMD.md`](deploy/docs/M4_SYSTEMD.md), [`deploy/docs/PROGRESS.md`](deploy/docs/PROGRESS.md) |

---

## 5. Chế độ Vận hành (Product / Developer Mode), Rollback & Update trên Orin

Chạy các lệnh sau trên Jetson Orin tại workspace runtime (hiện tại là `~/souta-parent-accept.x60eB1`), qua SSH hoặc TTY (`Ctrl+Alt+F3`):

```bash
cd "$WS"

# Xem mode, session, service systemd và SSH hiện tại
bash deploy/mode.sh status

# Chuyển sang Product Mode (vào thẳng Kiosk fullscreen, tắt user GNOME Desktop, tự chạy 9 module)
bash deploy/mode.sh product && sudo reboot

# Chuyển về Developer Mode (mở Ubuntu Desktop bình thường, tắt autostart service)
bash deploy/mode.sh developer && sudo reboot

# Khôi phục cấu hình GDM/AccountsService gốc đã backup (/var/lib/souta-mode-backup/)
bash deploy/mode.sh rollback && sudo reboot
```

**Cập nhật code chuẩn từ Git (tích hợp M2 + systemd):**

```bash
cd "$WS"

# Tự động dừng souta-robot.service -> update.sh -> build/skip -> bật lại -> kiểm tra health.json
bash deploy/deploy_update.sh --no-test

# Xem trạng thái Git, build, lock và khớp workspace của systemd service
bash deploy/status.sh
```

**Điều khiển & theo dõi service trực tiếp:**

```bash
sudo systemctl start souta-robot.service
sudo systemctl restart souta-robot.service
sudo systemctl stop souta-robot.service
sudo journalctl -u souta-robot.service -f
```

> **Lưu ý:** Ở phạm vi M1–M4, `souta-robot.service` chạy ở chế độ **motor-locked** (tự khởi động Kiosk, LiDAR, IMU, 3 Astra + AI RGB, obstacle detectors, YOLO, RTMPose và `system_monitor_node`; giữ Hoverboard/ESP32, Nav2 và mission offline). Khi cần quay lại Desktop từ màn hình Kiosk, luôn dùng SSH hoặc `Ctrl+Alt+F3` rồi chạy `bash deploy/mode.sh developer && sudo reboot`.
