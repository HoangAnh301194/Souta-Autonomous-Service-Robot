"""peripheral_panel.py - Reusable M4.1B/M4.2B Peripheral Diagnostics widget."""
from __future__ import annotations

import threading
import time
from typing import Any, Optional

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from robot_ui.kiosk.pages.system_status.components import StatusPill, create_section_card
from robot_ui.kiosk.pages.system_status.contracts import HealthStatus
from robot_ui.kiosk.pages.system_status.startup_health import (
    default_hint_for_device,
    load_startup_health,
    map_m4_state_to_health_status,
)
from robot_ui.kiosk.pages.system_status.theme import KioskTheme


def _peripheral_pill_status(label: str, *, active: Optional[bool]) -> HealthStatus:
    if active is False:
        return HealthStatus.UNKNOWN
    value = str(label).upper().strip()
    if value in ("CONNECTED", "OK", "HEALTHY", "IDLE", "RUNNING"):
        return HealthStatus.HEALTHY
    if value in ("DEGRADED", "RECOVERING", "WAITING", "WAITING_RECONNECT", "MISSING"):
        return HealthStatus.WARNING
    if value in ("DISCONNECTED", "IDENTITY_MISMATCH", "ERROR", "FAILED", "ISOLATED"):
        return HealthStatus.CRITICAL
    return HealthStatus.UNKNOWN


def _truncate_text(text: str, limit: int = 72) -> str:
    clean = text.replace("\n", " ").strip()
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


class PeripheralDiagnosticsPanel(QWidget):
    """Compact touch-friendly panel for M4.1B/M4.2B peripheral health.

    Supports two modes to avoid duplicating logic across screens:
    - Hardware mode (``show_rescan=False``): shows full 3-tier status, Hz, path, counts.
    - Diagnostics mode (``show_rescan=True``): adds warning banner, background rescan,
      and full error detail dialogs with Vietnamese remediation hints.
    """

    _snapshot_loaded = pyqtSignal(object)

    def __init__(
        self,
        *,
        title: str = "NGOẠI VI PHẦN CỨNG (M4.1B / M4.2B)",
        accent: str = "#38BDF8",
        show_warnings: bool = True,
        show_rescan: bool = False,
        only_issues: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._show_warnings = show_warnings
        self._show_rescan = show_rescan
        self._only_issues = only_issues
        self._rows: dict[str, dict[str, Any]] = {}
        self._devices: dict[str, dict[str, Any]] = {}
        self._rescan_busy = False

        self._snapshot_loaded.connect(self._on_snapshot_loaded)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(2000)
        self._refresh_timer.timeout.connect(self.refresh_from_disk)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card, body = create_section_card(title, accent)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.lbl_meta = QLabel("Chưa phát hiện dữ liệu thiết bị từ health.json")
        self.lbl_meta.setTextFormat(Qt.PlainText)
        self.lbl_meta.setWordWrap(True)
        self.lbl_meta.setStyleSheet(f"color: {KioskTheme.COLOR_TEXT_MUTED}; font-size: 11px;")
        top.addWidget(self.lbl_meta, 1)

        self.btn_rescan: Optional[QPushButton] = None
        if self._show_rescan:
            self.btn_rescan = QPushButton("Quét lại")
            self.btn_rescan.setFixedSize(92, KioskTheme.TOUCH_TARGET_MIN)
            self.btn_rescan.setCursor(Qt.PointingHandCursor)
            self.btn_rescan.setStyleSheet(f"""
                QPushButton {{
                    background-color: {KioskTheme.COLOR_SURFACE_ALT};
                    border: 1px solid {KioskTheme.COLOR_ACCENT};
                    color: {KioskTheme.COLOR_ACCENT};
                    border-radius: 6px;
                    font-size: 12px;
                    font-weight: 700;
                }}
                QPushButton:disabled {{
                    color: {KioskTheme.COLOR_TEXT_MUTED};
                    border-color: {KioskTheme.COLOR_CARD_BORDER};
                }}
            """)
            self.btn_rescan.clicked.connect(self.request_rescan)
            top.addWidget(self.btn_rescan)
        body.addLayout(top)

        self.warning_banner = QFrame()
        self.warning_banner.setStyleSheet(f"""
            QFrame {{
                background-color: {KioskTheme.COLOR_WARNING_BG};
                border: 1px solid {KioskTheme.COLOR_WARNING};
                border-radius: 6px;
            }}
        """)
        wb_layout = QVBoxLayout(self.warning_banner)
        wb_layout.setContentsMargins(10, 6, 10, 6)
        self.lbl_warnings = QLabel("")
        self.lbl_warnings.setTextFormat(Qt.PlainText)
        self.lbl_warnings.setWordWrap(True)
        self.lbl_warnings.setStyleSheet(
            f"color: {KioskTheme.COLOR_WARNING}; font-size: 11px; font-weight: 600;"
        )
        wb_layout.addWidget(self.lbl_warnings)
        self.warning_banner.hide()
        body.addWidget(self.warning_banner)

        self._rows_layout = QVBoxLayout()
        self._rows_layout.setSpacing(6)
        body.addLayout(self._rows_layout)

        self.lbl_empty = QLabel("Chưa có dữ liệu ngoại vi (chạy qua robot_startup.py để hiển thị).")
        self.lbl_empty.setTextFormat(Qt.PlainText)
        self.lbl_empty.setWordWrap(True)
        self.lbl_empty.setStyleSheet(f"color: {KioskTheme.COLOR_TEXT_SECONDARY}; font-size: 11px;")
        body.addWidget(self.lbl_empty)

        outer.addWidget(card)
        self.update_snapshot(load_startup_health())
        self._refresh_timer.start()

    def refresh_from_disk(self) -> None:
        """Reload health.json only while visible to avoid idle background polling."""
        if not self.isVisible():
            return
        self.update_snapshot(load_startup_health())

    def request_rescan(self) -> None:
        """Run load_startup_health() in a worker thread without blocking Qt main loop."""
        if self._rescan_busy:
            return
        self._rescan_busy = True
        if self.btn_rescan is not None:
            self.btn_rescan.setEnabled(False)
            self.btn_rescan.setText("Đang quét…")

        def _worker() -> None:
            snapshot = load_startup_health()
            self._snapshot_loaded.emit(snapshot)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_snapshot_loaded(self, snapshot: Any) -> None:
        self._rescan_busy = False
        if self.btn_rescan is not None:
            self.btn_rescan.setEnabled(True)
            self.btn_rescan.setText("Quét lại")
        if not self.isVisible():
            return
        if isinstance(snapshot, dict):
            self.update_snapshot(snapshot)

    def _clear_rows(self) -> None:
        for key in list(self._rows):
            row_info = self._rows.pop(key)
            row_info["frame"].deleteLater()

    def _show_device_detail(self, device_key: str) -> None:
        device = self._devices.get(device_key)
        if not device:
            return
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        dialog.setModal(True)
        dialog.setWindowTitle(f"Chi tiết thiết bị: {device.get('name', device_key)}")
        dialog.setFixedSize(680, 380)
        dialog.setStyleSheet(f"""
            QDialog {{
                background-color: {KioskTheme.COLOR_SURFACE};
                border: 2px solid {KioskTheme.COLOR_ACCENT};
                border-radius: 12px;
            }}
            QLabel {{
                color: {KioskTheme.COLOR_TEXT_PRIMARY};
            }}
            QPlainTextEdit {{
                background-color: {KioskTheme.COLOR_SURFACE_ALT};
                color: {KioskTheme.COLOR_TEXT_PRIMARY};
                border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                border-radius: 8px;
                padding: 10px;
                font-size: 13px;
            }}
        """)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(18, 14, 18, 16)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title_lbl = QLabel(f"Chi tiết: {device.get('name', device_key)}")
        title_lbl.setTextFormat(Qt.PlainText)
        title_lbl.setStyleSheet(
            f"color: {KioskTheme.COLOR_ACCENT}; font-size: 16px; font-weight: 800;"
        )
        header.addWidget(title_lbl, 1)

        btn_x = QPushButton("✕")
        btn_x.setFixedSize(44, 44)
        btn_x.setCursor(Qt.PointingHandCursor)
        btn_x.setStyleSheet(f"""
            QPushButton {{
                background-color: {KioskTheme.COLOR_SURFACE_ALT};
                color: {KioskTheme.COLOR_TEXT_PRIMARY};
                border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                border-radius: 8px;
                font-size: 18px;
                font-weight: 800;
            }}
            QPushButton:pressed {{
                background-color: {KioskTheme.COLOR_CRITICAL};
                color: #FFFFFF;
            }}
        """)
        btn_x.clicked.connect(dialog.reject)
        header.addWidget(btn_x)
        layout.addLayout(header)

        hint = default_hint_for_device(device)
        lines = [
            f"Thiết bị          : {device.get('name', device_key)} ({device_key})",
            f"Giao tiếp         : {device.get('interface', '—')}",
            f"Đường dẫn         : {device.get('device_path') or '—'}",
            f"Identity mong đợi : {device.get('expected_identity') or '—'}",
            f"Tầng Physical     : {device.get('physical_status')}",
            f"Tầng Comm         : {device.get('comm_status')}",
            f"Tầng Driver       : {device.get('driver_status')}",
            f"Tầng ROS          : {device.get('ros_status')}",
            f"Recovery          : {device.get('recovery_status')}  |  Disconnect: {device.get('disconnect_count', 0)}  |  Retry: {device.get('retry_count', 0)}",
            "",
            f"Lỗi gần nhất      : {device.get('last_error') or 'Không có'}",
            f"Gợi ý xử lý       : {hint}",
        ]
        editor = QPlainTextEdit()
        editor.setReadOnly(True)
        editor.setPlainText("\n".join(lines))
        layout.addWidget(editor, 1)

        btn_close = QPushButton("ĐÓNG")
        btn_close.setMinimumHeight(48)
        btn_close.setCursor(Qt.PointingHandCursor)
        btn_close.setStyleSheet(f"""
            QPushButton {{
                background-color: {KioskTheme.COLOR_ACCENT};
                color: #0B111A;
                border: none;
                border-radius: 8px;
                font-size: 14px;
                font-weight: 800;
            }}
            QPushButton:pressed {{
                background-color: #FFD480;
            }}
        """)
        btn_close.clicked.connect(dialog.accept)
        layout.addWidget(btn_close)

        top = self.window()
        if top is not None:
            geo = top.geometry()
            x = geo.x() + max(0, (geo.width() - dialog.width()) // 2)
            y = geo.y() + max(0, (geo.height() - dialog.height()) // 2)
            dialog.move(x, y)
        dialog.exec_()

    def update_snapshot(self, snapshot: dict[str, Any]) -> None:
        """Render normalized M4.1B/M4.2B device diagnostics and warnings."""
        if not isinstance(snapshot, dict):
            return
        devices = snapshot.get("devices") if isinstance(snapshot.get("devices"), dict) else {}
        warnings = snapshot.get("warnings") if isinstance(snapshot.get("warnings"), list) else []
        updated_at = snapshot.get("updated_at")
        active = snapshot.get("active")
        error = snapshot.get("error")

        if error:
            self.lbl_meta.setText(f"Nguồn: health.json (lỗi dữ liệu: {error})")
        elif updated_at is not None:
            try:
                stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(updated_at)))
            except (TypeError, ValueError, OverflowError, OSError):
                stamp = "không hợp lệ"
            if active is False:
                self.lbl_meta.setText(f"Phiên startup đã kết thúc · Dữ liệu cuối: {stamp}")
            else:
                self.lbl_meta.setText(f"Nguồn: health.json · Cập nhật: {stamp}")
        elif snapshot.get("path"):
            self.lbl_meta.setText("Nguồn: health.json (chưa đọc được dữ liệu hợp lệ)")
        else:
            self.lbl_meta.setText("Chưa phát hiện health.json từ phiên robot_startup.py")

        if self._show_warnings and warnings:
            self.lbl_warnings.setText("\n".join(f"• {w}" for w in warnings))
            self.warning_banner.show()
        else:
            self.warning_banner.hide()

        self._devices = {k: dict(v) for k, v in devices.items() if isinstance(v, dict)}
        if self._only_issues:
            display_keys = [
                k for k in sorted(self._devices)
                if self._devices[k].get("physical_status") not in ("CONNECTED", "DISABLED")
                or self._devices[k].get("driver_status") in ("DEGRADED", "RECOVERING", "FAILED", "MISSING")
                or bool(self._devices[k].get("last_error"))
            ]
        else:
            display_keys = sorted(self._devices)

        if not display_keys:
            self._clear_rows()
            if self._only_issues and self._devices:
                self.lbl_empty.setText("Không phát hiện lỗi ngoại vi nào đang hoạt động.")
            else:
                self.lbl_empty.setText("Chưa có dữ liệu ngoại vi (chạy qua robot_startup.py để hiển thị).")
            self.lbl_empty.show()
            return

        self.lbl_empty.hide()
        for key in list(self._rows):
            if key not in display_keys:
                row_info = self._rows.pop(key)
                row_info["frame"].deleteLater()

        for key in display_keys:
            device = self._devices[key]
            phys = str(device.get("physical_status", "UNKNOWN"))
            driver = str(device.get("driver_status", "UNKNOWN"))
            ros = str(device.get("ros_status", "UNKNOWN"))
            rate_hz = device.get("rate_hz")
            last_seen = device.get("last_seen")
            disconnects = int(device.get("disconnect_count", 0))
            retries = int(device.get("retry_count", 0))
            last_error = str(device.get("last_error", "")).strip()

            rate_str = f"{rate_hz:.1f} Hz" if isinstance(rate_hz, (int, float)) else "—"
            if isinstance(last_seen, (int, float)):
                try:
                    seen_str = time.strftime("%H:%M:%S", time.localtime(float(last_seen)))
                except (TypeError, ValueError, OverflowError, OSError):
                    seen_str = "—"
            else:
                seen_str = "—"

            if key not in self._rows:
                frame = QFrame()
                frame.setStyleSheet(f"""
                    QFrame {{
                        background-color: {KioskTheme.COLOR_SURFACE_ALT};
                        border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                        border-radius: 6px;
                    }}
                """)
                row_layout = QVBoxLayout(frame)
                row_layout.setContentsMargins(10, 6, 10, 6)
                row_layout.setSpacing(4)

                header_row = QHBoxLayout()
                header_row.setSpacing(6)
                lbl_name = QLabel(str(device.get("name", key)))
                lbl_name.setTextFormat(Qt.PlainText)
                lbl_name.setStyleSheet(
                    f"color: {KioskTheme.COLOR_TEXT_PRIMARY}; font-size: 12px; font-weight: 700;"
                )
                header_row.addWidget(lbl_name, 1)

                pill_phys = StatusPill(f"PHY: {phys}", _peripheral_pill_status(phys, active=active))
                pill_drv = StatusPill(f"DRV: {driver}", map_m4_state_to_health_status(driver, active=active))
                pill_ros = StatusPill(f"ROS: {ros}", map_m4_state_to_health_status(ros, active=active))
                header_row.addWidget(pill_phys)
                header_row.addWidget(pill_drv)
                header_row.addWidget(pill_ros)

                btn_detail = QPushButton("Chi tiết")
                btn_detail.setFixedSize(68, 30)
                btn_detail.setCursor(Qt.PointingHandCursor)
                btn_detail.setStyleSheet(f"""
                    QPushButton {{
                        background-color: {KioskTheme.COLOR_SURFACE};
                        border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                        color: {KioskTheme.COLOR_ACCENT};
                        border-radius: 5px;
                        font-size: 11px;
                        font-weight: 700;
                    }}
                """)
                btn_detail.clicked.connect(lambda _, dk=key: self._show_device_detail(dk))
                header_row.addWidget(btn_detail)
                row_layout.addLayout(header_row)

                lbl_sub = QLabel("")
                lbl_sub.setTextFormat(Qt.PlainText)
                lbl_sub.setWordWrap(True)
                lbl_sub.setStyleSheet(f"color: {KioskTheme.COLOR_TEXT_MUTED}; font-size: 10px;")
                row_layout.addWidget(lbl_sub)

                self._rows_layout.addWidget(frame)
                self._rows[key] = {
                    "frame": frame,
                    "name": lbl_name,
                    "sub": lbl_sub,
                    "pill_phys": pill_phys,
                    "pill_drv": pill_drv,
                    "pill_ros": pill_ros,
                }

            row_info = self._rows[key]
            row_info["name"].setText(str(device.get("name", key)))
            row_info["pill_phys"].set_status(f"PHY: {phys}", _peripheral_pill_status(phys, active=active))
            row_info["pill_drv"].set_status(f"DRV: {driver}", map_m4_state_to_health_status(driver, active=active))
            row_info["pill_ros"].set_status(f"ROS: {ros}", map_m4_state_to_health_status(ros, active=active))

            meta_line = (
                f"{device.get('interface', '—')} · {device.get('device_path') or '—'} · "
                f"{rate_str} · seen {seen_str} · disc {disconnects} · retry {retries}"
            )
            if last_error:
                meta_line = f"{meta_line}\nLỗi: {_truncate_text(last_error)}"
            row_info["sub"].setText(meta_line)
