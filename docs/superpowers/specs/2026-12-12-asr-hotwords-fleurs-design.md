# Thiết kế kỹ thuật — Gói A: ASR với `hotwords`, `batched`/`standard` và hiệu chỉnh bằng FLEURS `vi_vn`

**Ngày:** 2026-12-12  
**Phạm vi:** Gói A (triển khai trước để chốt cấu hình ASR và ngưỡng hiệu chỉnh dựa trên số liệu thực, trước khi sang Gói B — Wikipedia 3 ô `vi`/`en`, `select_wiki_terms`, đồng bộ Frontend và `C6`).  
**Tài liệu gốc:** `Backend/plan/spec.md`, `Backend/plan/dac-ta-de-tai-6_sua-doi.md`, `Backend/plan/c_t_s_a_i_t_i_6.md`, `Backend/plan/thiet-ke-asr-hotwords-fleurs.md`. Chỗ nào khác nhau trong phạm vi Gói A thì theo tài liệu này.

---

## 1. Mục đích và bối cảnh (Intent & Why)

Hệ thống Termwise hiện tại (`Backend` hoàn thiện Task 1–18, `Frontend` hoàn thiện Task 15b) đang gặp 3 điểm nghẽn ở tầng ASR:
1. Chỉ truyền thuật ngữ qua `initial_prompt`, nên ở chế độ giải mã tuần tự của Whisper, gợi ý bị đẩy khỏi cửa sổ ngữ cảnh `previous_tokens` (223 token) khi bài giảng kéo dài.
2. Chưa lưu `Word.probability` dù `faster-whisper==1.2.1` đã trả sẵn, nên chưa có dữ liệu đo độ tin cậy từng từ (tiền đề cho Luồng 1 và tô màu ở Gói B).
3. Quy trình ASR 2 lượt (lượt thô để trích ứng viên + lượt chính có gợi ý thuật ngữ) làm tăng RTF gấp đôi nếu cả hai lượt đều chạy `standard`.

**Mục tiêu của Gói A:**
- Hỗ trợ gợi ý thuật ngữ bằng `hotwords` (mặc định) song song với `initial_prompt`, có giới hạn ký tự và số thuật ngữ an toàn để không làm chật cửa sổ 448 token của Whisper.
- Giữ `Word.probability` xuyên suốt `transcribe` → `merge_chunks` → cache JSON.
- Tách pipeline lượt thô (`raw_pipeline: batched`) và lượt chính (`main_pipeline: standard`) trên **cùng một** `WhisperModel` trong bộ nhớ để giảm RTF lượt thô mà vẫn giữ temperature fallback ở lượt chính, đồng thời bảo đảm so sánh công bằng giữa `C0` và `C1–C5` (sau này là `C6`).
- Xây dựng script hiệu chỉnh độc lập `eval/fleurs_calibrate.py` trên FLEURS `vi_vn` để đo định lượng (a) đường cong chọn `low_prob_threshold` và (b) mức độ chèn nhầm từ không được nói của `hotwords`.

**Không làm trong Gói A (Non-goals):**
- Không fine-tune mô hình ASR.
- Không dùng FLEURS thay thế tập bài giảng dài của Task D (FLEURS là câu đọc rời < 30 giây, không đo được trôi `previous_tokens` trên bài dài, không có phiên âm tiếng Anh kiểu *"pai thon"* hay tóm tắt bài giảng).
- Không thay đổi hợp đồng HTTP `/api/*` hay giao diện Frontend Task 15b (để dành cho Gói B).
- Không triển khai Wikipedia 3 ô `vi`/`en`, `select_wiki_terms`, prompt Luồng 1 dùng `low_prob`, hay `C6` trong Gói A.

**Phản mục tiêu (Anti-goals — coi là thất bại dù test xanh):**
- `C0` và `C1–C5` chạy khác pipeline hoặc dùng chung cache giữa `batched` và `standard`, khiến số liệu thực nghiệm bị nhiễu.
- `BatchedInferencePipeline` chạy với `without_timestamps=True` mặc định làm mất mốc câu chi tiết (đoạn bị gộp dài theo khối VAD).
- Log ứng dụng in ra nội dung chuỗi `hotwords` hoặc văn bản bài giảng (vi phạm NFR-08).
- Nạp mô hình Whisper hai lần vào RAM/VRAM khi chuyển từ `raw_pipeline` sang `main_pipeline`.
- Thêm thư viện `datasets` vào `Backend/requirements.txt` hoặc phá môi trường khi `datasets >= 4.0` bỏ hỗ trợ loading script của `google/fleurs`.

---

## 2. Ràng buộc kỹ thuật

- **Phiên bản thư viện:** Giữ nguyên `faster-whisper==1.2.1` trong `Backend/requirements.txt`, không thêm package mới (`.venv` đã có sẵn `huggingface-hub==2.6.0`, `jiwer==4.0.0`, `ctranslate2==4.9.2`, `av==19.0.2`).
- **Hành vi `faster-whisper==1.2.1` đã kiểm chứng từ mã nguồn:**
  - `WhisperModel.get_prompt(...)` chỉ dùng `hotwords` khi `prefix` là `None` (tuyệt đối không đặt `prefix`).
  - Ở chế độ tuần tự (`standard`), `hotwords_tokens` (tối đa 223 token) và `previous_tokens` (tối đa 223 token) được ghép nối tiếp nhau trong cửa sổ 448 token → chuỗi `hotwords` phải gọn hơn `initial_prompt`.
  - `BatchedInferencePipeline.forward(...)` hỗ trợ đầy đủ `hotwords`, `without_timestamps=False`, `word_timestamps=True` và trả `Word.probability`, nhưng chỉ dùng `temperatures[0]` (không temperature fallback) và cần `vad_filter=True`.
- **NFR-08 (quyền riêng tư log):** Chỉ được log số nguyên (số token thực của `hotwords`, tên pipeline, số lượng thuật ngữ); tuyệt đối không log chuỗi thuật ngữ hay văn bản bài giảng.
- **Test offline:** Toàn bộ `pytest` chạy không cần GPU, mạng hay tải FLEURS.
- **Đa nền tảng:** Windows và Linux, dùng `pathlib`, UTF-8, chuẩn hóa Unicode NFC.

---

## 3. Các phương án đã cân nhắc (Approaches)

| Phương án | Mô tả ngắn | Đánh đổi | Quyết định |
| --- | --- | --- | --- |
| **Phương án 1: Một `WhisperModel` dùng chung, bọc lười `BatchedInferencePipeline`** | `FasterWhisperBackend` giữ duy nhất 1 thực thể `_model` và tạo lười `BatchedInferencePipeline(model=self._model)` khi cần chạy `batched`. `run_asr` / `backend.transcribe` nhận tham số `pipeline` (`standard` \| `batched`). | Phải thêm tham số `pipeline` vào luồng gọi backend (mặc định `None` để tương thích ngược với `FakeASR` cũ), nhưng chỉ tốn RAM/VRAM cho 1 mô hình và giữ kiến trúc gọn ở cả CLI, Web worker và thực nghiệm. | **Đã chọn** |
| **Phương án 2: Tách 2 lớp backend riêng (`Standard` và `Batched`)** | `get_backend(cfg, pipeline=...)` khởi tạo 2 đối tượng backend độc lập. | Từng lớp đơn giản hơn chút, nhưng quy trình 2 lượt trong `jobs.py` / `run_experiments.py` nạp trọng số Whisper 2 lần → tốn gấp đôi RAM/VRAM và thời gian khởi tạo. | Loại |
| **Phương án 3: Dùng chung 1 pipeline cho cả lượt thô và lượt chính** | Cả hai lượt đều chạy `standard` hoặc đều chạy `batched`. | Không cần luật cấm tái sử dụng chéo pipeline, nhưng đi ngược mục tiêu: đều `standard` thì RTF 2 lượt quá chậm; đều `batched` thì lượt chính mất temperature fallback. | Loại |

---

## 4. Thiết kế chi tiết

### 4.1. Hợp đồng dữ liệu (`Backend/schemas.py`)

Bổ sung trường `probability` vào `Word` với giá trị mặc định `None` để giữ tương thích ngược:

```python
@dataclass
class Word:
    start: float
    end: float
    text: str
    probability: float | None = None
```

Kiểm tra hợp lệ trong `validate_segments`: nếu `word.probability is not None`, giá trị phải nằm trong `[0.0, 1.0]` (nếu ngoài đoạn thì raise `ValueError`). *(Quyết định của agent)*

### 4.2. Cấu hình (`Backend/config.yaml` và `Backend/config.py`)

Bổ sung vào khối `asr` trong `config.yaml` và dataclass `ASRConfig`:

```yaml
asr:
  model: small
  backend: faster-whisper
  bias: hotwords                 # hotwords | initial_prompt
  prompt_max_chars: 400          # chỉ dùng cho initial_prompt
  hotwords_max_chars: 200        # khởi điểm, hiệu chỉnh sau thử nghiệm
  hotwords_max_terms: 30         # khởi điểm, hiệu chỉnh sau thử nghiệm
  low_prob_threshold: 0.5        # khởi điểm, hiệu chỉnh trên FLEURS + dev
  raw_pipeline: batched          # batched | standard
  main_pipeline: standard        # batched | standard
  batch_size: 8
  word_timestamps: true
  chunk_duration_s: 600
  chunk_overlap_s: 15
```

Ràng buộc kiểm tra trong `_validate_config_values(cfg)`:
- `asr.bias` thuộc `{"hotwords", "initial_prompt"}`.
- `asr.raw_pipeline` và `asr.main_pipeline` thuộc `{"batched", "standard"}`.
- `asr.hotwords_max_chars > 0`, `asr.hotwords_max_terms > 0`, `asr.batch_size > 0`.
- `0.0 <= asr.low_prob_threshold <= 1.0`.
- Các tệp `configs/c0.yaml` … `c5.yaml` tự kế thừa giá trị mặc định mới từ `config.yaml` qua `load_config`.

### 4.3. Dựng chuỗi gợi ý thuật ngữ (`Backend/glossary.py`)

Giữ nguyên `build_asr_prompt(terms: list[Term], max_chars: int = 400) -> str` cho `initial_prompt`, và bổ sung hàm riêng:

```python
def build_hotwords(terms: list[Term], cfg: Config) -> str: ...
```

Quy tắc của `build_hotwords`:
1. **Thứ tự ưu tiên ổn định (stable sort theo nhóm nguồn):**
   - Nhóm 0: `source == "user"` (người dùng nhập).
   - Nhóm 1: `source in {"asr_raw", "doc"}` (ứng viên có bằng chứng từ bản thô / tài liệu).
   - Nhóm 2: `source == "builtin"` (gói dựng sẵn).
   - Nhóm 3: `source == "wiki"` và các nguồn khác.
   - Bên trong cùng một nhóm, giữ nguyên thứ tự caller truyền vào (giúp Gói B sau này chỉ cần xếp ứng viên có bằng chứng lên trước trong nhóm `wiki`).
2. **Khử trùng lặp:** chuẩn hóa NFC, bỏ khoảng trắng thừa, khử trùng theo `canonical.lower()` (giữ lần xuất hiện có ưu tiên cao nhất).
3. **Giới hạn kép (chạm giới hạn nào trước thì dừng, không cắt dở thuật ngữ):**
   - Số thuật ngữ được chọn `<= cfg.asr.hotwords_max_terms`.
   - Tổng độ dài chuỗi nối bằng `", "` `<= cfg.asr.hotwords_max_chars`.
   - Nếu một thuật ngữ dài vượt phần còn lại của `hotwords_max_chars`, bỏ qua hoặc dừng? **Bỏ qua thuật ngữ quá dài đó và tiếp tục xét thuật ngữ kế tiếp** (giống hệt hành vi hiện có của `build_asr_prompt` trong `glossary.py` dòng 365–367), nhưng dừng ngay khi đã đạt `hotwords_max_terms`. *(Quyết định của agent: giữ nhất quán với `build_asr_prompt` hiện có.)*

### 4.4. Lõi ASR (`Backend/asr.py`)

#### Giao diện công khai

```python
class ASRBackend(Protocol):
    def transcribe(
        self,
        wav: Path,
        initial_prompt: str | None = None,
        hotwords: str | None = None,
        *,
        pipeline: str | None = None,
    ) -> list[Segment]: ...

def run_asr(
    wav: Path,
    cfg: Config,
    initial_prompt: str | None = None,
    hotwords: str | None = None,
    *,
    pipeline: str | None = None,
    backend: ASRBackend | None = None,
    cache_dir: Path | None = None,
) -> list[Segment]: ...
```

- Khi `pipeline` không được truyền vào `run_asr`, mặc định dùng `cfg.asr.main_pipeline`.
- **Hỗ trợ tương thích ngược cho `FakeASR` 2 tham số:** tạo hàm trợ giúp nội bộ `_invoke_backend_transcribe(backend, wav, initial_prompt, hotwords, pipeline)` dùng `inspect.signature` để chỉ truyền `hotwords` / `pipeline` nếu `backend.transcribe` chấp nhận chúng (hoặc có `**kwargs`). Nhờ đó không làm hỏng đột ngột các stub đơn giản, trong khi backend thật và các test mới luôn nhận đầy đủ tham số. *(Quyết định của agent)*

#### `FasterWhisperBackend` và `PhoWhisperBackend`

- Bổ sung tham số khởi tạo `batch_size: int = 8` và `default_pipeline: str = "standard"` (truyền từ `get_backend(cfg)`).
- Giữ một thực thể `self._model: WhisperModel | None = None` và một thực thể lười `self._batched_model: BatchedInferencePipeline | None = None`:
  - `_load_batched_model()` gọi `self._load_model()` rồi bọc `BatchedInferencePipeline(model=model)` đúng một lần.
  - Khi chạy trên CPU (fallback từ CUDA không khả dụng), ghi log mức `INFO` nếu `pipeline == "batched"` và `batch_size > 1` để người vận hành biết có thể hạ `batch_size` qua config nếu tốn RAM. *(Quyết định của agent: không âm thầm đổi `batch_size` để khóa cache luôn khớp config.)*
- Khi gọi `transcribe(wav, initial_prompt=None, hotwords=None, *, pipeline=None)`:
  - Chọn `active_pipeline = pipeline or self.default_pipeline` (validate thuộc `{"standard", "batched"}`).
  - Tuyệt đối **không đặt `prefix`** (để `hotwords` luôn có tác dụng).
  - **Log số token `hotwords` (tuân thủ NFR-08):** khi `hotwords` khác rỗng và có tokenizer của model (`getattr(model, "hf_tokenizer", None)`), đếm số token thực (`len(model.hf_tokenizer.encode(" " + hotwords.strip()).ids)`) và chỉ log con số nguyên, ví dụ: `"ASR hotwords token_count=%d (pipeline=%s)"` — không log chuỗi `hotwords`.
  - **Nhánh `standard`:** gọi `model.transcribe(str(wav), language=self.language, initial_prompt=prompt, hotwords=hw, vad_filter=self.vad_filter, word_timestamps=self.word_timestamps)`.
  - **Nhánh `batched`:** gọi `batched_model.transcribe(str(wav), language=self.language, initial_prompt=prompt, hotwords=hw, vad_filter=True, without_timestamps=False, word_timestamps=self.word_timestamps, batch_size=self.batch_size)`.
    - Chú ý: luôn đặt rõ `without_timestamps=False` và `vad_filter=True` (bắt buộc cho `BatchedInferencePipeline`).
  - **Đọc `Word.probability`:** lấy `getattr(rw, "probability", None)`; nếu khác `None` thì chuẩn hóa `max(0.0, min(1.0, float(prob)))`, gán vào `Word(start=..., end=..., text=..., probability=prob)`.

#### Bảo toàn `Word.probability` và khóa cache

- Cập nhật `_shift_segment`, `merge_chunks`, `_serialize_segments`, `_deserialize_segments` trong `asr.py` để giữ nguyên `probability` (khi đọc file cache cũ không có khóa `"probability"`, mặc định là `None`).
- Cập nhật `_build_cache_key` trong `asr.py` bổ sung:
  - `"pipeline": active_pipeline`
  - `"batch_size": cfg.asr.batch_size if active_pipeline == "batched" else None`
  - `"hotwords": _nfc(hotwords) if hotwords else ""`
  - `"faster_whisper_version": _pkg_version("faster-whisper")`
- Ghi thêm `pipeline`, `batch_size`, `faster_whisper_version` vào metadata của file cache JSON (không ghi nội dung bài giảng ngoài `segments` chuẩn của `mode: experiment`).

### 4.5. Điều phối gọi ASR và chống tái sử dụng chéo pipeline

Tạo một hàm trợ giúp dùng chung (đặt ở `glossary.py` hoặc `asr.py`, ví dụ `build_asr_bias_inputs(terms: list[Term], cfg: Config) -> tuple[str | None, str | None]`):
- Nếu `not cfg.glossary.use_asr` hoặc `not terms`: trả `(None, None)`.
- Nếu `cfg.asr.bias == "hotwords"`: trả `(None, build_hotwords(terms, cfg) or None)`.
- Nếu `cfg.asr.bias == "initial_prompt"`: trả `(build_asr_prompt(terms, max_chars=cfg.asr.prompt_max_chars) or None, None)`.

Và một hàm kiểm tra điều kiện tái sử dụng lượt thô:
```python
def can_reuse_raw_pass(cfg: Config, active_terms: list[Term]) -> bool:
    if cfg.asr.raw_pipeline != cfg.asr.main_pipeline:
        return False
    return (not cfg.glossary.use_asr) or (not active_terms)
```

Áp dụng đồng nhất ở **cả 3 nơi**:

1. **`Backend/runner.py`:**
   - `run_raw_pass(...)`: chạy với `initial_prompt=None`, `hotwords=None`, `pipeline=cfg.asr.raw_pipeline`, và bật `word_timestamps=True` (bằng bản sao config có `word_timestamps=True` nếu cần để lượt thô luôn có `Word.probability`). Khóa cache phiên `_build_raw_pass_cache_key` bổ sung `raw_pipeline`, `batch_size` (nếu `batched`), `faster_whisper_version`.
   - `run_pipeline(...)`: chỉ dùng `precomputed_raw` khi `precomputed_raw is not None and can_reuse_raw_pass(cfg, active_terms)`. Ngược lại, gọi `build_asr_bias_inputs(active_terms, cfg)` rồi gọi `run_asr(..., initial_prompt=..., hotwords=..., pipeline=cfg.asr.main_pipeline)`.
2. **`Backend/jobs.py`:**
   - `_execute_prepare`: gọi `run_raw_pass` (tự dùng `raw_pipeline` và `word_timestamps=True`).
   - `_execute_run`: dùng đúng `can_reuse_raw_pass(web_cfg, active_terms)` và `build_asr_bias_inputs(active_terms, web_cfg)`, truyền `pipeline=web_cfg.asr.main_pipeline` vào `run_asr`. Không thay đổi bất kỳ route/DTO nào của API web.
3. **`Backend/eval/run_experiments.py`:**
   - `_get_cached_asr` nhận thêm `hotwords: str | None` và `pipeline: str`; khóa `in_run_asr_cache` thêm `(pipeline, batch_size_if_batched, norm_hotwords, faster_whisper_version)`.
   - Lượt thô của `C5` (`if cfg.glossary.use_transcript`) gọi `_get_cached_asr(..., initial_prompt=None, hotwords=None, pipeline=cfg.asr.raw_pipeline)`.
   - Lượt chính của **mọi cấu hình `C0–C5`** (kể cả `C0`) gọi `build_asr_bias_inputs(active_terms, cfg)` và `_get_cached_asr(..., initial_prompt=..., hotwords=..., pipeline=cfg.asr.main_pipeline)`. Khi `raw_pipeline != main_pipeline`, `C0` tuyệt đối không dùng chung cache với lượt thô của `C5`.

### 4.6. Script hiệu chỉnh FLEURS `vi_vn` (`Backend/eval/fleurs_calibrate.py`)

Chạy độc lập qua CLI (không thuộc luồng web hay `run_experiments.py`):
`python -m eval.fleurs_calibrate --out results/fleurs_calibration`

#### Tải dữ liệu không phụ thuộc `datasets`
- Dùng `huggingface_hub.hf_hub_download(repo_id="google/fleurs", repo_type="dataset", filename=...)` (đã cài sẵn trong `.venv`) để tải về `Backend/cache/fleurs/vi_vn/`:
  - Split `validation`: `data/vi_vn/dev.tsv` và `data/vi_vn/audio/dev.tar.gz`.
  - Split `test`: `data/vi_vn/test.tsv` và `data/vi_vn/audio/test.tar.gz`.
- Giải nén an toàn (chặn path traversal `..` / đường dẫn tuyệt đối trong tar) vào `Backend/cache/fleurs/vi_vn/audio/{dev,test}/`, dùng cache cục bộ cho các lần chạy sau.
- Đọc cột chuẩn từ TSV (`id`, `file_name`, `raw_transcription`, `transcription`, ...) với UTF-8 + chuẩn hóa NFC. Có tham số `--max-samples` để thử nhanh khi cần, mặc định chạy toàn bộ split.

#### Thí nghiệm (a): Hiệu chỉnh `low_prob_threshold`
- Chạy ASR **không gợi ý** (`initial_prompt=None`, `hotwords=None`, `word_timestamps=True`) theo `main_pipeline` trên split `validation`.
- **Căn từ (word alignment):** chuẩn hóa từng từ ASR và câu chuẩn `raw_transcription` theo đúng quy tắc của `eval/wer.py` (NFC, chữ thường, bỏ dấu câu; tách những `Word` có khoảng trắng nếu có, giữ nguyên `probability` của từ cha cho các từ con). Dùng `jiwer.process_words(ref_norm, hyp_norm)` để gắn nhãn nhị phân cho từng từ giả thuyết:
  - `is_wrong = False` nếu nằm trong chunk `equal`.
  - `is_wrong = True` nếu nằm trong chunk `substitute` hoặc `insert`.
- Quét dải ngưỡng `t` (ví dụ `0.10, 0.20, ..., 0.90`, cấu hình được): với mỗi ngưỡng, đánh dấu các từ có `probability < t` và tính:
  - `error_precision`: tỷ lệ từ bị tô thật sự là từ sai (`TP / (TP + FP)`).
  - `error_recall`: tỷ lệ từ sai được bắt trúng (`TP / (TP + FN)`).
  - `error_f1`: F1 của việc bắt từ sai.
  - `flagged_ratio`: tỷ lệ từ bị tô trên tổng số từ ASR (`(TP + FP) / total_hyp_words`).
  - Thêm cột tham chiếu `wer` chung của split.
- Chọn ngưỡng đề xuất trên `validation` theo mục tiêu tối đa hóa `error_f1` với ràng buộc `flagged_ratio <= 0.25` (tránh tô quá nhiều làm rối mắt người xem và làm loãng prompt Luồng 1), sau đó báo cáo kết quả cố định với ngưỡng đã chọn trên split `test`. *(Quyết định của agent về tiêu chí chọn tự động; báo cáo vẫn in đầy đủ toàn bộ bảng quét để người dùng tự kiểm chứng.)*

#### Thí nghiệm (b): Đo chèn nhầm của `hotwords` (Distractor Insertion Test)
- Xây dựng danh sách thuật ngữ gây nhiễu (distractor terms) đa lĩnh vực (CNTT, tài chính, y học, marketing) và lọc bỏ mọi thuật ngữ đã xuất hiện (không phân biệt hoa thường) trong tập câu chuẩn của split đang đo, bảo đảm 100% thuật ngữ đưa vào `hotwords` **không có trong câu chuẩn**.
- Chạy ASR trên `validation` (và xác nhận trên `test`) với 4 mức số lượng thuật ngữ gây nhiễu: **0, 10, 30, 60** (tạm bỏ giới hạn `hotwords_max_chars` và `hotwords_max_terms` trong bước đo này bằng cách truyền trực tiếp chuỗi `hotwords`, vẫn log `token_count` thực để quan sát khoảng cách tới trần 223 token).
- Với mỗi mức, đếm:
  - `false_insertions`: tổng số lần xuất hiện của các distractor terms trong đầu ra ASR (dùng bộ khớp biên từ giống `eval/term_accuracy.py`), cùng `delta_insertions` so với mức 0.
  - `affected_utterances`: số câu bị chèn ít nhất 1 thuật ngữ gây nhiễu.
  - `wer` và `delta_wer` so với mức 0.
  - `rtf` trung bình.
- Báo cáo đầu ra ghi chú rõ: câu FLEURS ngắn (< 30s) không có `previous_tokens` tích lũy, nên sau khi chọn mức trần sơ bộ từ FLEURS cần lặp lại bước (b) trên 1 bài giảng dev dài (> 5 phút) trước khi khóa cứng `hotwords_max_chars` / `hotwords_max_terms`.

---

## 5. Kế hoạch kiểm thử (Tests phải pass)

Toàn bộ test chạy offline qua `pytest` (không GPU, không mạng, không tải FLEURS):

1. **`test_config_schema.py`:**
   - Khóa mới trong `asr` nạp đúng mặc định, ghi đè từng khóa hoạt động, giá trị sai (`bias="invalid"`, `raw_pipeline="foo"`, `hotwords_max_terms=0`, `low_prob_threshold=1.5`) báo `UserError`.
   - `Word.probability` mặc định `None`, giá trị hợp lệ `[0, 1]` qua `validate_segments`, giá trị ngoài `[0, 1]` raise `ValueError`.
2. **`test_glossary_load.py`:**
   - `test_hotwords_limits`: tôn trọng cả `hotwords_max_chars` và `hotwords_max_terms` (chạm giới hạn nào trước dừng trước), không cắt dở thuật ngữ, giữ đúng thứ tự ưu tiên `user > asr_raw/doc > builtin > wiki`.
3. **`test_asr.py`:**
   - `test_hotwords_passed` (cho cả `standard` và `batched`): mock `WhisperModel` và `BatchedInferencePipeline`, xác nhận `hotwords` được truyền đúng và `prefix` không được đặt.
   - `test_batched_without_timestamps_false`: xác nhận nhánh `batched` luôn truyền `without_timestamps=False`, `word_timestamps=True`, `vad_filter=True`, `batch_size=cfg.asr.batch_size`.
   - `test_word_probability_kept` (cho cả `standard` và `batched`): xác nhận `Word.probability` được giữ qua `transcribe`, `merge_chunks`, và vòng đọc/ghi cache JSON.
   - `test_single_model_shared_between_pipelines`: gọi `batched` rồi `standard` trên cùng `FasterWhisperBackend` chỉ khởi tạo `WhisperModel` đúng 1 lần.
   - `test_cache_key_hotwords_and_pipeline`: đổi `hotwords`, đổi `pipeline`, hoặc đổi `batch_size` (ở nhánh `batched`) đều tạo khóa cache khác và không hit nhầm cache cũ.
   - `test_hotwords_token_log_no_leak`: kiểm tra log chỉ chứa số token nguyên, không chứa văn bản thuật ngữ (NFR-08).
4. **`test_runner.py`, `test_transcript_terms.py`, `test_api.py`, `test_experiments.py`:**
   - `test_pipeline_selection`: lượt thô dùng `raw_pipeline`, lượt chính dùng `main_pipeline`.
   - `test_no_raw_reuse_across_pipelines`: khi `raw_pipeline != main_pipeline`, `run_pipeline` và `_execute_run` **không** tái sử dụng `precomputed_raw` ngay cả khi không có thuật ngữ hoặc `use_asr=False`; khi `raw_pipeline == main_pipeline`, hành vi tái sử dụng vẫn hoạt động như cũ.
   - `test_c0_uses_main_pipeline_not_raw_cache`: trong `run_experiments.py`, `C0` gọi `main_pipeline` và không dùng chung cache với lượt thô `raw_pipeline` của `C5` khi hai pipeline khác nhau.
   - Cập nhật các `FakeASR` hiện có trong 4 file test trên để nhận `hotwords` và `pipeline`, giữ toàn bộ test cũ xanh và kiểm tra đúng cả `bias="hotwords"` lẫn `bias="initial_prompt"`.
5. **`test_fleurs_calibrate.py` (mới):**
   - Dùng `FakeASR` và mẫu giả lập (không tải mạng): kiểm tra căn từ `jiwer.process_words` gắn đúng/sai chính xác (gồm trường hợp tách từ và dấu câu tiếng Việt), tính chính xác `error_precision`, `error_recall`, `error_f1`, `flagged_ratio`, chọn ngưỡng trên validation, và đếm đúng `false_insertions` + `delta_wer` ở thí nghiệm (b) cho các mức 0/10/30/60.

---

## 6. Phần để người triển khai tự quyết (Left to the Builder)

- Định dạng file báo cáo xuất ra của `eval/fleurs_calibrate.py` (nên xuất cả `report.json` để dễ đọc bằng máy và `report.md` / bảng stdout để đọc nhanh).
- Danh sách cụ thể ≥ 60 thuật ngữ gây nhiễu đa lĩnh vực (CNTT, tài chính, y học, marketing) dùng mặc định trong `eval/fleurs_calibrate.py` (có thể cho phép truyền tệp bên ngoài qua `--distractors` nếu muốn).
- Cấu trúc chi tiết các cờ CLI của `eval/fleurs_calibrate.py` (vd: `--split`, `--max-samples`, `--thresholds`, `--distractor-counts`, `--model`, `--cache-dir`, `--out`).
- Tên và vị trí helper nội bộ cho `build_asr_bias_inputs` / `can_reuse_raw_pass`.
