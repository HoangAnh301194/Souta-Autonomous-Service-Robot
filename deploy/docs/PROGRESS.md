# SOUTA deployment acceptance

- Phase 1 headless PASS. Runtime baseline `fb8f7cf`; Astra reproducibility fix and Orin retest `b3b39a5`. Phase 2 awaits sign-off.
- Orin checkout: `~/souta-phase1.dQsr78`, `feature/system-packaging` at `8f42085` plus the tested fixes published in `fb8f7cf`. Existing `~/ros2_ws` retains its branch and local edits.
- Baseline: Ubuntu 22.04.5, Humble, Python 3.10.12, L4T R36.4.7, CUDA 12.6.68, TensorRT 10.3.0, torch 2.8.0 with CUDA, NumPy 1.26.4. NVMe free space 37 GiB and available RAM 5.7 GiB at capture.
- PASS: approved rosdep APT transaction (two packages, zero upgrades/removals), final rosdep simulation (no transactions), and two isolated dependency setup runs with `--skip-pip --no-build --no-validate`. ARM64 build and validation run separately.
- PASS: cv_bridge BGR8 round trip; OpenCV V4L2 backend; RTMPose-S on ONNX Runtime CPU; YOLO TensorRT on CUDA (four detections on the sample). Installed NumPy, OpenCV, torch, TensorRT, ONNX Runtime and Ultralytics versions match baseline. The existing pip metadata conflicts remain.
- PASS: Astra fresh clone and recursive submodule update from GitHub and Orbbec at `b3b39a5`. The submodule used no Git object alternates. Astra pins `f7e71d9ce806e788cb48d8580aac2c778fba4214`. Source and SDK trees match the prior pin apart from the launch XML, which is preserved byte-for-byte in `mo_hinh`. The clone stayed clean after two dependency setup runs. Build and post-build checks passed in `~/souta-parent-accept.x60eB1`. The installed launch was parsed with `--show-args` and the submodule stayed clean.
- DEFERRED TO PHASE 3/4: all peripheral and physical safety checks. SSH showed no matching robot process/service or holder of the hoverboard serial port. No robot launch or motor action was performed.
- PASS: 27 packages built on ARM64 in 7m58s and all 27 resolved from the isolated overlay; final validator exited 0 with 33 PASS, 6 WARN, 0 FAIL. Astra retest also built 27 packages in 8m16s with 33 PASS, 6 WARN, 0 FAIL. A local snapshot check verified 100 operational files. Astra retest logs: `/tmp/souta-astra-parent-audit.log`, `/tmp/souta-astra-github-fresh.log`, and `/tmp/souta-astra-parent-build.log`. Phase 2 waits for Phase 1 sign-off. Logs: `/tmp/souta-orin-rosdep-apt.log`, `/tmp/souta-orin-setup-repeat.log`, `/tmp/souta-orin-build.log`, `/tmp/souta-orin-yolo.log`, `/tmp/souta-orin-ai-headless.log`, `/tmp/souta-orin-astra-repro.log`.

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

## Phase 2 checklist (0/28)

### Implementation Review

- [ ] Review update.sh, status.sh, rollback.sh
- [ ] Kiểm tra state management
- [ ] Kiểm tra package selection
- [ ] Kiểm tra deployment lock
- [ ] Chạy test suite hiện có

### Functional Testing

- [ ] No new commit
- [ ] Documentation-only update
- [ ] Python package update
- [ ] C++ package update
- [ ] ROS interface và downstream
- [ ] Package add/delete/rename
- [ ] Dependency và submodule update
- [ ] Dry-run

### Failure & Recovery

- [ ] Dirty working tree
- [ ] Network failure
- [ ] Build failure
- [ ] Interrupted deployment
- [ ] Concurrent deployment
- [ ] A → B fail → C
- [ ] Partial build artifacts recovery
- [ ] Rollback và validation
- [ ] Bảo toàn dữ liệu local

### Jetson Acceptance

- [ ] Update thực tế qua SSH
- [ ] Đối chiếu selective build với incremental build
- [ ] Xác minh workspace sau update
- [ ] Kiểm thử rollback an toàn
- [ ] Cập nhật báo cáo nghiệm thu
- [ ] Commit và push
