# Parallel Implementation Plan: Tasks 4, 5, and 7 (Subtitles, Document Export, Glossary Loader & ASR Prompt)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement three independent, file-disjoint Backend modules in parallel on top of Task 1: `.srt`/`.vtt` subtitle generation (`subtitle.py`), `.txt`/`.docx` reading transcript export (`export.py` + `Paragraph` schema), and glossary loading/merging/ASR prompt construction (`glossary.py`).

**Architecture:** Each task owns a disjoint set of files under `Backend/` and depends strictly on Task 1's locked contracts (`schemas.py`, `config.py`, `errors.py`). Because Task 4 touches only `subtitle.py`, Task 5 touches `schemas.py` (additive `Paragraph` dataclass) + `export.py` + `requirements.txt`, and Task 7 touches only `glossary.py`, all three tasks can execute concurrently with zero merge conflicts and combine cleanly into a single green `pytest` suite.

**Tech Stack:** Python 3.10+ (stdlib `dataclasses`, `csv`, `json`, `pathlib`, `unicodedata`, `re`), `python-docx` (added and pinned in Task 5), `pytest==9.2.0`, `PyYAML==6.0.4`.

**Spec:** `Backend/plan/spec.md` (Tasks 4, 5, 7) and `Backend/plan/rule.md`.

## Global Constraints

- Python 3.10+, cross-platform Windows and Linux: use `pathlib.Path`, read/write UTF-8 explicitly, no `shell=True`.
- Normalize incoming Vietnamese text to Unicode NFC (`unicodedata.normalize("NFC", ...)`).
- Terms with `keep_english=True` must NEVER be translated to Vietnamese (`vi_equivalent` is reference-only).
- User-facing errors use `UserError(message_vi, hint_vi)` in Vietnamese, never exposing raw stack traces.
- All Python paths and `pytest` commands are relative to `Backend/` (`.venv/bin/pytest -v`).
- Never modify existing Task 1 signatures or behavior (`Word`, `Segment`, `Term`, `Replacement`, `validate_segments`, `load_config`, `UserError`).
- Pin newly installed packages in `Backend/requirements.txt`.
- Strict TDD per task: write failing tests → confirm RED → write minimal code → confirm GREEN (full `pytest`) → commit.

## Review Focus

1. **Timestamp rounding rollover & empty segments (`subtitle.py`, Task 4):** `format_timestamp(59.9999, ",")` must roll over to `"00:01:00,000"` instead of `"00:00:59,1000"`, and empty/whitespace-only segments must be skipped instead of emitting blank cues.
2. **Word-level timestamp splitting (`subtitle.py`, Task 4):** When a long segment has `words` populated, splitting into multiple cues must use word boundary `start`/`end` timestamps (falling back to character-ratio only when `words` is `None`/empty) while keeping cues monotonic and non-overlapping.
3. **Export directory creation, empty paragraphs, and NFD Vietnamese (`export.py`, Task 5):** `export_txt` and `export_docx` must auto-create missing parent directories, normalize NFD Vietnamese input to NFC, and handle empty `paragraphs=[]` cleanly without crashing.
4. **Missing domain glossary vs corrupt JSON (`glossary.py`, Task 7):** Missing built-in domain produces a Vietnamese warning and empty term list so the pipeline continues (FR-06, AT-04), whereas an existing corrupt JSON file or invalid schema raises `UserError` with Vietnamese `message_vi` and `hint_vi`.
5. **Prompt char limit edge case & NFD/duplicate CSV/TXT input (`glossary.py`, Task 7):** `build_asr_prompt` must skip a single term longer than `max_chars` rather than truncating mid-word or overflowing `max_chars`; `load_user_terms` must normalize NFD input to NFC, ignore blank/comment lines in `.txt`, and raise `UserError` on invalid `keep_english` values or unsupported extensions.

## File Structure (Disjoint Parallel Ownership)

| Task | Create | Modify | Test |
| --- | --- | --- | --- |
| Task 4 (Subtitles) | `Backend/subtitle.py` | *(none)* | `Backend/tests/test_subtitle.py` |
| Task 5 (Document Export) | `Backend/export.py` | `Backend/schemas.py`, `Backend/requirements.txt` | `Backend/tests/test_export.py` |
| Task 7 (Glossary & ASR Prompt) | `Backend/glossary.py` | *(none)* | `Backend/tests/test_glossary_load.py` |

*(Note: Wiring `build_asr_prompt` into `runner.py` is deferred to Task 6 because `runner.py` does not exist yet.)*

---

### Task 4: Phụ đề `.srt` và `.vtt` (FR-28–32, AT-09)

**Files:**
- Create: `Backend/subtitle.py`
- Test: `Backend/tests/test_subtitle.py`

**Interfaces:**
- Consumes: `Segment`, `Word` from `Backend/schemas.py`; `Config` (`cfg.subtitle.max_chars`, `cfg.subtitle.max_lines`) from `Backend/config.py`.
- Produces (in `Backend/subtitle.py`):
  - `@dataclass class Cue: start: float; end: float; lines: list[str]`
  - `build_cues(segments: list[Segment], cfg: Config) -> list[Cue]`
  - `format_timestamp(seconds: float, sep: str) -> str`
  - `to_srt(cues: list[Cue]) -> str`
  - `to_vtt(cues: list[Cue]) -> str`

- [ ] **Step 1: Write failing tests in `Backend/tests/test_subtitle.py`**

```python
from __future__ import annotations

import sys
import unicodedata
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import load_config
from schemas import Segment, Word
from subtitle import Cue, build_cues, format_timestamp, to_srt, to_vtt


def test_format_timestamp_exact_and_rollover() -> None:
    assert format_timestamp(3661.5, ",") == "01:01:01,500"
    assert format_timestamp(3661.5, ".") == "01:01:01.500"
    assert format_timestamp(0.0, ",") == "00:00:00,000"
    # Review Focus #1: sub-millisecond rollover must carry into next second/minute
    assert format_timestamp(59.9999, ",") == "00:01:00,000"


def test_to_srt_and_to_vtt_formatting() -> None:
    cues = [
        Cue(start=0.0, end=2.5, lines=["Xin chào lớp học", "hôm nay học Python."]),
        Cue(start=2.5, end=5.125, lines=["Gọi API qua HTTP."]),
    ]
    srt = to_srt(cues)
    assert srt.startswith("1\n00:00:00,000 --> 00:00:02,500\n")
    assert "Xin chào lớp học\nhôm nay học Python." in srt
    assert "2\n00:00:02,500 --> 00:00:05,125\n" in srt

    vtt = to_vtt(cues)
    assert vtt.startswith("WEBVTT\n\n")
    assert "00:00:00.000 --> 00:00:02.500" in vtt
    assert "00:00:02.500 --> 00:00:05.125" in vtt
    assert "," not in vtt.splitlines()[2]


def test_build_cues_splits_300_char_segment_preserving_text() -> None:
    cfg = load_config()
    text = (
        "Trong bài giảng hôm nay chúng ta tìm hiểu cách xây dựng hệ thống nhận dạng "
        "giọng nói tiếng Việt có giữ nguyên các thuật ngữ chuyên ngành như Python, "
        "API, HTTP, SQL và overfitting để tạo phụ đề đồng bộ thời gian chính xác "
        "trên trình phát video và hỗ trợ sinh viên ôn tập hiệu quả hơn rất nhiều."
    )
    assert len(text) >= 300
    cues = build_cues([Segment(id=0, start=0.0, end=18.0, text=text)], cfg)

    assert len(cues) >= 4
    rejoined_words: list[str] = []
    for i, cue in enumerate(cues):
        assert 1 <= len(cue.lines) <= 2
        for line in cue.lines:
            assert len(line) <= 42
        assert cue.end > cue.start
        if i > 0:
            assert cue.start >= cues[i - 1].end
        rejoined_words.extend(" ".join(cue.lines).split())

    assert " ".join(rejoined_words) == " ".join(text.split())


def test_build_cues_resolves_overlapping_input_segments() -> None:
    cfg = load_config()
    segments = [
        Segment(id=0, start=0.0, end=4.0, text="Đoạn thứ nhất nói về Python."),
        Segment(id=1, start=3.0, end=6.5, text="Đoạn thứ hai bị chồng mốc."),
    ]
    cues = build_cues(segments, cfg)

    assert len(cues) == 2
    assert cues[0].end <= cues[1].start
    assert cues[0].end > cues[0].start
    assert cues[1].end > cues[1].start


def test_build_cues_single_word_over_42_chars_no_infinite_loop() -> None:
    cfg = load_config()
    long_url = "https://example.com/very/long/lecture/resource/path/over_forty_two_chars"
    assert len(long_url) > 42
    cues = build_cues([Segment(id=0, start=0.0, end=4.0, text=f"Xem {long_url} nhé.")], cfg)

    all_lines = [line for cue in cues for line in cue.lines]
    assert long_url in all_lines
    assert " ".join(" ".join(c.lines) for c in cues) == f"Xem {long_url} nhé."


def test_build_cues_uses_word_timestamps_and_skips_blank_segments() -> None:
    """Review Focus #1 & #2: skip empty segments, normalize NFC, split using Word timestamps."""
    cfg = load_config()
    words = [
        Word(start=float(i), end=float(i) + 0.9, text=w)
        for i, w in enumerate(
            [
                "Hôm", "nay", "chúng", "ta", "tìm", "hiểu", "kỹ", "về",
                "Python", "API", "SQL", "HTTP", "Docker", "và", "overfitting",
                "trong", "bài", "giảng", "môn", "học", "máy", "ứng", "dụng.",
            ]
        )
    ]
    nfd_text = unicodedata.normalize("NFD", " ".join(w.text for w in words))
    segments = [
        Segment(id=0, start=0.0, end=1.0, text="   "),
        Segment(id=1, start=0.0, end=23.0, text=nfd_text, words=words),
    ]
    cues = build_cues(segments, cfg)

    assert len(cues) >= 2
    assert cues[0].start == pytest.approx(0.0, abs=0.01)
    assert cues[-1].end == pytest.approx(22.9, abs=0.15)
    for cue in cues:
        for line in cue.lines:
            assert line == unicodedata.normalize("NFC", line)
            assert len(line) <= 42
    for prev, curr in zip(cues, cues[1:]):
        assert prev.end <= curr.start
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd Backend && .venv/bin/pytest -v tests/test_subtitle.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'subtitle'`.

- [ ] **Step 3: Implement `Backend/subtitle.py`**

Implement:
- `@dataclass class Cue: start: float; end: float; lines: list[str]`
- `format_timestamp(seconds: float, sep: str) -> str`: clamp `seconds >= 0`, convert to integer milliseconds via `round(seconds * 1000)` first (so `59.9999` carries cleanly into `60000` ms → `00:01:00,000`), then split into `hours, minutes, secs, ms` via `divmod`.
- `build_cues(segments: list[Segment], cfg: Config) -> list[Cue]`:
  - Reject non-`Segment` objects (e.g., `Paragraph` from Flow 2, FR-32) with `TypeError`.
  - Normalize segment text to Unicode NFC; skip empty/whitespace-only segments.
  - Greedy word-wrapping with `max_chars = cfg.subtitle.max_chars` (42) and `max_lines = cfg.subtitle.max_lines` (2): never split inside a word; if a single token exceeds `max_chars`, place it intact on its own line so the loop always advances.
  - Group wrapped lines into cue blocks of at most `max_lines` lines (aiming for ~1–7s per cue when timing permits).
  - Allocate timestamps per cue block:
    - If `seg.words` is present and token count matches the segment's split words, set each cue's `(start, end)` from the first and last `Word` in that cue block.
    - Otherwise distribute `[seg.start, seg.end]` proportionally by character length of each cue block.
  - Post-pass monotonic enforcement (FR-31): ensure every cue has `cue.start >= 0`, `cue.end > cue.start` (minimum `0.001s`), and whenever `prev.end > curr.start`, clamp `prev.end = max(prev.start + 0.001, curr.start)` and `curr.start = max(curr.start, prev.end)` so no two cues ever overlap.
- `to_srt(cues: list[Cue]) -> str`: 1-based index, `HH:MM:SS,mmm --> HH:MM:SS,mmm`, lines joined by `\n`, cues separated by `\n\n`, trailing newline (empty string if `cues` is empty).
- `to_vtt(cues: list[Cue]) -> str`: `"WEBVTT\n\n"` header, `HH:MM:SS.mmm --> HH:MM:SS.mmm`, lines joined by `\n`, cues separated by `\n\n`, trailing newline.

- [ ] **Step 4: Run test suite to verify Task 4 passes**

Run: `cd Backend && .venv/bin/pytest -v tests/test_subtitle.py`
Expected: All 6 tests in `tests/test_subtitle.py` PASS.

- [ ] **Step 5: Commit Task 4**

```bash
git add Backend/subtitle.py Backend/tests/test_subtitle.py
git commit -m "feat(subtitle): implement SRT/VTT cue builder and formatters (Task 4)"
```

---

### Task 5: Xuất bản đọc `.txt` và `.docx` (FR-33, FR-34)

**Files:**
- Modify: `Backend/schemas.py:37-44` (add `@dataclass class Paragraph`)
- Modify: `Backend/requirements.txt` (pin `python-docx`)
- Create: `Backend/export.py`
- Test: `Backend/tests/test_export.py`

**Interfaces:**
- Consumes: `Paragraph` from `Backend/schemas.py`.
- Produces:
  - In `Backend/schemas.py`: `@dataclass class Paragraph: start: float; end: float; text: str`
  - In `Backend/export.py`:
    - `export_txt(paragraphs: list[Paragraph], path: Path) -> None`
    - `export_docx(paragraphs: list[Paragraph], title: str, path: Path) -> None`

- [ ] **Step 1: Install `python-docx` into `Backend/.venv` and pin in `Backend/requirements.txt`**

Run: `uv pip install --python Backend/.venv/bin/python python-docx`
Record exact installed version of `python-docx` (e.g. `python-docx==1.x.x`) into `Backend/requirements.txt`.

- [ ] **Step 2: Write failing tests in `Backend/tests/test_export.py`**

```python
from __future__ import annotations

import sys
import unicodedata
from pathlib import Path

from docx import Document

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from export import export_docx, export_txt
from schemas import Paragraph


def test_export_txt_utf8_vietnamese_and_nfc(tmp_path: Path) -> None:
    out_file = tmp_path / "nested" / "reading.txt"
    nfd_text = unicodedata.normalize("NFD", "Đệ quy và ngăn xếp")
    paragraphs = [
        Paragraph(start=0.0, end=5.0, text=nfd_text),
        Paragraph(start=5.0, end=12.0, text="Giữ nguyên thuật ngữ Python và API."),
    ]

    export_txt(paragraphs, out_file)

    content = out_file.read_text(encoding="utf-8")
    assert "Đệ quy và ngăn xếp" in content
    assert content == unicodedata.normalize("NFC", content)
    assert "Giữ nguyên thuật ngữ Python và API." in content


def test_export_docx_has_title_and_exact_paragraph_count(tmp_path: Path) -> None:
    out_file = tmp_path / "nested" / "reading.docx"
    title = "Bài 3: Đệ quy và ngăn xếp"
    paragraphs = [
        Paragraph(start=0.0, end=6.0, text="Đệ quy là kỹ thuật hàm tự gọi lại chính nó."),
        Paragraph(start=6.0, end=14.0, text="Ngăn xếp lưu trữ các khung gọi hàm theo LIFO."),
        Paragraph(start=14.0, end=20.0, text="Ví dụ cài đặt bằng Python."),
    ]

    export_docx(paragraphs, title=title, path=out_file)

    doc = Document(str(out_file))
    non_empty = [p.text for p in doc.paragraphs if p.text.strip()]
    assert non_empty[0] == title
    assert len(non_empty) == 1 + len(paragraphs)
    assert non_empty[1:] == [p.text for p in paragraphs]


def test_export_empty_paragraphs_succeeds(tmp_path: Path) -> None:
    """Review Focus #3: empty paragraph list produces valid UTF-8 .txt and titled .docx."""
    txt_path = tmp_path / "empty.txt"
    docx_path = tmp_path / "empty.docx"

    export_txt([], txt_path)
    assert txt_path.read_text(encoding="utf-8") == ""

    export_docx([], title="Bài giảng trống", path=docx_path)
    doc = Document(str(docx_path))
    texts = [p.text for p in doc.paragraphs if p.text.strip()]
    assert texts == ["Bài giảng trống"]
```

- [ ] **Step 3: Run test to verify it fails**

Run: `cd Backend && .venv/bin/pytest -v tests/test_export.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'export'` (or `ImportError: cannot import name 'Paragraph'`).

- [ ] **Step 4: Add `Paragraph` to `Backend/schemas.py` and implement `Backend/export.py`**

- Append to `Backend/schemas.py` (right after `Replacement`, without modifying existing dataclasses or `validate_segments`):
  ```python
  @dataclass
  class Paragraph:
      start: float
      end: float
      text: str
  ```
- Implement `Backend/export.py`:
  - `export_txt(paragraphs: list[Paragraph], path: Path) -> None`: create `path.parent` if missing, normalize each paragraph text with `unicodedata.normalize("NFC", p.text.strip())`, skip blank paragraphs, join with `"\n\n"`, write UTF-8 (empty string if no paragraphs).
  - `export_docx(paragraphs: list[Paragraph], title: str, path: Path) -> None`: create `path.parent` if missing, create `python-docx` `Document()`, add heading level 1 with NFC-normalized `title` (if non-empty), add one paragraph per non-empty NFC-normalized `Paragraph.text`, save to `str(path)`.

- [ ] **Step 5: Run test suite to verify Task 5 passes**

Run: `cd Backend && .venv/bin/pytest -v tests/test_export.py`
Expected: All 3 tests in `tests/test_export.py` PASS.

- [ ] **Step 6: Commit Task 5**

```bash
git add Backend/schemas.py Backend/export.py Backend/requirements.txt Backend/tests/test_export.py
git commit -m "feat(export): add Paragraph schema and TXT/DOCX exporters (Task 5)"
```

---

### Task 7: Gói thuật ngữ và prompt ASR (FR-06, FR-07, FR-08, FR-11, AT-04, AT-05)

**Files:**
- Create: `Backend/glossary.py`
- Test: `Backend/tests/test_glossary_load.py`

**Interfaces:**
- Consumes: `Term` from `Backend/schemas.py`; `UserError` from `Backend/errors.py`.
- Produces (in `Backend/glossary.py`):
  - `load_glossary(path: Path) -> list[Term]`
  - `load_domain_terms(domain: str, glossaries_dir: Path) -> tuple[list[Term], list[str]]` *(helper returning `(terms, warnings)` for FR-06 / AT-04 missing-domain handling)*
  - `load_user_terms(path: Path) -> list[Term]` *(supports `.csv` with `utf-8-sig` and `.txt`)*
  - `merge_terms(user: list[Term], builtin: list[Term], wiki: list[Term]) -> list[Term]`
  - `build_asr_prompt(terms: list[Term], max_chars: int = 400) -> str`

- [ ] **Step 1: Write failing tests in `Backend/tests/test_glossary_load.py`**

```python
from __future__ import annotations

import json
import sys
import unicodedata
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from errors import UserError
from glossary import (
    build_asr_prompt,
    load_domain_terms,
    load_glossary,
    load_user_terms,
    merge_terms,
)
from schemas import Term


def test_load_glossary_json_and_missing_domain_warning(tmp_path: Path) -> None:
    cntt_file = tmp_path / "cntt.json"
    cntt_file.write_text(
        json.dumps(
            {
                "domain": "cntt",
                "terms": [
                    {
                        "term": "Python",
                        "variants": ["pai thon"],
                        "keep_english": True,
                        "vi_equivalent": None,
                        "source": "builtin",
                    },
                    {
                        "term": "API",
                        "variants": ["ây pi ai"],
                        "keep_english": True,
                        "vi_equivalent": "giao diện lập trình ứng dụng",
                        "source": "builtin",
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    terms = load_glossary(cntt_file)
    assert [t.term for t in terms] == ["Python", "API"]
    assert terms[0].keep_english is True

    # AT-04 / Review Focus #4: missing domain returns empty terms + Vietnamese warning
    missing_terms, warnings = load_domain_terms("thien_van", tmp_path)
    assert missing_terms == []
    assert len(warnings) == 1
    assert "thien_van" in warnings[0]

    # Review Focus #4: corrupt JSON raises UserError in Vietnamese
    broken = tmp_path / "broken.json"
    broken.write_text("{invalid json", encoding="utf-8")
    with pytest.raises(UserError) as exc_info:
        load_glossary(broken)
    assert exc_info.value.message_vi
    assert exc_info.value.hint_vi


def test_load_user_terms_csv_with_bom_and_txt(tmp_path: Path) -> None:
    csv_path = tmp_path / "excel_export.csv"
    nfd_vi = unicodedata.normalize("NFD", "học máy")
    csv_content = (
        "term,variants,keep_english,vi_equivalent\n"
        "Python,pai thon|py thon,,\n"
        "overfitting,ô vơ phít tinh,true,quá khớp\n"
        f"{nfd_vi},hoc may,false,\n"
    )
    csv_path.write_text(csv_content, encoding="utf-8-sig")

    terms = load_user_terms(csv_path)
    assert len(terms) == 3
    assert terms[0].term == "Python"
    assert terms[0].variants == ["pai thon", "py thon"]
    assert terms[0].keep_english is True  # blank keep_english -> True
    assert terms[0].source == "user"
    assert terms[1].keep_english is True
    assert terms[1].vi_equivalent == "quá khớp"
    assert terms[2].term == unicodedata.normalize("NFC", "học máy")
    assert terms[2].keep_english is False

    txt_path = tmp_path / "terms.txt"
    txt_path.write_text("# comment\n\nFastAPI\nhọc sâu\n", encoding="utf-8")
    txt_terms = load_user_terms(txt_path)
    assert [t.term for t in txt_terms] == ["FastAPI", "học sâu"]
    assert txt_terms[0].keep_english is True
    assert txt_terms[1].keep_english is False
    assert all(t.source == "user" for t in txt_terms)


def test_load_user_terms_invalid_csv_reports_missing_columns(tmp_path: Path) -> None:
    bad_csv = tmp_path / "missing_cols.csv"
    bad_csv.write_text("term,vi_equivalent\nPython,\n", encoding="utf-8")

    with pytest.raises(UserError) as exc_info:
        load_user_terms(bad_csv)
    assert "variants" in exc_info.value.message_vi
    assert "keep_english" in exc_info.value.message_vi
    assert exc_info.value.hint_vi

    bad_bool = tmp_path / "bad_bool.csv"
    bad_bool.write_text(
        "term,variants,keep_english,vi_equivalent\nPython,pai thon,maybe,\n",
        encoding="utf-8",
    )
    with pytest.raises(UserError) as bool_exc:
        load_user_terms(bad_bool)
    assert "keep_english" in bool_exc.value.message_vi


def test_merge_terms_priority_user_builtin_wiki() -> None:
    user = [Term(term="API", variants=["api riêng"], keep_english=True, source="user")]
    builtin = [
        Term(term="api", variants=["ây pi ai"], keep_english=True, source="builtin"),
        Term(term="Python", variants=["pai thon"], keep_english=True, source="builtin"),
    ]
    wiki = [
        Term(term="API", variants=["a pi ai"], keep_english=False, source="wiki"),
        Term(term="python", variants=["py thon"], keep_english=False, source="wiki"),
        Term(term="Transformer", variants=[], keep_english=True, source="wiki"),
    ]

    merged = merge_terms(user=user, builtin=builtin, wiki=wiki)
    by_lower = {t.term.lower(): t for t in merged}

    assert by_lower["api"].source == "user"
    assert by_lower["api"].keep_english is True
    assert {"api riêng", "ây pi ai", "a pi ai"}.issubset(set(by_lower["api"].variants))
    assert by_lower["python"].source == "builtin"
    assert by_lower["python"].keep_english is True
    assert by_lower["transformer"].source == "wiki"


def test_build_asr_prompt_respects_limit_and_no_mid_term_cut() -> None:
    terms = [
        Term(term="Python", variants=["pai thon"], keep_english=True),
        Term(term="API", variants=["ây pi ai"], keep_english=True),
        Term(term="overfitting", variants=["ô vơ phít tinh"], keep_english=True),
        *[Term(term=f"TermNumber{i:03d}", variants=[], keep_english=True) for i in range(60)],
    ]
    prompt = build_asr_prompt(terms, max_chars=400)

    assert len(prompt) <= 400
    assert "Python" in prompt
    assert "API" in prompt
    assert "overfitting" in prompt
    # Every comma-separated token must be a full term (no partial cut)
    valid_names = {t.term for t in terms}
    for piece in [p.strip() for p in prompt.split(",") if p.strip()]:
        assert piece in valid_names

    # Review Focus #5: oversized single term is skipped cleanly rather than truncated
    oversized = [Term(term="A" * 50, variants=[]), Term(term="SQL", variants=[])]
    short = build_asr_prompt(oversized, max_chars=20)
    assert short == "SQL"
    assert len(short) <= 20
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd Backend && .venv/bin/pytest -v tests/test_glossary_load.py`
Expected: FAIL with `ModuleNotFoundError: No module named 'glossary'`.

- [ ] **Step 3: Implement `Backend/glossary.py`**

Implement:
- `load_glossary(path: Path) -> list[Term]`:
  - Read UTF-8 JSON, normalize strings to Unicode NFC.
  - Raise `UserError` if file missing, invalid JSON, not a mapping, or missing `"terms"` list / invalid item (missing `"term"`).
  - Construct `Term` objects preserving `keep_english` (default `True`), `variants` (list of NFC strings), `vi_equivalent`, `source`, `source_title`, `source_page`, `retrieved_at`, `score`.
- `load_domain_terms(domain: str, glossaries_dir: Path) -> tuple[list[Term], list[str]]`:
  - Resolve `glossaries_dir / f"{domain}.json"`; if missing, return `([], [f"Chưa có gói thuật ngữ dựng sẵn cho lĩnh vực '{domain}'. Hệ thống tiếp tục xử lý không dùng glossary."])`; otherwise return `(load_glossary(file_path), [])`.
- `load_user_terms(path: Path) -> list[Term]`:
  - Validate existence and `.csv`/`.txt` extension (else `UserError` in Vietnamese).
  - Read with `encoding="utf-8-sig"` and normalize content to Unicode NFC.
  - `.csv`: require all 4 spec columns (`term`, `variants`, `keep_english`, `vi_equivalent`) — if any are missing, raise `UserError` explicitly naming the missing columns! Split `variants` on `|`; blank `keep_english` defaults to `True`; accept `true/1/yes` and `false/0/no` (case-insensitive), else raise `UserError`; set `source="user"`.
  - `.txt`: one term per non-empty, non-`#` line; `keep_english = True` when the term contains no Vietnamese diacritics (`[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]`), else `False`; `source="user"`.
- `merge_terms(user: list[Term], builtin: list[Term], wiki: list[Term]) -> list[Term]`:
  - Case-insensitive deduplication on `term.strip().lower()` in priority order `user > builtin > wiki`; preserve higher-priority `Term` fields and union unseen variants from lower-priority duplicates (never mutating input `Term` instances).
- `build_asr_prompt(terms: list[Term], max_chars: int = 400) -> str`:
  - Iterate canonical `term.term.strip()` (deduplicated case-insensitively), joining with `", "`; skip any term that would cause `len(prompt) > max_chars` so no term is ever cut mid-word and total length never exceeds `max_chars`.

- [ ] **Step 4: Run test suite to verify Task 7 passes**

Run: `cd Backend && .venv/bin/pytest -v tests/test_glossary_load.py`
Expected: All 5 tests in `tests/test_glossary_load.py` PASS.

- [ ] **Step 5: Commit Task 7**

```bash
git add Backend/glossary.py Backend/tests/test_glossary_load.py
git commit -m "feat(glossary): implement glossary loaders, priority merge, and ASR prompt (Task 7)"
```

---

### Final Verification (After All 3 Parallel Tasks Complete)

- [ ] Run the entire Backend test suite from `Backend/`:

Run: `cd Backend && .venv/bin/pytest -v`
Expected: All tests across `test_config_schema.py`, `test_subtitle.py`, `test_export.py`, and `test_glossary_load.py` PASS (20 tests total, 0 failures).
