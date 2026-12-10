# Đặc tả triển khai – Đề tài 6

Bổ sung cho SRS v1.3, không thay thế SRS. Quy tắc làm việc nằm trong `rule.md`.

## Bản đồ task

| Giai đoạn | Task | Kết quả |
| --- | --- | --- |
| 0. Nền móng | 1 | Khung dự án, schema, config |
| 1. Luồng lõi | 2–6 | Âm thanh ra .srt, .vtt, .txt, .docx bằng CLI |
| 2. Thuật ngữ | 7–9 | Gói CNTT, prompt ASR, khớp luật |
| 3. LLM | 10–12 | Hai luồng hậu xử lý, tóm tắt, mục lục |
| 4. Wikipedia | 13–14 | Ứng viên thuật ngữ có duyệt |
| 5. Giao diện | 15a, 15b, 16 | FastAPI + web Vite React tiếng Việt |
| 6. Đánh giá | 17–19 | Chỉ số, C0–C4, nghiệm thu |
| Song song | D | Dữ liệu gán nhãn (người làm, bắt đầu ngay) |

Task 4, 5 và 7 chỉ phụ thuộc Task 1 nên có thể làm song song. Task 13 cũng vậy, sau khi có Task 7.

## Hợp đồng dữ liệu

Cấu trúc thư mục:

```text
Backend/   config.py config.yaml errors.py schemas.py preprocess.py glossary.py
           asr.py wiki_terms.py llm_client.py llm_postprocess.py subtitle.py
           export.py summarize.py runner.py
           main.py routes.py api_schemas.py jobs.py session.py
           eval/     wer.py term_accuracy.py timing.py rouge_vi.py run_experiments.py
           configs/  c0.yaml … c4.yaml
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
    vi_equivalent: str | None = None; source: str = "builtin"  # builtin | user | wiki
    source_title: str | None = None; source_page: str | None = None
    retrieved_at: str | None = None; score: float | None = None
@dataclass
class Replacement: segment_id: int; original: str; replaced: str; score: float
```

File glossary: `{"domain": "cntt", "terms": [<Term>, …]}`.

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

- `config.yaml` chứa: `max_file_mb: 500`, `max_duration_min: 120`, `loudness_lufs: -16`, `asr.model`, `asr.backend`, `asr.prompt_max_chars: 400`, `glossary.use_asr/use_rule/use_llm/use_wiki`, `glossary.fuzzy_threshold`, `llm.max_terms: 60`, `llm.max_retries: 2`, `subtitle.max_chars: 42`, `subtitle.max_lines: 2`, `wiki.max_pages: 2`, `wiki.max_candidates: 150`, `wiki.timeout_s: 15`, `wiki.auto_approve: false`, `seed`, `mode: web|experiment`.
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
- Chỉ ở `mode: experiment`: lưu ASR thô vào `results/`, khóa cache gồm hash âm thanh, mô hình, prompt và tham số.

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
```

CLI: `python runner.py bai.mp4 --config config.yaml --out results/demo`

**Chốt:**

- Chưa có LLM thì `processed = raw` và mỗi đoạn là một paragraph.
- Giai đoạn tiến độ: tiền xử lý, ASR, khớp luật, LLM, xuất tệp (Wikipedia thuộc bước chuẩn bị).
- Ghi `metadata.json`: config, tên và phiên bản mô hình, seed, thời điểm, glossary dùng. Ghi RTF từng giai đoạn.

**Test phải pass:** chạy với `FakeASR` sinh đủ .srt, .vtt, .txt, .docx và `metadata.json`; `on_progress` được gọi cho từng giai đoạn.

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

## Task 14 – Duyệt, lưu gói Wikipedia, gợi ý biến thể

**Mã:** FR-54, FR-59, FR-60, FR-63, FR-64, FR-67 · **Phụ thuộc:** 10, 13

**Giao diện:**

```python
save_wiki_glossary(topic: str, approved: list[Term], dir: Path) -> Path
build_variant_prompt(terms: list[Term]) -> str
suggest_variants(terms: list[Term], llm: LLMClient) -> dict[str, list[str]]  # chỉ là đề xuất
```

**Chốt:** đề tài trống thì bỏ qua tra cứu; chỉ mục được chọn mới vào gói; `auto_approve` chỉ dùng cho thực nghiệm; prompt biến thể chỉ gửi thuật ngữ tiếng Anh còn thiếu. FR-67 (dự phòng Wikipedia tiếng Anh) là tùy chọn.

**Test phải pass:** file lưu ra nạp lại được bằng `load_glossary`; tên đề tài chứa `/` hoặc `..` không ghi ra ngoài thư mục; đề xuất chưa duyệt không đổi `Term`.

## Task 15a – API backend FastAPI

**Mã:** FR-02, FR-05, FR-42–44, NFR-07, NFR-08, AT-13 · **Phụ thuộc:** 6–14

**File:** `main.py`, `routes.py`, `api_schemas.py`, `jobs.py`, `session.py`, `tests/test_api.py`

**Giao diện** (mọi đường dẫn bắt đầu bằng `/api`):

```text
GET    /domains
POST   /sessions                     -> {session_id}
POST   /sessions/{id}/file           (multipart) -> {duration}
POST   /sessions/{id}/terms          (.csv/.txt)
POST   /sessions/{id}/wiki           {topic} -> {candidates, warnings}
POST   /sessions/{id}/run            {domain, skip, keep_original=true, approved_terms, read_mode}
GET    /sessions/{id}/status         -> {stage, progress, error}
GET    /sessions/{id}/result
GET    /sessions/{id}/audio
PUT    /sessions/{id}/edits          {segments, paragraphs}
GET    /sessions/{id}/files/{format} (txt, docx, srt, vtt)
DELETE /sessions/{id}
```

**Chốt:**

- `run` bị từ chối nếu chưa chọn chủ đề và cũng không `skip`: server tự kiểm tra, không chỉ dựa vào giao diện.
- Chuyển đổi chạy nền, mỗi lúc một việc.
- Tải lên ghi dần ra đĩa, dừng khi vượt 500 MB.
- Lỗi trả `{message_vi, hint_vi}`, không có stack trace.
- Endpoint audio hỗ trợ HTTP Range để tua được.
- Chỉ lắng nghe ở `127.0.0.1`. `session_id` là UUID.
- Giữ tệp phiên khi đang xem lại; xóa khi `DELETE` hoặc tải tệp mới; quét phiên quá hạn lúc khởi động và định kỳ.

**Test phải pass** (`TestClient`, `FakeASR`, `FakeLLM`): đi trọn luồng đến khi tải được .srt; `run` thiếu chủ đề bị từ chối; audio trả 206 khi gửi Range; `DELETE` xóa sạch thư mục; phiên đang dùng không bị quét; log không chứa văn bản bài giảng.

## Task 15b – Web React: tải tệp đến chạy chuyển đổi

**Mã:** FR-05, FR-38, FR-42–44, FR-54, FR-59, NFR-10 · **Phụ thuộc:** 15a

**File:** `Frontend/src/api/client.ts`, `pages/Wizard.tsx`, `components/`

**Công nghệ:** Vite, React, TypeScript, Tailwind CSS, Vitest, Testing Library.

**Giao diện dễ dùng:**

- 4 bước có thanh chỉ bước: Tải tệp → Chủ đề → Duyệt thuật ngữ (bỏ qua nếu không nhập đề tài) → Chuyển đổi.
- Mỗi màn hình một nút chính. Kéo thả tệp hoặc bấm chọn; hiện tiến độ tải.
- Thông báo quyền riêng tư đặt trước ô tải tệp.
- Chủ đề chọn bằng thẻ lớn, có “Bỏ qua”; “Giữ nguyên thuật ngữ gốc” bật sẵn.
- Thuật ngữ riêng nằm trong mục “Tùy chọn thêm” thu gọn. Bảng ứng viên có “Chọn tất cả”.
- Tiến độ ghi tên giai đoạn bằng tiếng Việt; lỗi nói rõ cách xử lý và có nút thử lại.
- Dùng được bằng bàn phím và trên màn hình hẹp.

**Chốt:** khi phát triển, Vite proxy `/api` sang FastAPI. Khi dùng thật, FastAPI phục vụ `../Frontend/dist`, người dùng chỉ chạy một lệnh. Ghim phiên bản bằng `package-lock.json`.

**Test phải pass:** nút bắt đầu bị khóa khi chưa chọn chủ đề hay bỏ qua; tùy chọn giữ thuật ngữ gốc mặc định bật; đề tài trống không gọi API wiki; lỗi từ API hiện `message_vi` và `hint_vi`.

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

## Task 18 – Thực nghiệm C0–C4

**Mã:** FR-11, FR-45–47, FR-66, NFR-09, NFR-16, AT-06, AT-12, AT-19 · **Phụ thuộc:** 8, 10, 14, 17, D

**File:** `eval/run_experiments.py`, `configs/c0.yaml` đến `c4.yaml`

**Lệnh:** `python -m eval.run_experiments --split test`

**Chốt:** C4 = C3 + gói Wikipedia đã lưu, không gọi mạng. Cấu hình dùng chung prompt ASR thì dùng chung ASR thô. Xuất `.csv` và `.json` (WER, số thuật ngữ sai, P/R/F1, lệch mốc, RTF, ROUGE-1, ROUGE-L), kèm metadata và chi phí API ước tính.

**Test phải pass:** chạy giả sinh đủ 5 dòng; chạy hai lần cho kết quả giống nhau; C4 chạy được khi chặn socket.

## Task 19 – Nghiệm thu và đóng gói

**Mã:** AT-01–20, NFR-10–12 · **Phụ thuộc:** tất cả

- Lập bảng `docs/acceptance.md`: mỗi AT ghi cách kiểm, kết quả, bằng chứng.
- Chạy trên Windows và Linux; mở phụ đề bằng VLC, YouTube và trình phát HTML5.
- Quét mã tìm khóa API; kiểm tra thư mục tạm và log.
- README: cài đặt, chạy web, chạy thực nghiệm, chạy trên Colab.

## Task D – Dữ liệu (người làm, bắt đầu ngay)

**Mã:** DR-01–07

- [ ] Chọn 3–5 bài giảng có nguồn và quyền sử dụng rõ ràng, ít nhất 3 bài CNTT.
- [ ] Mỗi bài chép tay một đoạn 10–15 phút, câu 3–10 giây, giữ từ đệm và thuật ngữ gốc.
- [ ] Gán danh sách thuật ngữ cho từng đoạn, độc lập với glossary.
- [ ] Viết tóm tắt chuẩn cho từng bài.
- [ ] Chốt `data/splits.json` (dev và test) và bảng thống kê bộ dữ liệu.

## Làm sau nếu còn thời gian

- FR-53: gói `kinh_te.json` tối thiểu 100 thuật ngữ đã duyệt (nên có).
- FR-49 hỏi đáp trên bài giảng, FR-50 forced alignment, FR-51 FFmpeg.wasm, FR-52 dịch phụ đề (tùy chọn).
