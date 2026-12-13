"""Kiểm thử Task 11: Luồng 2 – bản đọc hoàn chỉnh với 2 chế độ verbatim/smooth (FR-24, FR-25, FR-26)."""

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
from llm_postprocess import (
    _PARAGRAPH_FALLBACK_GAP_S,
    _PARAGRAPH_FALLBACK_MAX_CHARS,
    run_flow2,
    segments_to_paragraphs,
)
from schemas import Paragraph, Segment, Term


class FakeLLM:
    """LLM giả cho test, không gọi mạng hay cần API key."""

    def __init__(self, responses: list[str | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, prompt: str) -> str:
        idx = len(self.calls)
        self.calls.append((system, prompt))
        if idx < len(self._responses):
            item = self._responses[idx]
        elif self._responses:
            item = self._responses[-1]
        else:
            item = "[]"
        if isinstance(item, Exception):
            raise item
        return item


def _sample_terms() -> list[Term]:
    return [
        Term(
            term="overfitting",
            variants=["ô vơ phít tinh"],
            keep_english=True,
            vi_equivalent="quá khớp",
        ),
        Term(
            term="Python",
            variants=["pai thon"],
            keep_english=True,
        ),
        Term(
            term="học máy",
            variants=["hoc may"],
            keep_english=False,
            vi_equivalent="học máy",
        ),
    ]


def test_empty_segments_returns_empty() -> None:
    llm = FakeLLM(["[]"])
    paragraphs, warnings = run_flow2([], _sample_terms(), llm, mode="smooth")
    assert paragraphs == []
    assert warnings == []
    assert llm.calls == []


def test_invalid_mode_raises_user_error() -> None:
    segs = [Segment(id=0, start=0.0, end=2.0, text="Xin chào các bạn.")]
    llm = FakeLLM(["[]"])
    with pytest.raises(UserError) as exc_info:
        run_flow2(segs, _sample_terms(), llm, mode="invalid")  # type: ignore[arg-type]
    assert exc_info.value.message_vi
    assert llm.calls == []


def test_verbatim_prompt_preserves_fillers_and_does_not_ask_to_remove_them() -> None:
    segs = [
        Segment(
            id=0,
            start=0.0,
            end=4.0,
            text="Ờ hôm nay chúng ta học Python và tránh overfitting.",
        )
    ]
    reply = json.dumps(
        [{"start_id": 0, "end_id": 0, "text": "Ờ, hôm nay chúng ta học Python và tránh overfitting."}],
        ensure_ascii=False,
    )
    llm = FakeLLM([reply])

    paragraphs, warnings = run_flow2(segs, _sample_terms(), llm, mode="verbatim")

    assert warnings == []
    assert len(paragraphs) == 1
    assert paragraphs[0].text == "Ờ, hôm nay chúng ta học Python và tránh overfitting."

    system_msg, user_msg = llm.calls[0]
    combined_lower = (system_msg + "\n" + user_msg).lower()

    # verbatim chỉ sửa dấu câu, viết hoa, chính tả / thuật ngữ và giữ nguyên từ đệm
    assert "dấu câu" in combined_lower
    assert "chính tả" in combined_lower
    assert "giữ nguyên" in combined_lower
    assert "từ đệm" in combined_lower
    for forbidden_phrase in (
        "xóa từ đệm",
        "bỏ từ đệm",
        "loại bỏ từ đệm",
        "lược bỏ từ đệm",
        "xóa bỏ từ đệm",
    ):
        assert forbidden_phrase not in combined_lower

    # Ràng buộc giữ nguyên tiếng Anh phải xuất hiện khi có thuật ngữ keep_english=True
    assert "overfitting" in (system_msg + "\n" + user_msg)
    assert "keep_english" in combined_lower or "không dịch" in combined_lower


def test_smooth_prompt_polishes_fillers_but_protects_meaningful_function_words() -> None:
    segs = [
        Segment(
            id=0,
            start=0.0,
            end=5.0,
            text="Ừm học máy là nhánh quan trọng mà chúng ta thì cần nắm vững overfitting.",
        )
    ]
    reply = json.dumps(
        [
            {
                "start_id": 0,
                "end_id": 0,
                "text": "Học máy là nhánh quan trọng mà chúng ta cần nắm vững để tránh overfitting.",
            }
        ],
        ensure_ascii=False,
    )
    llm = FakeLLM([reply])

    paragraphs, warnings = run_flow2(segs, _sample_terms(), llm, mode="smooth")

    assert warnings == []
    assert len(paragraphs) == 1

    system_msg, user_msg = llm.calls[0]
    combined_lower = (system_msg + "\n" + user_msg).lower()

    # Yêu cầu loại bỏ từ đệm vô nghĩa và lặp từ
    assert "từ đệm" in combined_lower
    assert "ờ" in combined_lower and "à" in combined_lower and "ừm" in combined_lower
    # Cảnh báo không xóa máy móc "là", "thì", "mà" khi có nghĩa
    assert '"là"' in combined_lower or "là" in combined_lower
    assert '"thì"' in combined_lower and '"mà"' in combined_lower
    assert "máy móc" in combined_lower
    # Cấm bịa thông tin và cấm dịch thuật ngữ keep_english=True
    assert "bịa" in combined_lower or "thêm thông tin" in combined_lower
    assert "không dịch" in combined_lower


def test_multi_chunk_overlap_deduplicates_boundary_and_carries_prev_summary() -> None:
    segs = [
        Segment(id=0, start=0.0, end=2.0, text="Xin chào các bạn sinh viên."),
        Segment(id=1, start=2.0, end=4.0, text="Hôm nay chúng ta học Python."),
        Segment(id=2, start=4.0, end=6.0, text="Python rất dễ đọc."),
        Segment(id=3, start=6.0, end=8.0, text="Nó dùng nhiều trong học máy."),
        Segment(id=4, start=8.0, end=10.0, text="Ngoài ra còn dùng làm web."),
        Segment(id=5, start=10.0, end=12.0, text="Hãy bắt đầu cài đặt ngay."),
    ]
    # Với max_chunk_chars=110 và overlap_segments=2:
    # Chunk 1 gồm segs 0..3; Chunk 2 gối đầu bằng segs 2..3 rồi thêm segs 4..5.
    chunk1_reply = json.dumps(
        [
            {
                "start_id": 0,
                "end_id": 3,
                "text": (
                    "Xin chào các bạn sinh viên. Hôm nay chúng ta học Python. "
                    "Python rất dễ đọc. Nó dùng nhiều trong học máy."
                ),
            }
        ],
        ensure_ascii=False,
    )
    # Giả lập LLM ở Chunk 2 lặp lại 2 câu gối đầu (ở cả đoạn riêng lẫn đầu đoạn mới)
    chunk2_reply = json.dumps(
        [
            {
                "start_id": 2,
                "end_id": 2,
                "text": "Python rất dễ đọc.",
            },
            {
                "start_id": 3,
                "end_id": 5,
                "text": (
                    "Nó dùng nhiều trong học máy. "
                    "Ngoài ra còn dùng làm web. Hãy bắt đầu cài đặt ngay."
                ),
            },
        ],
        ensure_ascii=False,
    )
    llm = FakeLLM([chunk1_reply, chunk2_reply])

    paragraphs, warnings = run_flow2(
        segs,
        _sample_terms(),
        llm,
        mode="smooth",
        max_chunk_chars=110,
        overlap_segments=2,
    )

    assert warnings == []
    assert len(llm.calls) == 2

    # Prompt Chunk 2 phải chứa tóm tắt khối trước và các đoạn gối đầu id=2, id=3
    chunk2_user_prompt = llm.calls[1][1]
    assert "Xin chào các bạn sinh viên" in chunk2_user_prompt
    assert "Python rất dễ đọc." in chunk2_user_prompt
    assert "Nó dùng nhiều trong học máy." in chunk2_user_prompt

    full_text = " ".join(p.text for p in paragraphs)
    assert full_text.count("Python rất dễ đọc.") == 1
    assert full_text.count("Nó dùng nhiều trong học máy.") == 1
    assert "Ngoài ra còn dùng làm web." in full_text
    assert "Hãy bắt đầu cài đặt ngay." in full_text

    # Mốc thời gian hợp lệ và tăng dần
    prev_start = -1.0
    for p in paragraphs:
        assert isinstance(p, Paragraph)
        assert p.start >= 0.0
        assert p.end > p.start
        assert p.start >= prev_start
        prev_start = p.start


def test_nfd_output_normalized_to_nfc_and_markdown_fences_stripped() -> None:
    nfd_in = unicodedata.normalize("NFD", "Hôm nay học tiếng Việt.")
    nfd_out = unicodedata.normalize("NFD", "Hôm nay chúng ta học tiếng Việt chuẩn.")
    segs = [Segment(id=0, start=1.0, end=4.5, text=nfd_in)]
    fenced = f'```json\n[{{"start_id": 0, "end_id": 0, "text": "{nfd_out}"}}]\n```'
    llm = FakeLLM([fenced])

    paragraphs, warnings = run_flow2(segs, _sample_terms(), llm, mode="smooth")

    assert warnings == []
    assert len(paragraphs) == 1
    assert paragraphs[0].start == 1.0
    assert paragraphs[0].end == 4.5
    assert unicodedata.is_normalized("NFC", paragraphs[0].text)
    assert paragraphs[0].text == unicodedata.normalize("NFC", nfd_out)


def test_llm_exception_falls_back_to_flow1_non_overlapping_segments() -> None:
    segs = [
        Segment(id=0, start=0.0, end=2.0, text="Đoạn một giữ nguyên."),
        Segment(id=1, start=2.0, end=4.0, text="Đoạn hai giữ nguyên."),
        Segment(id=2, start=4.0, end=6.0, text="Đoạn ba giữ nguyên."),
        Segment(id=3, start=6.0, end=8.0, text="Đoạn bốn giữ nguyên."),
    ]
    chunk1_ok = json.dumps(
        [{"start_id": 0, "end_id": 1, "text": "Đoạn một giữ nguyên. Đoạn hai giữ nguyên."}],
        ensure_ascii=False,
    )
    # Chunk 2 (gối đầu id=0,1 + mới id=2,3) gặp lỗi gọi LLM -> fallback chỉ lấy id=2,3!
    llm = FakeLLM([chunk1_ok, UserError("Mất kết nối LLM.", "Thử lại sau.")])

    paragraphs, warnings = run_flow2(
        segs,
        _sample_terms(),
        llm,
        mode="smooth",
        max_chunk_chars=45,
        overlap_segments=2,
    )

    assert len(paragraphs) == 2
    assert paragraphs[0].text == "Đoạn một giữ nguyên. Đoạn hai giữ nguyên."
    assert paragraphs[1].text == "Đoạn ba giữ nguyên. Đoạn bốn giữ nguyên."
    assert paragraphs[1].start == 4.0
    assert paragraphs[1].end == 8.0
    assert len(warnings) == 1
    assert "khối 2" in warnings[0].lower()


def test_corrupt_json_falls_back_to_flow1_with_warning() -> None:
    nfd_seg = unicodedata.normalize("NFD", "Văn bản Luồng 1 dự phòng.")
    segs = [Segment(id=0, start=0.0, end=3.5, text=nfd_seg)]
    llm = FakeLLM(["{không phải json hợp lệ"])

    paragraphs, warnings = run_flow2(segs, _sample_terms(), llm, mode="verbatim")

    assert len(paragraphs) == 1
    assert paragraphs[0].start == 0.0
    assert paragraphs[0].end == 3.5
    assert paragraphs[0].text == unicodedata.normalize("NFC", nfd_seg)
    assert unicodedata.is_normalized("NFC", paragraphs[0].text)
    assert len(warnings) == 1
    assert "json" in warnings[0].lower()


def test_select_terms_caps_at_60_per_chunk() -> None:
    many_terms = [
        Term(term=f"Skill{i}", variants=[f"skin {i}"], keep_english=True)
        for i in range(80)
    ]
    text = " ".join(f"Skill{i}" for i in range(80))
    segs = [Segment(id=0, start=0.0, end=10.0, text=text)]
    reply = json.dumps([{"start_id": 0, "end_id": 0, "text": text}], ensure_ascii=False)
    llm = FakeLLM([reply])

    paragraphs, warnings = run_flow2(segs, many_terms, llm, mode="smooth")

    assert warnings == []
    assert len(paragraphs) == 1
    user_prompt = llm.calls[0][1]
    term_bullet_count = sum(1 for line in user_prompt.splitlines() if line.startswith("- Skill"))
    assert term_bullet_count == 60


def test_segments_to_paragraphs_constants_and_empty_filtering() -> None:
    assert _PARAGRAPH_FALLBACK_GAP_S == 2.0
    assert _PARAGRAPH_FALLBACK_MAX_CHARS == 800

    assert segments_to_paragraphs([]) == []
    blank_only = [
        Segment(id=0, start=0.0, end=1.0, text="   "),
        Segment(id=1, start=1.0, end=2.0, text="\n\t"),
    ]
    assert segments_to_paragraphs(blank_only) == []


def test_segments_to_paragraphs_splits_on_gap_ge_2s() -> None:
    segs = [
        Segment(id=0, start=0.0, end=1.5, text="Câu một."),
        Segment(id=1, start=3.49, end=5.0, text="Câu hai (gap 1.99s)."),
        Segment(id=2, start=7.0, end=8.5, text="Câu ba (gap đúng 2.0s)."),
        Segment(id=3, start=11.0, end=12.5, text="Câu bốn (gap 2.5s)."),
    ]

    paragraphs = segments_to_paragraphs(segs)

    assert len(paragraphs) == 3
    assert paragraphs[0] == Paragraph(start=0.0, end=5.0, text="Câu một. Câu hai (gap 1.99s).")
    assert paragraphs[1] == Paragraph(start=7.0, end=8.5, text="Câu ba (gap đúng 2.0s).")
    assert paragraphs[2] == Paragraph(start=11.0, end=12.5, text="Câu bốn (gap 2.5s).")


def test_segments_to_paragraphs_splits_over_800_chars_without_splitting_segment() -> None:
    s0 = "a" * 400
    s1 = "b" * 399  # 400 + 1 + 399 == 800 -> cùng đoạn
    s2 = "c" * 10   # thêm vào sẽ thành 811 > 800 -> sang đoạn mới
    s_long = "d" * 950  # 1 segment đơn lẻ > 800 ký tự -> không cắt giữa segment

    segs = [
        Segment(id=0, start=0.0, end=2.0, text=s0),
        Segment(id=1, start=2.1, end=4.0, text=s1),
        Segment(id=2, start=4.1, end=5.0, text=s2),
        Segment(id=3, start=5.1, end=10.0, text=s_long),
        Segment(id=4, start=10.1, end=11.0, text="Đoạn cuối."),
    ]

    paragraphs = segments_to_paragraphs(segs)

    assert len(paragraphs) == 4
    assert paragraphs[0].text == f"{s0} {s1}"
    assert len(paragraphs[0].text) == 800
    assert paragraphs[1].text == s2
    assert paragraphs[2].text == s_long
    assert len(paragraphs[2].text) == 950
    assert paragraphs[3].text == "Đoạn cuối."


def test_segments_to_paragraphs_preserves_monotonic_timestamps_and_nfc() -> None:
    nfd_text = unicodedata.normalize("NFD", "Tiếng Việt chuẩn.")
    segs = [
        Segment(id=0, start=-1.0, end=-1.0, text="   "),
        Segment(id=1, start=5.0, end=4.0, text=nfd_text),
        Segment(id=2, start=3.0, end=3.5, text="Sau mốc đảo ngược 1."),
        Segment(id=3, start=8.0, end=8.0, text="Sau gap >= 2s với end == start."),
    ]

    paragraphs = segments_to_paragraphs(segs)

    assert len(paragraphs) == 2
    assert paragraphs[0].text == f"{unicodedata.normalize('NFC', nfd_text)} Sau mốc đảo ngược 1."
    assert paragraphs[0].start == 5.0
    assert paragraphs[0].end > paragraphs[0].start
    assert paragraphs[1].text == "Sau gap >= 2s với end == start."
    assert paragraphs[1].start == 8.0
    assert paragraphs[1].end > paragraphs[1].start
    for p in paragraphs:
        assert p.text.strip() != ""
        assert unicodedata.is_normalized("NFC", p.text)
        assert p.start >= 0.0
        assert p.end > p.start


def test_run_flow2_fallback_splits_paragraphs_by_gap_and_length() -> None:
    segs = [
        Segment(id=0, start=0.0, end=1.0, text="Phần đầu."),
        Segment(id=1, start=3.5, end=4.5, text="Phần sau cách 2.5 giây."),
    ]
    llm = FakeLLM([UserError("Lỗi LLM.", "Thử lại.")])

    paragraphs, warnings = run_flow2(segs, _sample_terms(), llm, mode="smooth")

    assert len(warnings) == 1
    assert len(paragraphs) == 2
    assert paragraphs[0] == Paragraph(start=0.0, end=1.0, text="Phần đầu.")
    assert paragraphs[1] == Paragraph(start=3.5, end=4.5, text="Phần sau cách 2.5 giây.")
