# SOUTA deployment acceptance

- Phase 1 in progress. Phase 2 pending Phase 1 sign-off.
- Orin checkout: `~/souta-phase1.dQsr78`, `feature/system-packaging` at `da9be61`. The existing `~/ros2_ws` remains on `simulator_interface_lord` with four local edits.
- PASS: SSH, baseline capture, fast-forward pull, submodule metadata check, and setup dry-run. Astra is declared but uninitialized. Laser filters has no orphaned gitlink at this commit.
- Phase 1 PENDING: validation reported 17 PASS, 22 WARN, 0 FAIL. The clean checkout lacks an overlay and local assets. rosdep is absent. OpenCV lacks GStreamer and ONNX Runtime exposes only CPU and Azure providers. The strict validator currently reports the missing GPU provider as WARN. Pip reports OpenCV/NumPy and TensorFlow/protobuf conflicts.
- Baseline: Ubuntu 22.04.5, Humble, Python 3.10.12, L4T R36.4.7, CUDA 12.6.68, TensorRT 10.3.0, torch 2.8.0 with CUDA, NumPy 1.26.4. NVMe free space 37 GiB and available RAM 5.7 GiB at capture.
- Blockers: confirm physical robot is stopped and approve system changes. GPU dependencies need a separate remediation plan before acceptance. Direct script execution fails on the clone; preflight used Bash explicitly.
- Next: audit preflight defects, verify apt and rosdep plan, then run setup/build twice after approval. Logs on the development host: `/tmp/souta-orin-baseline.log`, `/tmp/souta-orin-phase1.log`, and `/tmp/souta-orin-preflight.log`.

## Phase 1 checklist (11/25)

### Git & Baseline

- [x] Xác nhận branch và commit trên PC/Orin
- [x] Kiểm tra dirty working tree
- [x] Thu thập Ubuntu, ROS, Python, L4T
- [x] Thu thập CUDA, TensorRT, PyTorch
- [x] Thu thập OpenCV, NumPy, ONNX Runtime
- [x] Kiểm tra SSD và RAM
- [x] Bảo toàn dữ liệu local bằng checkout riêng

### Pre-install

- [ ] Xác minh robot đã dừng an toàn
- [x] Kiểm tra Git submodule
- [x] Chạy dry-run
- [x] Chạy validation trước setup
- [x] Review toàn bộ WARN/FAIL (overlay và 11 ROS package chưa có vì checkout chưa build; rosdep chưa cài; pin L4T còn trống; hai cảnh báo GPU; thiếu cấu hình LLM/voice, 9router và ba model trong checkout)
- [ ] Xác nhận installation plan

### Installation

- [ ] Cài đặt dependencies
- [ ] Build workspace ARM64
- [ ] Kiểm tra ROS package resolution
- [ ] Kiểm tra Python runtime imports sau setup
- [ ] Kiểm tra PyTorch CUDA sau setup
- [ ] Kiểm tra TensorRT và OpenCV/GStreamer sau setup

### Acceptance

- [ ] Chạy setup lần thứ hai
- [ ] Đối chiếu baseline trước/sau
- [ ] Bổ sung Jetson version pin
- [ ] Xác minh dữ liệu local không thay đổi
- [ ] Cập nhật báo cáo nghiệm thu
- [ ] Commit và push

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
