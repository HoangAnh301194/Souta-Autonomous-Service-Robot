# M5.UI — Kiosk UI/UX & Functional Audit Summary

> Branch: `feature/system-packaging` · Audit baseline: `3d67c5f`  
> Scope: `src/robot_ui/robot_ui/kiosk/` (`36` Python files, `20,826` LOC)  
> Methods: Offscreen `1024×600` PyQt5 rendering (`16/16` screenshots), UI.1 inventory subagent, Codex CLI backend/duplication audit

## 1. Key Metrics

- **Top-level pages:** `9` (`idle`, `home`, `chat`, `service`, `admin`, `navigation`, `slam`, `system_config`, `detection_debug`)
- **Nested subpages:** `9` (`NavigationPage`: 2, `SlamMapPage`: 2, `SystemConfigPage`: 5)
- **Dialogs / Keyboards:** `AdminPinDialog`, `TouchMapNameDialog`, `InitialPoseDialog`, `DangerousActionDialog`, 2 device detail modals, 15 `QMessageBox` calls
- **Interactive elements (rendered):** `244` buttons, `44` visible buttons `< 38px` (`NavigationPage`: 15, `SlamMapPage`: 9, `ROS2SystemDetailScreen`: 8, `TouchMapNameDialog`: 7, `ChatPage`: 4, `HardwareDetailScreen`: 1)
- **Subprocess sites in Kiosk:** `10` `subprocess.Popen`, `2` `pkill`, `0` `os.system`

## 2. Batch 1 Fixes Applied (Low-Risk P1/P2/P3)

1. **`admin_page.py`:** Removed duplicate `back_button.clicked -> logout_requested` connection (previously triggered `go_back()` twice).
2. **`system_config_page.py`:** Initialized `stt_ok` / `stt_latency_ms` from cached values in `HostTelemetryWorker._collect()` (fixes silent `UnboundLocalError` outside 30s cloud probe window).
3. **`system_status/overview.py`:** Changed hardcoded `badge_nav = "SẴN SÀNG" (HEALTHY)` to honest initial `"CHƯA RÕ" (UNKNOWN)`.
4. **`window.py`:** Added `"system_config"` and `"detection_debug"` to `_admin_authenticated` route guard and logout reset.
5. **`detection_debug_page.py`:** Fixed stale pose topic `/ai/pose_image` → `/pose/image_debug`.
6. **`navigation_page.py` & `slam_page.py`:** Escaped `&` → `&&` on tab labels (`LỘ TRÌNH && TUẦN TRA`, `ĐỊNH VỊ && CHỌN MAP (AMCL)`) to fix Qt mnemonic underscore rendering.

## 3. Remaining Backlog (Batch 2 & Batch 3)

### P0 — Motion Safety (Standalone mode)
- Standalone SLAM/Layer 1 (`ros_node.py:1213, 2171`) can spawn `real_hw_hoverboard.launch.py` when `SOUTA_STARTUP_STOP_FILE` is absent; Diagnostics jog skips motion-lock check in standalone mode.
- E-stop reports latched even if mission stop service is absent; Quick Patrol clears `_is_emergency` and triggers start immediately without waiting for reset confirmation.

### P1 — Backend Consistency
- Managed `Apply Map` reports selection in UI even when backend returns early (`ros_node.py:1343`, `window.py:1071`).
- `config_manager_node` reads legacy `~/ros2_ws/config` and does not refresh in-memory cache on reload.
- Standalone Emergency Cleanup kills processes by name and `/dev/video0-5` holders without ownership check.
- `Diagnostics` preflight reports ready-to-depart using TF + odom rate without checking `motor_locked` / Supervisor readiness.

### P2/P3 — UX & Visual Polish (`1024×600`)
- Duplicate `VỀ ĐIỂM GỐC` button on `NavigationPage`.
- Managed camera checkboxes & serial rescan/swap overpromise; old peripheral renderer in `ros2_system.py` is unused.
- Header `Home` / `DỪNG` / `<` buttons render bright white on dark theme; missing icon glyphs render as `[]`; `Home` clips tightly on `SlamMapPage`.
- Resize 44 touch targets `< 38px` up to `>= 44px`.
- Dead `_admin_idle_timeout_seconds` (90s); disabled Face Recognition placeholders.
