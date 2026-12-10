# Đặc tả triển khai – Đề tài 6

Bổ sung cho SRS v1.3, không thay thế SRS. Quy tắc làm việc nằm trong `rule.md`.

## Bản đồ task

| Giai đoạn | Task | Kết quả |
| --- | --- | --- |
| 0. Nền móng | 1 | Khung dự án, schema, config |
| 1. Luồng lõi | 2–6 | Âm thanh ra .srt, .vtt, .txt, .docx bằng CLI |
| 2. Thuật ngữ | 7–9 | Gói CNTT, prompt ASR, khớp luật |
| 3. LLM | 10–12 | Hai luồng hậu xử lý, tóm tắt, mục lục |
| 4. Thuật ngữ mở rộng | 13, 13b, 14 | Ứng viên từ Wikipedia, tài liệu và bản thô; duyệt và lưu gói |
| 5. Giao diện | 15a, 15b, 16 | FastAPI + web Vite React tiếng Việt |
| 6. Đánh giá | 17–19 | Chỉ số, C0–C5, nghiệm thu |
| Song song | D | Dữ liệu gán nhãn (người làm, bắt đầu ngay) |

Task 4, 5 và 7 chỉ phụ thuộc Task 1 nên có thể làm song song. Task 13 cũng vậy, sau khi có Task 7. Task 13b phụ thuộc 3, 6, 7, 8, 10 và làm song song được với Task 13.

## Hợp đồng dữ liệu

Cấu trúc thư mục:

```text
Backend/   config.py config.yaml errors.py schemas.py preprocess.py glossary.py
           asr.py wiki_terms.py transcript_terms.py llm_client.py llm_postprocess.py
           subtitle.py export.py summarize.py runner.py
           main.py routes.py api_schemas.py jobs.py session.py
           eval/     wer.py term_accuracy.py timing.py rouge_vi.py run_experiments.py
           configs/  c0.yaml … c5.yaml
           cache/  data/  glossaries/  results/  tests/  plan/
Frontend/  (Vite) src/api/ src/pages/ src/components/
```

Mọi đường dẫn Python trong tài liệu này tính từ `Backend/`; lệnh cũng chạy trong thư mục đó. `schemas.py` chứa kiểu dữ liệu dùng chung, `api_schemas.py` chứa schema của API. `config.yaml` là cấu hình mặc định. Cache trên đĩa nằm trong `cache/`.

Kiểu dữ liệu dùng chung, nằm trong `schemas.py`:

```python
@dataclass
class Word:    start: float; end: float; text: str
@dataclass
class Segment: id: int; start: float; end: float; text: str; words: list[Word] | None = None
@dataclass
class Term:
    term: str; variants: list[str]; keep_english: bool = True
    vi_equivalent: str | None = None; source: str = "builtin"  # builtin | user | wiki | asr_raw | doc
    source_title: str | None = None; source_page: str | None = None
    retrieved_at: str | None = None; score: float | None = None
@dataclass
class Replacement: segment_id: int; original: str; replaced: str; score: float
@dataclass
class Paragraph:   start: float; end: float; text: str  # thêm ở Task 5
@dataclass
class VariantEvidence:                 # thêm ở Task 13b
    variant: str; segment_id: int
    sentence: str                      # câu gốc trong bản thô
    replaced: str                      # câu sau khi thay thử
    match_count: int                   # số đoạn trong toàn bài mà biến thể này khớp
@dataclass
class Candidate:                       # thêm ở Task 13b
    term: Term
    evidence: list[VariantEvidence]
    status: str = "unverified"         # unverified | approved
    flags: list[str] = field(default_factory=list)  # ví dụ "khớp nhiều đoạn"
```

`sentence` và `replaced` chỉ tồn tại trong phiên và trong phản hồi API. **Không ghi vào file glossary** và không ghi vào log (NFR-08: log không chứa văn bản bài giảng).

File glossary: `{"domain": "cntt", "terms": [<Term>, …]}`.

### Nguyên tắc dựng gói thuật ngữ cho lĩnh vực mới

Khi người dùng tải bản ghi thuộc lĩnh vực chưa có gói, hệ thống dựng gói thuật ngữ ngay trong bước chuẩn bị, người dùng duyệt, rồi lưu để dùng lại (ưu tiên độ chính xác hơn tốc độ):

1. **Mọi biến thể phải có bằng chứng** trong bản ASR thô của chính bản ghi này. LLM không được bịa biến thể từ tên đề tài.
2. **Không có gì tự vào gói.** Ứng viên do LLM đề xuất luôn ở trạng thái `unverified` cho đến khi người dùng tick. `auto_approve` chỉ dùng cho thực nghiệm.
3. **Giữ ràng buộc cốt lõi:** không gọi mạng trong lúc chạy từng đoạn ASR/LLM. Wikipedia, trích ứng viên và duyệt đều thuộc bước chuẩn bị; lúc chạy chính chỉ đọc gói đã lưu.
4. **Một hàm so khớp dùng chung:** bằng chứng được kiểm bằng đúng hàm mà `apply_rules` dùng (Task 8), nên biến thể đã duyệt chắc chắn khớp được khi chạy thật.

## Task 1 – Khung dự án, schema, config

**Mã:** FR-11, NFR-08, NFR-09, NFR-12 · **Phụ thuộc:** không

**File:** cấu trúc ở trên, `requirements.txt`, `.gitignore`, `.env.example`, `README.md`

**Giao diện:**

```python
load_config(path: Path) -> Config      # trộn đè lên config.yaml
validate_segments(segments: list[Segment]) -> None
class UserError(Exception): message_vi: str; hint_vi: str   # errors.py
```

**Chốt:**

- `config.yaml` chứa: `max_file_mb: 500`, `max_duration_min: 120`, `loudness_lufs: -16`, `asr.model`, `asr.backend`, `asr.prompt_max_chars: 400`, `glossary.use_asr/use_rule/use_llm/use_wiki`, `glossary.use_transcript: false` (thêm ở Task 13b; chỉ bật ở `c5.yaml` hoặc khi người dùng bật trong bước chuẩn bị), `glossary.fuzzy_threshold`, `llm.max_terms: 60`, `llm.max_retries: 2`, `subtitle.max_chars: 42`, `subtitle.max_lines: 2`, `wiki.max_pages: 2`, `wiki.max_candidates: 150`, `wiki.timeout_s: 15`, `wiki.auto_approve: false`, `transcript.max_candidates: 100`, `transcript.block_chars: 6000`, `transcript.max_examples: 3`, `transcript.max_doc_chars: 30000`, `transcript.max_doc_mb: 20` (thêm ở Task 13b), `seed`, `mode: web|experiment`.
- `.gitignore` loại `.env`, `results/`, cache và tệp tạm.

**Test phải pass:**

- `test_config_override`: file con chỉ đổi `glossary.use_rule` thì các khóa khác giữ mặc định.
- `test_config_unknown_key`: khóa gõ sai gây lỗi.
- `test_validate_segments`: `end <= start` hoặc `start` không tăng thì raise.

## Task 2 – Kiểm tra đầu vào và tiền xử lý âm thanh

**Mã:** FR-01–04, FR-14, FR-15, AT-01, AT-02 · **Phụ thuộc:** 1

**File:** `preprocess.py`, `tests/test_preprocess.py`

**Giao diện:**

```python
validate_input(path: Path, cfg: Config) -> float          # trả về độ dài (giây)
prepare_audio(path: Path, out_dir: Path, cfg: Config) -> Path   # wav 16 kHz mono
```

**Chốt:**

- Nhận .mp3, .wav, .m4a, .mp4 (không phân biệt hoa thường).
- Mỗi lỗi một `UserError` riêng: sai định dạng (liệt kê định dạng hỗ trợ), quá dung lượng, quá dài (nêu giới hạn), hỏng hoặc không có âm thanh (“không đọc được âm thanh”).
- Dùng `ffprobe` để kiểm tra và bộ lọc `loudnorm` để chuẩn hóa.

**Test phải pass** (tự sinh tệp mẫu bằng FFmpeg):

- 4 định dạng đều ra 16000 Hz, 1 kênh.
- `.txt`, tệp rác đổi tên `.mp3`, video không tiếng, tệp vượt ngưỡng: mỗi loại ra thông báo khác nhau.
- Âm lượng tích hợp của đầu ra nằm trong -16 ± 2 LUFS.

## Task 3 – ASR, chunk và cache thô

**Mã:** FR-16–21, AT-07 · **Phụ thuộc:** 1, 2

**File:** `asr.py`, `tests/test_asr.py`

**Giao diện:**

```python
class ASRBackend(Protocol):
    def transcribe(self, wav: Path, initial_prompt: str | None) -> list[Segment]: ...
get_backend(cfg: Config) -> ASRBackend
merge_chunks(chunks: list[tuple[float, list[Segment]]]) -> list[Segment]  # (offset, đoạn)
run_asr(wav: Path, cfg: Config, initial_prompt: str | None = None) -> list[Segment]
```

**Chốt:**

- Hai mô hình: faster-whisper và PhoWhisper, đổi chỉ bằng config. Gợi ý: chuyển PhoWhisper sang CTranslate2 để dùng chung code.
- Bật VAD sẵn có của faster-whisper (`vad_filter`), mốc trả về phải theo âm thanh gốc.
- Chunk có chồng lấn, ghép lại không lặp câu, đánh `id` liên tục.
- `words` được điền khi config bật.
- Chỉ ở `mode: experiment`: lưu ASR thô vào `results/`, khóa cache gồm hash âm thanh, mô hình, prompt và tham số. Với `mode: web` (khi dùng luồng chuẩn bị lĩnh vực mới ở Task 13b/15a): lượt ASR thô không prompt được lưu **trong thư mục phiên** (không vào `results/`), xóa cùng phiên khi `DELETE` hoặc quét quá hạn để sửa gói chạy lại không phải chạy lại lượt thô. Lượt chạy chính có prompt riêng nên dùng khóa cache khác; lượt thô không prompt trùng với ASR không prompt của C0 nên dùng chung được trong thực nghiệm.

**Test phải pass:**

- `test_merge_no_duplicate`: câu nằm ở vùng chồng lấn của 2 chunk chỉ xuất hiện một lần.
- `test_merge_offset`: mốc chunk 2 được cộng offset.
- `test_cache_hit`: lần hai không gọi backend; đổi prompt thì gọi lại.
- `test_silent_audio`: âm thanh toàn im lặng trả về `[]`, không lỗi.

**Kiểm tra tay:** một tệp 60 phút chạy xong; mốc câu cuối lệch không quá 0,5 giây.

## Task 4 – Phụ đề .srt và .vtt

**Mã:** FR-28–32, AT-09 · **Phụ thuộc:** 1

**File:** `subtitle.py`, `tests/test_subtitle.py`

**Giao diện:**

```python
@dataclass
class Cue: start: float; end: float; lines: list[str]
build_cues(segments: list[Segment], cfg: Config) -> list[Cue]
format_timestamp(seconds: float, sep: str) -> str
to_srt(cues: list[Cue]) -> str
to_vtt(cues: list[Cue]) -> str
```

**Chốt:**

- Tối đa 42 ký tự mỗi dòng, 2 dòng mỗi khối, không cắt giữa từ.
- Đoạn dài được tách, chia thời gian theo word timestamps nếu có, nếu không thì theo tỷ lệ ký tự. Nhắm 1–7 giây mỗi khối.
- Mốc tăng đơn điệu, không chồng lấn.
- Chỉ nhận đầu ra Luồng 1. Luồng 2 dùng kiểu `Paragraph` (Task 5) nên không truyền nhầm vào được.

**Test phải pass:**

- `format_timestamp(3661.5, ",") == "01:01:01,500"`.
- VTT bắt đầu bằng `WEBVTT` và dùng dấu chấm.
- Với đoạn 300 ký tự: mọi dòng ≤ 42, mỗi khối ≤ 2 dòng, nối lại đủ nguyên văn.
- Hai đoạn chồng nhau ở đầu vào cho ra cue không chồng.
- Một từ dài hơn 42 ký tự (URL) được giữ nguyên trên một dòng, không treo vòng lặp.

## Task 5 – Xuất bản đọc .txt và .docx

**Mã:** FR-33, FR-34 · **Phụ thuộc:** 1

**File:** `export.py`, thêm `Paragraph(start: float, end: float, text: str)` vào `schemas.py`

**Giao diện:**

```python
export_txt(paragraphs: list[Paragraph], path: Path) -> None
export_docx(paragraphs: list[Paragraph], title: str, path: Path) -> None
```

**Test phải pass:**

- Đọc lại .txt bằng UTF-8 giữ đúng “Đệ quy và ngăn xếp”.
- Mở lại .docx bằng python-docx: có tiêu đề và đúng số đoạn văn.

## Task 6 – Runner và CLI chạy thông đầu cuối

**Mã:** FR-20, FR-42, FR-47, NFR-01 · **Phụ thuộc:** 2–5

**File:** `runner.py`, `tests/test_runner.py`

**Giao diện:**

```python
@dataclass
class RunResult:
    raw: list[Segment]; processed: list[Segment]; paragraphs: list[Paragraph]
    replacements: list[Replacement]; warnings: list[str]
    files: dict[str, Path]; rtf: dict[str, float]
run_pipeline(input_path: Path, out_dir: Path, cfg: Config,
             terms: list[Term] | None = None,
             on_progress: Callable[[str, float], None] | None = None) -> RunResult
run_raw_pass(input_path: Path, out_dir: Path, cfg: Config) -> list[Segment]  # thêm cho bước chuẩn bị lĩnh vực mới (Task 13b)
```

CLI: `python runner.py bai.mp4 --config config.yaml --out results/demo`

**Chốt:**

- Chưa có LLM thì `processed = raw` và mỗi đoạn là một paragraph.
- Giai đoạn tiến độ: tiền xử lý, ASR, khớp luật, LLM, xuất tệp (Wikipedia và ASR thô/trích ứng viên thuộc bước chuẩn bị).
- `run_raw_pass`: chạy tiền xử lý rồi ASR **không prompt** với khóa cache gồm hash âm thanh, mô hình và tham số (lưu vào `results/` khi `mode: experiment`, hoặc trong thư mục phiên khi `mode: web`). Khi chạy chính sau bước chuẩn bị: nếu không có thuật ngữ nào được duyệt hoặc `glossary.use_asr=false`, tái sử dụng trực tiếp kết quả lượt thô để tránh chạy ASR hai lần vô ích.
- Ghi `metadata.json`: config, tên và phiên bản mô hình, seed, thời điểm, glossary dùng. Ghi RTF từng giai đoạn (tách riêng giai đoạn `"ASR thô"` khi có chạy lượt thô).

**Test phải pass:** chạy với `FakeASR` sinh đủ .srt, .vtt, .txt, .docx và `metadata.json`; `on_progress` được gọi cho từng giai đoạn. Bổ sung ở Task 13b/15a: `test_raw_pass_cache` (lần hai không gọi backend) và `test_raw_pass_session_cleanup` (`DELETE` xóa luôn lượt thô).

**Mốc 1:** chạy thật một bài 5 phút và mở phụ đề bằng VLC.

## Task 7 – Gói thuật ngữ và prompt ASR

**Mã:** FR-06, FR-07, FR-08, FR-11, AT-04, AT-05 · **Phụ thuộc:** 1

**File:** `glossary.py`, `tests/test_glossary_load.py`

**Giao diện:**

```python
load_glossary(path: Path) -> list[Term]
load_user_terms(path: Path) -> list[Term]            # .csv hoặc .txt
merge_terms(user: list[Term], builtin: list[Term], wiki: list[Term]) -> list[Term]
build_asr_prompt(terms: list[Term], max_chars: int = 400) -> str
```

**Chốt:**

- CSV có cột `term, variants, keep_english, vi_equivalent`; variants cách nhau bằng `|`. Đọc bằng `utf-8-sig`.
- Bỏ trống `keep_english` thì mặc định true. Với .txt, thuật ngữ không chứa chữ có dấu tiếng Việt được coi là ngoại ngữ (true).
- Trùng term (không phân biệt hoa thường): ưu tiên user, rồi builtin, rồi wiki.
- Chủ đề chưa có gói: thêm cảnh báo và chạy tiếp.
- Prompt ASR dùng dạng viết chuẩn, không cắt dở một thuật ngữ.

**Test phải pass:** CSV sai cột báo rõ cột thiếu; CSV có BOM (xuất từ Excel) đọc được; merge đúng ưu tiên; prompt ≤ 400 ký tự và giữ nguyên “Python”.

**Nối vào runner:** `use_asr` bật thì truyền prompt vào `run_asr`.

## Task 8 – Khớp luật fuzzy

**Mã:** FR-09, FR-12 · **Phụ thuộc:** 6, 7

**File:** `glossary.py`, `tests/test_glossary_match.py`

**Giao diện:**

```python
strip_diacritics(text: str) -> str
apply_rules(segments: list[Segment], terms: list[Term], threshold: float)
    -> tuple[list[Segment], list[Replacement]]
```

**Chốt:**

- So khớp không dấu, không phân biệt hoa thường, theo ranh giới từ, ưu tiên cụm dài trước.
- Xử lý riêng `đ` thành `d` (NFD không tách được ký tự này).
- Biến thể dưới 5 ký tự chỉ khớp tuyệt đối.
- Thay bằng `term`, không thay bằng `vi_equivalent` khi `keep_english=true`.
- Giữ dấu câu và mốc thời gian; ghi log thay thế ra JSON.

**Test phải pass:**

- “hoc may” → “học máy”; “pai thon” → “Python”; “ây pi ai” → “API”; “ô vơ phít tinh” → “overfitting”.
- Đầu vào dạng NFD cho cùng kết quả với NFC.
- “pai thon,” thành “Python,”.
- Ít nhất 20 câu tiếng Việt thông thường không bị sửa.

## Task 9 – Dựng gói thuật ngữ CNTT

**Mã:** DR-08 · **Phụ thuộc:** 7, 8

**File:** `glossaries/cntt.json`, `tests/test_glossary_data.py`

**Chốt:**

- 150–300 thuật ngữ, kèm biến thể phiên âm và `keep_english`.
- AI được đề xuất, nhưng **bạn phải duyệt từng mục** trước khi commit.
- Chỉ bổ sung biến thể lỗi thật từ tập dev, không bao giờ từ tập test.

**Test phải pass:** đúng schema; 150–300 mục; không trùng term; không có biến thể trỏ về 2 term khác nhau.

## Task 10 – LLM client, Luồng 1 và kiểm tra ràng buộc

**Mã:** FR-10, FR-22, FR-23, FR-25, FR-27, FR-48, NFR-07, NFR-13, AT-08 · **Phụ thuộc:** 6, 7

**File:** `llm_client.py`, `llm_postprocess.py`, `tests/test_llm_flow1.py`

**Giao diện:**

```python
class LLMClient(Protocol):
    def complete(self, system: str, prompt: str) -> str: ...
class CachedLLM:  # khóa = hash(system + prompt + model)
select_terms(text: str, terms: list[Term], limit: int = 60) -> list[Term]
validate_batch(source: list[Segment], output: list[dict], terms: list[Term]) -> dict[int, str]  # id lỗi -> lý do
run_flow1(segments: list[Segment], terms: list[Term], llm: LLMClient, cfg: Config)
    -> tuple[list[Segment], list[str]]
```

**Chốt:**

- LLM chỉ nhận và trả JSON `[{id, text}]`; `start/end` luôn lấy từ đầu vào.
- Prompt cấm dịch thuật ngữ `keep_english`, cấm thêm thông tin; có tóm tắt khối trước.
- Kiểm tra số đoạn, id, lệch số từ. Thay phiên âm bằng thuật ngữ hoặc chuẩn hóa chữ số không tính là lệch.
- Gọi lại tối đa 2 lần (tổng 3 lần), sau đó đoạn lỗi quay về bản trước LLM.
- Lỗi mạng, API hoặc hết hạn mức: giữ ASR, trả bản chưa qua LLM kèm cảnh báo.

**Test phải pass** (với `FakeLLM`): thiếu đoạn, sai id, JSON hỏng, đoạn 10 từ trả về 13 từ đều fallback; trả về 12 từ được nhận; JSON bọc trong rào ``` vẫn đọc được; client ném lỗi không làm crash; mốc không đổi. Thay phiên âm bằng thuật ngữ hoặc chuẩn hóa chữ số không bị fallback. `mode: web` không ghi cache LLM ra đĩa.

## Task 11 – Luồng 2: bản đọc

**Mã:** FR-24, FR-25, FR-26 · **Phụ thuộc:** 5, 10

**Giao diện:**

```python
run_flow2(segments: list[Segment], terms: list[Term], llm: LLMClient,
          mode: Literal["verbatim", "smooth"]) -> tuple[list[Paragraph], list[str]]
```

**Chốt:**

- `smooth`: bỏ từ đệm vô nghĩa và lặp từ, chia đoạn văn. Không xóa máy móc chữ “là”, “thì”, “mà” khi chúng có nghĩa.
- `verbatim`: chỉ sửa dấu câu và chính tả.
- Khối có chồng lấn, truyền tóm tắt khối trước, khử trùng lặp khi ghép.
- Khối lỗi thì dùng văn bản Luồng 1.

**Test phải pass:** không lặp câu ở ranh giới khối; prompt `verbatim` không yêu cầu xóa từ đệm; LLM lỗi vẫn ra paragraph.

**Kiểm tra tay:** rà 10 đoạn mỗi bài, không bịa và không dịch thuật ngữ.

## Task 12 – Tóm tắt, mục lục, câu hỏi ôn tập

**Mã:** FR-35, FR-36, FR-37 · **Phụ thuộc:** 11

**File:** `summarize.py`, `tests/test_summarize.py`

**Giao diện:**

```python
summarize(paragraphs: list[Paragraph], duration: float, terms: list[Term], llm: LLMClient) -> Summary
# Summary(overall: str, sections: list[Section], keywords: list[str], questions: list[str])
# Section(start: float, title: str, note: str, detail: str)
```

**Test phải pass:** mốc mục lục ngoài `[0, duration]` bị loại, còn lại tăng dần; JSON hỏng trả `Summary` rỗng kèm cảnh báo; bài từ 30 phút yêu cầu ít nhất 5 câu hỏi.

**Mốc 2:** chạy thật một bài CNTT, so C0 với đủ 3 điểm glossary.

## Task 13 – Tra cứu Wikipedia

**Mã:** FR-55–58, FR-61, FR-62, FR-65, NFR-14, NFR-15, NFR-18, AT-15, AT-17, AT-18 · **Phụ thuộc:** 7

**File:** `wiki_terms.py`, `tests/test_wiki_terms.py`

**Giao diện:**

```python
fetch_candidates(topic: str, cfg: Config, session=None) -> tuple[list[Term], list[str]]  # (ứng viên, cảnh báo)
```

**Chốt:**

- MediaWiki API tiếng Việt: tìm tối đa 2 trang, lấy liên kết, xếp hạng theo tần suất trong trang nguồn.
- Loại trang danh sách, thể loại, số, năm, tên quá 4 từ; giữ tối đa 150.
- Lấy tên tiếng Anh qua `langlinks` thành ứng viên riêng, `keep_english=true`.
- Bỏ phần trong ngoặc; sinh biến thể không dấu.
- Gọi tuần tự, `User-Agent` có liên hệ thật, timeout 15 giây, cache đĩa theo (URL, tham số), có cờ tắt cache.
- Mỗi mục có nguồn, trang, ngày tra cứu và ghi chú CC BY-SA.

**Test phải pass** (HTTP giả): lọc đúng; “Python (ngôn ngữ lập trình)” → “Python”; “Học máy” có biến thể “hoc may”; lần hai không gọi mạng; timeout trả `[]` kèm cảnh báo “chưa dùng được thuật ngữ từ Wikipedia”.

## Task 13b – Trích ứng viên từ bản thô và tài liệu

**Mã:** cần bổ sung mã FR/NFR/AT vào SRS · **Phụ thuộc:** 3, 6, 7, 8, 10 (làm song song được với Task 13)

**File:** `transcript_terms.py`, `tests/test_transcript_terms.py` (cập nhật thêm `VariantEvidence`, `Candidate` vào `schemas.py`, khóa `glossary.use_transcript` & `transcript.*` vào `config.yaml`/`config.py`, và `run_raw_pass` vào `runner.py`)

**Giao diện:**

```python
extract_doc_text(path: Path, max_chars: int) -> str                  # .txt, .md, .pdf
extract_candidates(raw: list[Segment], topic: str | None, doc_text: str | None,
                   existing: list[Term], llm: LLMClient, cfg: Config)
    -> tuple[list[Candidate], list[str]]                              # (ứng viên, cảnh báo)
```

**Chốt:**

- `extract_doc_text` đọc `.txt`, `.md`, `.pdf` (dùng `pypdf`, ghim phiên bản trong `requirements.txt`), chuẩn hóa NFC và cắt tối đa `max_chars`. Với PDF quét ảnh không trích được chữ phải báo `UserError` tiếng Việt rõ ràng, không im lặng trả chuỗi rỗng.
- Chia `raw` thành khối theo `transcript.block_chars` (6000), mỗi đoạn kèm `id`. LLM chỉ nhận và trả JSON: `[{term, keep_english, variants: [{text, segment_id}]}]`.
- Prompt: chỉ đề xuất thuật ngữ **xuất hiện trong văn bản được đưa**; mỗi biến thể phải trích từ đúng đoạn có `segment_id`; cấm tự thêm biến thể không thấy trong bản thô; cấm dịch thuật ngữ `keep_english`.
- **Kiểm bằng chứng:** với mỗi biến thể, dùng đúng hàm so khớp của Task 8 (`apply_rules` / lõi khớp luật trong `glossary.py`) trên đoạn `segment_id`; biến thể không khớp bị loại. Ứng viên được giữ nếu có **ít nhất 1 biến thể hợp lệ**, **hoặc** chính `term` chuẩn xuất hiện trực tiếp trong `raw` / `doc_text` (để không bỏ sót thuật ngữ ngoại ngữ đã nhận dạng đúng cần đưa vào prompt ASR/LLM); ngược lại loại hẳn.
- Tính `match_count` trên toàn bản thô. Nếu biến thể khớp thêm từ 3 đoạn trở lên ngoài các `segment_id` bằng chứng thì gắn cờ `"khớp nhiều đoạn"` để người duyệt chú ý, **không tự loại** (thuật ngữ thật cũng lặp nhiều lần).
- Giữ tối đa `transcript.max_examples` (3) bằng chứng mỗi biến thể và tổng số ứng viên ≤ `transcript.max_candidates` (100). Bỏ ứng viên trùng `term` (không phân biệt hoa thường) với `existing`; chỉ giữ biến thể mới nếu thuật ngữ đã có.
- Chạy qua `CachedLLM`; `mode: web` không ghi cache LLM ra đĩa. Tài liệu chỉ cho LLM thấy như ngữ cảnh gợi ý thuật ngữ, không dùng làm bằng chứng biến thể.
- Lỗi LLM hoặc JSON hỏng: trả `[]` kèm cảnh báo, luồng chính vẫn chạy.

**Test phải pass** (`FakeLLM`):

- Biến thể không có trong đoạn `segment_id` bị loại; biến thể có thật được giữ kèm `sentence`/`replaced` đúng.
- Thuật ngữ chuẩn xuất hiện nguyên văn trong `raw`/`doc_text` (không có biến thể sai) vẫn được giữ; thuật ngữ bịa không có trong cả `raw` lẫn `doc_text` bị loại.
- `status` của mọi ứng viên là `unverified`.
- Term trùng `existing` bị bỏ; biến thể mới của term đã có được giữ.
- Ứng viên có từ 3 đoạn khớp ngoài bằng chứng trở lên được gắn cờ `"khớp nhiều đoạn"`.
- JSON hỏng, client ném lỗi: trả `[]` kèm cảnh báo, không crash.
- Không khối nào vượt `block_chars`; số ứng viên ≤ `max_candidates`.
- Chặn socket vẫn chạy được (chỉ `FakeLLM`, không mạng nào khác).
- PDF quét ảnh / không có lớp văn bản báo `UserError` rõ ràng.
- Log không chứa văn bản bài giảng.

**Kiểm tay:** rà 20 ứng viên trên một bài ngoài CNTT, ghi tỷ lệ biến thể sai.

## Task 14 – Duyệt, lưu gói Wikipedia/lĩnh vực mới, gợi ý biến thể

**Mã:** FR-54, FR-59, FR-60, FR-63, FR-64, FR-67 · **Phụ thuộc:** 10, 13, 13b

**File:** `wiki_terms.py`, `tests/test_wiki_save.py`

**Giao diện:**

```python
save_wiki_glossary(topic: str, approved: list[Term], dir: Path) -> Path
merge_candidates(wiki: list[Term], doc_and_raw: list[Candidate]) -> list[Candidate]
save_domain_glossary(domain: str, approved: list[Term], dir: Path) -> Path
build_variant_prompt(terms: list[Term]) -> str
suggest_variants(terms: list[Term], llm: LLMClient) -> dict[str, list[str]]  # chỉ là đề xuất
```

**Chốt:**

- Đề tài trống thì bỏ qua tra cứu Wikipedia; chỉ mục được chọn mới vào gói; `auto_approve` chỉ dùng cho thực nghiệm; prompt biến thể chỉ gửi thuật ngữ tiếng Anh còn thiếu. FR-67 (dự phòng Wikipedia tiếng Anh) là tùy chọn.
- `merge_candidates`: gộp ba nguồn (`wiki`, `doc`, `asr_raw`) vào một danh sách `Candidate` thống nhất (mọi mục ban đầu có `status="unverified"`, giữ rõ `term.source`). Khi trùng `term` (không phân biệt hoa thường): ưu tiên giữ `Term` chuẩn từ `wiki` (kèm siêu dữ liệu nguồn CC BY-SA) và **gắn thêm** các biến thể + `evidence` đã kiểm chứng từ `doc_and_raw`.
- `save_domain_glossary`: nếu gói cùng tên đã có thì **gộp theo luật ưu tiên của `merge_terms`**, không ghi đè im lặng. File lưu ra tuyệt đối không chứa câu bằng chứng (`sentence`/`replaced`).
- Tên đề tài / tên lĩnh vực chứa `/` hoặc `..` không ghi ra ngoài thư mục.
- `suggest_variants` giữ nguyên, vẫn chỉ là đề xuất chưa duyệt.

**Test phải pass:** file lưu ra nạp lại được bằng `load_glossary`; tên đề tài/lĩnh vực chứa `/` hoặc `..` không ghi ra ngoài thư mục; đề xuất chưa duyệt không đổi `Term`; gộp ba nguồn giữ siêu dữ liệu Wikipedia kèm biến thể/bằng chứng từ bản thô; gói trùng tên được gộp chứ không mất mục cũ; file lưu không chứa văn bản bài giảng.

## Task 15a – API backend FastAPI

**Mã:** FR-02, FR-05, FR-42–44, NFR-07, NFR-08, AT-13 · **Phụ thuộc:** 6–14

**File:** `main.py`, `routes.py`, `api_schemas.py`, `jobs.py`, `session.py`, `tests/test_api.py`

**Giao diện** (mọi đường dẫn bắt đầu bằng `/api`):

```text
GET    /domains
POST   /sessions                     -> {session_id}
POST   /sessions/{id}/file           (multipart) -> {duration}
POST   /sessions/{id}/terms          (.csv/.txt)
POST   /sessions/{id}/doc            (multipart .txt/.md/.pdf) -> {chars}
POST   /sessions/{id}/prepare        {topic, use_wiki, use_transcript}   # chạy nền thống nhất: Wikipedia và/hoặc ASR thô -> trích ứng viên
GET    /sessions/{id}/candidates     -> {candidates, warnings}
POST   /sessions/{id}/glossary       {domain, approved_terms}            # tùy chọn lưu gói để dùng lại
POST   /sessions/{id}/run            {domain, skip, keep_original=true, approved_terms, read_mode}
GET    /sessions/{id}/status         -> {stage, progress, error}
GET    /sessions/{id}/result
GET    /sessions/{id}/audio
PUT    /sessions/{id}/edits          {segments, paragraphs}
GET    /sessions/{id}/files/{format} (txt, docx, srt, vtt)
DELETE /sessions/{id}
```

**Chốt:**

- Thống nhất bước chuẩn bị qua một endpoint `POST /sessions/{id}/prepare` (chỉ bật Wikipedia, chỉ bật trích bản thô, hoặc cả hai) dùng chung hàng đợi chạy nền "mỗi lúc một việc" với `run`; thêm các giai đoạn vào `status`: `"tra cứu Wikipedia"`, `"ASR thô"`, `"trích thuật ngữ"`.
- `run` bị từ chối nếu người dùng chưa chọn `domain`, không gửi `approved_terms` và cũng không đặt `skip=true`: server tự kiểm tra, không chỉ dựa vào giao diện.
- `POST /sessions/{id}/glossary` chỉ gọi khi người dùng muốn lưu gói vào `glossaries/` để dùng lại; người dùng vẫn chạy `run` với `approved_terms` ngay cả khi không lưu gói.
- `candidates` trả bằng chứng (`sentence`, `replaced`) chỉ cho phiên đang mở; gọi trước khi `prepare` xong trả lỗi rõ ràng; không ghi văn bản bài giảng vào log.
- Tải lên tệp âm thanh (dừng khi vượt `max_file_mb`, mặc định 500 MB) và tệp tài liệu (dừng khi vượt `transcript.max_doc_mb`, mặc định 20 MB) ghi dần ra đĩa; xóa cùng phiên.
- Lỗi trả `{message_vi, hint_vi}`, không có stack trace.
- Endpoint audio hỗ trợ HTTP Range để tua được.
- Chỉ lắng nghe ở `127.0.0.1`. `session_id` là UUID.
- Giữ tệp phiên (gồm âm thanh, tài liệu và lượt ASR thô) khi đang xem lại; xóa khi `DELETE` hoặc tải tệp mới; quét phiên quá hạn lúc khởi động và định kỳ.

**Test phải pass** (`TestClient`, `FakeASR`, `FakeLLM`): đi trọn luồng đến khi tải được .srt; đi trọn luồng `file → prepare → candidates → glossary → run`; chạy `run` với `approved_terms` mà không lưu gói vẫn hợp lệ; `candidates` gọi trước khi `prepare` xong trả lỗi rõ ràng; `run` thiếu cả `domain`/`approved_terms`/`skip` bị từ chối; audio trả 206 khi gửi Range; `DELETE` xóa sạch thư mục (gồm cả tài liệu và lượt ASR thô); phiên đang dùng không bị quét; log không chứa văn bản bài giảng.

## Task 15b – Web React: tải tệp đến chạy chuyển đổi

**Mã:** FR-05, FR-38, FR-42–44, FR-54, FR-59, NFR-10 · **Phụ thuộc:** 15a

**File:** `Frontend/src/api/client.ts`, `pages/Wizard.tsx`, `components/`

**Công nghệ:** Vite, React, TypeScript, Tailwind CSS, Vitest, Testing Library.

**Giao diện dễ dùng:**

- Luồng 5 bước có thanh chỉ bước: Tải tệp → Chủ đề (kèm tài liệu tùy chọn) → **Chuẩn bị** (tiến độ `prepare`) → **Duyệt thuật ngữ** (bỏ qua bước Chuẩn bị và Duyệt nếu bỏ qua cả đề tài Wikipedia lẫn phát hiện thuật ngữ) → Chuyển đổi.
- Mỗi màn hình một nút chính. Kéo thả tệp hoặc bấm chọn; hiện tiến độ tải.
- Thông báo quyền riêng tư đặt trước ô tải tệp, nói rõ nội dung bản ghi và tài liệu sẽ được gửi tới dịch vụ LLM ở bước chuẩn bị (khi bật phát hiện thuật ngữ).
- Chủ đề chọn bằng thẻ lớn: chọn lĩnh vực có sẵn, nhập đề tài mới, hoặc “Bỏ qua”; “Giữ nguyên thuật ngữ gốc” bật sẵn. Ô “Phát hiện thuật ngữ từ chính bản ghi” tự động bật sẵn khi lĩnh vực chưa có gói.
- Thuật ngữ riêng và ô tải tài liệu nằm trong mục “Tùy chọn thêm” thu gọn.
- Bảng duyệt có cột: thuật ngữ, nguồn, biến thể, trạng thái. Mục `unverified` hiện câu gốc (`sentence`), câu sau khi thay (`replaced`), số đoạn khớp (`match_count`) và cờ cảnh báo. **Mục từ bản thô (`asr_raw`) không tick sẵn.** “Chọn tất cả” có lọc theo nguồn để tick nhanh nhóm đã tin cậy (ví dụ Wikipedia) mà không kéo theo nhóm chưa kiểm chứng. Có ô “Lưu thành gói để dùng lại” kèm tên gói.
- Tiến độ ghi tên giai đoạn bằng tiếng Việt; lỗi nói rõ cách xử lý và có nút thử lại.
- Dùng được bằng bàn phím và trên màn hình hẹp.

**Chốt:** khi phát triển, Vite proxy `/api` sang FastAPI. Khi dùng thật, FastAPI phục vụ `../Frontend/dist`, người dùng chỉ chạy một lệnh. Ghim phiên bản bằng `package-lock.json`.

**Test phải pass:** nút bắt đầu bị khóa khi chưa chọn chủ đề hay bỏ qua; tùy chọn giữ thuật ngữ gốc mặc định bật; bỏ qua đề tài và phát hiện thuật ngữ thì không gọi `/prepare`; mục `asr_raw` không được tick sẵn; “Chọn tất cả” theo nguồn không chọn nhóm khác; câu gốc và câu sau thay hiển thị đúng; lỗi từ API hiện `message_vi` và `hint_vi`.

## Task 16 – Web React: xem lại, sửa, tải xuống

**Mã:** FR-12, FR-39–41, AT-11, AT-14 · **Phụ thuộc:** 12, 15b

**File:** `Frontend/src/pages/Review.tsx`, `components/`, `routes.py`

**Chốt:**

- Trình phát âm thanh ghim trên cùng. Bấm câu hoặc mục lục thì đặt `audio.currentTime`, sai số ≤ 0,5 giây; câu đang phát được tô sáng.
- Hai cột ASR gốc và đã xử lý, căn theo `id`; màn hình hẹp thì xếp chồng.
- Tab: Phụ đề, Bản đọc, Tóm tắt và mục lục, Thuật ngữ đã thay.
- Sửa trực tiếp, bấm “Lưu” rồi tải về; cảnh báo khi rời trang mà chưa lưu.
- Sửa phụ đề thì sinh lại .srt/.vtt; bản đọc sửa riêng cho .txt/.docx.
- Nút “Kết thúc phiên” gọi `DELETE`.

**Test phải pass:** bấm câu đặt đúng `currentTime`; tệp tải về chứa nội dung đã sửa; mốc thời gian không đổi.

**Mốc 3:** nhờ một người không rành kỹ thuật dùng thử trọn luồng.

## Task 17 – Bộ chỉ số đánh giá

**Mã:** FR-46, NFR-02–06, NFR-17, AT-10, AT-20 · **Phụ thuộc:** 1

**File:** `eval/wer.py`, `term_accuracy.py`, `timing.py`, `rouge_vi.py`, `tests/test_metrics.py`

**Giao diện:**

```python
compute_wer(ref: str, hyp: str) -> float
term_scores(ref: str, hyp: str, gold: list[str], vocabulary: list[str]) -> dict  # wrong, precision, recall, f1
timing_error(ref: list[Segment], hyp: list[Segment]) -> float   # giây, trung bình
rouge_vi(ref: str, hyp: str) -> dict                            # rouge1, rougeL
```

**Chốt:** WER chuẩn hóa NFC, chữ thường, bỏ dấu câu. Số thuật ngữ sai = thiếu + thừa, với cùng một `vocabulary` cho mọi cấu hình. ROUGE tách từ bằng underthesea; nếu dùng `rouge-score` phải thay tokenizer mặc định vì nó làm hỏng chữ có dấu.

**Test phải pass:** mỗi hàm có ví dụ tính tay; hai chuỗi giống nhau cho WER 0 và ROUGE 1.

## Task 18 – Thực nghiệm C0–C5

**Mã:** FR-11, FR-45–47, FR-66, NFR-09, NFR-16, AT-06, AT-12, AT-19 · **Phụ thuộc:** 8, 10, 13b, 14, 17, D

**File:** `eval/run_experiments.py`, `configs/c0.yaml` đến `c5.yaml`

**Lệnh:** `python -m eval.run_experiments --split test`

**Bảng ma trận cấu hình C0–C5:**

| Cấu hình | `use_asr` | `use_rule` | `use_llm` | `use_wiki` | `use_transcript` | Nguồn thuật ngữ |
| --- | --- | --- | --- | --- | --- | --- |
| **C0** | false | false | false | false | false | Không glossary (LLM vẫn chạy không nhận danh sách thuật ngữ) |
| **C1** | true | false | false | false | false | Gói dựng sẵn (nếu lĩnh vực có gói) |
| **C2** | true | true | false | false | false | Gói dựng sẵn |
| **C3** | true | true | true | false | false | Gói dựng sẵn |
| **C4** | true | true | true | true | false | C3 + gói `glossaries/wiki_<đề tài>.json` lưu cố định (không gọi mạng) |
| **C5** | true | true | true | false | true | C3 + ứng viên từ bản ASR thô tự duyệt (tách riêng với C4; với bài ngoài CNTT chưa có gói thì C3 trống nên C5 đo trực tiếp khả năng tự dựng gói) |

**Chốt:**

- **C5** chỉ tự duyệt các ứng viên đã qua kiểm bằng chứng (`auto_approve` chỉ ở thực nghiệm). Không kèm gói Wikipedia để tách riêng đóng góp của nguồn bản thô khỏi C4.
- **Không rò rỉ dữ liệu:** đầu vào của `extract_candidates` ở C5 chỉ gồm bản ASR thô, tuyệt đối không gồm bản chép tay chuẩn hay danh sách thuật ngữ gán nhãn. Báo cáo ghi rõ C5 là "tự duyệt" (ước lượng); nếu có thời gian thêm một lượt duyệt tay trên tập dev để đối chiếu.
- Cấu hình dùng chung prompt ASR thì dùng chung ASR thô; C5 dùng chung lượt ASR thô không prompt với C0.
- Xuất `.csv` và `.json` (WER, số thuật ngữ sai, P/R/F1, lệch mốc, RTF gồm cả `"ASR thô"` ở C5, ROUGE-1, ROUGE-L), kèm metadata và chi phí API ước tính.

**Test phải pass:** chạy giả sinh đủ 6 dòng (C0–C5); chạy hai lần cho kết quả giống nhau; C4 chạy được khi chặn socket; C5 chạy được khi chặn socket trừ `FakeLLM`; `extract_candidates` không nhận tham chiếu chuẩn (kiểm bằng chữ ký hàm và dữ liệu truyền vào).

## Task 19 – Nghiệm thu và đóng gói

**Mã:** AT-01–20, NFR-10–12 · **Phụ thuộc:** tất cả

- Lập bảng `docs/acceptance.md`: mỗi AT ghi cách kiểm, kết quả, bằng chứng.
- Thêm AT cho luồng lĩnh vực mới: tải bản ghi ngoài CNTT chưa có gói sẵn → dựng và lưu gói → chạy lại bản ghi khác cùng lĩnh vực bằng gói đã lưu → kiểm tra không phát sinh gọi mạng ở bước chạy chính.
- Chạy trên Windows và Linux; mở phụ đề bằng VLC, YouTube và trình phát HTML5.
- Quét mã tìm khóa API; kiểm tra thư mục tạm và log.
- README: cài đặt, chạy web, chạy thực nghiệm, chạy trên Colab.

## Task D – Dữ liệu (người làm, bắt đầu ngay)

**Mã:** DR-01–07

- [ ] Chọn 3–5 bài giảng có nguồn và quyền sử dụng rõ ràng, ít nhất 3 bài CNTT và **ít nhất 1 bài ngoài CNTT** (ví dụ kinh tế, đưa vào tập test) để đo khả năng tổng quát hóa.
- [ ] Mỗi bài chép tay một đoạn 10–15 phút, câu 3–10 giây, giữ từ đệm và thuật ngữ gốc.
- [ ] Gán danh sách thuật ngữ cho từng đoạn, độc lập với glossary.
- [ ] Viết tóm tắt chuẩn cho từng bài.
- [ ] Chốt `data/splits.json` (dev và test) và bảng thống kê bộ dữ liệu.

## Rủi ro mở rộng (lĩnh vực mới)

- **RTF tăng** vì ASR hai lượt: cần đo và ghi riêng giai đoạn `"ASR thô"` trong `metadata.json`.
- **Quyền riêng tư (NFR-08):** văn bản bản ghi và tài liệu đi qua dịch vụ LLM ở bước chuẩn bị; giao diện phải thông báo rõ trước khi tải tệp và kiểm tra lại phạm vi NFR-08 trong SRS.
- **PDF quét ảnh** không trích được chữ: `extract_doc_text` phải báo `UserError` rõ ràng, không im lặng trả chuỗi rỗng.
- **Chất lượng biến thể do LLM đề xuất:** số liệu kiểm tay ở Task 13b và kết quả C5 sẽ làm căn cứ xem có cần siết thêm ngưỡng khớp tuyệt đối (ví dụ nâng từ dưới 5 ký tự) hay không.

## Làm sau nếu còn thời gian

- FR-53: gói `kinh_te.json` tối thiểu 100 thuật ngữ đã duyệt (nên có).
- FR-49 hỏi đáp trên bài giảng, FR-50 forced alignment, FR-51 FFmpeg.wasm, FR-52 dịch phụ đề (tùy chọn).
