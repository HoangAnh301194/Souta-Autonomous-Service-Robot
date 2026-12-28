# Backend, Navigation & SLAM Reference

Tài liệu chi tiết cho phần cứng cơ sở, SLAM/Localization, Nav2 và Robot Backend (ROS 2 Humble).

## 1. Hardware & Odometry Launch

### Launch 1: LiDAR + IMU + ESP Communication

```bash
ros2 launch mo_hinh real_hw.launch.py
# Hoặc chỉ định cổng serial:
ros2 launch mo_hinh real_hw.launch.py esp_port:=/dev/ttyUSB0 lidar_port:=/dev/ttyUSB1
```

### Launch 2: Odometry (ESP hoặc RF2O)

```bash
ros2 launch mo_hinh real_odom.launch.py odom_source:=esp
ros2 launch mo_hinh real_odom.launch.py odom_source:=rf2o

# Chỉ dùng encoder bánh 1 & 4 (loại trừ 2 & 3)
ros2 launch mo_hinh real_odom.launch.py odom_source:=esp esp_wheel_odom_mode:=wheels_1_4
```

- Không chạy đồng thời Launch 1 và Launch 2 để tránh xung đột cổng serial.
- Quy trình 2 bước: chạy `real_odom.launch.py` trước, sau đó chạy SLAM hoặc Localization.

## 2. SLAM & Localization Workflow

1. Khởi chạy `real_odom.launch.py` để publish `/scan`, `/imu/data`, `/odom` và TF.
2. Quét bản đồ bằng SLAM:
   ```bash
   ros2 launch mo_hinh real_slam.launch.py
   ```
3. Lưu PoseGraph cho SLAM Toolbox:
   ```bash
   ros2 service call /slam_toolbox/serialize_map slam_toolbox/srv/SerializePoseGraph \
     "{filename: '$WS/src/mo_hinh/maps/my_slam_graph'}"
   ```
4. Lưu bản đồ 2D cho AMCL:
   ```bash
   ros2 run nav2_map_server map_saver_cli -f "$WS/src/mo_hinh/maps/my_map"
   ```
5. Chuyển sang Localization + Nav2 (giữ `real_odom.launch.py` chạy nền):
   ```bash
   # AMCL + Nav2
   ros2 launch mo_hinh real_localization_nav2.launch.py \
     localization_mode:=amcl map_yaml:="$WS/src/mo_hinh/maps/my_map.yaml"

   # SLAM Toolbox Localization + Nav2
   ros2 launch mo_hinh real_localization_nav2.launch.py \
     localization_mode:=slam_toolbox map_graph:="$WS/src/mo_hinh/maps/my_slam_graph"
   ```

> **Lưu ý:** Export `WS` trước khi dùng `config/nav2_params.yaml` cũ vì đường dẫn Behavior Tree XML dùng `$(env WS)`.

## 3. Layer 1 Bringup & Depth Obstacle Detector

```bash
ros2 launch layer1_bringup layer1.launch.py esp_port:=/dev/ttyUSB0 lidar_port:=/dev/ttyUSB1

ros2 run depth_obstacle_detector obstacle_detector \
  --ros-args -p config_file:="$WS/my_map/cam.yaml"
```

## 4. Robot Backend (`backend.launch.py`)

```bash
source "$WS/install/setup.bash"
ros2 launch robot_bringup backend.launch.py
```

Các node được khởi động:
- `robot_config_manager`
- `robot_system_monitor`
- `robot_navigation_manager`
- `robot_mission_control`

### Interfaces chính

- **Configuration services:**
  `/config/save_location`, `/config/get_location`, `/config/delete_location`, `/config/get_location_list`, `/config/save_route`, `/config/get_route`, `/config/set_language`, `/config/finish_setup`
- **Navigation:** Action `/navigation/direct_go`, Topic `/navigation/status`
- **Mission control:** `/mission/start_patrol`, `/mission/pause_patrol`, `/mission/status_log`
- **System status:** `/robot_status`

Thứ tự ưu tiên Behavior Tree:

```text
Emergency -> Battery Low -> Water Low -> Customer -> Patrol
```

### Giới hạn backend hiện tại

- `robot_mapping_nav` tồn tại như package riêng nhưng chưa được gọi bởi `backend.launch.py`; các mapping service handler hiện là placeholder.
- Localization health trong `robot_system_monitor` hiện được mock là healthy.
- Các action Charging, Refill và Customer-service trong BT hiện đang mô phỏng; Patrol đã tích hợp với Navigation Manager / Nav2.

## 5. Mô phỏng Gazebo

```bash
# Terminal 1: Gazebo
ros2 launch mo_hinh virtual_robot_gazebo.launch.py

# Terminal 2: Nav2 + Localization
ros2 launch nav2_bringup bringup_launch.py \
  use_sim_time:=true \
  map:="$WS/src/mo_hinh/maps/virtual_lab_map.yaml" \
  params_file:="$WS/src/mo_hinh/config/nav2_params.yaml"

# Terminal 3: Backend
ros2 launch robot_bringup backend.launch.py

# Terminal 4: Kiosk UI
ros2 launch robot_ui kiosk.launch.py windowed:=true hide_cursor:=false use_sim_time:=true
```
