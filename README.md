# Termwise – Chuyển bài giảng & bản ghi âm tiếng Việt thành văn bản & phụ đề

**Termwise** là hệ thống chuyển đổi bài giảng và bản ghi âm tiếng Việt (`.mp3`, `.wav`, `.m4a`, `.mp4`) sang văn bản biên tập (`.txt`, `.docx`) và phụ đề đồng bộ thời gian (`.srt`, `.vtt`), đồng thời bảo toàn thuật ngữ chuyên ngành ở ngôn ngữ gốc thông qua kết hợp ASR bias, khớp luật từ điển, ứng viên thuật ngữ (Wikipedia / tài liệu / bản thô ASR) và hậu xử lý LLM.

## Tính năng chính

- **Tiền xử lý & ASR tiếng Việt**: Chuẩn hóa âm thanh bằng FFmpeg (`16 kHz` mono, loudness `-16 LUFS`) và nhận dạng giọng nói với `faster-whisper` kèm danh sách từ ưu tiên (`hotwords` / `initial_prompt`).
- **Quản lý & bảo toàn thuật ngữ chuyên ngành**:
  - Dùng gói thuật ngữ dựng sẵn theo lĩnh vực (`Backend/glossaries/cntt.json`).
  - Tải lên danh sách thuật ngữ riêng (`.csv` / `.txt`).
  - Trích xuất & duyệt ứng viên thuật ngữ từ Wikipedia, tài liệu tham khảo (`.txt`, `.docx`, `.pdf`) hoặc bản thô ASR.
- **Hậu xử lý & định dạng đầu ra**:
  - Sửa lỗi chính tả/thuật ngữ theo ngữ cảnh và tóm tắt bài giảng bằng LLM (API tương thích OpenAI / GroqCloud).
  - Xuất đồng thời 4 định dạng: `.txt`, `.docx`, `.srt`, `.vtt`.
- **Giao diện Web theo từng bước (Wizard)**: Tải tệp, chọn chủ đề & nguồn thuật ngữ, duyệt ứng viên, theo dõi tiến trình xử lý, chỉnh sửa trực tiếp kết quả và tải tệp về.
- **Đánh giá thực nghiệm (`C0`–`C5`)**: Hỗ trợ chạy benchmark so sánh các cấu hình với WER, độ chính xác thuật ngữ, độ lệch thời gian phụ đề và ROUGE.

## Cấu trúc dự án

```text
Termwise/
├── Backend/
│   ├── main.py              # Điểm khởi chạy FastAPI (cổng 8000) & phục vụ Frontend/dist
│   ├── routes.py            # Các API endpoint (/api/...)
│   ├── runner.py            # Pipeline xử lý đầu cuối & giao diện CLI
│   ├── config.yaml          # Cấu hình mặc định (ASR, glossary, LLM, phụ đề, wiki, transcript)
│   ├── configs/             # Cấu hình thực nghiệm c0.yaml .. c5.yaml
│   ├── glossaries/          # Từ điển chuyên ngành dựng sẵn (vd: cntt.json)
│   ├── eval/                # Bộ công cụ đánh giá & chạy thực nghiệm C0–C5
│   ├── tests/               # Kiểm thử đơn vị & tích hợp (pytest)
│   └── requirements.txt     # Danh sách thư viện Python
├── Frontend/
│   ├── src/                 # Mã nguồn React + TypeScript + Tailwind CSS (Vite)
│   ├── vite.config.ts       # Cấu hình Vite dev server (cổng 5173, proxy /api -> :8000)
│   └── package.json         # Thư viện & script npm
├── .env.example             # Mẫu biến môi trường
├── run.sh                   # Script khởi chạy đồng thời Backend và Frontend
└── README.md
```

## Yêu cầu hệ thống

- **Python** 3.10+
- **Node.js** & **npm**
- **FFmpeg** (`ffmpeg` và `ffprobe` có sẵn trong `PATH`)

## Cài đặt

### 1. Cấu hình biến môi trường

Sao chép `.env.example` thành `.env` ở thư mục gốc và điền thông tin khóa API (tuyệt đối không đưa `.env` lên Git):

```bash
cp .env.example .env
```

Các biến trong `.env`:

- `LLM_API_KEY`: Khóa API cho dịch vụ LLM tương thích OpenAI (GroqCloud, OpenAI, v.v.).
- `LLM_BASE_URL`: Endpoint API (ví dụ `https://api.groq.com/openai/v1` hoặc `https://api.openai.com/v1`).
- `WIKI_USER_AGENT`: Chuỗi `User-Agent` gửi kèm khi truy vấn MediaWiki API.

> **Lưu ý:** Backend đọc biến môi trường trực tiếp từ tiến trình hệ điều hành (`os.environ`). Khi dùng `./run.sh`, script sẽ tự động phân tích và nạp tệp `.env` (kể cả giá trị có khoảng trắng hoặc dấu ngoặc). Nếu chạy Backend thủ công, hãy `export` các biến (ví dụ `LLM_API_KEY`, `LLM_BASE_URL`) hoặc đặt giá trị trong dấu ngoặc kép nếu dùng `source .env`.

### 2. Cài đặt Backend

```bash
cd Backend
python3 -m venv .venv
source .venv/bin/activate  # Linux/macOS (Windows: .venv\Scripts\activate)
pip install -r requirements.txt
```

### 3. Cài đặt Frontend

```bash
cd Frontend
npm install
```

## Khởi chạy ứng dụng

### Cách 1: Chạy nhanh cả Backend & Frontend bằng `run.sh`

Cấp quyền thực thi (chỉ cần làm 1 lần nếu chưa có) và chạy từ thư mục gốc:

```bash
chmod +x run.sh
./run.sh
```

Mặc định ở chế độ `--dev`, script tự động nạp `.env` và **mở 2 cửa sổ terminal riêng** (1 cho Backend, 1 cho Frontend; tự dò `$TERMINAL`, kitty, alacritty, foot, gnome-terminal, konsole, ...). Đóng cửa sổ hoặc nhấn `Ctrl+C` trong từng cửa sổ để dừng dịch vụ tương ứng:

- **Giao diện Web (Frontend):** `http://127.0.0.1:5173`
- **API Backend:** `http://127.0.0.1:8000/api`
- **Tài liệu API (Swagger UI):** `http://127.0.0.1:8000/docs`

Các tùy chọn khác của `./run.sh`:

```bash
./run.sh --inline      # Chạy cả hai trong chính terminal hiện tại (không mở cửa sổ mới)
./run.sh --no-reload   # Chạy chế độ dev nhưng tắt Uvicorn --reload
./run.sh --prod        # Build Frontend/dist và chạy gộp trên http://127.0.0.1:8000
./run.sh --help        # Xem hướng dẫn và biến tùy chỉnh cổng/host
```

### Cách 2: Chạy thủ công từng thành phần

**Terminal 1 – Backend:**

```bash
export LLM_API_KEY="your_api_key_here"
export LLM_BASE_URL="https://api.groq.com/openai/v1"
cd Backend
.venv/bin/uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```

**Terminal 2 – Frontend:**

```bash
cd Frontend
npm run dev
```

Vite dev server lắng nghe tại `http://127.0.0.1:5173` và tự động chuyển tiếp các yêu cầu `/api/*` sang `http://127.0.0.1:8000`.

## Chạy Pipeline qua CLI & Thực nghiệm

### Chạy xử lý một tệp âm thanh/video bằng CLI

```bash
export LLM_API_KEY="your_api_key_here"
export LLM_BASE_URL="https://api.groq.com/openai/v1"
cd Backend
.venv/bin/python runner.py /path/to/lecture.mp4 --out results/demo --domain cntt --title "Bài giảng 1"
```

Các tham số chính:
- `--out`: Thư mục lưu tệp kết quả (`.txt`, `.docx`, `.srt`, `.vtt`, `metadata.json`, ...).
- `--domain`: Tên gói thuật ngữ dựng sẵn trong `Backend/glossaries/` (ví dụ `cntt`).
- `--terms`: Đường dẫn tệp thuật ngữ riêng (`.csv` hoặc `.txt`).
- `--config`: Tệp YAML cấu hình ghi đè lên `Backend/config.yaml`.
- `--title`: Tiêu đề bài giảng ghi vào tài liệu `.docx`.

### Chạy bộ thực nghiệm `C0`–`C5`

```bash
export LLM_API_KEY="your_api_key_here"
export LLM_BASE_URL="https://api.groq.com/openai/v1"
cd Backend
.venv/bin/python -m eval.run_experiments --split test
```

Có thể chỉ định cấu hình cần chạy qua `--configs c0 c1 c3`.

## Kiểm thử

### Backend (`pytest`)

```bash
cd Backend
.venv/bin/pytest -v
```

### Frontend (`vitest` & build kiểm tra TypeScript)

```bash
cd Frontend
npm test
npm run build
```

## Lưu ý vận hành

- Giới hạn mặc định trong `Backend/config.yaml`: dung lượng tệp tối đa `500 MB`, thời lượng tối đa `120 phút`, tài liệu tham khảo tối đa `20 MB` / `30.000` ký tự.
- Dữ liệu phiên web được lưu tạm trong `Backend/cache/sessions` và tự động dọn dẹp theo TTL (mặc định `3600` giây).
- Không đưa `.env`, tệp khóa API, thư mục `Backend/cache/` hoặc `Backend/results/` lên kho lưu trữ Git.
