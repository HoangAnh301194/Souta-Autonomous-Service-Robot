"""Giao diện PyQt5 độc lập để test pipeline: TinyASR + Gemini Intent + TTS + Mock Robot."""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

from PyQt5.QtCore import QThread, QTimer, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QCompleter,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.testchatbot.asr_engine import AsrEngine
from tools.testchatbot.config import (
    AVAILABLE_MODELS,
    DEFAULT_MODEL,
    SLEEP_VARIANTS,
    WAKE_VARIANTS,
    load_env_file,
    load_locations,
)
from tools.testchatbot.llm_intent import IntentResponse, LlmIntentClient
from tools.testchatbot.robot_mock import MockRobotController
from tools.testchatbot.tts_output import (
    PRESET_FEMALE_VOICES,
    TtsSpeaker,
    fetch_vieneu_female_voices,
)


class ChatTurnWorker(QThread):
    """Chạy gọi Gemini API ở luồng nền để không làm đơ UI."""

    done = pyqtSignal(object)

    def __init__(self, client: LlmIntentClient, text: str, state_summary: str) -> None:
        super().__init__()
        self.client = client
        self.text = text
        self.state_summary = state_summary

    def run(self) -> None:
        res = self.client.ask(self.text, self.state_summary)
        self.done.emit(res)


class MicRecordWorker(QThread):
    """Thu âm micro và chuyển đổi bằng TinyASR('vi') ở luồng nền."""

    transcribed = pyqtSignal(str, str)  # (text, error)

    def __init__(self, asr: AsrEngine) -> None:
        super().__init__()
        self.asr = asr

    def run(self) -> None:
        try:
            wav_bytes = self.asr.record_until_silence()
            if not wav_bytes:
                self.transcribed.emit("", "Không phát hiện giọng nói từ micro.")
                return
            text = self.asr.transcribe_wav_bytes(wav_bytes)
            self.transcribed.emit(text, "")
        except Exception as exc:
            self.transcribed.emit("", f"Lỗi STT: {exc}")


class TtsWorker(QThread):
    """Phát TTS ở luồng nền."""

    finished_msg = pyqtSignal(str)

    def __init__(
        self,
        speaker: TtsSpeaker,
        text: str,
        engine: str = "vieneu",
        api_key: str = "",
        vieneu_key: str = "",
        voice_id: str = "",
    ) -> None:
        super().__init__()
        self.speaker = speaker
        self.text = text
        self.engine = engine
        self.api_key = api_key
        self.vieneu_key = vieneu_key
        self.voice_id = voice_id

    def run(self) -> None:
        err = self.speaker.speak_blocking(
            self.text,
            engine=self.engine,
            api_key=self.api_key,
            vieneu_key=self.vieneu_key,
            voice_id=self.voice_id,
        )
        if err:
            self.finished_msg.emit(err)


class VoiceFetchWorker(QThread):
    """Tải danh sách giọng nữ từ VieNeu API ở luồng nền."""

    voices_loaded = pyqtSignal(list)

    def run(self) -> None:
        try:
            voices = fetch_vieneu_female_voices(timeout=10.0)
            if voices:
                self.voices_loaded.emit(voices)
        except Exception:
            pass


class AlwaysOnListenerWorker(QThread):
    """Lắng nghe liên tục ở chế độ nền (tạm dừng tự động khi loa đang nói hoặc LLM đang bận)."""

    heard_text = pyqtSignal(str)
    status_note = pyqtSignal(str)

    def __init__(self, asr: AsrEngine, pause_event: threading.Event, parent=None) -> None:
        super().__init__(parent)
        self.asr = asr
        self.pause_event = pause_event
        self._stop_event = threading.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        while not self._stop_event.is_set():
            if self.pause_event.is_set():
                time.sleep(0.1)
                continue
            try:
                wav_bytes = self.asr.record_until_silence(
                    max_seconds=6.0,
                    silence_seconds=1.0,
                    should_stop=self._stop_event,
                )
                if self._stop_event.is_set() or self.pause_event.is_set():
                    continue
                if not wav_bytes:
                    continue
                text = self.asr.transcribe_wav_bytes(wav_bytes).strip()
                if text and not self._stop_event.is_set() and not self.pause_event.is_set():
                    self.heard_text.emit(text)
            except Exception as exc:
                self.status_note.emit(f"Lỗi nghe liên tục: {exc}")
                time.sleep(1.0)


class TestChatbotWindow(QWidget):
    """Cửa sổ thử nghiệm độc lập cho Chatbot + Điều khiển giọng nói."""

    def __init__(self) -> None:
        super().__init__()
        load_env_file()
        self.locations = load_locations()
        self.asr = AsrEngine()
        self.speaker = TtsSpeaker()
        self.robot = MockRobotController(self)
        self.llm_client = LlmIntentClient(
            api_key=os.getenv("LLM_API_KEY", ""),
            locations=self.locations,
            model=os.getenv("LLM_MODEL", DEFAULT_MODEL),
        )
        self._chat_worker: ChatTurnWorker | None = None
        self._mic_worker: MicRecordWorker | None = None
        self._tts_worker: TtsWorker | None = None
        self._voice_fetch_worker: VoiceFetchWorker | None = None
        self._always_on_worker: AlwaysOnListenerWorker | None = None
        self._mic_pause_event = threading.Event()
        self._female_voices = {k: list(v) for k, v in PRESET_FEMALE_VOICES.items()}
        self._awake = False
        self._last_awake_activity = 0.0
        self._pending_sleep_after_reply = False
        self._last_cpu_times = os.times()
        self._last_cpu_wall = time.monotonic()

        self._build_ui()
        self._bind_signals()
        self._populate_voice_combo()
        self._refresh_dependency_status()
        self._start_voice_scan()

        self._perf_timer = QTimer(self)
        self._perf_timer.setInterval(1000)
        self._perf_timer.timeout.connect(self._update_resource_stats)
        self._perf_timer.start()
        self._update_resource_stats()

    def _build_ui(self) -> None:
        self.setWindowTitle("Souta TestChatbot (Gemini + TinyASR + Mock Robot)")
        self.resize(1040, 640)

        root = QVBoxLayout(self)

        # Thanh cấu hình API
        cfg_box = QGroupBox("Cấu hình Gemini API")
        cfg_layout = QHBoxLayout(cfg_box)
        self.key_input = QLineEdit(os.getenv("LLM_API_KEY", ""))
        self.key_input.setPlaceholderText("Dán API Key Google AI Studio (hoặc đặt trong .env)...")
        self.key_input.setEchoMode(QLineEdit.Password)
        self.model_combo = QComboBox()
        self.model_combo.addItems(AVAILABLE_MODELS)
        self.chk_tts = QCheckBox("Đọc loa")
        self.chk_tts.setChecked(True)
        self.tts_combo = QComboBox()
        self.tts_combo.addItem("VieNeu TTS", "vieneu")
        self.tts_combo.addItem("Edge-TTS (Nhanh)", "edge")
        self.tts_combo.addItem("Gemini 3.8 TTS", "gemini")
        self.voice_combo = QComboBox()
        self.voice_combo.setEditable(True)
        self.voice_combo.setInsertPolicy(QComboBox.NoInsert)
        self.voice_combo.setMinimumWidth(220)
        completer = self.voice_combo.completer()
        if completer is not None:
            completer.setFilterMode(Qt.MatchContains)
            completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.btn_clear = QPushButton("Xóa lịch sử chat")

        cfg_layout.addWidget(QLabel("API Key:"))
        cfg_layout.addWidget(self.key_input, 2)
        cfg_layout.addWidget(QLabel("Model:"))
        cfg_layout.addWidget(self.model_combo, 1)
        cfg_layout.addWidget(self.chk_tts)
        cfg_layout.addWidget(self.tts_combo)
        cfg_layout.addWidget(QLabel("Giọng nữ:"))
        cfg_layout.addWidget(self.voice_combo, 2)
        cfg_layout.addWidget(self.btn_clear)
        root.addWidget(cfg_box)

        splitter = QSplitter(Qt.Horizontal)

        # Bên trái: Khung hội thoại & Voice Input
        left = QFrame()
        left_layout = QVBoxLayout(left)

        self.dep_label = QLabel()
        self.dep_label.setWordWrap(True)
        left_layout.addWidget(self.dep_label)

        self.lbl_resources = QLabel("Tài nguyên App: RAM -- MB | CPU -- %")
        self.lbl_resources.setStyleSheet("font-weight: bold; color: #0f766e; padding: 2px 0;")
        left_layout.addWidget(self.lbl_resources)

        self.chat_view = QTextEdit(readOnly=True)
        left_layout.addWidget(self.chat_view, 1)

        quick_row = QHBoxLayout()
        self.chk_handsfree = QCheckBox("🎙 Tự nghe ('Giúp tôi' / 'Sô-ta')")
        self.chk_handsfree.setStyleSheet("font-weight: bold; color: #b45309;")
        self.btn_wake = QPushButton("👋 Wake-up ('Sô-ta ơi')")
        self.btn_mic = QPushButton("🎤 Nói 1 lượt")
        self.btn_sample = QPushButton("▶ Thử: 'Điểm 1 và đứng yên'")
        quick_row.addWidget(self.chk_handsfree)
        quick_row.addWidget(self.btn_wake)
        quick_row.addWidget(self.btn_mic)
        quick_row.addWidget(self.btn_sample)
        left_layout.addLayout(quick_row)

        input_row = QHBoxLayout()
        self.text_input = QLineEdit()
        self.text_input.setPlaceholderText("Nhập câu lệnh tiếng Việt... (VD: Đi đến điểm 1 rồi đứng yên ở đó)")
        self.btn_send = QPushButton("Gửi")
        input_row.addWidget(self.text_input, 1)
        input_row.addWidget(self.btn_send)
        left_layout.addLayout(input_row)

        # Bên phải: Giả lập trạng thái Robot
        right = QFrame()
        right_layout = QVBoxLayout(right)

        robot_box = QGroupBox("Giả lập Robot (Thay cho ROS 2 Nav2/BT)")
        robot_layout = QVBoxLayout(robot_box)
        self.lbl_locations = QLabel(f"Điểm hợp lệ: {', '.join(self.locations)}")
        self.lbl_locations.setWordWrap(True)
        self.lbl_robot_state = QLabel("Trạng thái: Đang đứng chờ (khoihanh)")
        self.lbl_robot_state.setStyleSheet("font-weight: bold; font-size: 14px; color: #1d4ed8;")
        self.lbl_last_cmd = QLabel("Lệnh LLM tách được: NONE")

        btn_row = QHBoxLayout()
        self.btn_patrol = QPushButton("🔄 Bắt đầu tuần tra")
        self.btn_estop = QPushButton("🚨 Dừng khẩn cấp")
        self.btn_estop.setStyleSheet("background-color: #dc2626; color: white; font-weight: bold;")
        btn_row.addWidget(self.btn_patrol)
        btn_row.addWidget(self.btn_estop)

        robot_layout.addWidget(self.lbl_locations)
        robot_layout.addWidget(self.lbl_robot_state)
        robot_layout.addWidget(self.lbl_last_cmd)
        robot_layout.addLayout(btn_row)
        right_layout.addWidget(robot_box)

        self.robot_log = QTextEdit(readOnly=True)
        right_layout.addWidget(QLabel("Nhật ký điều khiển Robot giả lập:"))
        right_layout.addWidget(self.robot_log, 1)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setSizes([600, 420])
        root.addWidget(splitter, 1)

    def _bind_signals(self) -> None:
        self.btn_send.clicked.connect(self._on_send_text)
        self.text_input.returnPressed.connect(self._on_send_text)
        self.btn_sample.clicked.connect(self._on_send_sample)
        self.btn_wake.clicked.connect(self._on_wake_clicked)
        self.btn_mic.clicked.connect(self._on_mic_clicked)
        self.btn_clear.clicked.connect(self._on_clear_chat)
        self.btn_patrol.clicked.connect(self.robot.start_patrol)
        self.btn_estop.clicked.connect(self._on_estop)
        self.tts_combo.currentIndexChanged.connect(self._on_tts_engine_changed)
        self.chk_handsfree.toggled.connect(self._on_handsfree_toggled)

        self.robot.state_changed.connect(self._on_robot_state_changed)
        self.robot.log_added.connect(self.robot_log.append)

    def _start_voice_scan(self) -> None:
        self._voice_fetch_worker = VoiceFetchWorker(self)
        self._voice_fetch_worker.voices_loaded.connect(self._on_vieneu_voices_loaded)
        self._voice_fetch_worker.start()

    def _on_vieneu_voices_loaded(self, voices: list) -> None:
        self._female_voices["vieneu"] = voices
        if str(self.tts_combo.currentData() or "vieneu") == "vieneu":
            self._populate_voice_combo()

    def _on_tts_engine_changed(self) -> None:
        self._populate_voice_combo()
        self._refresh_dependency_status()

    def _populate_voice_combo(self) -> None:
        engine = str(self.tts_combo.currentData() or "vieneu")
        voices = self._female_voices.get(engine, [])
        self.voice_combo.blockSignals(True)
        self.voice_combo.clear()
        for vid, label in voices:
            self.voice_combo.addItem(label, vid)
        if engine == "vieneu":
            idx = self.voice_combo.findData(os.getenv("VIENEU_VOICE", "ai-cuc"))
            if idx >= 0:
                self.voice_combo.setCurrentIndex(idx)
        self.voice_combo.blockSignals(False)

    def _update_resource_stats(self) -> None:
        """Đo RAM (VmRSS) và CPU % thực tế của tiến trình app qua /proc & os.times()."""
        rss_mb = 0.0
        try:
            with open("/proc/self/status", "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        kb = int(line.split()[1])
                        rss_mb = kb / 1024.0
                        break
        except (OSError, ValueError):
            pass

        now_wall = time.monotonic()
        now_cpu = os.times()
        dt_wall = max(1e-6, now_wall - self._last_cpu_wall)
        dt_cpu = (now_cpu.user + now_cpu.system) - (
            self._last_cpu_times.user + self._last_cpu_times.system
        )
        cpu_pct = max(0.0, (dt_cpu / dt_wall) * 100.0)
        self._last_cpu_wall = now_wall
        self._last_cpu_times = now_cpu

        self.lbl_resources.setText(
            f"Tài nguyên App: RAM {rss_mb:.1f} MB | CPU {cpu_pct:.1f}% (1 core = 100%)"
        )
        if self._awake and self.chk_handsfree.isChecked() and not self._mic_pause_event.is_set():
            if time.monotonic() - self._last_awake_activity >= 20.0:
                self._awake = False
                self.chat_view.append("<i style='color:#6b7280;'>[Tự động ngủ] Hết 20s im lặng, quay về chờ 'Giúp tôi' / 'Sô-ta'.</i>")

    def _refresh_dependency_status(self) -> None:
        tts_engine = str(self.tts_combo.currentData() or "edge")
        asr_ok, asr_msg = self.asr.check_dependencies()
        tts_ok, tts_msg = self.speaker.check_dependencies(tts_engine)
        self.dep_label.setText(f"• STT: {asr_msg}\n• TTS: {tts_msg}")
        self.btn_mic.setEnabled(asr_ok)
        self.chk_handsfree.setEnabled(asr_ok)
        if not tts_ok:
            self.chk_tts.setChecked(False)

    def _on_handsfree_toggled(self, enabled: bool) -> None:
        if enabled:
            if self._always_on_worker and self._always_on_worker.isRunning():
                return
            self._always_on_worker = AlwaysOnListenerWorker(self.asr, self._mic_pause_event, self)
            self._always_on_worker.heard_text.connect(self._on_handsfree_heard)
            self._always_on_worker.status_note.connect(
                lambda msg: self.chat_view.append(f"<span style='color:#dc2626;'>{msg}</span>")
            )
            self._always_on_worker.start()
            self.btn_mic.setEnabled(False)
            self.chat_view.append(
                "<b style='color:#b45309;'>[Hands-free BẬT]</b> Đang chờ bạn nói 'Giúp tôi' hoặc 'Sô-ta ơi'..."
            )
        else:
            if self._always_on_worker:
                self._always_on_worker.stop()
                self._always_on_worker.wait(1500)
                self._always_on_worker = None
            asr_ok, _ = self.asr.check_dependencies()
            self.btn_mic.setEnabled(asr_ok)
            self.chat_view.append("<i style='color:#6b7280;'>[Hands-free TẮT]</i>")

    def _on_handsfree_heard(self, text: str) -> None:
        lowered = text.lower().strip()
        if not self._awake:
            matched_kw = next((w for w in WAKE_VARIANTS if w in lowered), None)
            if not matched_kw:
                self.chat_view.append(f"<i style='color:#9ca3af;'>[Đang chờ - bỏ qua]: {text}</i>")
                return
            self._awake = True
            self._last_awake_activity = time.monotonic()
            remainder = lowered.replace(matched_kw, "").strip(" ,.!?ơiạvới")
            if len(remainder) < 4:
                greeting = "Dạ em nghe ạ, anh chị cần giúp gì ạ?"
                self.chat_view.append(f"<b>[Wake-up '{matched_kw}']</b> -> <b>Souta:</b> {greeting}")
                self._speak_if_enabled(greeting)
                return

        self._last_awake_activity = time.monotonic()
        if any(s in lowered for s in SLEEP_VARIANTS):
            self._pending_sleep_after_reply = True
        self._dispatch_to_llm(text)

    def _on_wake_clicked(self) -> None:
        self._awake = True
        greeting = "Xin chào! Tôi là Souta Robot. Tôi có thể giúp gì cho bạn?"
        self.chat_view.append(f"<b>[Wake-up]</b> Đã tỉnh dậy -> <b>Souta:</b> {greeting}")
        self._speak_if_enabled(greeting)

    def _on_mic_clicked(self) -> None:
        if self._mic_worker and self._mic_worker.isRunning():
            return
        self.btn_mic.setEnabled(False)
        self.btn_mic.setText("🎙 Đang nghe...")
        self._mic_worker = MicRecordWorker(self.asr)
        self._mic_worker.transcribed.connect(self._on_mic_transcribed)
        self._mic_worker.start()

    def _on_mic_transcribed(self, text: str, err: str) -> None:
        self.btn_mic.setEnabled(True)
        self.btn_mic.setText("🎤 Nói qua Mic (TinyASR)")
        if err:
            self.chat_view.append(f"<span style='color:#dc2626;'>{err}</span>")
            return
        if not text:
            return
        lowered = text.lower()
        if not self._awake and any(w in lowered for w in WAKE_VARIANTS):
            self._awake = True
            self.chat_view.append(f"<b>[WakeWord phát hiện]:</b> {text}")
        self._dispatch_to_llm(text)

    def _on_send_sample(self) -> None:
        self.text_input.setText("Đi đến điểm 1 và đứng yên tại đó")
        self._on_send_text()

    def _on_send_text(self) -> None:
        text = self.text_input.text().strip()
        if not text:
            return
        self.text_input.clear()
        self._dispatch_to_llm(text)

    def _dispatch_to_llm(self, text: str) -> None:
        key = self.key_input.text().strip()
        if not key:
            self.chat_view.append("<span style='color:#dc2626;'>Vui lòng nhập API Key trước!</span>")
            return

        self.llm_client.update_settings(
            api_key=key,
            model=self.model_combo.currentText(),
            locations=self.locations,
        )
        self.chat_view.append(f"<b>Khách:</b> {text}")
        self.btn_send.setEnabled(False)

        self._mic_pause_event.set()
        self._chat_worker = ChatTurnWorker(self.llm_client, text, self.robot.get_summary())
        self._chat_worker.done.connect(self._on_llm_done)
        self._chat_worker.start()

    def _on_llm_done(self, res: IntentResponse) -> None:
        self.btn_send.setEnabled(True)
        if res.error:
            self._mic_pause_event.clear()
            self.chat_view.append(f"<span style='color:#dc2626;'>Lỗi LLM: {res.error}</span>")
            return

        self.chat_view.append(f"<b>Souta:</b> {res.speech_text}")
        cmd_desc = f"{res.command_type}" + (f" -> {res.target}" if res.target else "")
        self.lbl_last_cmd.setText(f"Lệnh LLM tách được: {cmd_desc}")
        self.chat_view.append(f"<i style='color:#6b7280;'>[Intent] {cmd_desc}</i><hr>")

        if res.command_type == "GO_TO" and res.target:
            self.robot.go_to_and_stand(res.target)
        elif res.command_type == "STOP":
            self.robot.stop_robot()
        elif res.command_type == "START_PATROL":
            self.robot.start_patrol()
        elif res.command_type == "SERVE_WATER":
            self.robot.serve_water()

        self._speak_if_enabled(res.speech_text)
        if self._pending_sleep_after_reply:
            self._pending_sleep_after_reply = False
            self._awake = False

    def _speak_if_enabled(self, text: str) -> None:
        if not self.chk_tts.isChecked() or not text:
            self._mic_pause_event.clear()
            return
        self._mic_pause_event.set()
        self.speaker.stop()
        tts_engine = str(self.tts_combo.currentData() or "vieneu")
        api_key = self.key_input.text().strip()
        vieneu_key = os.getenv("VIENEU_API_KEY", "")
        idx = self.voice_combo.currentIndex()
        voice_id = str(self.voice_combo.itemData(idx) or "") if idx >= 0 else ""
        self._tts_worker = TtsWorker(
            self.speaker,
            text,
            engine=tts_engine,
            api_key=api_key,
            vieneu_key=vieneu_key,
            voice_id=voice_id,
        )
        self._tts_worker.finished_msg.connect(
            lambda msg: self.chat_view.append(f"<span style='color:#d97706;'>{msg}</span>")
        )
        self._tts_worker.finished.connect(self._on_tts_finished)
        self._tts_worker.start()

    def _on_tts_finished(self) -> None:
        self._last_awake_activity = time.monotonic()
        self._mic_pause_event.clear()

    def _on_robot_state_changed(self, badge: str, detail: str) -> None:
        color_map = {
            "MOVING_TO": "#d97706",
            "STOPPED": "#16a34a",
            "PATROLLING": "#2563eb",
            "SERVING": "#7c3aed",
            "E_STOP": "#dc2626",
        }
        color = color_map.get(badge, "#1d4ed8")
        self.lbl_robot_state.setStyleSheet(f"font-weight: bold; font-size: 14px; color: {color};")
        self.lbl_robot_state.setText(f"Trạng thái [{badge}]: {detail}")

    def _on_estop(self) -> None:
        self.speaker.stop()
        self.robot.emergency_stop()

    def _on_clear_chat(self) -> None:
        self.llm_client.clear_history()
        self.chat_view.clear()

    def closeEvent(self, event) -> None:
        self.speaker.stop()
        if self._always_on_worker:
            self._always_on_worker.stop()
            self._always_on_worker.wait(1500)
        if self._voice_fetch_worker and self._voice_fetch_worker.isRunning():
            self._voice_fetch_worker.wait(1500)
        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    win = TestChatbotWindow()
    win.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
