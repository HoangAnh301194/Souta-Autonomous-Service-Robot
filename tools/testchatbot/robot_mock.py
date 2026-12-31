"""Mô phỏng trạng thái di chuyển & đứng yên của robot cho giao diện test."""
from __future__ import annotations

from PyQt5.QtCore import QObject, QTimer, pyqtSignal


class MockRobotController(QObject):
    """Giả lập hành vi robot: Tuần tra, Đi tới 1 điểm rồi đứng yên, Dừng khẩn cấp."""

    state_changed = pyqtSignal(str, str)  # (status_badge, detail_text)
    log_added = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.mode = "IDLE"  # IDLE | PATROLLING | MOVING_TO | STOPPED_AT | SERVING | E_STOP
        self.current_location = "khoihanh"
        self.target_location = ""
        self._progress = 0

        self._move_timer = QTimer(self)
        self._move_timer.setInterval(400)
        self._move_timer.timeout.connect(self._on_move_tick)

    def get_summary(self) -> str:
        if self.mode == "MOVING_TO":
            return f"Đang di chuyển tới {self.target_location}"
        if self.mode == "STOPPED_AT":
            return f"Đang đứng yên tại {self.current_location}"
        if self.mode == "PATROLLING":
            return f"Đang tuần tra (vị trí gần nhất: {self.current_location})"
        if self.mode == "E_STOP":
            return "Đang DỪNG KHẨN CẤP"
        return f"Đang đứng chờ ({self.current_location})"

    def start_patrol(self) -> None:
        self._move_timer.stop()
        self.mode = "PATROLLING"
        self.target_location = ""
        self.log_added.emit("[BT] Bắt đầu chế độ TUẦN TRA (HMI_start_patrol = True)")
        self.state_changed.emit("PATROLLING", f"Đang tuần tra liên tục (từ {self.current_location})")

    def go_to_and_stand(self, target: str) -> None:
        self._move_timer.stop()
        if self.mode == "PATROLLING":
            self.log_added.emit("[ROS] Gọi /mission/pause_patrol -> Tắt tuần tra (HMI_start_patrol = False)")
        self.mode = "MOVING_TO"
        self.target_location = target
        self._progress = 0
        self.log_added.emit(f"[DirectGo] Gửi NavigateToPose tới '{target}'")
        self.state_changed.emit("MOVING_TO", f"Đang di chuyển tới {target} (0%)...")
        self._move_timer.start()

    def stop_robot(self) -> None:
        self._move_timer.stop()
        self.mode = "STOPPED_AT"
        self.target_location = ""
        self.log_added.emit("[ROS] Hủy goal Nav2 + /cmd_vel = 0 -> Robot đứng yên tại chỗ")
        self.state_changed.emit("STOPPED", f"Đã dừng yên tại {self.current_location}")

    def serve_water(self) -> None:
        self._move_timer.stop()
        self.mode = "SERVING"
        self.log_added.emit("[BT] Kích hoạt chế độ PHỤC VỤ NƯỚC (IS_SERVING = True, khóa bánh)")
        self.state_changed.emit("SERVING", f"Đang mời nước tại {self.current_location}")

    def emergency_stop(self) -> None:
        self._move_timer.stop()
        self.mode = "E_STOP"
        self.target_location = ""
        self.log_added.emit("🚨 [E-STOP] Phanh tức thì + Hủy Nav2 + Ngắt âm thanh")
        self.state_changed.emit("E_STOP", "DỪNG KHẨN CẤP (Đã khóa mọi chuyển động)")

    def _on_move_tick(self) -> None:
        self._progress += 25
        if self._progress < 100:
            self.state_changed.emit(
                "MOVING_TO",
                f"Đang di chuyển tới {self.target_location} ({self._progress}%)...",
            )
            return

        self._move_timer.stop()
        self.current_location = self.target_location
        self.target_location = ""
        self.mode = "STOPPED_AT"
        self.log_added.emit(
            f"[Nav2] REACHED_GOAL! Đã tới '{self.current_location}' và giữ trạng thái ĐỨNG YÊN."
        )
        self.state_changed.emit(
            "STOPPED",
            f"Đã đến '{self.current_location}' — Đang đứng yên tại đó",
        )
