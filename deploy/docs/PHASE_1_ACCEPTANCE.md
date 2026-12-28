# Phase 1 Acceptance Report — Dependency Management

- **Repository:** `HoangAnh301194/Souta-Autonomous-Service-Robot`
- **Branch:** `feature/system-packaging`
- **Reviewed base commit:** `78c6039`
- **Status:** **PASS (headless)**. Sections 6 and 8 record the Orin runtime and fresh-clone retest. Peripheral checks are deferred to Phase 3/4.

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

## 4. Historical PC Sandbox Results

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

## 5. Original Jetson Orin Baseline Guide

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

## 6. Orin Nano headless acceptance at `8f42085`

The isolated checkout is `~/souta-phase1.dQsr78` on `feature/system-packaging`.
The test baseline was `8f42085` plus the Phase 1 fixes described below.
The operational `~/ros2_ws` remains on `simulator_interface_lord` with its
four existing local edits. All tests in this section use headless execution.

| Check | Result | Evidence |
| --- | --- | --- |
| Baseline and approved APT transaction | PASS | Ubuntu 22.04.5, ROS 2 Humble, Python 3.10.12, L4T R36.4.7, CUDA 12.6.68, TensorRT 10.3.0. APT added only `python3-rosdep` and `python3-rosdep-modules` at 0.27.0-1, with zero upgrades or removals. |
| RF2O and rosdep metadata | PASS | Removed unused `cmake_modules` declarations. RF2O already declares the `eigen3_cmake_module` used by CMake. Dropped unresolved `rclpy_action` and `ament_python` dependency keys while retaining `rclpy` and the Python build type. The unused controller test-node dependency was removed. The final rosdep simulation proposed zero transactions. |
| Dependency setup rerun | PASS | Two runs with `--skip-pip --no-build --no-validate` completed. No additional APT or pip transaction occurred. Build and validation ran separately. |
| ARM64 build and post-build validation | PASS for headless scope | 27 packages built in 7m58s and all 27 resolved from the isolated overlay. The sllidar SDK emitted compiler warnings. Validator exited 0 with 33 PASS, 6 WARN, 0 FAIL. |
| OpenCV and cv_bridge | PASS for headless scope | BGR8 round trip succeeded. OpenCV 4.14.0 has V4L2 available. Astra depth uses OpenNI and ROS image messages. GStreamer is an optional preferred path for AI RGB with V4L2 fallback. |
| RTMPose CPU on sample image | PASS | Project-configured OpenMMLab RTMPose-S model with the project's `BatchedRTMPose` wrapper, using `CPUExecutionProvider`. Output had finite keypoints and scores with shapes `(1, 17, 2)` and `(1, 17)`. |
| YOLO TensorRT on sample image | PASS | Existing `yolo11n.engine` ran with Ultralytics 8.4.96 and `TensorRTBackend` on `cuda:0`, returning four finite detections. TensorRT warned that the plan was generated on a different device model. |
| Astra exact revision in acceptance checkout | PASS | Recovered `67bef93790c40783cfcd0e768c3219f1323e101b` from the existing workspace Git object store and checked out that exact gitlink in the isolated workspace. |
| Astra reproducibility from fresh clone | FAIL | The declared Orbbec upstream returned `upload-pack: not our ref` for the same SHA from a fresh clone. A durable remote that serves the pinned commit is required for repeatable deployment. |
| Peripheral checks | DEFERRED TO PHASE 3/4 | Astra live RGB/depth, V4L2 frame capture and performance, camera pairing, physical audio I/O, touchscreen, motor and navigation. No robot launch or motor actuation was performed. |

The model archive matches the URL in `src/HandWaveDetection_Pose/config.yaml`.
The provisioned ONNX file SHA-256 is
`9aeb635b83f86aea45cf45d85798f7eba1a162de8e0d721c44e54fe5eebaf47d`.
The sample is the Ultralytics `bus.jpg` image, with a hand-selected person crop
for the RTMPose smoke test. The engine SHA-256 is
`c5e07355b509dde51ebe340561113f8c094289338a7e913c42319d42c1c0dfcb`.

To repeat the dependency and build checks in the isolated checkout with the
Astra Git object available:

```bash
source /opt/ros/humble/setup.bash
source deploy/dependencies/jetson_versions.env
rosdep install --simulate --from-paths src --ignore-src --rosdistro humble \
  --skip-keys "$ROSDEP_SKIP_KEYS $ROSDEP_SIM_SKIP_KEYS"
bash deploy/setup.sh --skip-sim --skip-pip --no-build --no-validate
CMAKE_BUILD_PARALLEL_LEVEL=2 colcon build --symlink-install --parallel-workers 2 \
  --packages-skip $COLCON_SIM_SKIP_PACKAGES
bash deploy/validate.sh --skip-sim --jetson --strict-gpu
```

`--skip-pip` preserves the provisioned Python stack. The existing
OpenCV/NumPy and TensorFlow/protobuf metadata conflicts are still present.
The headless imports and inference exercised here succeeded with those versions.
The six validator warnings cover optional GStreamer and ONNX GPU support,
two local env files, 9router, and the alternate YOLO `.pt` model. The
TensorRT engine and RTMPose ONNX model were both present in the test checkout.
PortAudio development headers and vcstool were deferred. Config and local
assets stayed in the operational workspace, apart from the acceptance
checkout's read-only symlink to the existing TensorRT engine.

For the AI smoke tests, use `https://ultralytics.com/images/bus.jpg` in a
temporary directory. Extract the single ONNX payload from the RTMPose
archive configured in the repository and verify the hash above. Call
`BatchedRTMPose(onnx_path=..., device="cpu")` with the decoded BGR image
and person box `[[50, 390, 230, 900]]`. For YOLO use
`YOLO(engine_path, task="detect").predict(image, device="cuda:0")`.
Check the reported backend and finite output arrays.

## 7. Historical Astra mirror preflight

The operational Orin checkout is at
`67bef93790c40783cfcd0e768c3219f1323e101b`. Its tracked files match that
commit and its Git history is complete. The pinned tree is
`a059442d6bd9325da860d77f92774d648f51c73e`. The immediate parent is
`f7e71d9ce806e788cb48d8580aac2c778fba4214`; the pin changes only
`astra_camera/launch/astra_pro.launch.xml`. The pin has 112 reachable
commits and no nested gitlinks. `git fsck --full --strict --no-reflogs`
exited zero and reported one unrelated dangling commit.

The pinned tree has no standalone LICENSE, COPYING, or NOTICE file.
The camera manifest has a placeholder license, the messages manifest
declares all copyrights reserved, and Orbbec driver file headers refer
to a proprietary license agreement. Some OpenNI headers carry
Apache-2.0 notices and some point-cloud files have permissive notices.
The tree also includes OpenNI and Orbbec shared libraries for ARM,
ARM64, and x64. Permission to mirror the full reachable history,
including these binaries, remains unverified.

Proposed destination is a private `HoangAnh301194/Souta-Astra-Camera-Driver`
repository with read access for the Orin deployment identity. Once creation
and redistribution rights are confirmed, publish a branch pointing directly
at the pinned commit. Update only the URL in `.gitmodules`. Validate from
a fresh clone and recursive submodule update and assert the gitlink and
checked-out Astra SHA match. Keep the driver source and Git history intact.

The six validation warnings remain classified as follows:

| Warning | Disposition |
| --- | --- |
| OpenCV GStreamer unavailable | Optional RGB path in this scope. V4L2 backend and cv_bridge round trip verified. Live camera checks deferred to Phase 3/4. |
| ONNX Runtime GPU provider unavailable | RTMPose uses CPU and passed sample inference. YOLO TensorRT was exercised separately on CUDA. |
| Missing `config/llm.local.env` | Outside headless scope. Kiosk chat remains unverified. |
| Missing `config/voice.local.env` | Outside headless scope. Voice flow remains unverified. |
| 9router unavailable | Outside headless scope. LLM routing remains unverified. |
| Missing `yolo11n.pt` | Alternate model format. The existing `.engine` passed sample inference. |

`--skip-pip` validates dependency setup and runtime on the provisioned
Orin Python stack. Clean Python provisioning, resolver compatibility and
pip idempotency are outside this result. The existing OpenCV/NumPy and
TensorFlow/protobuf metadata conflicts remain recorded.

## 8. Astra upstream pin and Souta launch

The upstream revision `f7e71d9ce806e788cb48d8580aac2c778fba4214` is the
immediate parent of the previous gitlink and checked out successfully in
an independent Orbbec clone. Comparing the recursive Git trees shows
identical source, SDK binary and dependency blobs outside
`astra_camera/launch/astra_pro.launch.xml`. The only change in the former
pin was declaring `serial_number` as a string in that XML file.

The new gitlink uses the fetchable upstream parent and the byte-identical
Souta launch is installed by the existing `mo_hinh` launch directory
installation. For standalone Astra Pro launch, select
`mo_hinh/astra_pro.launch.xml`. The main three-camera bringup already
starts Astra nodes directly with string serial parameters and keeps its
existing launch path. A ROS Humble frontend check preserved both
`00001234` and `12345` as strings without starting a node.

A local patch in setup would make the submodule working tree dirty and
require patch lifecycle handling on every update and rollback. Keeping
the launcher in Souta lets recursive submodule checkout materialize only
committed upstream content. Static review found that the gitlink path
falls back to a full build in the existing update script, and both update
and rollback already run recursive submodule update. A rollback target
that predates the fix still needs the old Astra Git object available
locally. Phase 2 deployment tests were not started.

The PC AI topic contract suite passed five checks. Its sixth check
errors because `start_person_following.sh` is absent from both the test
checkout and baseline `8a42b47`; the Astra change does not touch that path.

### Reproduce the fetch check

```bash
git clone --branch feature/system-packaging https://github.com/HoangAnh301194/Souta-Autonomous-Service-Robot.git
cd Souta-Autonomous-Service-Robot
git submodule update --init --recursive
git -C src/ros2_astra_camera rev-parse HEAD
git status --porcelain --ignore-submodules=none
```

This passed directly from GitHub at `b3b39a5`. The submodule was fetched
from Orbbec without alternates and resolved to
`f7e71d9ce806e788cb48d8580aac2c778fba4214`, with an empty status.
A separate new Orin build checkout used the same Git objects. Both
dependency setup runs completed with `--skip-sim --skip-pip --no-build
--no-validate`. The APT manifests were already satisfied, rosdep
simulation proposed zero transactions, and both checkouts stayed clean.

### Orin retest result

| Check | Result |
| --- | --- |
| Clean ARM64 build | PASS. 27 packages finished in 8m16s. The existing sllidar SDK compiler warning remained. |
| Post-build validation | PASS. 33 PASS, 6 WARN, 0 FAIL. Warning dispositions stay as recorded in Section 7. |
| Installed launch and ROS packages | PASS. Astra, `mo_hinh` and `robot_bringup` resolve from the test overlay. `ros2 launch mo_hinh astra_pro.launch.xml --show-args` parsed the installed launch and printed its defaults without starting nodes. |
| Repeat setup and Git state | PASS. Both dependency runs and the full build left the superproject and Astra submodule clean. |
| Existing operational data | PASS. All 100 files in the local config, map and model checksum snapshot matched on verification. The old workspace branch and four local edits remained present. |
| GPU/Python stack and Astra SDK | PASS. Baseline versions matched after retest. No dependency installation or GPU upgrade was needed. The SDK binary Git objects match the previous pin. |

**Phase 1 headless acceptance is complete.** The physical stop check
and peripheral tests stay deferred. Phase 2 has not started.
