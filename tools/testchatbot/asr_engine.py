"""Nhận diện giọng nói offline bằng thư viện native libtinyasr.so (Rust C-API) + sounddevice."""
from __future__ import annotations

import ctypes
import io
import json
import os
import threading
import wave
from pathlib import Path
from typing import Optional, Tuple

import numpy as np

TESTCHATBOT_DIR = Path(__file__).resolve().parent
DEFAULT_LIB_PATH = TESTCHATBOT_DIR / "native" / "libtinyasr.so"
DEFAULT_ASR_MODEL = TESTCHATBOT_DIR / "models" / "vi.tzf"
DEFAULT_VAD_MODEL = TESTCHATBOT_DIR / "models" / "silero_vad.onnx"


class _TinyAsrNative:
    """Binding ctypes gọn nhẹ tới C-API của libtinyasr.so."""

    def __init__(self, lib_path: Path, asr_path: Path, vad_path: Path, threads: int = 2) -> None:
        self.lib = ctypes.CDLL(str(lib_path))
        self._bind_signatures()

        err_buf = ctypes.create_string_buffer(512)
        self._models = self.lib.tinyasr_load_file(
            str(asr_path).encode("utf-8"),
            str(vad_path).encode("utf-8"),
            err_buf,
            len(err_buf),
        )
        if not self._models:
            raise RuntimeError(f"Không nạp được model TinyASR: {err_buf.value.decode('utf-8', errors='replace')}")

        self.lib.tinyasr_set_threads(self._models, threads)

    def _bind_signatures(self) -> None:
        c_void_p = ctypes.c_void_p
        c_char_p = ctypes.c_char_p
        c_size_t = ctypes.c_size_t
        c_uint32 = ctypes.c_uint32
        c_float_p = ctypes.POINTER(ctypes.c_float)

        self.lib.tinyasr_version.restype = c_uint32

        self.lib.tinyasr_load_file.argtypes = [c_char_p, c_char_p, c_char_p, c_size_t]
        self.lib.tinyasr_load_file.restype = c_void_p

        self.lib.tinyasr_set_threads.argtypes = [c_void_p, c_uint32]
        self.lib.tinyasr_set_threads.restype = None

        self.lib.tinyasr_free.argtypes = [c_void_p]
        self.lib.tinyasr_free.restype = None

        self.lib.tinyasr_file_new.argtypes = [c_void_p, c_char_p, c_uint32, c_char_p, c_size_t]
        self.lib.tinyasr_file_new.restype = c_void_p

        self.lib.tinyasr_file_set_context.argtypes = [c_void_p, c_char_p, c_char_p, c_char_p, ctypes.c_float]
        self.lib.tinyasr_file_set_context.restype = None

        self.lib.tinyasr_file_push.argtypes = [c_void_p, c_float_p, c_size_t]
        self.lib.tinyasr_file_push.restype = None

        self.lib.tinyasr_file_finish.argtypes = [c_void_p]
        self.lib.tinyasr_file_finish.restype = None

        self.lib.tinyasr_file_next.argtypes = [c_void_p]
        self.lib.tinyasr_file_next.restype = c_char_p

        self.lib.tinyasr_file_free.argtypes = [c_void_p]
        self.lib.tinyasr_file_free.restype = None

    def transcribe_pcm_f32(self, pcm_f32: np.ndarray, lang: str = "vi") -> str:
        """Nhận diện mảng PCM float32 mono 16kHz trong [-1, 1] và trả về text."""
        err_buf = ctypes.create_string_buffer(512)
        f_handle = self.lib.tinyasr_file_new(
            self._models,
            lang.encode("utf-8"),
            0,  # default beam=4
            err_buf,
            len(err_buf),
        )
        if not f_handle:
            raise RuntimeError(f"tinyasr_file_new lỗi: {err_buf.value.decode('utf-8', errors='replace')}")

        try:
            self.lib.tinyasr_file_set_context(
                f_handle,
                b"Souta Robot",
                b"diem1, diem3, diem4, khoihanh, tram_cho",
                None,
                1.5,
            )
            pcm_c = np.ascontiguousarray(pcm_f32, dtype=np.float32)
            chunk_samples = 16000  # push từng đoạn 1s
            words = []

            for start in range(0, len(pcm_c), chunk_samples):
                sub = pcm_c[start:start + chunk_samples]
                ptr = sub.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
                self.lib.tinyasr_file_push(f_handle, ptr, len(sub))
                self._drain_words(f_handle, words)

            self.lib.tinyasr_file_finish(f_handle)
            self._drain_words(f_handle, words)
            return " ".join(words).strip()
        finally:
            self.lib.tinyasr_file_free(f_handle)

    def _drain_words(self, f_handle: int, words_out: list[str]) -> None:
        while True:
            raw_ptr = self.lib.tinyasr_file_next(f_handle)
            if not raw_ptr:
                break
            raw_json = raw_ptr.decode("utf-8", errors="replace")
            try:
                items = json.loads(raw_json)
                for item in items:
                    txt = str(item.get("text", "")).strip()
                    if txt:
                        words_out.append(txt)
            except ValueError:
                pass

    def close(self) -> None:
        if getattr(self, "_models", None):
            self.lib.tinyasr_free(self._models)
            self._models = None


class AsrEngine:
    """Wrapper kết hợp sounddevice (thu âm tự ngắt) và libtinyasr.so (offline tiếng Việt)."""

    def __init__(self, sample_rate: int = 16000) -> None:
        self.sample_rate = sample_rate
        self._native: Optional[_TinyAsrNative] = None

    @staticmethod
    def check_dependencies() -> Tuple[bool, str]:
        """Kiểm tra thư viện thu âm và file native/model TinyASR."""
        import shutil

        missing = []
        if not DEFAULT_LIB_PATH.is_file():
            missing.append(f"libtinyasr.so ({DEFAULT_LIB_PATH.name})")
        if not DEFAULT_ASR_MODEL.is_file():
            missing.append("models/vi.tzf")
        if not DEFAULT_VAD_MODEL.is_file():
            missing.append("models/silero_vad.onnx")

        has_rec = False
        rec_backend = ""
        try:
            __import__("sounddevice")
            has_rec = True
            rec_backend = "sounddevice"
        except (ImportError, OSError):
            if shutil.which("arecord"):
                has_rec = True
                rec_backend = "arecord"
        if not has_rec:
            missing.append("sounddevice/arecord")

        if missing:
            return False, f"Thiếu thành phần: {', '.join(missing)}"
        return True, f"Sẵn sàng (libtinyasr.so + vi.tzf + {rec_backend})"

    def _ensure_model(self) -> None:
        if self._native is None:
            self._native = _TinyAsrNative(
                DEFAULT_LIB_PATH,
                DEFAULT_ASR_MODEL,
                DEFAULT_VAD_MODEL,
                threads=2,
            )

    def record_until_silence(
        self,
        max_seconds: float = 8.0,
        silence_seconds: float = 1.3,
        rms_threshold: float = 0.015,
        should_stop: Optional[threading.Event] = None,
    ) -> Optional[bytes]:
        """Thu âm từ micro tới khi người nói dừng, trả về dữ liệu WAV bytes."""
        try:
            import sounddevice as sd  # type: ignore
            use_sd = True
        except (ImportError, OSError):
            use_sd = False

        if not use_sd:
            return self._record_via_arecord(max_seconds, silence_seconds, rms_threshold, should_stop)

        block_sec = 0.1
        block_size = int(self.sample_rate * block_sec)
        max_blocks = int(max_seconds / block_sec)
        silence_blocks_limit = int(silence_seconds / block_sec)

        frames = []
        speech_started = False
        silent_blocks = 0

        with sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            blocksize=block_size,
        ) as stream:
            for _ in range(max_blocks):
                if should_stop is not None and should_stop.is_set():
                    return None
                chunk, _ = stream.read(block_size)
                mono = chunk[:, 0].copy()
                frames.append(mono)
                rms = float(np.sqrt(np.mean(mono ** 2)))
                if rms >= rms_threshold:
                    speech_started = True
                    silent_blocks = 0
                elif speech_started:
                    silent_blocks += 1
                    if silent_blocks >= silence_blocks_limit:
                        break

        if not speech_started or not frames:
            return None

        audio = np.concatenate(frames)
        pcm16 = np.clip(audio * 32767.0, -32768, 32767).astype(np.int16)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(pcm16.tobytes())
        return buf.getvalue()

    def _record_via_arecord(
        self,
        max_seconds: float,
        silence_seconds: float,
        rms_threshold: float,
        should_stop: Optional[threading.Event] = None,
    ) -> Optional[bytes]:
        """Thu âm dự phòng qua ALSA arecord (không cần libportaudio2)."""
        import subprocess

        block_bytes = int(self.sample_rate * 0.1) * 2  # 16-bit mono
        max_blocks = int(max_seconds / 0.1)
        silence_blocks_limit = int(silence_seconds / 0.1)

        proc = subprocess.Popen(
            ["arecord", "-q", "-f", "S16_LE", "-r", str(self.sample_rate), "-c", "1", "-t", "raw"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        chunks = []
        speech_started = False
        silent_blocks = 0
        try:
            assert proc.stdout is not None
            for _ in range(max_blocks):
                if should_stop is not None and should_stop.is_set():
                    return None
                raw = proc.stdout.read(block_bytes)
                if not raw:
                    break
                chunks.append(raw)
                pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                rms = float(np.sqrt(np.mean(pcm ** 2)))
                if rms >= rms_threshold:
                    speech_started = True
                    silent_blocks = 0
                elif speech_started:
                    silent_blocks += 1
                    if silent_blocks >= silence_blocks_limit:
                        break
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                proc.kill()

        if not speech_started or not chunks:
            return None

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(b"".join(chunks))
        return buf.getvalue()

    def transcribe_wav_bytes(self, wav_bytes: bytes) -> str:
        """Chuyển WAV bytes (16kHz mono) thành text tiếng Việt bằng TinyASR native."""
        self._ensure_model()
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            n_channels = wf.getnchannels()
            raw_frames = wf.readframes(wf.getnframes())

        pcm_i16 = np.frombuffer(raw_frames, dtype=np.int16)
        if n_channels > 1:
            pcm_i16 = pcm_i16.reshape(-1, n_channels)[:, 0]
        pcm_f32 = pcm_i16.astype(np.float32) / 32768.0
        return self._native.transcribe_pcm_f32(pcm_f32, lang="vi")
