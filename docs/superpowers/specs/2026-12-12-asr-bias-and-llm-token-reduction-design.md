# Thiết kế: Giảm tải LLM & Tăng độ chính xác thuật ngữ ngay từ tầng ASR
 
**Ngày:** 2026-12-12  
**Phạm vi:** Tối ưu pipeline ASR → Luồng 1 → Luồng 2 → Tóm tắt (Backend)
 
## 1. Mục tiêu & Lý do
 
Khi chạy trên gói miễn phí Groq với model suy luận nặng (`openai/gpt-oss-120b`), pipeline hiện tại gửi 100% văn bản qua Luồng 1 (nhiều khối ~3.500 ký tự), sau đó gửi lại 100% qua Luồng 2 rồi Tóm tắt. Hệ quả là tốn nhiều token, liên tiếp gặp lỗi `429` (vượt RPM/TPM), `timeout` (>60s) và bị validator chặn do LLM tự rút gọn từ đệm.
 
Mục tiêu là **đẩy việc nhận diện thuật ngữ về tầng `faster-whisper`** và **cắt giảm mạnh số lần gọi + lượng token LLM** trên toàn pipeline mà không phá vỡ hợp đồng API/UI hiện tại.
 
### Mục tiêu (Goals)
- Giảm 70–90% lượng token và số lượt gọi LLM trên mỗi bài giảng dài.
- Giảm lỗi nhận diện thuật ngữ chuyên ngành ngay từ bước ASR.
- Chấm dứt lỗi `429` và `timeout` dây chuyền trên gói giới hạn.
- Giảm cảnh báo lệch số từ (`max(2, ceil(10%))`) ở Luồng 1.
 
### Ngoài phạm vi (Non-goals)
- Không fine-tune (LoRA) hay chuyển đổi model Whisper mới.
- Không thay đổi cấu trúc response API trả về Frontend.
 
### Anti-goals
- Không làm mất mốc thời gian phụ đề (Luồng 1) hoặc làm hỏng phần Tóm tắt/Mục lục khi tắt Luồng 2.
- Không cứng nhắc bắt buộc GPU (vẫn chạy được trên CPU khi cấu hình model nhỏ).
 
## 2. Các hướng tiếp cận đã cân nhắc
 
- **Cách A — Tối ưu đầy đủ theo từng tầng (Đã chọn):** Nâng cấp tầng ASR (`both` bias + lưu `avg_logprob`/`no_speech_prob`), lọc chỉ gửi segment độ tin cậy thấp cho Luồng 1, cho phép tắt Luồng 2 (`enable_flow2`), thêm giãn nhịp có khóa (lock) + retry tôn trọng `Retry-After`, và tách model nhẹ hơn cho Luồng 2 / Tóm tắt. *Lý do chọn:* Giải quyết tận gốc cả quota, timeout lẫn lỗi lệch số từ mà giữ nguyên kiến trúc 2 luồng.
- **Cách B — Gộp Luồng 1 và Luồng 2 thành 1 lượt LLM:** Vẫn phải gửi 100% văn bản (không lọc được đoạn đã chuẩn) và dễ làm lệch mốc thời gian phụ đề.
- **Cách C — Chỉ tối ưu ASR + lọc Luồng 1, giữ nguyên Luồng 2 bắt buộc:** Luồng 2 vẫn gửi toàn bộ bài giảng lên LLM nên vẫn dễ chạm giới hạn TPM/RPM trên bài dài.
 
## 3. Thiết kế chi tiết (Cách A)
 
### 3.1. Tầng ASR (`schemas.py`, `asr.py`, `glossary.py`, `config.py`, `config.yaml`)
- **`Segment` schema:** Thêm 2 trường tùy chọn, tương thích ngược (dữ liệu cũ thiếu 2 trường này vẫn deserialize bình thường):
  - `avg_logprob: float | None = None`
  - `no_speech_prob: float | None = None`
- **`FasterWhisperBackend.transcribe`:** Trích xuất `avg_logprob` và `no_speech_prob` từ từng segment của `faster-whisper` và lưu vào `Segment`. Giữ `vad_filter=True` để chặn khoảng lặng/tiếng ồn ngay từ gốc.
- **Chế độ bias `both`:** Mở rộng `asr.bias` chấp nhận `"hotwords" | "initial_prompt" | "both"`. Khi là `"both"`, `build_asr_bias_inputs()` trả về cả `initial_prompt` (tối đa `prompt_max_chars`, tôn trọng giới hạn ~224 token — lưu ý `initial_prompt` tác động mạnh nhất ở cửa sổ 30s đầu) lẫn `hotwords` (tác động xuyên suốt, giữ `hotwords_max_terms` ở mức vừa phải ~20–50 thuật ngữ cốt lõi để tránh chậm decoding hoặc bias ngược).
- **Model ASR:** Giữ `asr.model` cấu hình trong `config.yaml` (gợi ý `large-v3-turbo` khi có CUDA GPU; giữ `small` hoặc cấu hình phù hợp nếu chạy CPU).
 
### 3.2. Luồng 1 — Lọc theo độ tin cậy, xử lý nhiễu & Siết prompt (`llm_postprocess.py`, `config.py`)
- **Tách biệt hallucination / tiếng ồn khỏi đoạn cần sửa chính tả:**
  - Nếu segment có `no_speech_prob > cfg.asr.high_no_speech_threshold` (mặc định `0.6`) **kèm** `avg_logprob < cfg.asr.low_logprob_threshold` (mặc định `-0.7`), **không** ép LLM sửa chính tả (tránh LLM bịa câu hoặc bị validator chặn khi xóa rác); thay vào đó giữ nguyên văn bản ASR và ghi cảnh báo nghi nhiễu/hallucination (kèm `id` và mốc thời gian) vào danh sách `warnings` hiện có của job, đồng thời ghi log nội bộ kèm `avg_logprob` / `no_speech_prob`. Không thêm trường bắt buộc mới vào payload trả về UI.
- **Điều kiện gắn cờ segment cần gửi LLM sửa lỗi:** Một segment được gửi Luồng 1 khi không rơi vào nhánh nhiễu ở trên và thỏa:
  - Có ít nhất 1 từ có `Word.prob < cfg.asr.low_prob_threshold` (mặc định `0.5`), HOẶC
  - `avg_logprob is not None and avg_logprob < cfg.asr.low_logprob_threshold` (mặc định `-0.7`).
  - *(Lưu ý: Với trường hợp Whisper phiên âm sai thuật ngữ nhưng vẫn tự tin cao `Word.prob ~ 0.85–0.95`, tầng ASR `bias="both"` + bước rule-based glossary trước LLM là lớp phòng thủ chính.)*
- **Gom cụm & chống lệch index khi batch các segment rời rạc:**
  - Thêm `llm.filter_low_confidence: bool = True` và `llm.enable_flow1: bool = True`.
  - Khi 2 segment nghi ngờ chỉ cách nhau 1–2 segment tin cậy cao, gom thành một cụm liên tiếp nhỏ để tránh lặp ngữ cảnh gây tốn token. Segment cầu nối chỉ nằm trong block ngữ cảnh chỉ đọc (có `id` để giữ đúng thứ tự), không thuộc tập `id` được sửa; nếu LLM vẫn trả về `id` của nó thì bỏ qua.
  - Định dạng input/output theo `id` tường minh (`[{"id": 17, "text": "..."}]`) và tách riêng block ngữ cảnh chỉ đọc (không yêu cầu trả lại). Khi merge kết quả: chỉ cập nhật các `id` hợp lệ thuộc tập gửi đi; `id` nào bị thiếu hoặc vi phạm validator thì fallback riêng segment đó về bản ASR, các segment hợp lệ khác trong cùng batch vẫn được áp dụng.
  - Nếu không có segment nào bị gắn cờ (hoặc `enable_flow1=False`), bỏ qua gọi LLM cho Luồng 1.
- **Siết system prompt Luồng 1:** Nhấn mạnh rõ *không được xóa từ đệm/từ nối khẩu ngữ và không viết lại câu*, chỉ sửa chính tả, dấu câu và thuật ngữ sai.
 
### 3.3. Luồng 2, Tóm tắt & Kiểm soát RPM/TPM (`llm_client.py`, `llm_postprocess.py`, `summarize.py`, `jobs.py`, `runner.py`)
- **Bật/tắt Luồng 2:** Thêm `llm.enable_flow2: bool = False`.
  - Khi `False`: chuyển trực tiếp kết quả Luồng 1 sang `list[Paragraph]` bằng hàm fallback, nhưng cải tiến hàm fallback để **gom đoạn theo khoảng lặng (gap thời gian giữa các segment) hoặc giới hạn số ký tự/đoạn** để UI không hiển thị thành một khối chữ quá dài.
  - Trong `summarize.py`: nhắc nhẹ trong prompt bỏ qua từ đệm khẩu ngữ khi trích xuất ý chính, mục lục và câu hỏi ôn tập.
- **Tách model theo tác vụ:** Thêm `llm.fast_model: str = ""` (nếu rỗng thì dùng `llm.model`). Cho phép dùng model nhanh/nhẹ hơn (ví dụ `openai/gpt-oss-20b`, cần thử chất lượng tiếng Việt trước; không dùng `llama-3.3-70b-versatile` vì Groq đã ngừng model này cho gói free/developer từ 16/08/2026) cho Luồng 2 và Tóm tắt để tránh timeout 60s của model suy luận nặng.
- **Giãn nhịp có khóa & giới hạn TPM:**
  - Thêm `llm.request_interval_s: float = 1.0` dùng chung ở mức module (mọi instance `OpenAICompatibleLLM` trong cùng process) với `threading.Lock` + `last_request_ts` để đảm bảo nhiều job song song không bắn request dồn cùng lúc.
  - Lock chỉ dùng để **đặt trước lượt gửi**; `sleep` và gọi HTTP nằm ngoài lock. `last_request_ts` phải được cập nhật thành mốc gửi đã đặt (có thể ở tương lai), không phải thời điểm hiện tại, nếu không các luồng đến cùng lúc sẽ ngủ bằng nhau rồi gửi dồn:
    ```python
    with _lock:
        slot = max(time.monotonic(), _last_request_ts + interval)
        _last_request_ts = slot
    time.sleep(max(0.0, slot - time.monotonic()))
    # gọi HTTP ở đây, ngoài lock
    ```
  - Mỗi lần retry cũng phải đi qua bước đặt lượt này.
  - Giữ kích thước batch vừa phải và giữ nguyên cơ chế retry + tôn trọng header `Retry-After` đã có để xử lý giới hạn TPM của Groq.
 
## 4. Điểm để lại cho bước triển khai & Kiểm chứng
- Các giá trị ngưỡng mặc định (`low_logprob_threshold = -0.7`, `high_no_speech_threshold = 0.6`, `request_interval_s = 1.0`) đặt trong `config.py` và `config.yaml` để dễ tinh chỉnh.
- Kiểm chứng bằng unit test cho:
  1. `asr.bias == "both"` trả về đủ `initial_prompt` + `hotwords`.
  2. `Segment` nhận và bảo toàn `avg_logprob` / `no_speech_prob`; kiểm tra **backward compatibility** khi deserialize `Segment` cũ thiếu 2 trường này (bộ lọc không crash và fallback theo `Word.prob`).
  3. `run_flow1` chỉ gửi đúng các segment nghi ngờ, tách riêng nhánh nhiễu (`no_speech_prob > 0.6` + `avg_logprob < -0.7`) thành cảnh báo trong `warnings` của job (không đổi schema response), và bỏ qua LLM khi tất cả segment đều đạt ngưỡng.
  4. **Merge & Fallback từng phần ở Luồng 1:** Giả lập LLM trả về thiếu 1 `id` hoặc lệch số từ ở 1 segment trong batch → chỉ segment lỗi fallback về bản ASR, các segment hợp lệ còn lại vẫn được cập nhật. LLM trả về `id` của segment cầu nối → bị bỏ qua.
  5. Tắt `enable_flow2` tạo `Paragraph` chia đoạn hợp lý theo gap/độ dài và chạy `summarize()` bình thường.
  6. Tách `fast_model` và giãn nhịp có lock (`request_interval_s`) hoạt động đúng: nhiều luồng gọi đồng thời có mốc gửi cách nhau tối thiểu `request_interval_s`, và một request HTTP chậm không chặn luồng khác gửi.
 
