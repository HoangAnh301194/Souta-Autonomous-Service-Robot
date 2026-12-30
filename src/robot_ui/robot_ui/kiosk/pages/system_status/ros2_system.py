"""ros2_system.py - Screen 2: Module C (ROS 2 System Detail).

Organizes:
1. ROS 2 System Health & Process Hierarchy (Distinguishing Process Running vs Node Available).
2. 5-Layer Process Control: Hardware, Navigation, SLAM, Perception, Voice Interaction.
3. Peripheral Hardware Ports: USB/Serial bus scanner & swap interface.
4. Advanced Controls / Dangerous Actions: Emergency ROS 2 Process Cleanup with Confirmation Dialog.
"""
from __future__ import annotations

from collections import deque
import glob
import os
import threading
import time
from typing import Any, Callable, Optional
import weakref

from PyQt5.QtCore import Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QTextCursor
from PyQt5.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QScroller,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from robot_ui.kiosk.pages.system_status.components import (
    DangerousActionDialog,
    PageHeader,
    StatusPill,
    create_section_card,
)
from robot_ui.kiosk.pages.system_status.contracts import HealthStatus
from robot_ui.kiosk.pages.system_status.startup_health import (
    LAYER_IDS,
    OPERATION_MODES,
    default_hint_for_device,
    load_startup_health,
    map_m4_state_to_health_status,
    map_m5_layer_state,
)
from robot_ui.kiosk.pages.system_status.theme import KioskTheme


class ROS2SystemDetailScreen(QWidget):
    """Screen 2: ROS 2 System & Layer Management Screen."""

    _PERIPHERAL_PILLS = {
        "physical_status": "Kết nối",
        "comm_status": "Giao tiếp",
        "driver_status": "Driver",
        "ros_status": "ROS",
        "recovery_status": "Khôi phục",
    }
    _PERIPHERAL_COLORS = {
        "CONNECTED": HealthStatus.HEALTHY,
        "OK": HealthStatus.HEALTHY,
        "WAITING": HealthStatus.WARNING,
        "DISCONNECTED": HealthStatus.CRITICAL,
        "IDENTITY_MISMATCH": HealthStatus.CRITICAL,
        "ERROR": HealthStatus.CRITICAL,
        "ISOLATED": HealthStatus.CRITICAL,
    }

    back_requested = pyqtSignal()
    start_layer_requested = pyqtSignal(str)
    stop_layer_requested = pyqtSignal(str)
    operation_mode_requested = pyqtSignal(str)
    emergency_cleanup_requested = pyqtSignal()
    log_filter_changed = pyqtSignal(str)
    swap_ports_requested = pyqtSignal()
    rescan_ports_requested = pyqtSignal()
    camera_options_changed = pyqtSignal(bool, bool, bool)
    _startup_health_loaded = pyqtSignal(dict)

    def __init__(
        self,
        icons: Optional[dict[str, Any]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ros2SystemDetailScreen")
        self.icons = icons or {}
        self.layer_rows: dict[str, dict[str, Any]] = {}
        self._supervisor_layer_keys: set[str] = set()
        self.operation_mode_requested.connect(self._forward_operation_mode)
        self._log_snapshot_provider: Optional[Callable[[str], list[str]]] = None
        self._logs_by_layer: dict[str, deque[str]] = {
            "all": deque(maxlen=400),
            "layer1": deque(maxlen=400),
            "layer2": deque(maxlen=400),
            "layer3": deque(maxlen=400),
            "layer4": deque(maxlen=400),
            "layer5": deque(maxlen=400),
            "system": deque(maxlen=400),
        }
        self._current_filter: str = "all"
        self._auto_scroll: bool = True
        self._filter_buttons: dict[str, QPushButton] = {}
        self._is_console_visible: bool = True
        self._pending_render_lines: list[str] = []
        self._batch_render_timer = QTimer(self)
        self._batch_render_timer.setInterval(100)  # Gom log flush định kỳ 100ms
        self._batch_render_timer.setSingleShot(True)
        self._batch_render_timer.timeout.connect(self._flush_pending_logs)
        self._health_rows: dict[str, dict[str, Any]] = {}
        self._device_rows: dict[str, dict[str, Any]] = {}
        self._health_scan_in_progress = False
        self._startup_health_loaded.connect(self._apply_startup_health, Qt.QueuedConnection)
        self._health_refresh_timer = QTimer(self)
        self._health_refresh_timer.setInterval(2000)
        self._health_refresh_timer.timeout.connect(self.refresh_startup_health)
        self._init_ui()

    def _init_ui(self) -> None:
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f"QWidget#ros2SystemDetailScreen {{ background-color: {KioskTheme.COLOR_BG}; }}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 12, 18, 16)
        layout.setSpacing(10)

        # 1. Header with Back button
        self.header = PageHeader(
            title="HỆ THỐNG ROS 2 & TIẾN TRÌNH",
            subtitle="Quản lý 5 Layer Kiến trúc, Cổng Serial & Khôi phục Khẩn cấp",
            back_callback=self.back_requested.emit,
            back_icon_path=self.icons.get("back"),
            status_text="0/5 ACTIVE",
            status=HealthStatus.STOPPED,
        )
        layout.addLayout(self.header)

        # 2. Scroll Area
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet(f"QScrollArea {{ background: {KioskTheme.COLOR_BG}; border: none; }}")
        scroll.viewport().setStyleSheet(f"background: {KioskTheme.COLOR_BG};")
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        QScroller.grabGesture(scroll.viewport(), QScroller.LeftMouseButtonGesture)

        container = QWidget()
        container.setStyleSheet(f"background: {KioskTheme.COLOR_BG};")
        c_layout = QVBoxLayout(container)
        c_layout.setContentsMargins(0, 0, 4, 0)
        c_layout.setSpacing(12)

        self.operation_mode_card = self._create_operation_mode_card()
        c_layout.addWidget(self.operation_mode_card)
        self._update_operation_mode({})

        # A. QUẢN LÝ TIẾN TRÌNH 5 LAYER ROS 2
        card_layers, l_layout = create_section_card("QUẢN LÝ 5 LAYER KIẾN TRÚC PHẦN MỀM ROBOT", KioskTheme.COLOR_ACCENT)

        layers_info = [
            ("layer_hardware", "Layer 1: Cảm Biến (1A) & Động Cơ (1B)", "lidar, rf2o, bno055 | motion: hoverboard_driver"),
            ("layer_navigation", "Layer 2: Điều Hướng Tự Hành Nav2", "nav2_bringup, amcl, costmap_2d, controller_server"),
            ("layer_slam", "Layer 3: Lập Bản Đồ SLAM Toolbox", "slam_toolbox, map_saver_server"),
            ("layer_perception", "Layer 4: Thị Giác Máy Tính AI Astra", "astra_camera, yolo_detector, hand_wave_pose"),
            ("layer_voice_interaction", "Layer 5: Backend & Quản Lý Nhiệm Vụ (Mission Control)", "mission_controller, navigation_manager, config_manager, audio_player"),
        ]

        for key, name, desc in layers_info:
            row_frame = QFrame()
            row_frame.setFixedHeight(54)
            row_frame.setStyleSheet(f"""
                QFrame {{
                    background-color: {KioskTheme.COLOR_SURFACE_ALT};
                    border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                    border-radius: 6px;
                }}
            """)
            rl = QHBoxLayout(row_frame)
            rl.setContentsMargins(12, 4, 12, 4)
            rl.setSpacing(10)

            title_box = QVBoxLayout()
            title_box.setSpacing(1)
            lbl_name = QLabel(name)
            lbl_name.setStyleSheet(f"color: {KioskTheme.COLOR_TEXT_PRIMARY}; font-size: 13px; font-weight: 700;")
            lbl_desc = QLabel(desc)
            lbl_desc.setTextFormat(Qt.PlainText)
            lbl_desc.setStyleSheet(f"color: {KioskTheme.COLOR_TEXT_MUTED}; font-size: 11px;")
            title_box.addWidget(lbl_name)
            title_box.addWidget(lbl_desc)
            rl.addLayout(title_box)
            rl.addStretch()

            lbl_st = StatusPill("STOPPED", HealthStatus.STOPPED)
            rl.addWidget(lbl_st)

            btn_start = QPushButton("BẬT")
            btn_start.setFixedSize(56, 38)
            btn_start.setCursor(Qt.PointingHandCursor)
            btn_start.setStyleSheet(f"""
                QPushButton {{
                    background-color: {KioskTheme.COLOR_HEALTHY_BG};
                    color: {KioskTheme.COLOR_HEALTHY};
                    border: 1px solid {KioskTheme.COLOR_HEALTHY};
                    border-radius: 6px;
                    font-weight: 800;
                    font-size: 12px;
                }}
                QPushButton:hover {{ background-color: {KioskTheme.COLOR_HEALTHY}; color: #ffffff; }}
                QPushButton:disabled {{
                    background-color: {KioskTheme.COLOR_SURFACE_ALT};
                    border-color: {KioskTheme.COLOR_CARD_BORDER};
                    color: {KioskTheme.COLOR_TEXT_MUTED};
                }}
            """)
            btn_start.clicked.connect(lambda _, k=key: self.start_layer_requested.emit(k))
            rl.addWidget(btn_start)

            btn_stop = QPushButton("TẮT")
            btn_stop.setFixedSize(56, 38)
            btn_stop.setCursor(Qt.PointingHandCursor)
            btn_stop.setStyleSheet(f"""
                QPushButton {{
                    background-color: {KioskTheme.COLOR_CRITICAL_BG};
                    color: {KioskTheme.COLOR_CRITICAL};
                    border: 1px solid {KioskTheme.COLOR_CRITICAL};
                    border-radius: 6px;
                    font-weight: 800;
                    font-size: 12px;
                }}
                QPushButton:hover {{ background-color: {KioskTheme.COLOR_CRITICAL}; color: #ffffff; }}
                QPushButton:disabled {{
                    background-color: {KioskTheme.COLOR_SURFACE_ALT};
                    border-color: {KioskTheme.COLOR_CARD_BORDER};
                    color: {KioskTheme.COLOR_TEXT_MUTED};
                }}
            """)
            btn_stop.clicked.connect(lambda _, k=key: self.stop_layer_requested.emit(k))
            rl.addWidget(btn_stop)

            l_layout.addWidget(row_frame)
            self.layer_rows[key] = {
                "status_lbl": lbl_st,
                "description_lbl": lbl_desc,
                "description": desc,
                "start_btn": btn_start,
                "stop_btn": btn_stop,
            }

        c_layout.addWidget(card_layers)

        # A2. TRẠNG THÁI MODULE KHỞI ĐỘNG (M4 HEALTH & AUTO-RECOVERY)
        card_health, health_layout = create_section_card(
            "TRẠNG THÁI MODULE KHỞI ĐỘNG (M4 HEALTH & AUTO-RECOVERY)",
            "#22C55E",
        )
        self.lbl_health_meta = QLabel("Chưa phát hiện health.json từ phiên robot_startup.py")
        self.lbl_health_meta.setTextFormat(Qt.PlainText)
        self.lbl_health_meta.setStyleSheet(
            f"color: {KioskTheme.COLOR_TEXT_MUTED}; font-size: 11px;"
        )
        health_layout.addWidget(self.lbl_health_meta)

        self._health_rows_layout = QVBoxLayout()
        self._health_rows_layout.setSpacing(6)
        health_layout.addLayout(self._health_rows_layout)

        self.lbl_health_empty = QLabel("Không có dữ liệu module M4 (hệ thống đang chạy thủ công hoặc chưa khởi động).")
        self.lbl_health_empty.setStyleSheet(
            f"color: {KioskTheme.COLOR_TEXT_SECONDARY}; font-size: 11px;"
        )
        health_layout.addWidget(self.lbl_health_empty)
        c_layout.addWidget(card_health)

        # B. NHẬT KÝ TIẾN TRÌNH LAYER (LIVE LOG CONSOLE)
        card_log, log_layout = create_section_card("NHẬT KÝ TIẾN TRÌNH LAYER (LIVE LOG CONSOLE)", "#10B981")

        # Filter and control toolbar
        filter_bar = QHBoxLayout()
        filter_bar.setSpacing(6)

        filters = [
            ("all", "Tất Cả"),
            ("layer1", "L1: Phần Cứng"),
            ("layer2", "L2: Điều Hướng"),
            ("layer3", "L3: SLAM"),
            ("layer4", "L4: AI Vision"),
            ("layer5", "L5: Backend Mission"),
        ]

        for f_key, f_label in filters:
            btn_f = QPushButton(f_label)
            btn_f.setFixedHeight(38)
            btn_f.setCursor(Qt.PointingHandCursor)
            btn_f.clicked.connect(lambda _, k=f_key: self._set_log_filter(k))
            filter_bar.addWidget(btn_f)
            self._filter_buttons[f_key] = btn_f

        filter_bar.addStretch()

        self.btn_autoscroll = QPushButton("Cuộn: BẬT")
        self.btn_autoscroll.setFixedHeight(38)
        self.btn_autoscroll.setCursor(Qt.PointingHandCursor)
        self.btn_autoscroll.clicked.connect(self._toggle_autoscroll)
        self._update_autoscroll_style()
        filter_bar.addWidget(self.btn_autoscroll)

        btn_clear = QPushButton("Xóa Log")
        btn_clear.setFixedHeight(38)
        btn_clear.setCursor(Qt.PointingHandCursor)
        btn_clear.setStyleSheet(f"""
            QPushButton {{
                background-color: {KioskTheme.COLOR_SURFACE_ALT};
                border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                color: {KioskTheme.COLOR_TEXT_MUTED};
                border-radius: 4px;
                padding: 0 10px;
                font-size: 11px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                color: #ffffff;
                background-color: {KioskTheme.COLOR_CRITICAL_BG};
                border-color: {KioskTheme.COLOR_CRITICAL};
            }}
        """)
        btn_clear.clicked.connect(self._clear_current_log)
        filter_bar.addWidget(btn_clear)

        log_layout.addLayout(filter_bar)

        self.txt_layer_log = QTextEdit()
        self.txt_layer_log.setReadOnly(True)
        self.txt_layer_log.document().setMaximumBlockCount(500)
        self.txt_layer_log.setMinimumHeight(150)
        self.txt_layer_log.setMaximumHeight(230)
        self.txt_layer_log.setStyleSheet(f"""
            QTextEdit {{
                background-color: #06090e;
                color: #10b981;
                font-family: 'JetBrains Mono', 'Fira Code', 'DejaVu Sans Mono', monospace;
                font-size: 11px;
                line-height: 1.4;
                border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                border-radius: 6px;
                padding: 8px;
            }}
        """)
        self.txt_layer_log.setText("[CONSOLE] Hệ thống sẵn sàng. Bấm BẬT ở một Layer để xem luồng khởi động tiến trình...")
        orig_toPlainText = self.txt_layer_log.toPlainText
        def _flushing_toPlainText() -> str:
            if getattr(self, "_pending_render_lines", None):
                self._flush_pending_logs()
            return orig_toPlainText()
        self.txt_layer_log.toPlainText = _flushing_toPlainText
        log_layout.addWidget(self.txt_layer_log)

        c_layout.addWidget(card_log)
        self._update_filter_button_styles()

        # B. CẤU HÌNH CAMERA THỊ GIÁC (LAYER 4 ASTRA PRO)
        card_cam, cam_layout = create_section_card("CẤU HÌNH CAMERA THỊ GIÁC (LAYER 4 ASTRA PRO)", "#A855F7")

        lbl_cam_desc = QLabel("Bật/Tắt độc lập từng camera (khởi động tuần tự 2s chống sụt nguồn). Camera RGB hỗ trợ Auto-Reconnect khi cắm lại:")
        lbl_cam_desc.setWordWrap(True)
        lbl_cam_desc.setStyleSheet(f"color: {KioskTheme.COLOR_TEXT_MUTED}; font-size: 11px;")
        cam_layout.addWidget(lbl_cam_desc)

        cam_row = QHBoxLayout()
        cam_row.setSpacing(18)

        cb_style = f"""
            QCheckBox {{
                color: {KioskTheme.COLOR_TEXT_PRIMARY};
                font-size: 12px;
                font-weight: 600;
                spacing: 8px;
            }}
            QCheckBox::indicator {{
                width: 18px;
                height: 18px;
                border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                border-radius: 4px;
                background-color: {KioskTheme.COLOR_SURFACE_ALT};
            }}
            QCheckBox::indicator:checked {{
                background-color: {KioskTheme.COLOR_HEALTHY};
                border-color: {KioskTheme.COLOR_HEALTHY};
            }}
        """

        self.chk_cam_ai = QCheckBox("Camera AI (RGB Màu - Auto Reconnect)")
        self.chk_cam_ai.setChecked(True)
        self.chk_cam_ai.setStyleSheet(cb_style)
        self.chk_cam_ai.stateChanged.connect(self._on_camera_options_changed)
        cam_row.addWidget(self.chk_cam_ai)

        self.chk_cam_front = QCheckBox("Camera Trước (Front Depth)")
        self.chk_cam_front.setChecked(True)
        self.chk_cam_front.setStyleSheet(cb_style)
        self.chk_cam_front.stateChanged.connect(self._on_camera_options_changed)
        cam_row.addWidget(self.chk_cam_front)

        self.chk_cam_rear = QCheckBox("Camera Sau (Rear Depth)")
        self.chk_cam_rear.setChecked(False)
        self.chk_cam_rear.setStyleSheet(cb_style)
        self.chk_cam_rear.stateChanged.connect(self._on_camera_options_changed)
        cam_row.addWidget(self.chk_cam_rear)

        cam_row.addStretch()
        cam_layout.addLayout(cam_row)
        c_layout.addWidget(card_cam)

        # C. THIẾT BỊ NGOẠI VI & CỔNG SERIAL
        card_ports, port_layout = create_section_card("THIẾT BỊ NGOẠI VI & ĐƯỜNG TRUYỀN SERIAL", "#38BDF8")
        ports_row = QHBoxLayout()
        ports_row.setSpacing(10)

        self.btn_rescan_ports = QPushButton("Quét Lại Cổng Serial")
        self.btn_rescan_ports.setFixedHeight(KioskTheme.TOUCH_TARGET_MIN)
        self.btn_rescan_ports.setCursor(Qt.PointingHandCursor)
        self.btn_rescan_ports.setStyleSheet(f"""
            QPushButton {{
                background-color: {KioskTheme.COLOR_SURFACE_ALT};
                border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                color: {KioskTheme.COLOR_TEXT_PRIMARY};
                border-radius: 6px;
                font-weight: bold;
                padding: 0 14px;
            }}
            QPushButton:hover {{ background-color: {KioskTheme.COLOR_SURFACE_ACTIVE}; border-color: {KioskTheme.COLOR_ACCENT}; }}
        """)
        self.btn_rescan_ports.clicked.connect(self._on_rescan_ports)
        ports_row.addWidget(self.btn_rescan_ports)

        self.btn_swap_ports = QPushButton("Hoán Đổi Cổng Hoverboard/ESP32")
        self.btn_swap_ports.setFixedHeight(KioskTheme.TOUCH_TARGET_MIN)
        self.btn_swap_ports.setCursor(Qt.PointingHandCursor)
        self.btn_swap_ports.setStyleSheet(f"""
            QPushButton {{
                background-color: {KioskTheme.COLOR_SURFACE_ALT};
                border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                color: {KioskTheme.COLOR_ACCENT};
                border-radius: 6px;
                font-weight: bold;
                padding: 0 14px;
            }}
            QPushButton:hover {{ background-color: {KioskTheme.COLOR_SURFACE_ACTIVE}; border-color: {KioskTheme.COLOR_ACCENT}; }}
        """)
        self.btn_swap_ports.clicked.connect(self._on_swap_ports)
        ports_row.addWidget(self.btn_swap_ports)
        port_layout.addLayout(ports_row)

        ports_desc_frame = QFrame()
        ports_desc_frame.setStyleSheet(f"""
            QFrame {{
                background-color: {KioskTheme.COLOR_SURFACE_ALT};
                border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                border-radius: 6px;
                padding: 6px 10px;
            }}
        """)
        pdf_layout = QVBoxLayout(ports_desc_frame)
        pdf_layout.setContentsMargins(8, 6, 8, 6)
        pdf_layout.setSpacing(4)

        self.lbl_esp_port = QLabel("⚡ Động cơ Hoverboard / ESP32: Đang quét...")
        self.lbl_esp_port.setStyleSheet(f"color: {KioskTheme.COLOR_HEALTHY}; font-size: 12px; font-weight: bold;")
        self.lbl_lidar_port = QLabel("📡 Cảm biến LiDAR SLAMTEC: Đang quét...")
        self.lbl_lidar_port.setStyleSheet(f"color: {KioskTheme.COLOR_ACCENT}; font-size: 12px; font-weight: bold;")
        self.lbl_ports_info = QLabel("Cơ chế nhận diện: Chờ khởi tạo...")
        self.lbl_ports_info.setStyleSheet(f"color: {KioskTheme.COLOR_TEXT_MUTED}; font-size: 11px;")

        pdf_layout.addWidget(self.lbl_esp_port)
        pdf_layout.addWidget(self.lbl_lidar_port)
        pdf_layout.addWidget(self.lbl_ports_info)
        port_layout.addWidget(ports_desc_frame)
        c_layout.addWidget(card_ports)

        # C. ADVANCED CONTROLS / RISKY ACTIONS (SEPARATE SECTION)
        card_danger, danger_layout = create_section_card("THAO TÁC NÂNG CAO & KHÔI PHỤC TIẾN TRÌNH", KioskTheme.COLOR_CRITICAL)

        lbl_danger_desc = QLabel("CẢNH BÁO: Thao tác bên dưới sẽ can thiệp trực tiếp vào toàn bộ tiến trình ROS 2 đang chạy. Chỉ sử dụng khi hệ thống gặp sự cố treo cứng hoặc xung đột node.")
        lbl_danger_desc.setWordWrap(True)
        lbl_danger_desc.setStyleSheet(f"color: {KioskTheme.COLOR_WARNING}; font-size: 11px; font-weight: 500;")
        danger_layout.addWidget(lbl_danger_desc)

        self.btn_emergency_cleanup = QPushButton("DỌN DẸP KHẨN CẤP TIẾN TRÌNH ROS 2 (EMERGENCY CLEANUP)")
        self.btn_emergency_cleanup.setFixedHeight(KioskTheme.TOUCH_TARGET_MIN)
        self.btn_emergency_cleanup.setCursor(Qt.PointingHandCursor)
        self.btn_emergency_cleanup.setStyleSheet(f"""
            QPushButton {{
                background-color: {KioskTheme.COLOR_CRITICAL_BG};
                color: {KioskTheme.COLOR_CRITICAL};
                border: 1px solid {KioskTheme.COLOR_CRITICAL};
                border-radius: 6px;
                font-weight: 800;
                font-size: 12px;
            }}
            QPushButton:hover {{ background-color: {KioskTheme.COLOR_CRITICAL}; color: #ffffff; }}
        """)
        self.btn_emergency_cleanup.clicked.connect(self._on_emergency_cleanup_clicked)
        danger_layout.addWidget(self.btn_emergency_cleanup)

        c_layout.addWidget(card_danger)
        c_layout.addStretch(1)

        scroll.setWidget(container)
        layout.addWidget(scroll)

        # Initial ports scan
        self._on_rescan_ports()

    LAYER_NAME_MAP = {
        "layer1": "layer_hardware",
        "layer2": "layer_navigation",
        "layer3": "layer_slam",
        "layer4": "layer_perception",
        "layer5": "layer_voice_interaction",
        "layer_backend": "layer_voice_interaction",
        "layer_mission": "layer_voice_interaction",
    }

    def update_layer_status(self, layers_state: dict[str, Any]) -> None:
        """Cập nhật trạng thái hiển thị cho từng Layer và Header counter."""
        for raw_k, is_on in layers_state.items():
            k = self.LAYER_NAME_MAP.get(raw_k, raw_k)
            if k in self._supervisor_layer_keys:
                continue
            if k in self.layer_rows:
                lbl = self.layer_rows[k]["status_lbl"]
                btn_start = self.layer_rows[k].get("start_btn")
                btn_stop = self.layer_rows[k].get("stop_btn")

                state_str = str(is_on.value) if hasattr(is_on, "value") else str(is_on)

                if os.environ.get("SOUTA_STARTUP_STOP_FILE"):
                    self._render_supervisor_layer(k, {"actual_state": state_str}, False)
                elif state_str == "STARTING":
                    lbl.set_status("STARTING", HealthStatus.UNKNOWN)
                    if btn_start:
                        btn_start.setEnabled(False)
                    if btn_stop:
                        btn_stop.setEnabled(False)
                elif state_str == "STOPPING":
                    lbl.set_status("STOPPING", HealthStatus.WARNING)
                    if btn_start:
                        btn_start.setEnabled(False)
                    if btn_stop:
                        btn_stop.setEnabled(False)
                elif state_str == "ERROR":
                    lbl.set_status("ERROR", HealthStatus.CRITICAL)
                    if btn_start:
                        btn_start.setEnabled(False)
                    if btn_stop:
                        btn_stop.setEnabled(True)
                elif is_on is True or state_str == "RUNNING":
                    lbl.set_status("RUNNING", HealthStatus.RUNNING)
                    if btn_start:
                        btn_start.setEnabled(False)
                    if btn_stop:
                        btn_stop.setEnabled(True)
                else:
                    lbl.set_status("STOPPED", HealthStatus.STOPPED)
                    if btn_start:
                        btn_start.setEnabled(True)
                    if btn_stop:
                        btn_stop.setEnabled(False)

        self._update_layer_header()

    def _update_layer_header(self) -> None:
        active_count = sum(
            1 for row in self.layer_rows.values()
            if row["status_lbl"].text() in ("RUNNING", "PARTIAL", "DEGRADED")
        )
        total_layers = len(self.layer_rows)
        header_st = HealthStatus.RUNNING if active_count > 0 else HealthStatus.STOPPED
        self.header.set_status(f"{active_count}/{total_layers} ACTIVE", header_st)

    def _forward_operation_mode(self, mode: str) -> None:
        # The kiosk window owns the ROS node and embeds this detail screen.
        ros_node = getattr(self.window(), "ros_node", None)
        request_mode = getattr(ros_node, "request_operation_mode", None)
        if request_mode is not None:
            request_mode(mode)

    def _create_operation_mode_card(self) -> QFrame:
        card, layout = create_section_card("CHẾ ĐỘ VẬN HÀNH", KioskTheme.COLOR_ACCENT)
        card.setStyleSheet(card.styleSheet() + f"""
            QPushButton {{
                background: {KioskTheme.COLOR_SURFACE_ACTIVE};
                color: {KioskTheme.COLOR_TEXT_PRIMARY};
                border: 1px solid {KioskTheme.COLOR_BORDER_LIGHT};
                border-radius: 6px;
                padding: 0 12px;
                font-weight: 700;
            }}
            QPushButton:checked {{ border-color: {KioskTheme.COLOR_ACCENT}; }}
            QPushButton:disabled {{ color: {KioskTheme.COLOR_TEXT_MUTED}; }}
        """)
        summary = QHBoxLayout()
        self.lbl_operation_mode = QLabel()
        summary.addWidget(self.lbl_operation_mode, 1)
        self.motor_lock_pill = StatusPill()
        summary.addWidget(self.motor_lock_pill)
        layout.addLayout(summary)
        self.lbl_operation_readiness = QLabel()
        self.lbl_operation_error = QLabel()
        for label in (
            self.lbl_operation_mode, self.lbl_operation_readiness, self.lbl_operation_error,
        ):
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            label.setStyleSheet(f"color: {KioskTheme.COLOR_TEXT_PRIMARY};")
        self.lbl_operation_error.setStyleSheet(f"color: {KioskTheme.COLOR_WARNING};")
        layout.addWidget(self.lbl_operation_readiness)
        layout.addWidget(self.lbl_operation_error)

        buttons = QHBoxLayout()
        self.operation_mode_buttons: dict[str, QPushButton] = {}
        for mode in OPERATION_MODES:
            button = QPushButton(mode)
            button.setMinimumHeight(KioskTheme.TOUCH_TARGET_MIN)
            button.setCursor(Qt.PointingHandCursor)
            button.setCheckable(True)
            button.clicked.connect(
                lambda _, selected=mode: self._on_operation_mode_clicked(selected)
            )
            self.operation_mode_buttons[mode] = button
            buttons.addWidget(button, 1)
        layout.addLayout(buttons)
        return card

    def _on_operation_mode_clicked(self, mode: str) -> None:
        button = self.operation_mode_buttons[mode]
        button.setChecked(mode == self._actual_operation_mode)
        self.operation_mode_requested.emit(mode)

    def _update_operation_mode(self, snapshot: dict[str, Any]) -> None:
        def value(key: str) -> str:
            return snapshot.get(key) or "—"

        self._actual_operation_mode = snapshot.get("actual_mode")
        transition = snapshot.get("transition_state")
        self.lbl_operation_mode.setText(
            f"Yêu cầu: {value('desired_mode')}  ·  Thực tế: {value('actual_mode')}"
            f"  ·  {value('transition_state')}"
        )
        self.lbl_operation_readiness.setText(
            f"Bản đồ: {value('active_map')}  ·  Định vị: {value('localization_status')}"
            f"  ·  Điều hướng: {value('navigation_readiness')}"
        )
        locked = snapshot.get("motor_locked")
        if locked is True:
            self.motor_lock_pill.set_status("ĐỘNG CƠ ĐÃ KHÓA", HealthStatus.WARNING)
        elif locked is False:
            self.motor_lock_pill.set_status("ĐỘNG CƠ MỞ KHÓA", HealthStatus.RUNNING)
        else:
            self.motor_lock_pill.set_status("KHÓA ĐỘNG CƠ: —", HealthStatus.UNKNOWN)

        error = snapshot.get("last_error")
        self.lbl_operation_error.setText(f"Lỗi: {error}" if error else "")
        self.lbl_operation_error.setVisible(bool(error))
        for mode, button in self.operation_mode_buttons.items():
            button.setChecked(mode == self._actual_operation_mode)
            button.setEnabled(transition != "TRANSITIONING")
        self.operation_mode_card.setVisible(bool(
            os.environ.get("SOUTA_STARTUP_STOP_FILE")
            or self._actual_operation_mode or snapshot.get("desired_mode")
            or snapshot.get("layers") or locked is not None
        ))

    def _render_supervisor_layer(
        self, key: str, info: dict[str, Any], transitioning: bool, motor_locked: bool = False,
    ) -> None:
        row = self.layer_rows[key]
        state = info.get("actual_state") or "UNKNOWN"
        status, label = map_m5_layer_state(state)
        reason = info.get("blocked_reason", "")
        detail = label if not reason else f"{label} · {reason}"
        if key == "layer_hardware" and state == "PARTIAL" and (
            motor_locked or reason.lower() == "motion_locked"
        ):
            detail = "Sensors ON • Motion LOCKED"
        row["status_lbl"].set_status(state, status)
        row["status_lbl"].setToolTip(detail)
        row["description_lbl"].setText(detail)

        can_start = state in ("STOPPED", "FAILED", "MISSING") and not reason
        can_stop = (
            state in ("RUNNING", "PARTIAL", "DEGRADED", "RECOVERING")
            or (state in ("FAILED", "MISSING") and info.get("desired_state") == "RUNNING")
        )
        row["start_btn"].setEnabled(can_start and not transitioning)
        row["stop_btn"].setEnabled(can_stop and not transitioning)
        row["start_btn"].setToolTip(detail)
        row["stop_btn"].setToolTip(detail)

    def set_log_provider(self, provider: Optional[Callable[[str], list[str]]]) -> None:
        """Cấu hình provider hàm lấy snapshot log từ ROS backend node."""
        self._log_snapshot_provider = provider

    def sync_log_snapshot_from_backend(self, logs: list[str], layer_key: str = "all") -> None:
        """Đồng bộ toàn bộ danh sách dòng log từ backend vào bộ đệm của widget."""
        norm_key = self._normalize_layer_key(layer_key)
        if norm_key not in self._logs_by_layer:
            self._logs_by_layer[norm_key] = deque(maxlen=400)
        self._logs_by_layer[norm_key] = deque(logs, maxlen=400)
        if self._is_console_visible and (self._current_filter in ("all", norm_key)):
            self._refresh_log_view()

    def _normalize_layer_key(self, raw_key: str) -> str:
        k = raw_key.lower().strip()
        if k in self.LAYER_NAME_MAP:
            return k
        rev_map = {v: k for k, v in self.LAYER_NAME_MAP.items()}
        if k in rev_map:
            return rev_map[k]
        if k.startswith("layer") and k[5:].isdigit():
            return k
        return "all" if k in ("all", "system") else k

    def set_console_visible(self, visible: bool) -> None:
        """Kích hoạt hoặc tắt trạng thái render trực tiếp của Live Log Console."""
        was_visible = self._is_console_visible
        self._is_console_visible = visible
        if visible and not was_visible:
            self._pending_render_lines.clear()
            self._refresh_log_view()
        elif not visible:
            self._pending_render_lines.clear()
            if self._batch_render_timer.isActive():
                self._batch_render_timer.stop()

    def _create_peripheral_card(self) -> QFrame:
        card, layout = create_section_card("CHẨN ĐOÁN THIẾT BỊ NGOẠI VI (M4.1B)", KioskTheme.COLOR_ACCENT)
        card.setStyleSheet(card.styleSheet() + f"""
            QPushButton {{
                background: {KioskTheme.COLOR_SURFACE_ACTIVE};
                color: {KioskTheme.COLOR_TEXT_PRIMARY};
                border: 1px solid {KioskTheme.COLOR_BORDER_LIGHT};
                border-radius: 6px;
                padding: 0 12px;
                font-weight: 600;
            }}
            QPushButton:disabled {{ color: {KioskTheme.COLOR_TEXT_MUTED}; }}
        """)
        toolbar = QHBoxLayout()
        toolbar.addWidget(layout.takeAt(0).widget(), 1)
        self.btn_health_rescan = QPushButton("Quét lại")
        self.btn_health_rescan.setMinimumHeight(KioskTheme.TOUCH_TARGET_MIN)
        self.btn_health_rescan.setCursor(Qt.PointingHandCursor)
        self.btn_health_rescan.clicked.connect(self.refresh_startup_health)
        toolbar.addWidget(self.btn_health_rescan)
        layout.addLayout(toolbar)

        self.lbl_peripheral_warnings = QLabel()
        self.lbl_peripheral_warnings.setTextFormat(Qt.PlainText)
        self.lbl_peripheral_warnings.setWordWrap(True)
        self.lbl_peripheral_warnings.setStyleSheet(f"""
            color: {KioskTheme.COLOR_WARNING};
            background: {KioskTheme.COLOR_WARNING_BG};
            border: 1px solid {KioskTheme.COLOR_WARNING};
            border-radius: 6px;
            padding: 8px;
        """)
        self.lbl_peripheral_warnings.hide()
        layout.addWidget(self.lbl_peripheral_warnings)
        self.lbl_peripheral_empty = QLabel("Chưa có dữ liệu chẩn đoán thiết bị.")
        self.lbl_peripheral_empty.setStyleSheet(f"color: {KioskTheme.COLOR_TEXT_SECONDARY};")
        layout.addWidget(self.lbl_peripheral_empty)
        self._device_rows_layout = QVBoxLayout()
        self._device_rows_layout.setSpacing(6)
        layout.addLayout(self._device_rows_layout)
        return card

    def _create_device_row(self, key: str) -> dict[str, Any]:
        frame = QFrame()
        frame.setObjectName("peripheralRow")
        frame.setStyleSheet(f"""
            QFrame#peripheralRow {{
                background: {KioskTheme.COLOR_SURFACE_ALT};
                border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                border-radius: 6px;
            }}
        """)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(10, 4, 10, 8)
        layout.setSpacing(4)

        header = QHBoxLayout()
        identity = QLabel()
        identity.setTextFormat(Qt.PlainText)
        identity.setWordWrap(True)
        identity.setStyleSheet(f"color: {KioskTheme.COLOR_TEXT_PRIMARY}; font-weight: 700;")
        header.addWidget(identity, 1)
        detail_button = QPushButton("Chi tiết")
        detail_button.setMinimumHeight(KioskTheme.TOUCH_TARGET_MIN)
        detail_button.setCursor(Qt.PointingHandCursor)
        detail_button.clicked.connect(lambda: self._show_device_details(key))
        header.addWidget(detail_button)
        layout.addLayout(header)

        states = QHBoxLayout()
        states.setSpacing(6)
        pills = {}
        for field in self._PERIPHERAL_PILLS:
            pill = StatusPill()
            pill.setTextFormat(Qt.PlainText)
            pills[field] = pill
            states.addWidget(pill)
        states.addStretch()
        layout.addLayout(states)

        metrics = QLabel()
        error = QLabel()
        for label in (metrics, error):
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            label.setStyleSheet(f"color: {KioskTheme.COLOR_TEXT_SECONDARY}; font-size: 12px;")
            layout.addWidget(label)
        self._device_rows_layout.addWidget(frame)
        return {
            "frame": frame,
            "identity": identity,
            "pills": pills,
            "metrics": metrics,
            "error": error,
            "detail_button": detail_button,
        }

    def _update_peripherals(
        self, devices: dict[str, dict[str, Any]], warnings: list[str], active: Optional[bool],
    ) -> None:
        banner_text = "\n".join(warnings)
        self.lbl_peripheral_warnings.setText(f"Cảnh báo hệ thống / USB\n{banner_text}" if warnings else "")
        self.lbl_peripheral_warnings.setVisible(bool(warnings))
        self.lbl_peripheral_empty.setVisible(not devices)

        for key in self._device_rows.keys() - devices.keys():
            frame = self._device_rows.pop(key)["frame"]
            self._device_rows_layout.removeWidget(frame)
            frame.hide()
            frame.deleteLater()

        for key, device in devices.items():
            if key not in self._device_rows:
                self._device_rows[key] = self._create_device_row(key)
            row = self._device_rows[key]
            row["device"] = device
            interface = device["interface"] or "—"
            path = device["device_path"] or "—"
            row["identity"].setText(f"{device['name']}  ·  {interface}  ·  {path}")
            for field, caption in self._PERIPHERAL_PILLS.items():
                state = device[field]
                color = map_m4_state_to_health_status(state, active=active)
                if active is not False:
                    color = self._PERIPHERAL_COLORS.get(state, color)
                display_state = state if len(state) <= 20 else state[:19] + "…"
                row["pills"][field].set_status(f"{caption} · {display_state}", color)

            rate = device["rate_hz"]
            rate_text = f"{rate:.2f} Hz" if rate is not None else "—"
            last_seen = device["last_seen"]
            seen_text = "—"
            if last_seen is not None:
                try:
                    seen_text = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(last_seen))
                except (ValueError, OverflowError, OSError):
                    pass
            row["metrics"].setText(
                f"Tần số: {rate_text}  ·  Lần cuối: {seen_text}  ·  "
                f"Mất kết nối: {device['disconnect_count']}  ·  Thử lại: {device['retry_count']}"
            )
            error_preview = " ".join(device["last_error"].split())
            if len(error_preview) > 80:
                error_preview = error_preview[:79] + "…"
            row["error"].setText(f"Lỗi cuối: {error_preview or '—'}")

    def _show_device_details(self, key: str) -> None:
        row = self._device_rows.get(key)
        if not self.isVisible() or row is None:
            return
        device = row["device"]
        dialog = QDialog(self)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setWindowTitle(f"Chi tiết · {device['name']}")
        dialog.resize(600, 320)
        layout = QVBoxLayout(dialog)
        details = QPlainTextEdit()
        details.setReadOnly(True)
        details.setPlainText(
            f"Định danh mong đợi: {device['expected_identity'] or '—'}\n"
            f"Gợi ý: {default_hint_for_device(device)}\n\n"
            f"Lỗi cuối:\n{device['last_error'] or '—'}"
        )
        layout.addWidget(details)
        close_button = QPushButton("Đóng")
        close_button.setMinimumHeight(KioskTheme.TOUCH_TARGET_MIN)
        close_button.clicked.connect(dialog.accept)
        layout.addWidget(close_button)
        dialog.open()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.refresh_startup_health()
        self._health_refresh_timer.start()

    def hideEvent(self, event) -> None:
        self._health_refresh_timer.stop()
        super().hideEvent(event)

    def refresh_startup_health(self) -> None:
        """Load health.json off the GUI thread with at most one read in flight."""
        if not self.isVisible() or self._health_scan_in_progress:
            return
        self._health_scan_in_progress = True
        screen_ref = weakref.ref(self)

        def read_snapshot() -> None:
            snapshot = {"error": "read_failed"}
            try:
                snapshot = load_startup_health()
            except OSError:
                pass
            finally:
                screen = screen_ref()
                if screen is not None:
                    try:
                        screen._startup_health_loaded.emit(snapshot)
                    except RuntimeError:
                        # The Qt widget may have been deleted while the read ran.
                        pass

        try:
            threading.Thread(target=read_snapshot, daemon=True).start()
        except RuntimeError:
            self._apply_startup_health({"error": "read_failed"})

    @pyqtSlot(dict)
    def _apply_startup_health(self, snapshot: dict[str, Any]) -> None:
        self._health_scan_in_progress = False
        if self.isVisible():
            self.update_startup_health(snapshot)

    def update_startup_health(self, snapshot: dict[str, Any]) -> None:
        """Render Supervisor mode and layers alongside M4 module health."""
        if not isinstance(snapshot, dict):
            snapshot = {}
        modules = snapshot.get("modules")
        if not isinstance(modules, dict):
            modules = {}
        updated_at = snapshot.get("updated_at")
        active = snapshot.get("active")
        error = snapshot.get("error")

        if not error:
            supervisor = snapshot if active is not False else {}
            self._update_operation_mode(supervisor)
            layers = supervisor.get("layers", {})
            transitioning = supervisor.get("transition_state") == "TRANSITIONING"
            layer_keys = set()
            for layer_id in LAYER_IDS:
                if layer_id in layers:
                    key = self.LAYER_NAME_MAP[layer_id]
                    self._render_supervisor_layer(
                        key, layers[layer_id], transitioning,
                        motor_locked=supervisor.get("motor_locked") is True,
                    )
                    layer_keys.add(key)
            removed = self._supervisor_layer_keys - layer_keys
            self._supervisor_layer_keys = layer_keys
            for key in removed:
                row = self.layer_rows[key]
                row["description_lbl"].setText(row["description"])
                for widget in ("status_lbl", "start_btn", "stop_btn"):
                    row[widget].setToolTip("")
            if removed:
                self.update_layer_status(dict.fromkeys(removed, "UNKNOWN"))
            self._update_layer_header()

        if error:
            self.lbl_health_meta.setText(f"Nguồn: health.json (lỗi dữ liệu: {error})")
        elif updated_at is not None:
            try:
                stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(updated_at)))
            except (TypeError, ValueError, OverflowError, OSError):
                stamp = "không hợp lệ"
            if active is False:
                self.lbl_health_meta.setText(f"Phiên startup đã kết thúc · Dữ liệu cuối: {stamp}")
            else:
                self.lbl_health_meta.setText(f"Nguồn: health.json · Cập nhật: {stamp}")
        elif snapshot.get("path"):
            self.lbl_health_meta.setText("Nguồn: health.json (chưa đọc được dữ liệu hợp lệ)")
        else:
            self.lbl_health_meta.setText("Chưa phát hiện health.json từ phiên robot_startup.py")

        self.lbl_health_empty.setVisible(not modules)
        for stage in list(self._health_rows):
            if stage not in modules:
                frame = self._health_rows.pop(stage)["frame"]
                self._health_rows_layout.removeWidget(frame)
                frame.hide()
                frame.deleteLater()

        for stage in sorted(modules):
            info = modules[stage]
            state = str(info.get("state", "UNKNOWN")).upper()
            try:
                retries = int(info.get("retries", 0))
            except (TypeError, ValueError, OverflowError):
                retries = 0
            reason_raw = info.get("reason")
            reason = ("" if reason_raw is None else str(reason_raw).strip()) or "—"
            status_enum = map_m4_state_to_health_status(state, active=active)

            if stage not in self._health_rows:
                row_frame = QFrame()
                row_frame.setStyleSheet(f"""
                    QFrame {{
                        background-color: {KioskTheme.COLOR_SURFACE_ALT};
                        border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                        border-radius: 6px;
                    }}
                """)
                rl = QHBoxLayout(row_frame)
                rl.setContentsMargins(10, 6, 10, 6)
                rl.setSpacing(8)

                text_col = QVBoxLayout()
                text_col.setSpacing(1)
                lbl_stage = QLabel(stage)
                lbl_stage.setTextFormat(Qt.PlainText)
                lbl_stage.setStyleSheet(
                    f"color: {KioskTheme.COLOR_TEXT_PRIMARY}; font-size: 12px; font-weight: 700;"
                )
                lbl_detail = QLabel("")
                lbl_detail.setTextFormat(Qt.PlainText)
                lbl_detail.setWordWrap(True)
                lbl_detail.setStyleSheet(
                    f"color: {KioskTheme.COLOR_TEXT_MUTED}; font-size: 11px;"
                )
                text_col.addWidget(lbl_stage)
                text_col.addWidget(lbl_detail)
                rl.addLayout(text_col, 1)

                pill = StatusPill(state, status_enum)
                rl.addWidget(pill)

                self._health_rows_layout.addWidget(row_frame)
                self._health_rows[stage] = {
                    "frame": row_frame,
                    "detail_lbl": lbl_detail,
                    "pill": pill,
                }

            row_info = self._health_rows[stage]
            row_info["detail_lbl"].setText(f"retries: {retries} · {reason}")
            row_info["pill"].set_status(state, status_enum)

    def refresh_display(self) -> None:
        """Cập nhật lại giao diện và snapshot log khi mở lại màn hình ROS 2."""
        self._refresh_log_view()
        self.refresh_startup_health()

    def append_layer_log(self, layer_key: str, text: str) -> None:
        """Thêm dòng log mới từ tiến trình Layer và chỉ render lên console theo batch nếu đang hiển thị."""
        norm_key = self._normalize_layer_key(layer_key)
        now_str = time.strftime("%H:%M:%S")
        prefix = norm_key.upper() if norm_key != "all" else "SYSTEM"
        formatted_line = f"[{now_str}] [{prefix}] {text}"

        for target_key in ("all", norm_key):
            if target_key not in self._logs_by_layer:
                self._logs_by_layer[target_key] = deque(maxlen=400)
            self._logs_by_layer[target_key].append(formatted_line)

        if self._is_console_visible and self._current_filter in ("all", norm_key):
            self._pending_render_lines.append(formatted_line)
            if not self._batch_render_timer.isActive():
                self._batch_render_timer.start()

    def _flush_pending_logs(self) -> None:
        """Render các dòng log đang gom theo đợt để tránh làm đơ main Qt event loop."""
        if not self._pending_render_lines:
            return
        pending = self._pending_render_lines
        self._pending_render_lines = []
        if not self._is_console_visible:
            return

        cursor = self.txt_layer_log.textCursor()
        cursor.movePosition(QTextCursor.End)
        current_text = self.txt_layer_log.toPlainText()
        if not current_text or current_text.startswith("[CONSOLE] Chưa có log") or current_text.startswith("[CONSOLE] Hệ thống sẵn sàng"):
            self.txt_layer_log.setPlainText("\n".join(pending))
        else:
            cursor.insertText("\n" + "\n".join(pending))

        if self._auto_scroll:
            cursor.movePosition(QTextCursor.End)
            self.txt_layer_log.setTextCursor(cursor)

    def _refresh_log_view(self) -> None:
        """Render lại toàn bộ snapshot log theo bộ lọc hiện tại."""
        self._pending_render_lines.clear()
        if self._batch_render_timer.isActive():
            self._batch_render_timer.stop()
        if self._log_snapshot_provider is not None:
            try:
                backend_logs = self._log_snapshot_provider(self._current_filter)
                if backend_logs:
                    self._logs_by_layer[self._current_filter] = deque(backend_logs, maxlen=400)
            except Exception:
                pass
        logs = list(self._logs_by_layer.get(self._current_filter, []))
        if not logs:
            self.txt_layer_log.setText(f"[CONSOLE] Chưa có log cho {self._current_filter.upper()}.")
        else:
            self.txt_layer_log.setPlainText("\n".join(logs))
            if self._auto_scroll:
                cursor = self.txt_layer_log.textCursor()
                cursor.movePosition(QTextCursor.End)
                self.txt_layer_log.setTextCursor(cursor)

    def _set_log_filter(self, filter_key: str) -> None:
        self._current_filter = filter_key
        self._update_filter_button_styles()
        self._refresh_log_view()
        self.log_filter_changed.emit(filter_key)

    def _update_filter_button_styles(self) -> None:
        for k, btn in self._filter_buttons.items():
            if k == self._current_filter:
                btn.setStyleSheet(f"""
                    QPushButton {{
                        background-color: #eaf8f0;
                        border: 1px solid #10b981;
                        color: #10b981;
                        border-radius: 4px;
                        font-weight: 700;
                        font-size: 11px;
                        padding: 0 8px;
                    }}
                """)
            else:
                btn.setStyleSheet(f"""
                    QPushButton {{
                        background-color: {KioskTheme.COLOR_SURFACE_ALT};
                        border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                        color: {KioskTheme.COLOR_TEXT_PRIMARY};
                        border-radius: 4px;
                        font-weight: 500;
                        font-size: 11px;
                        padding: 0 8px;
                    }}
                    QPushButton:hover {{
                        background-color: {KioskTheme.COLOR_SURFACE_ACTIVE};
                        border-color: {KioskTheme.COLOR_ACCENT};
                    }}
                """)

    def _toggle_autoscroll(self) -> None:
        self._auto_scroll = not self._auto_scroll
        self._update_autoscroll_style()

    def _update_autoscroll_style(self) -> None:
        if self._auto_scroll:
            self.btn_autoscroll.setText("Cuộn: BẬT")
            self.btn_autoscroll.setStyleSheet(f"""
                QPushButton {{
                    background-color: #eaf8f0;
                    border: 1px solid #10b981;
                    color: #10b981;
                    border-radius: 4px;
                    padding: 0 8px;
                    font-size: 11px;
                    font-weight: 700;
                }}
            """)
        else:
            self.btn_autoscroll.setText("Cuộn: TẮT")
            self.btn_autoscroll.setStyleSheet(f"""
                QPushButton {{
                    background-color: {KioskTheme.COLOR_SURFACE_ALT};
                    border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
                    color: {KioskTheme.COLOR_TEXT_MUTED};
                    border-radius: 4px;
                    padding: 0 8px;
                    font-size: 11px;
                    font-weight: 600;
                }}
            """)

    def _clear_current_log(self) -> None:
        self._pending_render_lines.clear()
        if self._batch_render_timer.isActive():
            self._batch_render_timer.stop()
        if self._current_filter == "all":
            for k in self._logs_by_layer:
                self._logs_by_layer[k].clear()
        else:
            if self._current_filter in self._logs_by_layer:
                self._logs_by_layer[self._current_filter].clear()
        self.txt_layer_log.setText("[CONSOLE] Đã xóa nhật ký tiến trình.")

    def set_detected_ports(self, esp_port: str, lidar_port: str, detect_src: str) -> None:
        """Cập nhật thông tin cổng Serial hiển thị lên giao diện."""
        ports = sorted(glob.glob("/dev/serial/by-id/*") + glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))
        unique_ports = list(dict.fromkeys(ports))
        ports_str = ", ".join(unique_ports) if unique_ports else "Không phát hiện"
        if hasattr(self, "lbl_esp_port"):
            self.lbl_esp_port.setText(f"⚡ Động cơ Hoverboard / ESP32: {esp_port}")
        if hasattr(self, "lbl_lidar_port"):
            self.lbl_lidar_port.setText(f"📡 Cảm biến LiDAR SLAMTEC: {lidar_port}")
        self.lbl_ports_info.setText(f"Cơ chế: {detect_src} | Cổng hệ thống: {ports_str}")

    def _on_rescan_ports(self) -> None:
        self.rescan_ports_requested.emit()

    def _on_swap_ports(self) -> None:
        self.swap_ports_requested.emit()

    def _on_emergency_cleanup_clicked(self) -> None:
        dialog = DangerousActionDialog(
            title="DỌN DẸP KHẨN CẤP TOÀN BỘ TIẾN TRÌNH ROS 2",
            message="Hành động này sẽ gửi tín hiệu SIGTERM/SIGKILL đến toàn bộ các node ROS 2, Nav2, SLAM và driver phần cứng. Hệ thống sẽ tạm dừng hoạt động và cần khởi động lại các layer.",
            action_button_text="TÔI XÁC NHẬN DỌN DẸP",
            parent=self,
        )
        if dialog.exec_():
            self.emergency_cleanup_requested.emit()

    def _on_camera_options_changed(self) -> None:
        self.camera_options_changed.emit(
            self.chk_cam_front.isChecked(),
            self.chk_cam_rear.isChecked(),
            self.chk_cam_ai.isChecked(),
        )
