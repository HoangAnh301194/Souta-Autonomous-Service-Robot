"""Phát giọng nói tiếng Việt qua VieNeu TTS, Edge-TTS hoặc Gemini 3.8 Flash Lite TTS."""
from __future__ import annotations

import asyncio
import base64
import os
import shutil
import subprocess
import tempfile
import threading
import wave
from typing import Dict, List, Optional, Tuple

import numpy as np
import requests


def fetch_vieneu_female_voices(timeout: float = 10.0) -> List[Tuple[str, str]]:
    """Tải danh sách giọng NỮ từ VieNeu API v4, trả về list (voice_id, display_label)."""
    resp = requests.get("https://api.vieneu.io/api/v1/voices?engine=v4", timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    items = data if isinstance(data, list) else data.get("voices", data.get("data", []))
    female_voices: List[Tuple[str, str]] = []
    for item in items:
        if str(item.get("gender", "")).lower() != "female":
            continue
        vid = str(item.get("id", "")).strip()
        if not vid:
            continue
        name = str(item.get("name", vid)).strip()
        desc = str(item.get("description", "")).strip()
        label = f"{name} ({desc})" if desc else name
        female_voices.append((vid, label))
    # Đưa giọng mặc định 'ai-cuc' lên đầu danh sách nhưng vẫn giữ toàn bộ các giọng khác
    female_voices.sort(key=lambda pair: (0 if pair[0] == "ai-cuc" else 1))
    return female_voices


PRESET_FEMALE_VOICES: Dict[str, List[Tuple[str, str]]] = {
    "vieneu": [("ai-cuc", "Ái Cúc (Nữ, kể chuyện, tâm sự, podcast)")],
    "edge": [("vi-VN-HoaiMyNeural", "Hoài My (Edge-TTS Nữ Tiếng Việt)")],
    "gemini": [
        ("Aoede", "Aoede (Gemini Nữ)"),
        ("Kore", "Kore (Gemini Nữ)"),
        ("Leda", "Leda (Gemini Nữ)"),
        ("Zephyr", "Zephyr (Gemini Nữ)"),
    ],
}


class TtsSpeaker:
    """Chuyển câu trả lời text thành giọng nói và phát qua loa (chống tiếng xẹt cuối câu)."""

    def __init__(
        self,
        edge_voice: str = "vi-VN-HoaiMyNeural",
        gemini_model: str = "gemini-3.8-flash-lite-tts",
        gemini_voice: str = "Aoede",
        vieneu_voice: str = "ai-cuc",
    ) -> None:
        self.edge_voice = edge_voice
        self.gemini_model = gemini_model
        self.gemini_voice = gemini_voice
        self.vieneu_voice = vieneu_voice
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()

    @staticmethod
    def check_dependencies(engine: str = "edge") -> Tuple[bool, str]:
        if engine == "vieneu":
            player = shutil.which("mpv") or shutil.which("ffplay")
            if not player:
                return False, "Cần mpv hoặc ffmpeg (ffplay) để phát âm thanh MP3 từ VieNeu"
            return True, f"Sẵn sàng (VieNeu TTS v4 + {os.path.basename(player)})"

        if engine == "gemini":
            player = shutil.which("ffplay") or shutil.which("mpv") or shutil.which("aplay")
            if not player:
                return False, "Cần ffplay, mpv hoặc aplay để phát âm thanh Gemini TTS"
            return True, f"Sẵn sàng (Gemini TTS + {os.path.basename(player)})"

        try:
            __import__("edge_tts")
        except ImportError:
            return False, "Chưa cài edge-tts (chạy: pip install edge-tts)"
        player = shutil.which("mpv") or shutil.which("ffplay")
        if not player:
            return False, "Cần cài mpv hoặc ffmpeg (ffplay) để phát âm thanh MP3"
        return True, f"Sẵn sàng (edge-tts + {os.path.basename(player)})"

    def stop(self) -> None:
        with self._lock:
            if self._proc and self._proc.poll() is None:
                try:
                    self._proc.terminate()
                except OSError:
                    pass
                self._proc = None

    def speak_blocking(
        self,
        text: str,
        engine: str = "edge",
        api_key: str = "",
        vieneu_key: str = "",
        voice_id: str = "",
    ) -> Optional[str]:
        """Tổng hợp giọng nói và phát ra loa (chạy trong worker thread)."""
        if not text.strip():
            return None

        ok, msg = self.check_dependencies(engine)
        if not ok:
            return msg

        if engine == "vieneu":
            return self._speak_vieneu(text, vieneu_key, voice_id=voice_id)
        if engine == "gemini":
            return self._speak_gemini(text, api_key, voice_id=voice_id)
        return self._speak_edge(text, voice_id=voice_id)

    def _play_file(self, audio_path: str, is_wav: bool = False) -> None:
        if is_wav and shutil.which("aplay") and not shutil.which("ffplay"):
            cmd = ["aplay", "-q", audio_path]
        elif shutil.which("mpv"):
            cmd = ["mpv", "--no-video", "--really-quiet", audio_path]
        else:
            # Pad 150ms im lặng cuối câu khi dùng ffplay để tránh tiếng xẹt đóng stream
            cmd = [
                "ffplay",
                "-nodisp",
                "-autoexit",
                "-loglevel",
                "quiet",
                "-af",
                "apad=pad_dur=0.15",
                audio_path,
            ]

        with self._lock:
            self._proc = subprocess.Popen(cmd)
            proc = self._proc
        proc.wait()

    @staticmethod
    def _smooth_pcm_tail(pcm_bytes: bytes, sample_rate: int = 24000) -> bytes:
        """Làm mượt đuôi sóng 40ms và đệm 150ms im lặng để loại bỏ tiếng click/xẹt cuối WAV."""
        even_len = len(pcm_bytes) - (len(pcm_bytes) % 2)
        if even_len <= 0:
            return pcm_bytes
        samples = np.frombuffer(pcm_bytes[:even_len], dtype=np.int16).astype(np.float32)

        fade_samples = min(len(samples), int(sample_rate * 0.04))
        if fade_samples > 0:
            fade_curve = np.linspace(1.0, 0.0, fade_samples, dtype=np.float32)
            samples[-fade_samples:] *= fade_curve

        pad_samples = int(sample_rate * 0.15)
        padded = np.concatenate([samples, np.zeros(pad_samples, dtype=np.float32)])
        return np.clip(padded, -32768, 32767).astype(np.int16).tobytes()

    def _speak_vieneu(self, text: str, vieneu_key: str, voice_id: str = "") -> Optional[str]:
        key = (vieneu_key or os.getenv("VIENEU_API_KEY", "")).strip()
        voice = (voice_id or os.getenv("VIENEU_VOICE", self.vieneu_voice)).strip() or self.vieneu_voice
        if not key:
            return "Thiếu VIENEU_API_KEY trong .env."

        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
            mp3_path = tmp.name

        try:
            resp = requests.post(
                "https://api.vieneu.io/api/v1/audio/speech",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={"input": text, "voice": voice},
                timeout=20,
            )
            if resp.status_code != 200:
                return f"Lỗi VieNeu TTS HTTP {resp.status_code}: {resp.text[:200]}"
            with open(mp3_path, "wb") as f:
                f.write(resp.content)
            self._play_file(mp3_path, is_wav=False)
            return None
        except Exception as exc:
            return f"Lỗi phát VieNeu TTS: {exc}"
        finally:
            if os.path.exists(mp3_path):
                try:
                    os.remove(mp3_path)
                except OSError:
                    pass

    def _speak_edge(self, text: str, voice_id: str = "") -> Optional[str]:
        import edge_tts  # type: ignore

        voice = voice_id.strip() or self.edge_voice
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
            mp3_path = tmp.name

        try:
            async def _gen() -> None:
                communicate = edge_tts.Communicate(text, voice)
                await communicate.save(mp3_path)

            asyncio.run(_gen())
            self._play_file(mp3_path, is_wav=False)
            return None
        except Exception as exc:
            return f"Lỗi phát Edge-TTS: {exc}"
        finally:
            if os.path.exists(mp3_path):
                try:
                    os.remove(mp3_path)
                except OSError:
                    pass

    def _speak_gemini(self, text: str, api_key: str, voice_id: str = "") -> Optional[str]:
        if not api_key.strip():
            return "Thiếu API Key cho Gemini TTS."

        voice = voice_id.strip() or self.gemini_voice
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.gemini_model}:generateContent?key={api_key.strip()}"
        )
        payload = {
            "contents": [{"parts": [{"text": text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": voice}
                    }
                },
            },
        }

        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            wav_path = tmp.name

        try:
            resp = requests.post(url, json=payload, timeout=20)
            if resp.status_code != 200:
                return f"Lỗi Gemini TTS HTTP {resp.status_code}: {resp.text[:200]}"
            data = resp.json()
            part = data["candidates"][0]["content"]["parts"][0]["inlineData"]
            raw_pcm = base64.b64decode(part["data"])
            smooth_pcm = self._smooth_pcm_tail(raw_pcm, sample_rate=24000)

            with wave.open(wav_path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(24000)
                wf.writeframes(smooth_pcm)

            self._play_file(wav_path, is_wav=True)
            return None
        except Exception as exc:
            return f"Lỗi phát Gemini TTS: {exc}"
        finally:
            if os.path.exists(wav_path):
                try:
                    os.remove(wav_path)
                except OSError:
                    pass
