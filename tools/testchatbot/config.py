"""Cấu hình cho giao diện thử nghiệm TestChatbot."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, List

import yaml

TESTCHATBOT_DIR = Path(__file__).resolve().parent
WS_ROOT = TESTCHATBOT_DIR.parents[1]
LOCATIONS_YAML = WS_ROOT / "config" / "locations.yaml"
RAG_DOCS_DIR = WS_ROOT / "src" / "robot_ui" / "robot_ui" / "kiosk" / "rag_docs"
ENV_FILE = TESTCHATBOT_DIR / ".env"

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
AVAILABLE_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-flash-latest",
    "gemini-3-flash-preview",
]

WAKE_VARIANTS = [
    "giúp tôi",
    "giúp với",
    "giúp mình",
    "hỗ trợ",
    "sô ta",
    "souta",
    "sô-ta",
    "xô ta",
    "sota",
    "hey souta",
]

SLEEP_VARIANTS = [
    "tạm biệt",
    "cảm ơn",
    "thôi nhé",
    "ngừng nghe",
]

FALLBACK_LOCATIONS: Dict[str, Dict[str, float]] = {
    "diem1": {"x": -10.988, "y": 10.727, "yaw": -0.066},
    "diem3": {"x": -8.63, "y": 10.57, "yaw": -1.773},
    "diem4": {"x": -9.084, "y": 8.35, "yaw": 2.246},
    "khoihanh": {"x": 0.0, "y": 0.0, "yaw": 0.0},
    "tram_cho": {"x": -1.0, "y": 0.0, "yaw": 0.0},
}


def load_env_file() -> None:
    """Nạp biến môi trường từ tools/testchatbot/.env nếu tồn tại."""
    if not ENV_FILE.is_file():
        return
    try:
        for raw_line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val
    except OSError:
        pass


def load_locations() -> List[str]:
    """Đọc danh sách tên điểm hợp lệ từ config/locations.yaml."""
    if LOCATIONS_YAML.is_file():
        try:
            data = yaml.safe_load(LOCATIONS_YAML.read_text(encoding="utf-8")) or {}
            if isinstance(data, dict) and data:
                return [str(k) for k in data.keys()]
        except (OSError, yaml.YAMLError):
            pass
    return list(FALLBACK_LOCATIONS.keys())
