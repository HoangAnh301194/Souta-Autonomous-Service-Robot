# AI Pipeline — 3 Cameras + YOLO11 TensorRT + ByteTrack + RTMPose

Tài liệu chi tiết cho pipeline AI RGB / 2D trên Jetson Orin Nano (ROS 2 Humble).

## 1. Kiến trúc & Topic Contract

- `/ai_camera/color/image_raw` → YOLO detector + ByteTrack tracker + RTMPose
- `/yolo/detections`, `/yolo/tracking`, `/yolo/dbg_image`
- `/pose/image_debug` (chỉ publish khi có subscriber)
- `/pose/wave_detected`, `/pose/wave_status`

**Lưu ý:** Đây là pipeline **AI RGB / 2D**, chưa phải 3D person follower đã hiệu chuẩn. Chỉ bật `use_3d:=True` khi đã có cặp RGB–Depth đăng ký & hiệu chuẩn extrinsics.

## 2. Cấu hình 3 Camera Astra Pro (Serial-pinned)

| Stream | Topic | Serial mặc định | Ghi chú |
| :--- | :--- | :--- | :--- |
| Front Depth | `/front_camera/depth/image_raw` | `17110310855` | OpenNI serial-pinned |
| Rear Depth | `/rear_camera/depth/image_raw` | `17122514440` | OpenNI serial-pinned |
| AI RGB | `/ai_camera/color/image_raw` | `17122611013` | `usb_cam` MJPEG → RGB |

Astra Pro RGB là giao diện UVC USB riêng: launch script tự ánh xạ từ serial OpenNI (qua `libOpenNI2.so`) tới đúng `/dev/videoN` dưới cùng USB hub. Nếu topology không duy nhất, hệ thống **fail closed** thay vì lấy nhầm camera Rear.

Kiểm tra ghép serial ↔ `/dev/videoN` trước khi chạy lần đầu:

```bash
python3 src/mo_hinh/launch/_astra_serial_resolver.py \
  --front-serial 17110310855 \
  --rear-serial 17122514440 \
  --ai-serial 17122611013
```

Nếu báo thiếu `libOpenNI2.so`, trỏ biến `OPENNI2_LIBRARY` tới thư viện đang dùng bởi `astra_camera`. Kiểm tra phần cứng qua `lsusb -t` và `v4l2-ctl --list-devices`.

Unit test không cần phần cứng:

```bash
python3 tools/test_astra_serial_resolver.py
python3 tools/test_ai_topic_contract.py
```

## 3. Bảng tham số mặc định (Jetson Orin Nano)

| Module | Parameter | Default | Ghi chú |
| :--- | :--- | :--- | :--- |
| **YOLO** | `model` | `yolo11n.engine` | TensorRT FP16 engine (dùng `.pt` nếu chưa export engine) |
| | `device` | `cuda:0` | GPU Jetson |
| | `classes` | `"0"` | Chỉ lớp người (`0`) |
| | `threshold` | `0.35` | Cân bằng cho ByteTrack |
| | `iou` | `0.7` | NMS IoU |
| | `imgsz_width` / `imgsz_height` | `640` / `384` | 384 giúp tiết kiệm ~20% compute so với 480 |
| | `half` | `True` | FP16 inference |
| | `max_det` | `5` | Tối đa 5 người/frame |
| | `skip_frames` | `1` | Xử lý ~15 FPS từ stream 30 FPS |
| | `fuse_model` | `False` | Tắt vì TensorRT graph đã fuse |
| | `use_tracking` | `True` | Bật ByteTrack |
| | `use_debug` | `False` | Tắt mặc định để tiết kiệm 10–15% CPU |
| | `use_3d` | `False` | Giữ False tới khi hiệu chuẩn RGB–Depth |
| **ByteTrack** | `tracker` | `bytetrack.yaml` | Detection-only tracking |
| | `tracking_image_width` / `height` | `640` / `480` | Kích thước frame RGB gốc |
| **RTMPose** | `backend` | `rtmpose` | RTMPose-S ONNX SDK |
| | `device` | `cpu` | ONNX Runtime CPU (`intra-op=4`, `inter-op=2`) |
| | `max_people` | `5` | Chọn qua `NearestTrackSelector` |
| | `pose_input_width` / `height` | `192` / `256` | Kích thước đầu vào pose |
| | `confidence` | `0.25` | Ngưỡng bbox đầu vào |
| | `keypoint_threshold` | `0.40` | Ngưỡng hiển thị keypoint |
| **Camera** | `front/rear/ai_depth` | `160x120 @ 15fps` | Cấu hình depth nhẹ |
| | `ai_color` | `640x480 @ 30fps` | RGB cho AI |
| | `device_num` | `3` | Tổng số Astra driver node |

> **Quan trọng:** YOLO chạy **GPU (`cuda:0`)**, nhưng RTMPose hiện chạy **ONNX Runtime CPU (`device:=cpu`)** do môi trường Jetson chưa có `CUDAExecutionProvider` (chỉ có `AzureExecutionProvider` và `CPUExecutionProvider`).

## 4. Lệnh chạy tuỳ biến đầy đủ

```bash
# 3 Camera Astra Pro
ros2 launch mo_hinh three_astra.launch.py \
  front_serial:=17110310855 \
  rear_serial:=17122514440 \
  ai_serial:=17122611013 \
  front_depth_width:=160 front_depth_height:=120 front_depth_fps:=15 \
  rear_depth_width:=160 rear_depth_height:=120 rear_depth_fps:=15 \
  ai_depth_width:=160 ai_depth_height:=120 ai_depth_fps:=15 \
  ai_color_width:=640 ai_color_height:=480 ai_color_fps:=30 \
  device_num:=3 enable_front:=true enable_rear:=true enable_ai:=true enable_ai_depth:=true

# Chỉ test riêng AI RGB
ros2 launch mo_hinh three_astra.launch.py \
  enable_front:=false enable_rear:=false enable_ai:=true

# YOLO11 TensorRT + ByteTrack
ros2 launch yolo_bringup yolo.launch.py \
  model:=yolo11n.engine device:=cuda:0 classes:=0 \
  threshold:=0.35 iou:=0.7 max_det:=5 skip_frames:=1 \
  imgsz_width:=640 imgsz_height:=384 half:=True fuse_model:=False \
  use_tracking:=True use_3d:=False use_debug:=False \
  input_image_topic:=/ai_camera/color/image_raw

# RTMPose Skeleton & HandWave
ros2 launch hand_wave_detection hand_wave_detection.launch.py \
  backend:=rtmpose device:=cpu max_people:=5 \
  detector_model:=yolo11n.engine \
  image_topic:=/ai_camera/color/image_raw \
  tracking_topic:=/yolo/tracking
```

Hoặc ghi đè qua biến môi trường khi chạy script:

```bash
PERSON_MODEL=yolo11n.engine YOLO_MAX_DET=5 YOLO_SKIP_FRAMES=1 HAND_WAVE_MAX_PEOPLE=5 bash start_person_following.sh
```

## 5. Xem ảnh debug & Kiểm tra

```bash
# Desktop / X11
ros2 run rqt_image_view rqt_image_view /pose/image_debug

# Headless / SSH qua trình duyệt (không mở public ra Internet)
sudo apt install -y ros-humble-web-video-server
ros2 run web_video_server web_video_server --ros-args -p port:=8080
# Mở: http://<JETSON_IP>:8080/stream_viewer?topic=/pose/image_debug
```

Kiểm tra node/topic đang chạy:

```bash
ros2 topic list | grep -E '^/(ai_camera|yolo|pose)/'
ros2 topic hz /yolo/tracking
ros2 topic hz /pose/image_debug
ros2 topic echo /pose/wave_detected
ros2 topic info /ai_camera/color/image_raw -v
ros2 param get /ai_camera/color/usb_cam video_device
```
