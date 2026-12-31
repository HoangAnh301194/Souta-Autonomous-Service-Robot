"""Tầng LLM + tách Intent/Command điều khiển robot."""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from dataclasses import dataclass
from typing import Dict, List, Optional

import requests

from .config import DEFAULT_BASE_URL, DEFAULT_MODEL, RAG_DOCS_DIR, WS_ROOT

CMD_PATTERN = re.compile(r"\[\[CMD:([^\]]+)\]\]")


def _load_knowledge_retriever():
    """Nạp KnowledgeRetriever từ robot_ui mà không phụ thuộc ROS 2 environment."""
    knowledge_py = WS_ROOT / "src" / "robot_ui" / "robot_ui" / "kiosk" / "knowledge.py"
    if not knowledge_py.is_file() or not RAG_DOCS_DIR.is_dir():
        return None
    spec = importlib.util.spec_from_file_location("kiosk_knowledge_standalone", knowledge_py)
    if spec is None or spec.loader is None:
        return None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod.KnowledgeRetriever(RAG_DOCS_DIR)


@dataclass
class IntentResponse:
    """Kết quả trả về sau khi gọi LLM và tách lệnh."""

    speech_text: str
    raw_text: str
    command_type: str  # NONE | GO_TO | STOP | START_PATROL | SERVE_WATER
    target: Optional[str] = None
    error: Optional[str] = None


class LlmIntentClient:
    """Giao tiếp Gemini OpenAI-compatible API và trích xuất lệnh điều khiển robot."""

    def __init__(
        self,
        api_key: str,
        locations: List[str],
        base_url: str = DEFAULT_BASE_URL,
        model: str = DEFAULT_MODEL,
    ) -> None:
        self.api_key = api_key.strip()
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.locations = locations
        self.history: List[Dict[str, str]] = []
        self.retriever = _load_knowledge_retriever()

    def update_settings(self, api_key: str, model: str, locations: List[str]) -> None:
        self.api_key = api_key.strip()
        self.model = model
        self.locations = locations

    def clear_history(self) -> None:
        self.history.clear()

    def _build_system_prompt(self, robot_state_summary: str, rag_context: str = "") -> str:
        loc_desc = ", ".join(self.locations)
        prompt = (
            "Bạn là Souta, robot lễ tân và phục vụ tự hành thông minh tại PTIT-FEE1.\n"
            f"Trạng thái hiện tại của robot: {robot_state_summary}\n"
            f"Danh sách tên điểm hợp lệ: [{loc_desc}].\n\n"
            "QUY TẮC TRẢ LỜI:\n"
            "1. Trả lời bằng văn nói tiếng Việt tự nhiên, lịch sự, ngắn gọn (1-3 câu), KHÔNG dùng markdown (** **), "
            "KHÔNG trích dẫn tên file nguồn hay đặt chú thích trong ngoặc đơn.\n"
            "2. Khi hỏi về khoa phòng, giảng viên, phòng lab, chương trình đào tạo hoặc thông số robot: "
            "chỉ dựa vào NGỮ CẢNH TÀI LIỆU bên dưới; nếu tài liệu không có thì nói không rõ.\n"
            "3. Nếu người dùng ra lệnh đi tới 1 điểm (ví dụ 'đi đến điểm 1', 'ra bàn 1 đứng yên'), "
            "hãy xác nhận bằng lời và gắn ĐÚNG 1 tag ở cuối câu:\n"
            "   [[CMD:GO_TO:<tên_điểm_chính_xác>]]\n"
            "   (Lưu ý: map các cách nói như 'điểm một', 'bàn 1', 'số 1' về đúng tên trong danh sách hợp lệ như 'diem1').\n"
            "4. Nếu người dùng ra lệnh dừng lại / đứng yên: gắn [[CMD:STOP]].\n"
            "5. Nếu người dùng ra lệnh bắt đầu / tiếp tục tuần tra: gắn [[CMD:START_PATROL]].\n"
            "6. Nếu người dùng xin nước / nhờ phục vụ nước: gắn [[CMD:SERVE_WATER]].\n"
            "7. Nếu chỉ trò chuyện, hỏi thăm bình thường: KHÔNG gắn tag [[CMD:...]]."
        )
        if rag_context:
            prompt += f"\n\n--- NGỮ CẢNH TÀI LIỆU (RAG) ---\n{rag_context}"
        return prompt

    def ask(self, user_text: str, robot_state_summary: str) -> IntentResponse:
        """Gửi câu nói người dùng tới Gemini kèm ngữ cảnh RAG và phân tích lệnh điều khiển."""
        if not self.api_key:
            return IntentResponse(
                speech_text="",
                raw_text="",
                command_type="NONE",
                error="Chưa nhập API Key.",
            )

        rag_context = self.retriever.context(user_text, top_k=4, max_chars=3000) if self.retriever else ""
        messages = [{"role": "system", "content": self._build_system_prompt(robot_state_summary, rag_context)}]
        messages.extend(self.history[-8:])
        messages.append({"role": "user", "content": user_text})

        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.3,
            "max_tokens": 300,
        }

        try:
            resp = requests.post(url, headers=headers, data=json.dumps(payload), timeout=25)
        except requests.RequestException as exc:
            return IntentResponse(
                speech_text="",
                raw_text="",
                command_type="NONE",
                error=f"Lỗi kết nối API: {exc}",
            )

        if resp.status_code != 200:
            return IntentResponse(
                speech_text="",
                raw_text="",
                command_type="NONE",
                error=f"HTTP {resp.status_code}: {resp.text[:250]}",
            )

        try:
            data = resp.json()
            raw_reply = data["choices"][0]["message"]["content"].strip()
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            return IntentResponse(
                speech_text="",
                raw_text="",
                command_type="NONE",
                error=f"Phản hồi JSON không hợp lệ: {exc}",
            )

        cmd_type, target = self._parse_command(raw_reply)
        speech_text = CMD_PATTERN.sub("", raw_reply).strip()

        self.history.append({"role": "user", "content": user_text})
        self.history.append({"role": "assistant", "content": speech_text})

        return IntentResponse(
            speech_text=speech_text,
            raw_text=raw_reply,
            command_type=cmd_type,
            target=target,
        )

    def _parse_command(self, raw_reply: str) -> tuple[str, Optional[str]]:
        match = CMD_PATTERN.search(raw_reply)
        if not match:
            return "NONE", None

        cmd_body = match.group(1).strip()
        parts = [p.strip() for p in cmd_body.split(":", 1)]
        action = parts[0].upper()

        if action == "GO_TO" and len(parts) == 2:
            target = parts[1]
            if target in self.locations:
                return "GO_TO", target
            return "NONE", None
        if action in {"STOP", "START_PATROL", "SERVE_WATER"}:
            return action, None
        return "NONE", None
