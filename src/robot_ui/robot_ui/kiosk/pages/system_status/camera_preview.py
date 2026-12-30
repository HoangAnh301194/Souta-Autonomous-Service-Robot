"""camera_preview.py - Frameless in-Kiosk live camera & pose viewer dialog.

Replaces detached rqt_image_view subprocesses so debug previews can always be
closed by touch in Product Mode (no window manager).
"""
from __future__ import annotations

import threading
import time
from typing import Optional

from PyQt5.QtCore import Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QImage, QPixmap
from PyQt5.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from robot_ui.kiosk.pages.system_status.theme import KioskTheme


def _ros_image_to_qimage(msg) -> Optional[QImage]:
    """Convert a ROS 2 sensor_msgs/Image (rgb8/bgr8/mono8/16UC1) to QImage."""
    try:
        import numpy as np

        w = int(msg.width)
        h = int(msg.height)
        if w <= 0 or h <= 0 or not msg.data:
            return None
        enc = str(msg.encoding).lower()
        raw = np.frombuffer(msg.data, dtype=np.uint8)

        if enc == "rgb8":
            arr = raw.reshape((h, w, 3))
            return QImage(arr.data, w, h, w * 3, QImage.Format_RGB888).copy()
        if enc == "bgr8":
            arr = raw.reshape((h, w, 3))[:, :, ::-1].copy()
            return QImage(arr.data, w, h, w * 3, QImage.Format_RGB888).copy()
        if enc == "mono8":
            arr = raw.reshape((h, w))
            return QImage(arr.data, w, h, w, QImage.Format_Grayscale8).copy()
        if enc in ("16uc1", "mono16"):
            depth = np.frombuffer(msg.data, dtype=np.uint16).reshape((h, w))
            clipped = np.clip(depth.astype(np.float32), 0.0, 4000.0)
            norm = (clipped / 4000.0 * 255.0).astype(np.uint8)
            return QImage(norm.data, w, h, w, QImage.Format_Grayscale8).copy()
    except Exception:
        return None
    return None


class CameraPreviewDialog(QDialog):
    """Frameless touch-friendly dialog displaying a live ROS 2 image topic."""

    frame_ready = pyqtSignal(QImage, str)

    def __init__(
        self,
        topic: str,
        title: str = "Xem Camera",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.topic = str(topic).strip()
        self._stop_event = threading.Event()
        self._worker: Optional[threading.Thread] = None
        self._frame_count = 0
        self._fps_t0 = time.monotonic()

        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setModal(True)
        self.resize(920, 560)
        self.setStyleSheet(f"""
            QDialog {{
                background-color: #0b1120;
                border: 2px solid {KioskTheme.COLOR_CARD_BORDER};
                border-radius: 12px;
            }}
        """)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 14)
        root.setSpacing(10)

        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.lbl_title = QLabel(title)
        self.lbl_title.setStyleSheet("color: #f8fafc; font-size: 16px; font-weight: 800;")
        self.lbl_meta = QLabel(f"Topic: {self.topic} · Đang chờ khung hình...")
        self.lbl_meta.setStyleSheet("color: #94a3b8; font-size: 11px;")
        title_col.addWidget(self.lbl_title)
        title_col.addWidget(self.lbl_meta)
        header.addLayout(title_col)
        header.addStretch()

        self.btn_close_x = QPushButton("✕")
        self.btn_close_x.setFixedSize(44, 44)
        self.btn_close_x.setCursor(Qt.PointingHandCursor)
        self.btn_close_x.setStyleSheet("""
            QPushButton {
                background: #1e293b; color: #f8fafc;
                border: 1px solid #334155; border-radius: 8px;
                font-size: 18px; font-weight: 800;
            }
            QPushButton:hover { background: #dc2626; border-color: #ef4444; }
        """)
        self.btn_close_x.clicked.connect(self.reject)
        header.addWidget(self.btn_close_x)
        root.addLayout(header)

        self.lbl_image = QLabel(f"Đang kết nối {self.topic}...")
        self.lbl_image.setAlignment(Qt.AlignCenter)
        self.lbl_image.setMinimumSize(640, 380)
        self.lbl_image.setStyleSheet("""
            QLabel {
                background-color: #020617;
                color: #94a3b8;
                border: 1px solid #1e293b;
                border-radius: 8px;
                font-size: 13px;
            }
        """)
        root.addWidget(self.lbl_image, stretch=1)

        footer = QHBoxLayout()
        footer.addStretch()
        self.btn_close = QPushButton("ĐÓNG")
        self.btn_close.setFixedHeight(48)
        self.btn_close.setMinimumWidth(180)
        self.btn_close.setCursor(Qt.PointingHandCursor)
        self.btn_close.setStyleSheet("""
            QPushButton {
                background: #dc2626; color: #ffffff;
                border: 1px solid #ef4444; border-radius: 8px;
                font-size: 14px; font-weight: 800;
            }
            QPushButton:hover { background: #b91c1c; }
        """)
        self.btn_close.clicked.connect(self.reject)
        footer.addWidget(self.btn_close)
        footer.addStretch()
        root.addLayout(footer)

        self.frame_ready.connect(self._on_frame, Qt.QueuedConnection)
        self._center_on_screen()
        QTimer.singleShot(50, self._start_worker)

    def _center_on_screen(self) -> None:
        parent = self.parentWidget()
        if parent is not None:
            geo = parent.window().geometry()
            self.move(
                geo.x() + max(0, (geo.width() - self.width()) // 2),
                geo.y() + max(0, (geo.height() - self.height()) // 2),
            )

    @pyqtSlot(QImage, str)
    def _on_frame(self, image: QImage, meta: str) -> None:
        if self._stop_event.is_set():
            return
        pix = QPixmap.fromImage(image).scaled(
            self.lbl_image.size(),
            Qt.KeepAspectRatio,
            Qt.FastTransformation,
        )
        self.lbl_image.setPixmap(pix)
        self.lbl_meta.setText(meta)

    def _start_worker(self) -> None:
        if self._worker is not None or self._stop_event.is_set():
            return
        self._worker = threading.Thread(target=self._ros_loop, daemon=True)
        self._worker.start()

    def _ros_loop(self) -> None:
        node = None
        try:
            import rclpy
            from rclpy.qos import qos_profile_sensor_data
            from sensor_msgs.msg import Image

            if not rclpy.ok():
                return
            node_name = f"kiosk_cam_preview_{abs(hash(self.topic)) % 100000}"
            node = rclpy.create_node(node_name)

            def _cb(msg) -> None:
                if self._stop_event.is_set():
                    return
                qimg = _ros_image_to_qimage(msg)
                if qimg is None:
                    return
                self._frame_count += 1
                now = time.monotonic()
                dt = max(0.001, now - self._fps_t0)
                if dt >= 0.5:
                    fps = self._frame_count / dt
                    self._frame_count = 0
                    self._fps_t0 = now
                    meta = f"Topic: {self.topic} · {msg.width}×{msg.height} ({msg.encoding}) · {fps:.1f} FPS"
                else:
                    meta = f"Topic: {self.topic} · {msg.width}×{msg.height} ({msg.encoding})"
                self.frame_ready.emit(qimg, meta)

            node.create_subscription(Image, self.topic, _cb, qos_profile_sensor_data)
            while not self._stop_event.is_set() and rclpy.ok():
                rclpy.spin_once(node, timeout_sec=0.1)
        except Exception as exc:
            if not self._stop_event.is_set():
                self.frame_ready.emit(QImage(), f"Lỗi kết nối {self.topic}: {exc}")
        finally:
            if node is not None:
                try:
                    node.destroy_node()
                except Exception:
                    pass

    def _stop_worker(self) -> None:
        self._stop_event.set()
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=0.5)
        self._worker = None

    def closeEvent(self, event) -> None:  # noqa: N802
        self._stop_worker()
        super().closeEvent(event)

    def reject(self) -> None:
        self._stop_worker()
        super().reject()

    def accept(self) -> None:
        self._stop_worker()
        super().accept()
