"""overview.py - Screen 1: System Status Overview.

Features:
- Header with Back button (to Admin Page) & overall health pill
- Overall Robot Status Card with computed status & quick badges (Battery, Localization, Nav2)
- Dynamic Active Warning Bar (auto-hides when 0 warnings)
- 2x2 Module Grid for navigation into Module Detail Screens
- Tailored for 800x480 Kiosk touch display
"""
from __future__ import annotations

import math
from typing import Any, Optional

from PyQt5.QtCore import QObject, Qt, QThreadPool, QTimer, pyqtSignal
from PyQt5.QtGui import QHideEvent, QShowEvent
from PyQt5.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from robot_ui.kiosk.pages.system_status.components import (
    ModuleCard,
    PageHeader,
    StatusPill,
    load_pixmap,
)
from robot_ui.kiosk.pages.system_status.contracts import (
    HealthStatus,
    HostTelemetrySnapshot,
    PowerWaterSnapshot,
    SystemTelemetrySnapshot,
    compute_overall_health,
)
from robot_ui.kiosk.pages.system_status.startup_health import load_startup_health
from robot_ui.kiosk.pages.system_status.theme import KIOSK_BASE_QSS, KioskTheme


_MODULE_SUMMARY = {
    HealthStatus.UNKNOWN: "Chưa có dữ liệu",
    HealthStatus.STOPPED: "Đang dừng",
    HealthStatus.WARNING: "Có cảnh báo",
    HealthStatus.CRITICAL: "Gặp lỗi",
}


class _StartupHealthResult(QObject):
    loaded = pyqtSignal(dict)

    def read(self) -> None:
        self.loaded.emit(load_startup_health())


class SystemOverviewScreen(QWidget):
    """Screen 1: High-level System Status Overview for Souta Kiosk."""

    navigate_to_module = pyqtSignal(str)   # "sensors", "hardware", "ros2", "diagnostics"
    back_to_admin_requested = pyqtSignal()

    def __init__(
        self,
        icons: Optional[dict[str, Any]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("systemOverviewScreen")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(KIOSK_BASE_QSS + f"""
            QWidget#systemOverviewScreen {{ background: {KioskTheme.COLOR_BG}; }}
            QPushButton#overviewWarningLink {{
                color: {KioskTheme.COLOR_ACCENT};
                font-size: 11px;
                font-weight: bold;
                padding: 2px 8px;
            }}
        """)
        self.icons = icons or {}
        self._current_warnings: list[str] = []

        self._init_ui()
        self._startup_health_result = _StartupHealthResult()
        self._startup_health_result.loaded.connect(self._update_nav_badge, Qt.QueuedConnection)
        self._startup_health_pending = False
        self._nav_timer = QTimer(self)
        self._nav_timer.setInterval(2000)
        self._nav_timer.timeout.connect(self._refresh_nav_badge)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._set_badge(self.badge_nav, "CHƯA RÕ", HealthStatus.UNKNOWN)
        self._refresh_nav_badge()
        self._nav_timer.start()

    def hideEvent(self, event: QHideEvent) -> None:
        self._nav_timer.stop()
        super().hideEvent(event)

    def _refresh_nav_badge(self) -> None:
        if not self._startup_health_pending:
            self._startup_health_pending = True
            QThreadPool.globalInstance().start(self._startup_health_result.read)

    def _update_nav_badge(self, snapshot: dict[str, Any]) -> None:
        self._startup_health_pending = False
        text, status = "CHƯA RÕ", HealthStatus.UNKNOWN
        if snapshot.get("active") is True and not snapshot.get("error"):
            locked = snapshot.get("motor_locked")
            readiness = snapshot.get("navigation_readiness")
            if locked is True or readiness == "MOTION_LOCKED":
                text, status = "ĐÃ KHÓA", HealthStatus.WARNING
            elif locked is False and readiness == "READY":
                text, status = "SẴN SÀNG", HealthStatus.HEALTHY
            elif locked is False and readiness and readiness != "UNKNOWN":
                text, status = "CHƯA SẴN SÀNG", HealthStatus.WARNING
        self._set_badge(self.badge_nav, text, status)

    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 12, 18, 16)
        layout.setSpacing(10)

        # 1. Header with Back button (Touch Target >= 44px)
        self.header = PageHeader(
            title="TRẠNG THÁI HỆ THỐNG",
            subtitle="Souta Robot",
            back_callback=self.back_to_admin_requested.emit,
            back_icon_path=self.icons.get("back"),
            status_text="UNKNOWN",
            status=HealthStatus.UNKNOWN,
        )
        layout.addLayout(self.header)

        # 2. Overall Robot Status Card
        self.card_overall = QFrame()
        self.card_overall.setObjectName("overallStatusCard")
        self.card_overall.setStyleSheet(f"""
            QFrame#overallStatusCard {{
                background-color: {KioskTheme.COLOR_SURFACE};
                border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                border-left: 5px solid {KioskTheme.COLOR_ACCENT};
                border-radius: {KioskTheme.CARD_RADIUS};
            }}
        """)
        overall_layout = QVBoxLayout(self.card_overall)
        overall_layout.setContentsMargins(16, 12, 16, 12)
        overall_layout.setSpacing(8)

        # Top row: Robot status title & main state
        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        self.lbl_robot_icon = QLabel()
        self.lbl_robot_icon.setFixedSize(32, 32)
        r_pm = load_pixmap(self.icons.get("status"), size=28)
        if r_pm:
            self.lbl_robot_icon.setPixmap(r_pm)
            top_row.addWidget(self.lbl_robot_icon)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.lbl_overall_title = QLabel("TRẠNG THÁI TỔNG THỂ ROBOT")
        self.lbl_overall_title.setStyleSheet(f"color: {KioskTheme.COLOR_TEXT_SECONDARY}; font-size: 11px; font-weight: 700; letter-spacing: 0.5px;")
        self.lbl_overall_headline = QLabel("ĐANG KHỞI TẠO...")
        self.lbl_overall_headline.setStyleSheet(f"color: {KioskTheme.COLOR_TEXT_PRIMARY}; font-size: 16px; font-weight: 800;")
        title_col.addWidget(self.lbl_overall_title)
        title_col.addWidget(self.lbl_overall_headline)
        top_row.addLayout(title_col)
        top_row.addStretch()

        self.overall_pill = StatusPill("UNKNOWN", HealthStatus.UNKNOWN)
        top_row.addWidget(self.overall_pill)
        overall_layout.addLayout(top_row)

        # Bottom row: 3 Quick Telemetry Badges (Battery, Localization, Nav2)
        badges_row = QHBoxLayout()
        badges_row.setSpacing(8)

        self.badge_bat = self._create_quick_badge("PIN", "--%", HealthStatus.UNKNOWN)
        self.badge_loc = self._create_quick_badge("ĐỊNH VỊ", "CHƯA RÕ", HealthStatus.UNKNOWN)
        self.badge_nav = self._create_quick_badge("NAV2", "CHƯA RÕ", HealthStatus.UNKNOWN)

        badges_row.addWidget(self.badge_bat)
        badges_row.addWidget(self.badge_loc)
        badges_row.addWidget(self.badge_nav)
        overall_layout.addLayout(badges_row)

        layout.addWidget(self.card_overall)

        # 3. Dynamic Warning Bar (Initially hidden)
        self.warning_bar = QFrame()
        self.warning_bar.setStyleSheet(f"""
            QFrame {{
                background-color: {KioskTheme.COLOR_WARNING_BG};
                border: 1px solid {KioskTheme.COLOR_WARNING};
                border-radius: 6px;
                padding: 6px 12px;
            }}
        """)
        wb_layout = QHBoxLayout(self.warning_bar)
        wb_layout.setContentsMargins(8, 4, 8, 4)
        self.lbl_warning_text = QLabel("Cảnh báo hệ thống")
        self.lbl_warning_text.setStyleSheet(f"color: {KioskTheme.COLOR_WARNING}; font-size: 11px; font-weight: bold;")
        wb_layout.addWidget(self.lbl_warning_text)
        wb_layout.addStretch()
        self.btn_warning_link = QPushButton("Chi tiết")
        self.btn_warning_link.setFixedHeight(28)
        self.btn_warning_link.setObjectName("overviewWarningLink")
        self.btn_warning_link.clicked.connect(self._on_warning_detail_clicked)
        wb_layout.addWidget(self.btn_warning_link)
        self.warning_bar.hide()
        layout.addWidget(self.warning_bar)

        # 4. Module Grid 2x2 (Touch Targets >= 44px)
        grid = QGridLayout()
        grid.setSpacing(10)

        # Card 1: Sensors & AI
        self.card_sensors = ModuleCard(
            title="Cảm biến và AI",
            subtitle="LiDAR · Camera Astra · YOLO",
            icon_path=self.icons.get("status"),
            status_text="UNKNOWN",
            status=HealthStatus.UNKNOWN,
        )
        self.card_sensors.clicked.connect(lambda: self.navigate_to_module.emit("sensors"))
        grid.addWidget(self.card_sensors, 0, 0)

        # Card 2: Hardware
        self.card_hardware = ModuleCard(
            title="Phần cứng",
            subtitle="Jetson Orin · Pin 36V · Nước",
            icon_path=self.icons.get("status"),
            status_text="UNKNOWN",
            status=HealthStatus.UNKNOWN,
        )
        self.card_hardware.clicked.connect(lambda: self.navigate_to_module.emit("hardware"))
        grid.addWidget(self.card_hardware, 0, 1)

        # Card 3: ROS 2 System
        self.card_ros2 = ModuleCard(
            title="Hệ thống ROS 2",
            subtitle="Node · Tầng · Cổng nối tiếp",
            icon_path=self.icons.get("settings"),
            status_text="STOPPED",
            status=HealthStatus.STOPPED,
        )
        self.card_ros2.clicked.connect(lambda: self.navigate_to_module.emit("ros2"))
        grid.addWidget(self.card_ros2, 1, 0)

        # Card 4: Diagnostics
        self.card_diagnostics = ModuleCard(
            title="Chẩn đoán",
            subtitle="Kiểm tra trước ca và thử thiết bị",
            icon_path=self.icons.get("settings"),
            status_text="STANDBY",
            status=HealthStatus.UNKNOWN,
        )
        self.card_diagnostics.clicked.connect(lambda: self.navigate_to_module.emit("diagnostics"))
        grid.addWidget(self.card_diagnostics, 1, 1)

        for card, status in (
            (self.card_sensors, HealthStatus.UNKNOWN),
            (self.card_hardware, HealthStatus.UNKNOWN),
            (self.card_ros2, HealthStatus.STOPPED),
            (self.card_diagnostics, HealthStatus.UNKNOWN),
        ):
            card.lbl_bottom.setText(_MODULE_SUMMARY[status])

        layout.addLayout(grid)
        layout.addStretch()

    def _create_quick_badge(self, label: str, value: str, status: HealthStatus) -> QFrame:
        badge = QFrame()
        badge.setStyleSheet(f"""
            QFrame {{
                background-color: {KioskTheme.COLOR_SURFACE_ALT};
                border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                border-radius: 6px;
                padding: 4px 10px;
            }}
        """)
        bl = QHBoxLayout(badge)
        bl.setContentsMargins(6, 4, 6, 4)
        bl.setSpacing(6)

        lbl_k = QLabel(label)
        lbl_k.setStyleSheet(f"color: {KioskTheme.COLOR_TEXT_SECONDARY}; font-size: 10px; font-weight: bold;")
        bl.addWidget(lbl_k)

        lbl_v = QLabel(value)
        color = KioskTheme.get_status_color(status)
        lbl_v.setStyleSheet(f"color: {color}; font-size: 11px; font-weight: 800;")
        bl.addWidget(lbl_v)
        badge.lbl_val = lbl_v  # attach for fast access
        return badge

    @staticmethod
    def _set_badge(badge: QFrame, text: str, status: HealthStatus) -> None:
        color = KioskTheme.get_status_color(status)
        badge.lbl_val.setText(text)
        badge.lbl_val.setStyleSheet(f"color: {color}; font-size: 11px; font-weight: 800;")

    def update_telemetry(
        self,
        sensors: SystemTelemetrySnapshot,
        host: HostTelemetrySnapshot,
        power: PowerWaterSnapshot,
    ) -> None:
        """Update Overview cards & calculated overall health status."""
        health, headline, warnings = compute_overall_health(sensors, host, power)

        # Header status
        self.header.set_status(health.value, health)

        # Overall Status Card
        self.lbl_overall_headline.setText(headline)
        self.overall_pill.set_status(health.value, health)
        border_color = KioskTheme.get_status_color(health)
        self.card_overall.setStyleSheet(f"""
            QFrame#overallStatusCard {{
                background-color: {KioskTheme.COLOR_SURFACE};
                border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                border-left: 5px solid {border_color};
                border-radius: {KioskTheme.CARD_RADIUS};
            }}
        """)

        # Quick Badges
        # 1. Battery
        percent = power.battery_percent
        # Snapshots start with 0% and nominal voltage before any battery reading.
        has_voltage_reading = power.voltage_source in (
            "hoverboard (/hoverboard/battery_voltage)",
            "battery (/battery)",
        )
        if not math.isfinite(percent) or percent < 0 or (percent == 0 and not has_voltage_reading):
            self._set_badge(self.badge_bat, "--%", HealthStatus.UNKNOWN)
        else:
            battery_status = (
                HealthStatus.HEALTHY if percent >= 30 else
                HealthStatus.WARNING if percent >= 15 else HealthStatus.CRITICAL
            )
            self._set_badge(self.badge_bat, f"{percent:.0f}% ({power.voltage_smooth:.1f}V)", battery_status)

        # 2. Localization
        if sensors.tf_map_odom_ok:
            self.badge_loc.lbl_val.setText("ĐÃ ĐỊNH VỊ")
            self.badge_loc.lbl_val.setStyleSheet(f"color: {KioskTheme.COLOR_HEALTHY}; font-size: 11px; font-weight: 800;")
        else:
            self.badge_loc.lbl_val.setText("MẤT DẤU")
            self.badge_loc.lbl_val.setStyleSheet(f"color: {KioskTheme.COLOR_CRITICAL}; font-size: 11px; font-weight: 800;")

        # 3. Dynamic Warning Bar
        self._current_warnings = warnings
        if warnings:
            self.lbl_warning_text.setText(f"Cảnh báo: {warnings[0]}")
            self.warning_bar.show()
        else:
            self.warning_bar.hide()

        # Update Module Cards
        # Module A (Sensors)
        s_health = HealthStatus.UNKNOWN
        if sensors.lidar_hz > 5.0 and sensors.tf_odom_base_ok:
            s_health = HealthStatus.HEALTHY
        elif sensors.lidar_hz > 0 or sensors.odom_hz > 0 or sensors.tf_odom_base_ok:
            s_health = HealthStatus.WARNING
        self.card_sensors.set_status(
            s_health.value,
            s_health,
            _MODULE_SUMMARY.get(s_health, f"LiDAR: {sensors.lidar_hz:.1f} Hz | RF2O: {sensors.odom_hz:.1f} Hz"),
        )

        # Module B (Hardware)
        h_health = HealthStatus.UNKNOWN
        if host.cpu_temp >= 85:
            h_health = HealthStatus.CRITICAL
        elif host.cpu_temp >= 75:
            h_health = HealthStatus.WARNING
        elif host.cpu_temp > 0:
            h_health = HealthStatus.HEALTHY
        self.card_hardware.set_status(
            h_health.value,
            h_health,
            _MODULE_SUMMARY.get(h_health, f"Jetson: {host.cpu_temp:.1f}°C | CPU: {host.cpu_pct:.0f}%"),
        )

    def update_ros2_status(self, active_count: int, total_count: int = 5) -> None:
        """Update the ROS 2 module based on its active layers."""
        if active_count <= 0:
            status = HealthStatus.STOPPED
        elif active_count < total_count:
            status = HealthStatus.WARNING
        else:
            status = HealthStatus.HEALTHY
        status_text = f"{active_count}/{total_count} ACTIVE" if active_count > 0 else status.value
        summary = _MODULE_SUMMARY.get(status, f"Tất cả {total_count} tầng đang chạy")
        self.card_ros2.set_status(status_text, status, summary)

    def _on_warning_detail_clicked(self) -> None:
        """Route to appropriate detail screen based on top warning."""
        if not self._current_warnings:
            return
        w = self._current_warnings[0].lower()
        if any(k in w for k in ("pin", "nhiệt độ", "ram", "disk", "nước", "gateway", "bình")):
            self.navigate_to_module.emit("hardware")
        elif any(k in w for k in ("lidar", "camera", "tf", "vật cản", "ai", "yolo")):
            self.navigate_to_module.emit("sensors")
        elif any(k in w for k in ("layer", "tiến trình", "ros")):
            self.navigate_to_module.emit("ros2")
        else:
            self.navigate_to_module.emit("sensors")
