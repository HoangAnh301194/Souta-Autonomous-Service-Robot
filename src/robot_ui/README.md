# Robot UI — Souta Autonomous Service Robot

Giao diện tương tác người–robot (Human–Robot Interface) sử dụng PyQt5 và ROS 2 Humble, được phát triển cho robot dịch vụ tự hành Souta.

**Repository:** Souta-Autonomous-Service-Robot  
**Development branch:** `main`

## 1. Main Features

- Idle Screen — Souta Robot.
- Home Screen — PTIT.
- AI Chatbot — 9router + LLM + RAG.
- Voice Assistant — STT & TTS.
- Admin Authentication.
- Robot Status Monitoring.
- Map Visualization & Nav2 Navigation Interface.

## 2. System Requirements

- Ubuntu 22.04.
- ROS 2 Humble.
- Python 3 và PyQt5.
- Jetson Orin hoặc Laptop/PC.
- 9router CLI hoặc Docker container đã được cấu hình.
- Microphone và loa cho Voice Assistant.

## 3. Update & Build

Thực hiện sau khi clone repository hoặc cập nhật mã nguồn:

```bash
cd ~/ros2_ws

git fetch origin
git switch main
git pull --ff-only origin main

source /opt/ros/humble/setup.bash

colcon build --packages-up-to \
    robot_ui \
    robot_system_monitor \
    mo_hinh \
    layer1_bringup \
    --symlink-install

source install/setup.bash
```

## 4. AI Configuration

Tạo hoặc cập nhật file:

```text
config/llm.local.env
```

```dotenv
LLM_BASE_URL=http://127.0.0.1:20128/v1
LLM_API_KEY=your-api-key
LLM_MODEL=your-model-id
```

Kiosk hỗ trợ tự động đọc file ENV và khởi động 9router nếu API chưa hoạt động.

9router phải được cài đặt và cấu hình trước trên máy tính chạy Kiosk.

Không commit file chứa API key lên GitHub.

## 5. Quick Start

### 5.1. Jetson Orin — Fullscreen Mode

```bash
cd ~/ros2_ws
source /opt/ros/humble/setup.bash
source install/setup.bash

ros2 launch robot_ui kiosk.launch.py
```

### 5.2. Laptop / PC — Development Mode

```bash
cd ~/ros2_ws
source /opt/ros/humble/setup.bash
source install/setup.bash

ros2 launch robot_ui kiosk.launch.py \
    windowed:=true \
    hide_cursor:=false
```

### 5.3. Debug Mode

```bash
ros2 launch robot_ui kiosk.launch.py \
    windowed:=true \
    hide_cursor:=false \
    debug:=true
```

### 5.4. Simulation Clock

Khi tích hợp với Gazebo:

```bash
ros2 launch robot_ui kiosk.launch.py \
    windowed:=true \
    hide_cursor:=false \
    use_sim_time:=true
```

Tham số `use_sim_time` chỉ lựa chọn nguồn thời gian ROS 2, không tự khởi động Gazebo.

## 6. Launch Arguments

| Argument | Default | Description |
|---|---|---|
| `windowed` | `false` | Chế độ cửa sổ |
| `hide_cursor` | `true` | Ẩn con trỏ chuột |
| `debug` | `false` | Bật debug logging |
| `use_sim_time` | `false` | Sử dụng thời gian mô phỏng |
| `llm_env_file` | Auto detect | Đường dẫn file cấu hình LLM |
| `auto_start_9router` | `true` | Cho phép tự khởi động 9router |
| `router_command` | Empty / ENV | Lệnh tùy chỉnh khởi động 9router |

## 7. Runtime Architecture

`kiosk.launch.py` khởi động executable `robot_ui_kiosk`.

Các chức năng chính của Kiosk:

- Quản lý giao diện người dùng.
- Quản lý tương tác Chatbot và Voice Assistant.
- Kết nối dịch vụ LLM và RAG.
- Hỗ trợ tự khởi động 9router.
- Kết nối các ROS topic, service và action phục vụ giám sát và dẫn đường.

Launch file không trực tiếp khởi động:

- Gazebo Simulator.
- Nav2 Stack.
- Hardware Bringup.
- Localization / SLAM.
- Robot Backend.

Các thành phần này cần được quản lý bởi các launcher hoặc cơ chế điều phối hệ thống tương ứng.

### Current Limitation — Pre-launch Cleanup

Phiên bản hiện tại thực hiện dọn dẹp tiến trình ROS 2 trước khi khởi động Kiosk.

Quá trình này có thể dừng các node Nav2, LiDAR, odometry, localization và hardware bridge đang hoạt động.

Không khởi động lại Kiosk trong khi robot đang thực hiện nhiệm vụ dẫn đường. Cần xử lý giới hạn này trước khi triển khai quy trình vận hành toàn hệ thống.

## 8. Legacy GUI

`gui_v3.py` là giao diện riêng phục vụ phát triển và kiểm thử.

Không bắt buộc khởi động GUI này khi sử dụng Kiosk.

```bash
cd ~/ros2_ws
source /opt/ros/humble/setup.bash
source install/setup.bash

python3 src/gui_v3.py
```

## 9. Shutdown

Để dừng Kiosk, sử dụng `Ctrl+C` tại terminal khởi chạy.

Để dọn dẹp toàn bộ hệ thống khi cần thiết:

```bash
cd ~/ros2_ws
./kill_all.sh
```

Chỉ sử dụng lệnh dọn dẹp toàn hệ thống khi robot đã dừng an toàn.

## 10. Additional Documentation

- [Kiosk Interface](README_INTERFACE.md)
- [Voice & Chat Architecture](README_VOICE_CHAT.md)
- [AI & RAG Configuration](robot_ui/kiosk/README_AI.md)
- [Main Project Documentation](../../readme.md)

