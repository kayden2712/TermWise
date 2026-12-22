"""Kiểm thử Task 12: Tóm tắt, mục lục và câu hỏi ôn tập (FR-35, FR-36, FR-37)."""

from __future__ import annotations

import json
import logging
import sys
import unicodedata
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from schemas import Paragraph, Term
from summarize import Section, Summary, summarize


class FakeLLM:
    def __init__(self, reply: str | Exception) -> None:
        self.reply = reply
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, prompt: str) -> str:
        self.calls.append((system, prompt))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_summarize_filters_out_of_range_and_sorts_sections() -> None:
    """Mốc mục lục ngoài [0, duration] bị loại, các mốc hợp lệ còn lại được sắp xếp tăng dần."""
    paragraphs = [
        Paragraph(start=0.0, end=60.0, text="Giới thiệu về học máy và Python."),
        Paragraph(start=60.0, end=180.0, text="Giải thích overfitting và cách dùng API."),
    ]
    terms = [
        Term(term="Python", variants=["pai thon"], keep_english=True),
        Term(term="overfitting", variants=["ô vơ phít tinh"], keep_english=True),
        Term(term="API", variants=["ây pi ai"], keep_english=True),
    ]
    payload = {
        "overall": "Bài giảng trình bày khái niệm học máy với Python và cách tránh overfitting.",
        "sections": [
            {"start": -5.0, "title": "Mốc âm", "note": "Không hợp lệ", "detail": "Phải bị loại."},
            {"start": 120.0, "title": "Tránh overfitting", "note": "Regularization", "detail": "Cách kiểm soát overfitting."},
            {"start": 250.0, "title": "Vượt quá thời lượng", "note": "Sai mốc", "detail": "Phải bị loại."},
            {"start": 10.0, "title": "Mở đầu Python", "note": "Giới thiệu", "detail": "Tổng quan ngôn ngữ Python."},
            {"start": "không phải số", "title": "Sai kiểu", "note": "", "detail": ""},
        ],
        "keywords": ["Python", "overfitting", "học máy", "Python"],
        "questions": [
            "overfitting là gì và cách khắc phục?",
            "Vai trò của Python trong bài giảng là gì?",
            "API được sử dụng ở bước nào?",
        ],
    }
    llm = FakeLLM(f"```json\n{json.dumps(payload, ensure_ascii=False)}\n```")

    summary = summarize(paragraphs, duration=200.0, terms=terms, llm=llm)

    assert isinstance(summary, Summary)
    assert summary.warnings == []
    assert "Python" in summary.overall
    assert [s.start for s in summary.sections] == [10.0, 120.0]
    assert [s.title for s in summary.sections] == ["Mở đầu Python", "Tránh overfitting"]
    assert all(isinstance(s, Section) for s in summary.sections)
    assert summary.keywords == ["Python", "overfitting", "học máy"]
    assert len(summary.questions) == 3

    # System/user prompt phải nhắc không dịch thuật ngữ keep_english
    sys_prompt, user_prompt = llm.calls[0]
    combined = sys_prompt + "\n" + user_prompt
    assert "Python" in combined
    assert "overfitting" in combined
    assert "KHÔNG dịch" in combined or "không dịch" in combined.lower()


def test_summarize_malformed_json_returns_empty_summary_with_warning() -> None:
    """JSON hỏng trả về Summary rỗng kèm cảnh báo, không làm crash."""
    paragraphs = [Paragraph(start=0.0, end=30.0, text="Nội dung bài giảng về cấu trúc dữ liệu.")]
    llm = FakeLLM("{đây không phải json hợp lệ")

    summary = summarize(paragraphs, duration=60.0, terms=[], llm=llm)

    assert summary.overall == ""
    assert summary.sections == []
    assert summary.keywords == []
    assert summary.questions == []
    assert len(summary.warnings) >= 1


def test_summarize_llm_error_returns_empty_summary_without_logging_lecture(caplog) -> None:
    """Lỗi gọi LLM trả về Summary rỗng kèm cảnh báo và không ghi văn bản bài giảng vào log (NFR-08)."""
    secret_lecture = "Bí mật nội dung bài giảng mật mã học XYZ123."
    paragraphs = [Paragraph(start=0.0, end=20.0, text=secret_lecture)]
    llm = FakeLLM(RuntimeError("network timeout"))

    with caplog.at_level(logging.DEBUG):
        summary = summarize(paragraphs, duration=30.0, terms=[], llm=llm)

    assert summary.overall == ""
    assert summary.sections == []
    assert summary.keywords == []
    assert summary.questions == []
    assert len(summary.warnings) >= 1
    assert secret_lecture not in caplog.text


def test_summarize_30min_lecture_requires_at_least_5_questions() -> None:
    """Bài giảng từ 30 phút (>= 1800s) yêu cầu ít nhất 5 câu hỏi ôn tập trong prompt và kết quả."""
    paragraphs = [
        Paragraph(start=0.0, end=600.0, text="Phần 1: Tổng quan kiến trúc hệ thống."),
        Paragraph(start=600.0, end=1200.0, text="Phần 2: Thiết kế cơ sở dữ liệu."),
        Paragraph(start=1200.0, end=1850.0, text="Phần 3: Triển khai và kiểm thử."),
    ]
    payload = {
        "overall": "Tóm tắt bài giảng 30 phút về kiến trúc hệ thống.",
        "sections": [
            {"start": 0.0, "title": "Tổng quan", "note": "Kiến trúc", "detail": "Giới thiệu tổng quan."},
            {"start": 600.0, "title": "Cơ sở dữ liệu", "note": "SQL", "detail": "Thiết kế lược đồ."},
            {"start": 1200.0, "title": "Triển khai", "note": "CI/CD", "detail": "Quy trình phát hành."},
        ],
        "keywords": ["kiến trúc", "SQL", "CI/CD"],
        "questions": [
            "Câu hỏi 1?",
            "Câu hỏi 2?",
            "Câu hỏi 3?",
            "Câu hỏi 4?",
            "Câu hỏi 5?",
        ],
    }
    llm = FakeLLM(json.dumps(payload, ensure_ascii=False))

    summary = summarize(paragraphs, duration=1850.0, terms=[], llm=llm)

    assert len(summary.questions) >= 5
    sys_prompt, user_prompt = llm.calls[0]
    combined = sys_prompt + "\n" + user_prompt
    assert "ít nhất 5 câu hỏi ôn tập" in combined.lower()

    # Nếu LLM trả ít hơn 5 câu cho bài >= 30 phút thì phải có cảnh báo
    short_payload = dict(payload, questions=["Câu 1?", "Câu 2?"])
    llm_short = FakeLLM(json.dumps(short_payload, ensure_ascii=False))
    summary_short = summarize(paragraphs, duration=1800.0, terms=[], llm=llm_short)
    assert len(summary_short.questions) == 2
    assert any("5" in w for w in summary_short.warnings)


def test_summarize_normalizes_nfd_to_nfc_and_handles_empty_input() -> None:
    """Chuẩn hóa NFC cho đầu ra và trả Summary rỗng an toàn khi paragraphs rỗng hoặc toàn khoảng trắng."""
    llm = FakeLLM("{}")
    empty_res = summarize([], duration=100.0, terms=[], llm=llm)
    assert empty_res.overall == ""
    assert empty_res.sections == []
    assert empty_res.keywords == []
    assert empty_res.questions == []
    assert llm.calls == []

    blank_res = summarize([Paragraph(start=0.0, end=5.0, text="   \n\t  ")], duration=100.0, terms=[], llm=llm)
    assert blank_res.overall == ""
    assert blank_res.sections == []
    assert llm.calls == []

    nfd_title = unicodedata.normalize("NFD", "Học máy cơ bản")
    payload = {
        "overall": unicodedata.normalize("NFD", "Tóm tắt về học máy."),
        "sections": [{"start": 0.0, "title": nfd_title, "note": "Ghi chú", "detail": "Chi tiết."}],
        "keywords": [nfd_title],
        "questions": [unicodedata.normalize("NFD", "Học máy là gì?")],
    }
    llm2 = FakeLLM(json.dumps(payload, ensure_ascii=False))
    res = summarize([Paragraph(start=0.0, end=10.0, text="Học máy cơ bản.")], duration=10.0, terms=[], llm=llm2)
    assert res.overall == unicodedata.normalize("NFC", res.overall)
    assert res.sections[0].title == unicodedata.normalize("NFC", nfd_title)
    assert res.keywords[0] == unicodedata.normalize("NFC", nfd_title)
    assert res.questions[0] == unicodedata.normalize("NFC", res.questions[0])


def test_summarize_non_dict_json_and_invalid_field_types(caplog) -> None:
    """JSON không phải dict trả Summary rỗng kèm cảnh báo; kiểu sai trong sections/keywords/questions bị lọc sạch."""
    secret_lecture = "Nội dung nhạy cảm tuyệt mật ABC999."
    paragraphs = [Paragraph(start=0.0, end=40.0, text=secret_lecture)]

    # Non-dict JSON (list)
    llm_list = FakeLLM('["không phải object"]')
    with caplog.at_level(logging.DEBUG):
        res_list = summarize(paragraphs, duration=40.0, terms=[], llm=llm_list)
    assert res_list.overall == ""
    assert res_list.sections == []
    assert len(res_list.warnings) >= 1
    assert "Traceback" not in " ".join(res_list.warnings)
    assert secret_lecture not in caplog.text

    # Invalid field types inside valid dict JSON
    payload = {
        "overall": "Tóm tắt ngắn.",
        "sections": [
            {"start": True, "title": "Bool không hợp lệ", "note": "", "detail": "Loại."},
            {"start": 10.0, "title": ["không phải chuỗi"], "note": 123, "detail": None},
            {"start": 15.0, "title": "Mục hợp lệ", "note": ["bỏ qua"], "detail": "Nội dung hợp lệ."},
        ],
        "keywords": ["Python", 123, None, "  python  ", ""],
        "questions": ["Câu 1?", 42, "Câu 1?", "Câu 2?"],
    }
    llm_mixed = FakeLLM(json.dumps(payload, ensure_ascii=False))
    res_mixed = summarize(paragraphs, duration=40.0, terms=[], llm=llm_mixed)
    assert len(res_mixed.sections) == 1
    assert res_mixed.sections[0] == Section(
        start=15.0,
        title="Mục hợp lệ",
        note="",
        detail="Nội dung hợp lệ.",
    )
    assert res_mixed.keywords == ["Python"]
    assert res_mixed.questions == ["Câu 1?", "Câu 2?"]


def test_summarize_map_reduce_covers_long_lecture_and_recovers_window_error() -> None:
    # Tạo transcript đủ dài để chia thành 3 cửa sổ với _WINDOW_CHARS = 26000
    paragraphs = [
        Paragraph(start=float(i * 80), end=float((i + 1) * 80), text=f"Đoạn {i} " + ("nội dung bài giảng chi tiết " * 35))
        for i in range(60)
    ]

    class _SeqLLM:
        def __init__(self) -> None:
            self.calls = 0

        def complete(self, system: str, prompt: str) -> str:
            self.calls += 1
            if "Tóm tắt theo đoạn:" in prompt:
                return json.dumps(
                    {
                        "overall": "Tổng quan toàn bài từ đầu đến cuối.",
                        "keywords": ["Claude", "Automation"],
                        "questions": [f"Câu {i}?" for i in range(1, 6)],
                    },
                    ensure_ascii=False,
                )
            if self.calls == 2:
                raise RuntimeError("transient error")
            return (
                "Kết quả JSON:\n"
                + json.dumps(
                    {
                        "digest": f"Tóm tắt cửa sổ {self.calls}.",
                        "sections": [
                            {
                                "start": float((self.calls - 1) * 1000),
                                "title": f"Mục {self.calls}",
                                "note": "Ghi chú",
                                "detail": "Chi tiết",
                            }
                        ],
                        "keywords": [f"kw{self.calls}"],
                    },
                    ensure_ascii=False,
                )
            )

    llm = _SeqLLM()
    res = summarize(paragraphs, duration=4800.0, terms=[], llm=llm)
    assert res.overall == "Tổng quan toàn bài từ đầu đến cuối."
    assert len(res.sections) >= 2
    assert len(res.questions) == 5
    assert any("Không tóm tắt được đoạn 2/" in w for w in res.warnings)


def test_summarize_retries_once_on_invalid_json() -> None:
    class _RetryLLM:
        def __init__(self) -> None:
            self.calls = 0

        def complete(self, system: str, prompt: str) -> str:
            self.calls += 1
            if self.calls == 1:
                return "not valid json"
            return json.dumps(
                {
                    "overall": "OK",
                    "sections": [{"start": 0.0, "title": "Mở đầu", "note": "", "detail": "Chi tiết"}],
                    "keywords": ["AI"],
                    "questions": ["Q1?", "Q2?", "Q3?"],
                },
                ensure_ascii=False,
            )

    llm = _RetryLLM()
    res = summarize([Paragraph(start=0.0, end=10.0, text="Nội dung ngắn.")], duration=10.0, terms=[], llm=llm)
    assert llm.calls == 2
    assert res.overall == "OK"
    assert res.warnings == []
