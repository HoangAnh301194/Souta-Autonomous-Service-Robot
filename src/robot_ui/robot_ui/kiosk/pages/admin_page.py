"""Touchscreen admin PIN dialog and robot control overview page."""
from __future__ import annotations

import hmac
from pathlib import Path
from typing import Any, Callable

from PyQt5.QtCore import Qt, QSize, pyqtSignal
from PyQt5.QtGui import QIcon, QPixmap
from PyQt5.QtWidgets import (
    QDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSizePolicy, QStyle, QVBoxLayout, QWidget,
)

from robot_ui.kiosk.pages.base import check_wifi_connected
from robot_ui.kiosk.pages.system_status.theme import KIOSK_BASE_QSS, KioskTheme


class AdminPinDialog(QDialog):
    """Touch keypad. Default PIN '1' is for prototyping, not deployed security."""

    def __init__(self, expected: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.expected = expected
        self.attempts = 0
        self.setWindowTitle("Đăng nhập quản trị")
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setModal(True)
        self.setMinimumWidth(340)
        self.setObjectName("adminPinDialog")
        self.setAttribute(Qt.WA_StyledBackground, True)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 12, 24, 12)
        root.setSpacing(5)
        title = QLabel("QUẢN TRỊ ROBOT")
        title.setObjectName("adminPinTitle")
        title.setAlignment(Qt.AlignCenter)
        root.addWidget(title)
        prompt = QLabel("Nhập mã PIN để truy cập")
        prompt.setAlignment(Qt.AlignCenter)
        root.addWidget(prompt)

        self.entry = QLineEdit()
        self.entry.setEchoMode(QLineEdit.Password)
        self.entry.setInputMethodHints(Qt.ImhDigitsOnly | Qt.ImhSensitiveData)
        self.entry.setMaxLength(12)
        self.entry.setMinimumHeight(48)
        self.entry.setAlignment(Qt.AlignCenter)
        self.entry.returnPressed.connect(self._check)
        root.addWidget(self.entry)
        self.error = QLabel("")
        self.error.setObjectName("adminPinError")
        self.error.setMinimumHeight(24)
        self.error.setAlignment(Qt.AlignCenter)
        root.addWidget(self.error)

        grid = QGridLayout()
        grid.setSpacing(8)
        grid.setAlignment(Qt.AlignCenter)
        btn_w, btn_h = 72, 60
        for row, digits in enumerate((("1", "2", "3"), ("4", "5", "6"), ("7", "8", "9"))):
            for col, digit in enumerate(digits):
                button = QPushButton(digit)
                button.setFixedSize(btn_w, btn_h)
                button.clicked.connect(lambda checked=False, d=digit: self.entry.insert(d))
                grid.addWidget(button, row, col)
        back = QPushButton("Xóa")
        back.setFixedSize(btn_w, btn_h)
        back.clicked.connect(self.entry.backspace)
        grid.addWidget(back, 3, 0)
        zero = QPushButton("0")
        zero.setFixedSize(btn_w, btn_h)
        zero.clicked.connect(lambda: self.entry.insert("0"))
        grid.addWidget(zero, 3, 1)
        self.confirm = QPushButton("OK")
        self.confirm.setObjectName("adminPinConfirm")
        self.confirm.setFixedSize(btn_w, btn_h)
        self.confirm.clicked.connect(self._check)
        grid.addWidget(self.confirm, 3, 2)
        root.addLayout(grid)
        cancel = QPushButton("Hủy")
        cancel.setMinimumHeight(44)
        cancel.clicked.connect(self.reject)
        root.addWidget(cancel)
        self.setStyleSheet(KIOSK_BASE_QSS + f"""
            QDialog#adminPinDialog {{ background: {KioskTheme.COLOR_BG}; }}
            QLabel {{ font-size: 14px; }}
            QLabel#adminPinTitle {{ color: {KioskTheme.COLOR_ACCENT}; font-size: 20px; font-weight: 700; }}
            QLabel#adminPinError {{ color: #ff8585; }}
            QLineEdit {{
                color: {KioskTheme.COLOR_TEXT_PRIMARY};
                background: {KioskTheme.COLOR_SURFACE_ELEVATED};
                border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                border-radius: 8px;
                font-size: 22px;
            }}
            QPushButton {{ font-size: 18px; font-weight: 700; }}
            QPushButton#adminPinConfirm:enabled {{ color: {KioskTheme.COLOR_ACCENT}; }}
        """)

    def _check(self):
        if hmac.compare_digest(self.entry.text(), self.expected):
            self.entry.clear()
            self.accept()
        else:
            self.attempts += 1
            self.error.setText("Mã PIN không đúng")
            self.entry.clear()
            if self.attempts >= 5:
                self.error.setText("Đã nhập sai 5 lần; đóng hộp thoại để thử lại.")
                self.entry.setEnabled(False)
                self.confirm.setEnabled(False)

    def showEvent(self, event):
        super().showEvent(event)
        parent = self.parentWidget()
        if parent is not None and parent.window() is not None:
            geo = parent.window().geometry()
            self.move(
                geo.x() + max(0, (geo.width() - self.width()) // 2),
                geo.y() + max(0, (geo.height() - self.height()) // 2),
            )


class AdminPage(QWidget):
    navigation_requested = pyqtSignal()
    logout_requested = pyqtSignal()
    back_requested = pyqtSignal()
    home_requested = pyqtSignal()
    emergency_stop_requested = pyqtSignal()
    patrol_toggle_requested = pyqtSignal()
    detection_debug_requested = pyqtSignal()
    slam_requested = pyqtSignal()
    start_nav_requested = pyqtSignal()
    stop_nav_requested = pyqtSignal()
    system_status_requested = pyqtSignal()
    system_config_requested = pyqtSignal()
    fullscreen_toggle_requested = pyqtSignal()

    def __init__(
        self,
        nav_icon: Path,
        slam_icon: Path,
        detection_icon: Path | None = None,
        start_nav_icon: Path | None = None,
        stop_nav_icon: Path | None = None,
        status_icon: Path | None = None,
        wifi_connected_icon: Path | None = None,
        wifi_disconnected_icon: Path | None = None,
        battery_icons: dict[str, Path] | None = None,
        back_icon: Path | None = None,
        home_icon: Path | None = None,
        emergency_icon: Path | None = None,
    ):
        super().__init__()
        self.setObjectName("adminPage")
        self.setAttribute(Qt.WA_StyledBackground, True)

        self.wifi_connected_icon = wifi_connected_icon
        self.wifi_disconnected_icon = wifi_disconnected_icon
        self.battery_icons = battery_icons or {}
        self.back_icon = back_icon
        self.home_icon = home_icon
        self.emergency_icon = emergency_icon
        self.start_nav_icon = start_nav_icon
        self.stop_nav_icon = stop_nav_icon

        # Fallback status labels for backwards compatibility
        self.connection = QLabel("Kết nối ROS 2: Đang chờ")
        self.robot = QLabel("Trạng thái robot: Chưa có dữ liệu")
        self.nav = QLabel("Điều hướng: Chưa có dữ liệu")
        self.battery = QLabel("Pin: --")

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 24)
        root.setSpacing(14)

        # Header: Control cluster (Home, E-Stop, Back) + Title on Left, Status Bar on Right
        header = QHBoxLayout()
        header.setSpacing(8)

        # 1. Home button in top-left
        self.home_button = QPushButton()
        self.home_button.setObjectName("adminHomeButton")
        self.home_button.setCursor(Qt.PointingHandCursor)
        self.home_button.setFixedSize(46, 46)
        self.home_button.setToolTip("Về màn hình chính")
        self.home_button.setAccessibleName(self.home_button.toolTip())
        if home_icon and Path(home_icon).is_file():
            self.home_button.setIcon(QIcon(str(home_icon)))
            self.home_button.setIconSize(QSize(28, 28))
        else:
            self.home_button.setText("Nhà")
        self.home_button.clicked.connect(self.home_requested.emit)
        header.addWidget(self.home_button)

        # 2. Emergency stop button in top-left
        self.emergency_button = QPushButton()
        self.emergency_button.setObjectName("adminEmergencyButton")
        self.emergency_button.setCursor(Qt.PointingHandCursor)
        self.emergency_button.setFixedSize(46, 46)
        self.emergency_button.setToolTip("DỪNG KHẨN CẤP")
        self.emergency_button.setAccessibleName(self.emergency_button.toolTip())
        if emergency_icon and Path(emergency_icon).is_file():
            self.emergency_button.setIcon(QIcon(str(emergency_icon)))
            self.emergency_button.setIconSize(QSize(36, 36))
        else:
            self.emergency_button.setText("Dừng")
        self.emergency_button.clicked.connect(self.emergency_stop_requested.emit)
        header.addWidget(self.emergency_button)

        # 2b. Patrol toggle button in top-left
        self.patrol_button = QPushButton()
        self.patrol_button.setObjectName("adminPatrolButton")
        self.patrol_button.setCursor(Qt.PointingHandCursor)
        self.patrol_button.setFixedSize(46, 46)
        self.patrol_button.setIconSize(QSize(30, 30))
        self.update_patrol_state(False)
        self.patrol_button.clicked.connect(self.patrol_toggle_requested.emit)
        header.addWidget(self.patrol_button)

        # 3. Back button in top-left
        self.back_button = QPushButton()
        self.back_button.setObjectName("adminBackButton")
        self.back_button.setCursor(Qt.PointingHandCursor)
        self.back_button.setFixedSize(46, 46)
        self.back_button.setToolTip("Quay lại")
        self.back_button.setAccessibleName(self.back_button.toolTip())
        if back_icon and Path(back_icon).is_file():
            self.back_button.setIcon(QIcon(str(back_icon)))
            self.back_button.setIconSize(QSize(32, 32))
        else:
            self.back_button.setText("‹")
        self.back_button.clicked.connect(self.back_requested)
        header.addWidget(self.back_button)

        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("QUẢN TRỊ ROBOT")
        title.setObjectName("adminTitle")
        subtitle = QLabel("Điều khiển và giám sát hệ thống")
        subtitle.setObjectName("adminSubtitle")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header.addLayout(title_box)
        header.addStretch()

        # Status Bar on Top Right (Wifi, Battery)
        status_bar = QHBoxLayout()
        status_bar.setSpacing(12)

        # Wifi Badge
        self.wifi_widget = QWidget()
        self.wifi_widget.setObjectName("adminHeaderBadge")
        wifi_layout = QHBoxLayout(self.wifi_widget)
        wifi_layout.setContentsMargins(10, 5, 12, 5)
        wifi_layout.setSpacing(8)
        self.wifi_icon_label = QLabel()
        self.wifi_icon_label.setFixedSize(28, 28)
        self.wifi_icon_label.setAlignment(Qt.AlignCenter)
        self.wifi_text_label = QLabel("Wifi")
        self.wifi_text_label.setObjectName("adminBadgeText")
        wifi_layout.addWidget(self.wifi_icon_label)
        wifi_layout.addWidget(self.wifi_text_label)
        status_bar.addWidget(self.wifi_widget)

        # Battery Badge
        self.battery_widget = QWidget()
        self.battery_widget.setObjectName("adminHeaderBadge")
        battery_layout = QHBoxLayout(self.battery_widget)
        battery_layout.setContentsMargins(10, 5, 12, 5)
        battery_layout.setSpacing(8)
        self.battery_icon_label = QLabel()
        self.battery_icon_label.setFixedSize(28, 28)
        self.battery_icon_label.setAlignment(Qt.AlignCenter)
        self.battery_text_label = QLabel("--%")
        self.battery_text_label.setObjectName("adminBadgeText")
        battery_layout.addWidget(self.battery_icon_label)
        battery_layout.addWidget(self.battery_text_label)
        status_bar.addWidget(self.battery_widget)

        # Single Fullscreen / Windowed toggle button (only on AdminPage)
        self.fullscreen_button = QPushButton()
        self.fullscreen_button.setObjectName("adminFullscreenButton")
        self.fullscreen_button.setCursor(Qt.PointingHandCursor)
        self.fullscreen_button.setFixedSize(46, 46)
        self.fullscreen_button.clicked.connect(self.fullscreen_toggle_requested.emit)
        self.update_fullscreen_button(is_fullscreen=True)
        status_bar.addWidget(self.fullscreen_button)

        header.addLayout(status_bar)
        root.addLayout(header)

        # Status Banner
        self.status_banner = QLabel("Trạng thái robot: Chưa có dữ liệu")
        self.status_banner.setObjectName("adminStatusBanner")
        self.status_banner.setMinimumHeight(36)
        root.addWidget(self.status_banner)

        grid = QGridLayout()
        grid.setSpacing(12)
        for column in range(3):
            grid.setColumnStretch(column, 1)
        for row in range(2):
            grid.setRowStretch(row, 1)

        def make_launcher(
            title: str,
            subtitle: str,
            icon_file: Path | None,
            object_name: str,
            callback: Callable[[], object],
        ) -> QPushButton:
            button = QPushButton()
            button.setObjectName(object_name)
            button.setProperty("launcher", True)
            button.setAccessibleName(title)
            button.setAccessibleDescription(subtitle)
            button.setCursor(Qt.PointingHandCursor)
            button.setMinimumHeight(112)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            layout = QVBoxLayout(button)
            layout.setContentsMargins(12, 10, 12, 10)
            layout.setSpacing(4)
            layout.setAlignment(Qt.AlignCenter)

            pixmap = QPixmap(str(icon_file)) if icon_file else QPixmap()
            if not pixmap.isNull():
                icon = QLabel()
                icon.setPixmap(pixmap.scaled(36, 36, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                icon.setAlignment(Qt.AlignCenter)
                icon.setAttribute(Qt.WA_TransparentForMouseEvents)
                layout.addWidget(icon)

            for text, name in ((title, "launcherTitle"), (subtitle, "launcherSubtitle")):
                label = QLabel(text)
                label.setObjectName(name)
                label.setAlignment(Qt.AlignCenter)
                label.setWordWrap(True)
                label.setAttribute(Qt.WA_TransparentForMouseEvents)
                layout.addWidget(label)

            button.clicked.connect(callback)
            return button

        self.btn_status = make_launcher(
            "Trạng thái hệ thống",
            "Giám sát cảm biến, nguồn và ROS 2",
            status_icon,
            "adminSystemStatusButton",
            lambda: (self.system_status_requested.emit(), self.system_config_requested.emit()),
        )
        grid.addWidget(self.btn_status, 0, 0)

        self.btn_slam = make_launcher(
            "Lập bản đồ SLAM",
            "Tạo và quản lý bản đồ",
            slam_icon,
            "adminSlamButton",
            self.slam_requested,
        )
        grid.addWidget(self.btn_slam, 0, 1)

        self.btn_nav_config = make_launcher(
            "Cấu hình điều hướng",
            "Thiết lập điểm đến và tuyến tuần tra",
            nav_icon,
            "adminNavButton",
            self.navigation_requested,
        )
        grid.addWidget(self.btn_nav_config, 0, 2)

        self.btn_detection = make_launcher(
            "Kiểm tra nhận diện",
            "Xem camera và kết quả nhận diện",
            detection_icon,
            "adminDetectionButton",
            self.detection_debug_requested,
        )
        grid.addWidget(self.btn_detection, 1, 0)

        self.btn_start_nav = make_launcher(
            "Bắt đầu điều hướng",
            "Mở trang chọn điểm đến",
            start_nav_icon,
            "adminStartNavButton",
            self.start_nav_requested,
        )
        grid.addWidget(self.btn_start_nav, 1, 1)

        self.btn_stop_nav = make_launcher(
            "Dừng điều hướng",
            "Hủy lệnh di chuyển hiện tại",
            stop_nav_icon,
            "adminStopNavButton",
            self.stop_nav_requested,
        )
        grid.addWidget(self.btn_stop_nav, 1, 2)

        root.addLayout(grid, 1)

        self.setStyleSheet(KIOSK_BASE_QSS + f"""
            QWidget#adminPage {{ background: {KioskTheme.COLOR_BG}; }}
            QLabel {{ color: {KioskTheme.COLOR_TEXT_PRIMARY}; }}
            QLabel#adminTitle {{ color: {KioskTheme.COLOR_ACCENT}; font-size: 24px; font-weight: 800; }}
            QLabel#adminSubtitle {{ color: {KioskTheme.COLOR_TEXT_SECONDARY}; font-size: 12px; }}
            QWidget#adminHeaderBadge, QLabel#adminStatusBanner {{
                background: {KioskTheme.COLOR_SURFACE};
                border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                border-radius: 8px;
            }}
            QLabel#adminBadgeText {{ font-size: 14px; font-weight: 700; }}
            QLabel#adminStatusBanner {{
                color: {KioskTheme.COLOR_TEXT_SECONDARY};
                padding: 6px 12px;
                font-size: 13px;
            }}
            QPushButton#adminBackButton {{ font-size: 24px; font-weight: 700; }}
            QPushButton#adminEmergencyButton {{ color: #ff8585; font-weight: 700; }}
            QPushButton[launcher="true"] {{
                background: {KioskTheme.COLOR_SURFACE};
                border-radius: 12px;
            }}
            QPushButton[launcher="true"]:hover {{ background: {KioskTheme.COLOR_SURFACE_ELEVATED}; }}
            QPushButton[launcher="true"]:pressed {{
                background: {KioskTheme.COLOR_SURFACE_ACTIVE};
                border-color: {KioskTheme.COLOR_ACCENT};
            }}
            QLabel#launcherTitle {{ font-size: 16px; font-weight: 700; }}
            QLabel#launcherSubtitle {{ color: {KioskTheme.COLOR_TEXT_SECONDARY}; font-size: 12px; }}
        """)

        self.update_wifi()
        self.set_battery(None)

    def update_fullscreen_button(self, is_fullscreen: bool) -> None:
        """Update single button icon and tooltip alternating between fullscreen and windowed mode."""
        if is_fullscreen:
            self.fullscreen_button.setText("Thu")
            self.fullscreen_button.setToolTip("Thoát toàn màn hình (Esc hoặc F11)")
        else:
            self.fullscreen_button.setText("Toàn")
            self.fullscreen_button.setToolTip("Toàn màn hình (F11)")
        self.fullscreen_button.setAccessibleName(self.fullscreen_button.toolTip())

    def update_wifi(self) -> None:
        self.set_wifi(check_wifi_connected())

    def set_wifi(self, connected: bool) -> None:
        icon = self.wifi_connected_icon if connected else self.wifi_disconnected_icon
        if icon and Path(icon).is_file():
            pm = QPixmap(str(icon))
            if not pm.isNull():
                self.wifi_icon_label.setPixmap(
                    pm.scaled(24, 24, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                )
        self.wifi_text_label.setText("Online" if connected else "Offline")
        self.wifi_text_label.setStyleSheet("color: #4cd964;" if connected else "color: #ff5252;")

    def set_battery(self, percent: float | None) -> None:
        if percent is None or percent < 0:
            key = "0"
            text = "--%"
        else:
            text = f"{percent:.0f}%"
            if percent >= 85:
                key = "100"
            elif percent >= 60:
                key = "75"
            elif percent >= 35:
                key = "50"
            elif percent >= 15:
                key = "25"
            else:
                key = "0"
        icon = self.battery_icons.get(key)
        if icon and Path(icon).is_file():
            pm = QPixmap(str(icon))
            if not pm.isNull():
                self.battery_icon_label.setPixmap(
                    pm.scaled(24, 24, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                )
        self.battery_text_label.setText(text)
        self.battery.setText(f"Pin: {text}")

    def set_connection(self, connected: bool):
        self.connection.setText("Kết nối ROS 2: Có phản hồi" if connected else "Kết nối ROS 2: Chưa kết nối")
        if not connected:
            self.status_banner.setText("ROS 2: Chưa kết nối")

    def set_robot_status(self, status: dict[str, Any]):
        battery = status.get("battery_percent")
        if isinstance(battery, (int, float)):
            self.set_battery(float(battery))
        else:
            self.set_battery(None)
        state = status.get("robot_state", "Bình thường")
        self.robot.setText(f"Trạng thái robot: {state}")
        self.status_banner.setText(f"Trạng thái robot: {state}")

    def set_navigation_status(self, status: dict[str, Any]):
        nav_state = status.get("status", "Chưa có dữ liệu")
        self.nav.setText(f"Điều hướng: {nav_state}")
        self.status_banner.setText(f"Điều hướng: {nav_state}")

    def update_patrol_state(self, is_patrolling: bool) -> None:
        icon_path = self.stop_nav_icon if is_patrolling else self.start_nav_icon
        tooltip = "Tạm dừng tuần tra" if is_patrolling else "Bắt đầu tuần tra"
        self.patrol_button.setToolTip(tooltip)
        self.patrol_button.setAccessibleName(tooltip)
        if icon_path and Path(icon_path).is_file():
            self.patrol_button.setIcon(QIcon(str(icon_path)))
        else:
            icon = QStyle.SP_MediaPause if is_patrolling else QStyle.SP_MediaPlay
            self.patrol_button.setIcon(self.style().standardIcon(icon))
