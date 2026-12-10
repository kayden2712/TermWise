# Quy tắc làm việc – Đề tài 6

## Cách dùng

Làm từng task theo thứ tự, mỗi task một phiên chat AI mới. Đưa cho AI: file SRS, `rule.md`, `spec.md`, rồi nói rõ số task. Dùng prompt này:

```text
Bạn đang code dự án theo SRS đính kèm. Đọc rule.md và spec.md.
Chỉ làm Task N trong spec.md.
1. Đọc các mã FR/NFR của task trong SRS.
2. Viết test trong mục “Test phải pass” trước, chạy và xác nhận chúng fail.
3. Viết code tối thiểu để pass, đúng tên file và chữ ký hàm đã cho.
4. Chạy toàn bộ pytest (và npm test nếu sửa frontend), dán kết quả.
Không sửa chữ ký của task trước. Nếu thấy cần sửa hoặc SRS mơ hồ, hỏi tôi trước.
```

Chỉ sang task kế khi test xanh và đã commit.

## Quy tắc chung

- Python 3.10+, FFmpeg, chạy được trên Windows và Linux. Dùng `pathlib`, đọc/ghi UTF-8, gọi FFmpeg bằng danh sách tham số (không dùng `shell=True`).
- Thư viện: faster-whisper, rapidfuzz, jiwer, underthesea, python-docx, pypdf, fastapi, uvicorn, python-multipart, pyyaml, requests, pytest. Ghim phiên bản trong `requirements.txt`.
- Chuỗi tiếng Việt chuẩn hóa Unicode NFC khi đọc vào.
- Thuật ngữ có `keep_english=true` không bao giờ bị dịch sang tiếng Việt.
- Không gọi mạng tra cứu trong lúc xử lý từng đoạn ASR/LLM.
- Khóa API chỉ lấy từ biến môi trường. Không ghi nội dung bài giảng vào log ứng dụng.
- Thông báo cho người dùng bằng tiếng Việt, không lộ stack trace.
- Test không cần GPU, mạng hay API key: dùng `FakeASR`, `FakeLLM`, HTTP giả.

## Quyết định đã chốt

Bốn điểm sau áp dụng cho mọi task:

1. C1 = glossary ở ASR; C2 = C1 + khớp luật; C3 = C2 + glossary trong prompt LLM. C0 vẫn chạy LLM nhưng không nhận danh sách thuật ngữ. C4 = C3 + gói `glossaries/wiki_<đề tài>.json` đã duyệt, đọc từ đĩa, không gọi mạng. C5 = C3 + ứng viên trích từ bản ASR thô của chính bản ghi (đã kiểm bằng chứng, tự duyệt cho thực nghiệm), không kèm gói Wikipedia.
2. Giới hạn lệch số từ của FR-22 là `max(2, ceil(10% số từ))`. Thay cụm phiên âm bằng thuật ngữ gốc và chuẩn hóa chữ số không tính là vi phạm.
3. Giao diện dùng Vite + React (TypeScript), gọi backend FastAPI. SRS mục 2.2, 6.1 và 9 đang ghi Streamlit hoặc Gradio, nên cần cập nhật SRS.
4. Có hai chế độ: `web` và `experiment` (CLI mặc định dùng `experiment`). Chế độ `web` tắt cache ASR thô vào `results/` và tắt cache LLM trên đĩa; riêng lượt ASR thô của bước chuẩn bị (nếu bật) chỉ lưu tạm trong thư mục phiên và bị xóa cùng phiên khi `DELETE` hoặc quét quá hạn.
