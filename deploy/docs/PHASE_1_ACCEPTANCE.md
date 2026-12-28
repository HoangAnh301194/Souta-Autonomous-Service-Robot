# Phase 1 Acceptance Report — Dependency Management

- **Repository:** `HoangAnh301194/Souta-Autonomous-Service-Robot`
- **Branch:** `feature/system-packaging`
- **Reviewed base commit:** `78c6039`
- **Status:** **READY FOR JETSON ACCEPTANCE** (PC checks complete; Jetson Orin checks **PENDING** hardware access)

---

## 1. Summary of P0 / P1 Fixes Implemented

| ID | Issue in `78c6039` | Fix Implemented |
| :--- | :--- | :--- |
| **P0-1** | `pip install --upgrade pip` ran unconditionally; `--skip-opencv-pip` did not prevent transitive OpenCV / CPU PyTorch / `numpy>=2` / CPU `onnxruntime` installs. | Removed automatic `pip --upgrade pip`. Added [requirements-jetson.txt](../dependencies/requirements-jetson.txt). On Jetson (or `--jetson-safe-pip` / `--skip-opencv-pip`), [setup.sh](../setup.sh) snapshots protected packages (`numpy`, `opencv-*`, `torch`, `torchvision`, `torchaudio`, `tensorrt`, `onnxruntime*`), pins their existing versions in a temporary `-c` constraints file (cleaned up via `trap EXIT`), installs with `--no-deps`, and verifies protected versions after install. |
| **P0-2** | JetPack / CUDA / TensorRT pins were empty with no collection instructions. | Kept `EXPECTED_JETPACK_L4T_MAJOR`, `EXPECTED_CUDA_MAJOR`, and `EXPECTED_TENSORRT_MAJOR` empty (**PENDING** real Jetson baseline — no guessing). Added baseline capture commands in Section 5 below. |
| **P0-3** | `--skip-sim` only skipped `[SIM]` lines in `ros_packages.txt`, while `rosdep` and `colcon build` still processed sim packages. | Made `--skip-sim` consistent across all 3 layers without creating dirty `COLCON_IGNORE` files: (1) `ros_packages.txt` skips `[SIM]`, (2) `rosdep install` skips `ROSDEP_SIM_SKIP_KEYS` (passed as separate `--skip-keys <key>` flags), (3) `colcon build` passes `--packages-skip rviz_imu_plugin imu_tools`. |
| **P0-4** | No post-install validation existed. | Added standalone read-only [validate.sh](../validate.sh) checking Python version, ROS 2 setup/overlay, `rosdep check`, ROS 2 package resolution, core Python imports (`yaml`, `serial`, `requests`, `psutil`, `PyQt5`, `numpy<2`), `cv2` + GStreamer, `torch` + CUDA, `tensorrt`, `onnxruntime` providers, `ultralytics`, `rtmlib`, `vosk`, audio CLI tools (`mpv`, `ffplay`, `parecord`), and manual/external provisions. Invoked automatically at end of `setup.sh` (unless `--no-validate` or `--dry-run`) or via `--validate-only`. |
| **P0-5** | Missing dependencies discovered during audit (`psutil`, `mpv`, `ffmpeg`, `pulseaudio-utils`, `onnxruntime`, `torch`), plus orphaned gitlink `src/laser_filters` breaking `git submodule status`. | Added `python3-psutil`, `pulseaudio-utils`, `mpv`, `ffmpeg` to [apt.txt](../dependencies/apt.txt) and `psutil` to `requirements*.txt`. Hardened `sync_submodules()` in [setup.sh](../setup.sh) to iterate only over entries declared in `.gitmodules` that exist as gitlinks in the index (skipping `src/ros_gz` when `--skip-sim` is set). Documented auto-installed vs manually provisioned components below. |
| **P1** | Temp file leak in `--dry-run --skip-opencv-pip`; missing ROS 2 only warned and kept running; `--skip-keys` quoting bug. | Guaranteed temp cleanup via `trap EXIT` and avoided creating temp files during `--dry-run`. Fail fast when `/opt/ros/humble/setup.bash` is missing in non-dry-run mode (unless `--no-build`). Passed each `--skip-keys` argument separately. Never auto-launches robot. |

---

## 2. Dependency Inventory: Auto-Installed vs Manual Provision

### A. Automatically Managed (`deploy/setup.sh`)
- **System/apt ([apt.txt](../dependencies/apt.txt)):** `build-essential`, `cmake`, `git`, `curl`, `pkg-config`, `python3-pip`, `python3-rosdep`, `python3-colcon-common-extensions`, `python3-vcstool`, `python3-numpy`, `python3-opencv`, `python3-yaml`, `python3-pyqt5`, `python3-serial`, `python3-requests`, `python3-psutil`, Qt5/Eigen dev libs, `udev`, `v4l-utils`, `libusb-1.0-0-dev`, `libgoogle-glog-dev`, `libgflags-dev`, `libopenni2-dev`, `portaudio19-dev`, `alsa-utils`, `pulseaudio-utils`, `mpv`, `ffmpeg`.
- **ROS 2 Humble apt ([ros_packages.txt](../dependencies/ros_packages.txt)):** Core build/tf2/nav2/slam_toolbox/robot_localization/ros2_control/cv_bridge/usb_cam, plus optional `[SIM]` group (`rviz2`, `joint_state_publisher_gui`, `gazebo_ros`, `gazebo_plugins`).
- **Python (PC — [requirements.txt](../dependencies/requirements.txt)):** `numpy<2`, `typing-extensions>=4.4.0`, `PyYAML`, `opencv-python>=4.8.1.78`, `ultralytics==8.4.6`, `lap>=0.5.12`, `rtmlib`, `vosk==0.3.45`, `requests`, `pyserial`, `psutil`.
- **Python (Jetson — [requirements-jetson.txt](../dependencies/requirements-jetson.txt) with `--no-deps`):** `typing-extensions>=4.4.0`, `PyYAML`, `requests`, `pyserial`, `psutil`, `lap>=0.5.12`, `vosk==0.3.45`, `ultralytics==8.4.6`, `rtmlib`.

### B. Provisioned Separately (NOT auto-installed / NOT upgraded)
- **Jetson GPU stack:** JetPack / L4T, CUDA, TensorRT, NVIDIA `torch`/`torchvision` wheels, `onnxruntime-gpu` wheel, system OpenCV with GStreamer.
- **LLM & Voice services:** `9router` (CLI or Docker container), `config/llm.local.env`, `config/voice.local.env` (never commit API keys).
- **AI & STT Models:** `yolo11n.engine` (export on target Jetson), `yolo11n.pt`, `yolo11n-pose.pt`, `src/HandWaveDetection_Pose/models/rtmpose-s.onnx`, and Vosk models in `~/vosk-models` (can be fetched via `src/robot_ui/wakeupword/download_models.py`).
- **Embedded firmware:** `firmware/esp32_bridge` and `firmware/hoverboard_foc` (PlatformIO — separate from `colcon`).
- **Known repo metadata mismatch (left untouched outside `deploy/`):** `src/laser_filters` is tracked as a gitlink (`160000`) without a `.gitmodules` entry; `src/ros_gz` is in `.gitmodules` without a gitlink in the index.

---

## 3. Operations That Modify the System

When executed **without** `--dry-run` or `--validate-only`, `deploy/setup.sh` may execute:
1. `git submodule sync` / `git submodule update --init --recursive` (declared entries only).
2. `sudo apt-get update && sudo apt-get install -y ...` (missing packages only).
3. `sudo rosdep init` (only if missing), `rosdep update`, and `rosdep install`.
4. `python3 -m pip install ...` (missing requirements only; no `pip --upgrade pip`; protected packages pinned with `-c`).
5. `colcon build --symlink-install` (creates/updates `build/`, `install/`, `log/`).

`deploy/setup.sh` **never** launches the robot, **never** flashes firmware, and **never** upgrades JetPack/CUDA/TensorRT/PyTorch.

---

## 4. Test Results (Executed Honestly on PC Sandbox)

Environment tested: `Ubuntu 22.04.5 LTS`, `x86_64`, Python `3.10.12`, no `/opt/ros/humble/setup.bash`, not Jetson.

| Test | Status | Actual Output / Notes |
| :--- | :--- | :--- |
| `bash -n deploy/setup.sh && bash -n deploy/validate.sh` | **PASS** | `SYNTAX OK` |
| `./deploy/setup.sh --dry-run --skip-sim --skip-opencv-pip` | **PASS** | Correctly skipped `[SIM]` in apt, `ROSDEP_SIM_SKIP_KEYS` in `rosdep`, `rviz_imu_plugin imu_tools` in `colcon`; detected & protected `numpy`/`opencv`/`torch`/`onnxruntime`; no temp file leak. |
| `./deploy/setup.sh --dry-run --jetson-safe-pip --skip-sim` | **PASS** | Switched to `requirements-jetson.txt` with `--no-deps -c <protected-constraints>`. |
| `./deploy/setup.sh` (real mode, missing ROS 2) | **PASS** | Failed fast before running `apt`/`rosdep`/`pip`/`colcon` with clear install instructions (`exit 1`). |
| `./deploy/validate.sh --skip-sim` on PC sandbox | **PARTIAL (`exit 1` expected)** | `PASS: 16 | WARN: 7 | FAIL: 1 | SKIP: 2`. Only `FAIL` is missing `/opt/ros/humble/setup.bash` in this sandbox. Warnings caught real state (`numpy 2.2.6 >= 2`, `vosk` missing, `voice.local.env` missing, model files missing). Confirmed `mpv`, `ffplay`, `parecord`, `psutil`, `9router`, `llm.local.env`, `ultralytics`, `rtmlib`, `onnxruntime`. |
| Real `apt` / `rosdep` / `pip` / `colcon build` idempotency run | **PENDING** | Not executed on host with `/opt/ros/humble`. |
| Jetson Orin validation (`--jetson --strict-gpu`) | **PENDING** | No access to Jetson Orin hardware in this session. |

---

## 5. Jetson Orin Baseline Capture & Acceptance Guide

Run these commands on the actual **Jetson Orin** (read-only first):

### Step 1: Capture baseline versions (to fill `jetson_versions.env`)
```bash
cat /etc/nv_tegra_release
dpkg-query -W -f='${Package} ${Version}\n' nvidia-jetpack tensorrt libnvinfer-bin python3-libnvinfer 2>/dev/null || true
nvcc --version 2>/dev/null || true
python3 -c "
for m in ['numpy', 'cv2', 'torch', 'torchvision', 'tensorrt', 'onnxruntime', 'ultralytics', 'rtmlib', 'vosk', 'psutil', 'yaml', 'serial', 'requests', 'PyQt5']:
    try:
        mod = __import__(m)
        extra = ''
        if m == 'torch':
            extra = f' cuda={mod.cuda.is_available()} torch_cuda={mod.version.cuda}'
        elif m == 'onnxruntime':
            extra = f' providers={mod.get_available_providers()}'
        elif m == 'cv2':
            gst = any('GStreamer:' in l and 'YES' in l for l in mod.getBuildInformation().splitlines())
            extra = f' gstreamer={gst}'
        print(f'{m}: {getattr(mod, \"__version__\", \"ok\")}{extra}')
    except Exception as e:
        print(f'{m}: MISSING ({e})')
"
```

### Step 2: Dry-run on Jetson
```bash
git checkout feature/system-packaging
git pull origin feature/system-packaging
./deploy/setup.sh --dry-run --skip-sim --jetson-safe-pip
```
Verify:
- Detected as Jetson (`/etc/nv_tegra_release`).
- Protected packages (`torch`, `torchvision`, `cv2`, `tensorrt`, `onnxruntime*`, `numpy`) are listed.
- No `pip install --upgrade pip`.
- `rosdep` and `colcon` both skip simulation packages.

### Step 3: Read-only validation on Jetson
```bash
./deploy/validate.sh --skip-sim --jetson --strict-gpu
```

### Step 4: Acceptance Criteria before Phase 2
- [ ] Baseline L4T / CUDA / TensorRT versions recorded in `deploy/dependencies/jetson_versions.env`.
- [ ] `./deploy/setup.sh --skip-sim` succeeds twice (idempotency verified) without changing `torch`, `cv2` (GStreamer), `tensorrt`, `onnxruntime-gpu`, or `numpy<2`.
- [ ] `./deploy/validate.sh --skip-sim --jetson --strict-gpu` exits `0` (all required checks PASS).
- [ ] Confirm robot was NOT auto-launched during setup/validation.
