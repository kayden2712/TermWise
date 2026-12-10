# Termwise – Chuyển bài giảng và bản ghi âm tiếng Việt thành văn bản & phụ đề

Hệ thống chuyển đổi theo lô (batch) bài giảng/bản ghi âm tiếng Việt sang bản đọc (`.txt`, `.docx`), phụ đề đồng bộ thời gian (`.srt`, `.vtt`) và tài liệu ôn tập, đồng thời bảo toàn thuật ngữ chuyên ngành ở ngôn ngữ gốc (`keep_english=true`).

## Cấu trúc dự án

- `Backend/`: Pipeline xử lý Python (cấu hình, schema, tiền xử lý, ASR, thuật ngữ, Wikipedia, LLM, phụ đề, xuất tệp, FastAPI, thực nghiệm `C0`–`C4` và `tests/`).
- `Frontend/`: Giao diện web Vite + React + TypeScript (triển khai ở Task 15b–16).
- `Backend/plan/`: Tài liệu quy tắc (`rule.md`) và đặc tả triển khai theo task (`spec.md`).

## Cài đặt nhanh (Backend)

Yêu cầu: Python 3.10+ và FFmpeg (`ffmpeg`, `ffprobe`) đã cài sẵn trong `PATH`.

```bash
cd Backend
python -m venv .venv
source .venv/bin/activate  # Linux/macOS (Windows: .venv\Scripts\activate)
pip install -r requirements.txt
```

Sao chép `.env.example` thành `.env` ở thư mục gốc và điền khóa API khi sử dụng các bước có gọi LLM (tuyệt đối không đưa `.env` lên Git).

## Chạy kiểm thử

```bash
cd Backend
.venv/bin/pytest -v
```
# TermWise
