# Kế hoạch triển khai: Giảm tải LLM & Tăng độ chính xác thuật ngữ từ tầng ASR

**Ngày:** 2026-12-12  
**Thiết kế tham chiếu (nguồn quyết định khi có mâu thuẫn):** `docs/superpowers/specs/2026-12-12-asr-bias-and-llm-token-reduction-design.md`

## Global Constraints

- Không đổi schema response API trả về Frontend. Cảnh báo đi qua `warnings` hiện có và log.
- `Segment` cũ thiếu `avg_logprob` / `no_speech_prob` vẫn deserialize được; khi đó chỉ xét `Word.prob`.
- Segment nhiễu (`no_speech_prob > cfg.asr.high_no_speech_threshold` và `avg_logprob < cfg.asr.low_logprob_threshold`) không bao giờ được gửi LLM sửa, kể cả khi `filter_low_confidence=False`.
- `filter_low_confidence=False`: gửi mọi segment không nhiễu. `enable_flow1=False`: không gọi LLM Luồng 1.
- Segment cầu nối chỉ là ngữ cảnh chỉ đọc. Chỉ cập nhật các `id` đã gửi đi.
- Lock không được giữ trong lúc `sleep` hoặc gọi HTTP. Mọi retry đều phải đặt slot mới, và vẫn tôn trọng `Retry-After`.
- Ngắt `Paragraph` khi `gap >= 2.0s` hoặc vượt `800` ký tự (đặt thành hằng số, không cắt giữa segment).
- Nếu có cache kết quả LLM, key phải phân biệt được model (`llm` và `fast_llm`).
- Test không gọi API Groq thật và không `sleep` thật.
- Không xóa hoặc nới lỏng test cũ chỉ để pass. Nếu test cũ fail vì `enable_flow2` mặc định là `False`, sửa test để khai báo rõ cấu hình và ghi vào ledger.

### Task 1: config.py, config.yaml, schemas.py

**Phạm vi tệp:**
- `Backend/config.py`
- `Backend/config.yaml`
- `Backend/schemas.py`
- `Backend/tests/test_config_schema.py`

**Yêu cầu:**
1. Trong `Backend/config.py`:
   - Mở rộng `_VALID_ASR_BIAS = {"hotwords", "initial_prompt", "both"}` và cập nhật `hint_vi` tương ứng khi `asr.bias` không hợp lệ.
   - Thêm vào `ASRConfig`:
     - `low_logprob_threshold: float = -0.7`
     - `high_no_speech_threshold: float = 0.6`
   - Validate trong `_validate_config_values`:
     - `cfg.asr.low_logprob_threshold <= 0.0` (và hữu hạn)
     - `0.0 <= cfg.asr.high_no_speech_threshold <= 1.0`
   - Thêm vào `LLMConfig`:
     - `enable_flow1: bool = True`
     - `filter_low_confidence: bool = True`
     - `enable_flow2: bool = False`
     - `fast_model: str = ""`
     - `request_interval_s: float = 1.0`
   - Validate trong `_validate_config_values`:
     - `cfg.llm.request_interval_s >= 0.0` (và hữu hạn).
   - Giữ `asr.bias` mặc định là `"hotwords"` trong `ASRConfig` và `config.yaml` để không phá hợp đồng test mặc định hiện có; `"both"` được hỗ trợ qua cấu hình.
2. Trong `Backend/config.yaml`:
   - Thêm các khóa mặc định tương ứng dưới `asr:` (`low_logprob_threshold: -0.7`, `high_no_speech_threshold: 0.6`) và `llm:` (`enable_flow1: true`, `filter_low_confidence: true`, `enable_flow2: false`, `fast_model: ""`, `request_interval_s: 1.0`).
3. Trong `Backend/schemas.py`:
   - Thêm 2 trường tùy chọn vào `Segment`:
     - `avg_logprob: float | None = None`
     - `no_speech_prob: float | None = None`
   - Trong `validate_segments`: nếu `seg.no_speech_prob is not None`, kiểm tra `0.0 <= seg.no_speech_prob <= 1.0`; nếu `seg.avg_logprob is not None`, kiểm tra `math.isfinite(seg.avg_logprob)`.

**TDD & Kiểm chứng (`Backend/tests/test_config_schema.py`):**
- Viết test trước cho: giá trị mặc định mới của `ASRConfig`/`LLMConfig`, chấp nhận `asr.bias: both`, từ chối `high_no_speech_threshold` ngoài `[0, 1]` hoặc `request_interval_s < 0`, và `Segment` tạo có/không có `avg_logprob` & `no_speech_prob`.
- Chạy `cd Backend && .venv/bin/python -m pytest tests/test_config_schema.py -q`, rồi chạy full suite trước khi commit.

### Task 2: asr.py, glossary.py (bias "both", lưu avg_logprob/no_speech_prob)

**Phạm vi tệp:**
- `Backend/asr.py`
- `Backend/glossary.py`
- `Backend/jobs.py` (chỗ tạo `Segment` fallback khi `use_rule=False` giữ nguyên `avg_logprob`/`no_speech_prob`)
- `Backend/tests/test_asr.py`
- `Backend/tests/test_glossary_match.py`

**Yêu cầu:**
1. Trong `Backend/asr.py`:
   - `FasterWhisperBackend.transcribe`: trích xuất `avg_logprob` (lấy `float` hữu hạn nếu có, ngược lại `None`) và `no_speech_prob` (dùng `_clamp_probability` hoặc chuẩn hóa `[0.0, 1.0]`) từ từng segment trả về của `faster-whisper` và lưu vào `Segment`. Giữ `vad_filter=True` (bật sẵn ở cả batched & standard khi mặc định `vad_filter=True`).
   - Bảo toàn `avg_logprob` và `no_speech_prob` khi đi qua `_shift_segment`, `merge_chunks`, và nhánh `if not cfg.asr.word_timestamps` trong `run_asr`.
   - Trong `_serialize_segments` / `_deserialize_segments`: lưu và khôi phục `avg_logprob`, `no_speech_prob`; dữ liệu cache cũ thiếu 2 trường này vẫn deserialize thành công với giá trị `None`.
2. Trong `Backend/glossary.py`:
   - `build_asr_bias_inputs(terms, cfg)`: bổ sung nhánh `cfg.asr.bias == "both"` trả về `(build_asr_prompt(terms, max_chars=cfg.asr.prompt_max_chars) or None, build_hotwords(terms, cfg) or None)`.
   - `apply_rules`: bảo toàn `avg_logprob` và `no_speech_prob` trên mọi `Segment` đầu ra (cả khi `not terms` lẫn khi có `terms`).
3. Trong `Backend/jobs.py` (nhánh `else` khi `not web_cfg.glossary.use_rule`): bảo toàn `avg_logprob=s.avg_logprob, no_speech_prob=s.no_speech_prob`.

**TDD & Kiểm chứng (`Backend/tests/test_asr.py`, `Backend/tests/test_glossary_match.py`):**
- Test `asr.bias == "both"` trả về đủ `(initial_prompt, hotwords)`.
- Test `FasterWhisperBackend.transcribe` trích xuất đúng `avg_logprob` & `no_speech_prob`, bảo toàn qua `merge_chunks` & `apply_rules`.
- Test backward compatibility: `_deserialize_segments` đọc cache `Segment` cũ thiếu `avg_logprob` / `no_speech_prob` không crash và trả về `None`.
- Chạy test liên quan rồi full suite trước khi commit.

### Task 3: llm_client.py (giãn nhịp có lock)

**Phạm vi tệp:**
- `Backend/llm_client.py`
- `Backend/tests/test_llm_flow1.py`

**Yêu cầu:**
1. Trong `Backend/llm_client.py`:
   - Thêm `request_interval_s: float = 1.0` vào `OpenAICompatibleLLM.__init__` (nếu âm thì kẹp hoặc raise, đảm bảo không âm).
   - Dùng `_rate_lock = threading.Lock()` và `_last_request_ts: float = float("-inf")` ở mức module (dùng chung cho mọi instance `OpenAICompatibleLLM` trong cùng process) để đặt slot trước mỗi lần gọi HTTP (bao gồm cả mọi lần retry):
     ```python
     with _rate_lock:
         slot = max(time.monotonic(), _last_request_ts + self.request_interval_s)
         _last_request_ts = slot
     delay = slot - time.monotonic()
     if delay > 0:
         _sleep(delay)
     ```
   - Tuyệt đối không giữ `_rate_lock` trong lúc `_sleep(...)` hay `requests.post(...)`.
   - Giữ nguyên cơ chế retry + tôn trọng header `Retry-After` hiện có; mỗi lần retry tiếp theo vẫn phải đi qua bước đặt slot mới.

**TDD & Kiểm chứng (`Backend/tests/test_llm_flow1.py`):**
- Test đồng thời nhiều luồng (threads) gọi `OpenAICompatibleLLM.complete` với đồng hồ monotonic giả lập + `_sleep` giả lập: chứng minh mốc gửi (hoặc delay cộng dồn) giãn cách tối thiểu `request_interval_s` và một `requests.post` chậm không chặn luồng khác đặt slot.
- Test khi retry sau `429` có `Retry-After` hoặc `Timeout`, lần thử lại vẫn đi qua bước đặt slot mới.
- Không gọi mạng thật, không `sleep` thật.

### Task 4: llm_postprocess.py (phân loại, lọc, gom cụm, merge theo id, siết prompt)

**Phạm vi tệp:**
- `Backend/llm_postprocess.py`
- `Backend/tests/test_llm_flow1.py`

**Yêu cầu:**
1. Trong `Backend/llm_postprocess.py`:
   - Bảo toàn `avg_logprob` và `no_speech_prob` trong `_clone_segment`.
   - Phân loại từng segment trước khi gọi LLM:
     - **Nhánh nhiễu / hallucination:** `seg.no_speech_prob is not None and seg.no_speech_prob > cfg.asr.high_no_speech_threshold` **và** `seg.avg_logprob is not None and seg.avg_logprob < cfg.asr.low_logprob_threshold`. Luôn giữ nguyên văn bản ASR, không bao giờ gửi lên LLM (kể cả khi `cfg.llm.filter_low_confidence=False`), ghi cảnh báo vào `warnings` (kèm `id` và mốc thời gian) và ghi `_LOGGER.warning(...)` nội bộ (không ghi nội dung bài giảng nhạy cảm, chỉ log id/chỉ số).
     - **Nhánh nghi ngờ cần sửa (khi không rơi vào nhánh nhiễu):** có ít nhất 1 từ `w.probability is not None and w.probability < cfg.asr.low_prob_threshold`, HOẶC `seg.avg_logprob is not None and seg.avg_logprob < cfg.asr.low_logprob_threshold`.
   - Xử lý cờ cấu hình:
     - Nếu `not cfg.llm.enable_flow1`: bỏ qua gọi LLM Luồng 1, giữ nguyên tất cả segment (vẫn chạy phân loại nhiễu hoặc clone sạch? Giữ nguyên segment và trả warnings nếu có, không gọi `llm.complete`).
     - Nếu `not cfg.llm.filter_low_confidence`: gửi mọi segment **không nhiễu** lên LLM.
     - Nếu `cfg.llm.filter_low_confidence` là `True`: chỉ gửi các segment nghi ngờ. Nếu không có segment nghi ngờ nào, bỏ qua `llm.complete`.
   - Gom cụm & chống lệch index:
     - Khi 2 segment nghi ngờ chỉ cách nhau 1–2 segment tin cậy cao (và không phải nhiễu), gom thành cụm gần nhau nhưng **segment cầu nối chỉ nằm trong block ngữ cảnh chỉ đọc (kèm `id` để giữ thứ tự), tuyệt đối không nằm trong danh sách JSON đầu vào yêu cầu trả về**.
     - Khi merge kết quả batch: chỉ cập nhật các `id` thuộc tập target gửi đi trong batch; nếu LLM trả thừa `id` (ví dụ `id` của segment cầu nối hoặc ngữ cảnh), bỏ qua không cập nhật và không làm fail cả batch; nếu một `id` target bị thiếu hoặc vi phạm `validate_batch`, fallback riêng segment đó về bản ASR, các segment hợp lệ khác trong cùng batch vẫn được cập nhật.
   - Siết `_build_system_prompt()` của Luồng 1: nhấn mạnh rõ **KHÔNG được xóa từ đệm/từ nối khẩu ngữ và KHÔNG viết lại câu**, chỉ sửa chính tả, dấu câu và thuật ngữ sai.

**TDD & Kiểm chứng (`Backend/tests/test_llm_flow1.py`):**
- Test tách nhánh nhiễu (`no_speech_prob > 0.6` + `avg_logprob < -0.7`) vào `warnings` và không gửi LLM ngay cả khi `filter_low_confidence=False`.
- Test backward compatibility: `Segment` cũ thiếu `avg_logprob`/`no_speech_prob` không crash, lọc theo `Word.prob`.
- Test bỏ qua LLM khi mọi segment đều đạt ngưỡng hoặc `enable_flow1=False`.
- Test gom cụm khi 2 segment nghi ngờ cách nhau 1–2 segment tin cậy cao: segment cầu nối chỉ nằm ở ngữ cảnh chỉ đọc, nếu LLM trả về `id` cầu nối thì bị bỏ qua.
- Test merge & fallback từng phần: thiếu 1 `id` hoặc 1 segment lệch số từ -> chỉ segment đó fallback về bản ASR, segment hợp lệ khác vẫn cập nhật.

### Task 5: llm_postprocess.py (fallback chia Paragraph theo gap/độ dài)

**Phạm vi tệp:**
- `Backend/llm_postprocess.py`
- `Backend/tests/test_llm_flow2.py`

**Yêu cầu:**
1. Trong `Backend/llm_postprocess.py`:
   - Định nghĩa hằng số module:
     - `_PARAGRAPH_FALLBACK_GAP_S = 2.0`
     - `_PARAGRAPH_FALLBACK_MAX_CHARS = 800`
   - Viết hàm công khai `segments_to_paragraphs(segments: list[Segment]) -> list[Paragraph]` (và dùng lại logic cho fallback khi cần):
     - Gom tuần tự các segment có text không rỗng thành các `Paragraph`.
     - Ngắt sang `Paragraph` mới trước segment hiện tại (không cắt giữa segment) khi:
       - `seg.start - prev_seg.end >= _PARAGRAPH_FALLBACK_GAP_S` (`2.0s`), HOẶC
       - nối thêm segment hiện tại sẽ vượt quá `_PARAGRAPH_FALLBACK_MAX_CHARS` (`800` ký tự) khi đoạn hiện tại đã có ít nhất 1 segment.
     - Bảo đảm `start` không giảm và `end > start`.

**TDD & Kiểm chứng (`Backend/tests/test_llm_flow2.py`):**
- Test `segments_to_paragraphs` ngắt đoạn khi `gap >= 2.0s`.
- Test `segments_to_paragraphs` ngắt đoạn khi vượt `800` ký tự và không bao giờ cắt ngang giữa một segment (kể cả khi 1 segment đơn lẻ dài hơn 800 ký tự).
- Test giữ mốc thời gian tăng dần và không rỗng.

### Task 6: summarize.py, jobs.py, runner.py (fast_llm, enable_flow2)

**Phạm vi tệp:**
- `Backend/summarize.py`
- `Backend/jobs.py`
- `Backend/runner.py`
- `Backend/tests/test_summarize.py`
- `Backend/tests/test_api.py`
- `Backend/tests/test_runner.py`
- *(Kiểm tra thêm `Backend/eval/run_experiments.py` và các test liên quan nếu bị ảnh hưởng bởi default mới)*

**Yêu cầu:**
1. Trong `Backend/summarize.py`:
   - Cập nhật `_build_system_prompt`: thêm quy tắc nhắc nhẹ bỏ qua từ đệm khẩu ngữ (như "à", "ừm", "kiểu như", lặp từ nói chuyện) khi trích xuất ý chính, mục lục và câu hỏi ôn tập.
2. Trong `Backend/jobs.py`:
   - Cập nhật `_get_llm_client(self, web_cfg: Config, *, model_name: str | None = None) -> LLMClient`:
     - Dùng `resolved_model = (model_name or "").strip() or web_cfg.llm.model`.
     - Nếu `self.llm_client is None`: tạo `OpenAICompatibleLLM(model=resolved_model, request_interval_s=web_cfg.llm.request_interval_s)`.
     - Bọc `CachedLLM(inner, model=resolved_model, mode="web")` để cache key phân biệt `llm` và `fast_llm`.
   - Trong `_run_job`:
     - `llm = self._get_llm_client(web_cfg)`
     - `fast_model_name = web_cfg.llm.fast_model.strip() or web_cfg.llm.model`
     - `fast_llm = llm if fast_model_name == web_cfg.llm.model else self._get_llm_client(web_cfg, model_name=fast_model_name)`
     - Chạy `run_flow1(rule_segments, active_terms, llm, web_cfg)`.
     - Nếu `web_cfg.llm.enable_flow2`: gọi `run_flow2(processed, llm_terms, fast_llm, mode=req.read_mode)`. Ngược lại (`False`): gọi `segments_to_paragraphs(processed)`.
     - Gọi `summarize(paragraphs, duration_s, llm_terms, fast_llm)`.
     - Trong nhánh `except` fallback của `_run_job`: dùng `segments_to_paragraphs(processed)` thay vì tạo 1 `Paragraph` cho mỗi segment.
3. Trong `Backend/runner.py`:
   - Kiểm tra bước 4 (nếu vẫn chỉ tạo `paragraphs` trực tiếp từ `processed`, dùng `segments_to_paragraphs(processed)` để nhất quán chia đoạn theo gap/độ dài và ghi `fast_llm_model` vào `metadata["models"]` nếu hữu ích mà không phá schema test cũ).

**TDD & Kiểm chứng (`Backend/tests/test_summarize.py`, `Backend/tests/test_api.py`, `Backend/tests/test_runner.py`):**
- Test `summarize()` system prompt có nhắc bỏ qua từ đệm khẩu ngữ.
- Test `jobs.py`: khi `enable_flow2=False`, không gọi LLM Luồng 2, vẫn tạo `Paragraph` hợp lệ từ `segments_to_paragraphs` và gọi `summarize()` bằng `fast_llm`.
- Test `jobs.py`: khi `fast_model` được cấu hình khác `model` và `enable_flow2=True`, `OpenAICompatibleLLM` và `CachedLLM` nhận đúng `fast_model` cho Luồng 2 và `summarize()`, phân biệt key cache.
- Chạy toàn bộ test suite `cd Backend && .venv/bin/python -m pytest -q`.
