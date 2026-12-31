# Souta TestChatbot (Môi trường thử nghiệm tách biệt)

Giao diện độc lập (không phụ thuộc ROS 2) dùng để test pipeline:
`TinyASR (STT Offline)` -> `Gemini (Chat + Tách Intent)` -> `Edge-TTS` -> `Giả lập Robot`.

## 1. Chạy ngay chế độ Text + Giả lập Robot
```bash
python3 tools/testchatbot/app.py
```
Dán API Key vào ô `API Key:` (hoặc tạo file `tools/testchatbot/.env` với nội dung `LLM_API_KEY=...`) rồi bấm **Thử: 'Điểm 1 và đứng yên'**.

## 2. Nếu muốn test thêm Mic (TinyASR) & Loa (Edge-TTS)
```bash
pip install -r tools/testchatbot/requirements.txt
```
*(Cần có `ffplay` hoặc `mpv` để phát file âm thanh MP3 từ Edge-TTS).*
