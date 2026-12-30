# AGENTS.md — Souta Autonomous Service Robot

Quy tắc phát triển và triển khai bắt buộc cho mọi coding agent làm việc trong repository này.
Tài liệu này bổ sung (không thay thế) các quy tắc hiện có trong `.agent/rules/`:

- `.agent/rules/file_edit_permission.md`
- `.agent/rules/coding_style_quality.md`
- `.agent/rules/cross_agent_sync.md`
- `.agent/rules/git_conventions.md`
- `.agent/rules/git_credentials.md`
- `.agent/rules/subagent_collaboration.md`

---

## 1. Development Workflow

- **PC** là môi trường phát triển, chỉnh sửa và kiểm thử chính.
- **Jetson Orin Nano** là môi trường deployment và nghiệm thu thực tế.
- Trước khi chỉnh sửa: kiểm tra branch, `HEAD` và working tree (`git status`, `git branch --show-current`).
- Làm việc đúng branch do người dùng chỉ định; **không ghi đè thay đổi local** và **không tự ý merge `main`**.
- Luôn chỉnh sửa, build và chạy test trên PC trước khi triển khai lên Orin.
- Tái sử dụng công cụ sẵn có trong `deploy/` (`setup.sh`, `update.sh`, `deploy_update.sh`, `status.sh`, `rollback.sh`, `start.sh`, `mode.sh`, `systemd/`).

---

## 2. Deployment Workflow (Orin)

Khi người dùng yêu cầu triển khai phiên bản mới lên Jetson Orin:

1. Xác minh commit cần triển khai **đã được push lên GitHub**.
2. SSH vào Orin.
3. Chạy kiểm tra trước khi deploy:
   ```bash
   ./deploy/status.sh
   ```
4. Xác minh `workspace=MATCH`, branch, Git SHA và trạng thái runtime/service.
5. Kiểm tra điều kiện an toàn trước khi dừng service (không có tác vụ vận hành nguy hiểm đang chạy).
6. Ưu tiên triển khai bằng một lệnh chuẩn:
   ```bash
   ./deploy/deploy_update.sh
   ```
7. Để deployment pipeline tự xử lý:
   - Service lifecycle (`stop` / `start`).
   - Git fetch và fast-forward update.
   - Change detection và selective build (kèm downstream packages).
   - Validation.
   - Khởi động lại service và health check khi phù hợp.
8. Kiểm tra lại Git SHA, `Last build status`, trạng thái `souta-robot.service` và `health.json`.
9. Báo cáo ngắn gọn kết quả nghiệm thu theo mục 6.

> Giữ nguyên **Developer Mode** hoặc **Product Mode** hiện tại. Nếu service ban đầu đang `inactive`, không tự ý khởi động trừ khi nhiệm vụ yêu cầu chạy runtime và đã đủ điều kiện an toàn.

---

## 3. Các hành vi cần tránh khi deploy

Không mặc định dùng các cách sau để deploy bản chính thức lên Orin:

- `git pull` trực tiếp vào runtime workspace.
- `scp`/`rsync` source code thay thế Git deployment.
- `colcon build` toàn bộ workspace thủ công.
- `colcon build --packages-select` thủ công.
- Xóa `build/`, `install/`, `log/` tùy tiện.
- `git reset --hard` hoặc `git clean -fd`.
- Tự viết deployment script mới khi công cụ trong `deploy/` đã đáp ứng.

**Ngoại lệ:** Cho phép build/đồng bộ thủ công khi debug candidate chưa commit, kiểm thử độc lập hoặc sửa chính deployment pipeline. Phải nêu rõ lý do và nghiệm thu lại bằng `./deploy/deploy_update.sh` sau khi commit chính thức đã được push.

---

## 4. Test & Recovery

- **Không mặc định bỏ qua test bằng `--no-test`.**
- Nếu gặp lỗi môi trường `pytest`/lint đã biết, chạy targeted tests phù hợp (ví dụ `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`) và ghi rõ giới hạn trong báo cáo.
- Khi deployment thất bại: kiểm tra `.deploy/state.env`, log trong `.deploy/logs/` và `last-good` commit.
- Khôi phục bằng `./deploy/rollback.sh` theo đúng cơ chế hiện có.
- **Không** khởi động runtime từ build thất bại.
- **Không** coi deployment thành công nếu health check bắt buộc chưa đạt, kể cả khi lệnh trả exit code `0`.

---

## 5. Bảo toàn hệ thống & An toàn

- Không tự ý thay đổi JetPack, CUDA, TensorRT, OpenCV, Python environment hoặc GPU stack.
- Bảo toàn model, map, config, API key, calibration, dữ liệu vận hành và cấu hình local.
- Không tự ý reboot, đổi mode (`./deploy/mode.sh`), kích hoạt motor, Hoverboard controller hoặc Nav2 ngoài phạm vi đã được người dùng cho phép.
- Không tự ý reset USB toàn cục hoặc tắt dịch vụ SSH/desktop recovery.

---

## 6. Báo cáo sau mỗi lần deployment

Mỗi báo cáo deployment phải nêu ngắn gọn:

- Branch và commit SHA trên PC / GitHub / Orin.
- Workspace runtime.
- Lệnh deployment thực tế đã chạy.
- Các package được rebuild và thời gian build (hoặc `mode=skip`).
- Kết quả test và runtime health (`health.json` / service).
- Phân loại rõ: **PASS / WARN / FAIL / PENDING**.
- Mọi trường hợp phải bypass deployment tool (nếu có) và lý do cụ thể.
