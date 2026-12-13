"""Tóm tắt bài giảng, mục lục theo mốc thời gian và câu hỏi ôn tập (Task 12: FR-35, FR-36, FR-37)."""

from __future__ import annotations

import json
import logging
import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from llm_client import LLMClient
from llm_postprocess import select_terms
from schemas import Paragraph, Term

_LOGGER = logging.getLogger(__name__)
_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)
_LONG_LECTURE_DURATION_S = 1800.0
_MIN_LONG_LECTURE_QUESTIONS = 5
_MAX_PROMPT_CHARS = 24000
_MAX_TERMS_IN_PROMPT = 60


@dataclass
class Section:
    start: float
    title: str
    note: str
    detail: str


@dataclass
class Summary:
    overall: str
    sections: list[Section]
    keywords: list[str]
    questions: list[str]
    warnings: list[str] = field(default_factory=list)


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _format_mmss(seconds: float) -> str:
    clamped = max(0, int(round(seconds)))
    hours, rem = divmod(clamped, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _build_transcript_context(paragraphs: list[Paragraph], max_chars: int = _MAX_PROMPT_CHARS) -> str:
    lines = [
        f"[{round(p.start, 2)}s ({_format_mmss(p.start)})] {_nfc(p.text).strip()}"
        for p in paragraphs
        if _nfc(p.text).strip()
    ]
    joined = "\n".join(lines)
    if len(joined) <= max_chars:
        return joined

    # Giữ rải đều các đoạn trên toàn bộ thời lượng để mục lục bao phủ đủ bài giảng
    budget_per_line = max(80, max_chars // max(1, len(lines)))
    trimmed_lines: list[str] = []
    total = 0
    for line in lines:
        snippet = line if len(line) <= budget_per_line else line[: budget_per_line - 1].rstrip() + "…"
        if total + len(snippet) + 1 > max_chars:
            break
        trimmed_lines.append(snippet)
        total += len(snippet) + 1
    return "\n".join(trimmed_lines)


def _build_system_prompt(min_questions: int) -> str:
    return (
        "Bạn là trợ lý học thuật chuyên tóm tắt bài giảng tiếng Việt, lập mục lục theo mốc thời gian và tạo câu hỏi ôn tập.\n"
        "Hãy trả về DUY NHẤT một đối tượng JSON hợp lệ theo đúng cấu trúc:\n"
        "{\n"
        '  "overall": "Tóm tắt tổng quan bài giảng bằng tiếng Việt",\n'
        '  "sections": [{"start": 0.0, "title": "Tiêu đề mục", "note": "Ghi chú ngắn", "detail": "Tóm tắt chi tiết mục"}],\n'
        '  "keywords": ["từ khóa 1", "từ khóa 2"],\n'
        '  "questions": ["Câu hỏi ôn tập 1?", "Câu hỏi ôn tập 2?"]\n'
        "}\n\n"
        "Quy tắc bắt buộc:\n"
        "1. KHÔNG bịa đặt kiến thức ngoài nội dung bài giảng được cung cấp.\n"
        "2. KHÔNG dịch các thuật ngữ tiếng Anh có keep_english=true sang tiếng Việt; giữ nguyên cách viết chuẩn.\n"
        "3. Mỗi mục trong 'sections' phải có 'start' (giây, dạng số thực) nằm trong khoảng [0, duration] và sắp xếp tăng dần.\n"
        f"4. Tạo ít nhất {min_questions} câu hỏi ôn tập rõ ràng, bám sát bài giảng trong 'questions'.\n"
        "5. Bỏ qua các từ đệm khẩu ngữ (như \"à\", \"ừm\", \"kiểu như\", lặp từ nói chuyện) khi trích xuất ý chính, mục lục và câu hỏi ôn tập.\n"
        "6. Chỉ trả về JSON, không kèm giải thích ngoài JSON."
    )


def _build_user_prompt(
    paragraphs: list[Paragraph],
    duration: float,
    terms: list[Term],
    min_questions: int,
) -> str:
    parts: list[str] = [
        f"Thời lượng bài giảng: {round(max(0.0, duration), 2)} giây ({_format_mmss(duration)}). "
        f"Yêu cầu ít nhất {min_questions} câu hỏi ôn tập."
    ]

    transcript_block = _build_transcript_context(paragraphs)
    selected_terms = select_terms(transcript_block, terms, limit=_MAX_TERMS_IN_PROMPT) if terms else []
    if selected_terms:
        term_lines = [
            f"- {_nfc(t.term).strip()} [{'giữ nguyên tiếng Anh (KHÔNG dịch)' if t.keep_english else 'tiếng Việt chuẩn'}]"
            for t in selected_terms
            if _nfc(t.term).strip()
        ]
        if term_lines:
            parts.append("Thuật ngữ chuyên ngành cần bảo toàn:\n" + "\n".join(term_lines))

    parts.append("Nội dung bài giảng theo mốc thời gian:\n" + transcript_block)
    return "\n\n".join(parts)


def _parse_json_object(raw_reply: str) -> dict[str, Any]:
    cleaned = _nfc(raw_reply).strip()
    fence_match = _FENCE_RE.search(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("Summary JSON root must be an object")
    return parsed


def _parse_string_list(raw_items: Any, *, dedupe: bool = False) -> list[str]:
    if not isinstance(raw_items, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        if not isinstance(item, str):
            continue
        cleaned = _nfc(item).strip()
        if not cleaned:
            continue
        if dedupe:
            key = cleaned.lower()
            if key in seen:
                continue
            seen.add(key)
        result.append(cleaned)
    return result


def _parse_sections(raw_sections: Any, duration: float) -> list[Section]:
    if not isinstance(raw_sections, list):
        return []
    valid_duration = max(0.0, float(duration))
    sections: list[Section] = []
    for item in raw_sections:
        if not isinstance(item, dict):
            continue
        raw_start = item.get("start")
        if isinstance(raw_start, bool) or not isinstance(raw_start, (int, float)):
            continue
        start_val = float(raw_start)
        if not math.isfinite(start_val) or start_val < 0.0 or start_val > valid_duration:
            continue

        raw_title = item.get("title")
        raw_note = item.get("note")
        raw_detail = item.get("detail")
        title = _nfc(raw_title).strip() if isinstance(raw_title, str) else ""
        note = _nfc(raw_note).strip() if isinstance(raw_note, str) else ""
        detail = _nfc(raw_detail).strip() if isinstance(raw_detail, str) else ""
        if not title and not detail:
            continue
        sections.append(Section(start=start_val, title=title, note=note, detail=detail))

    sections.sort(key=lambda sec: sec.start)
    return sections


def summarize(
    paragraphs: list[Paragraph],
    duration: float,
    terms: list[Term],
    llm: LLMClient,
) -> Summary:
    """Tạo tóm tắt tổng quan, mục lục theo mốc thời gian, từ khóa và câu hỏi ôn tập."""
    if not paragraphs or not any(_nfc(p.text).strip() for p in paragraphs):
        return Summary(overall="", sections=[], keywords=[], questions=[], warnings=[])

    safe_duration = max(0.0, float(duration))
    min_questions = _MIN_LONG_LECTURE_QUESTIONS if safe_duration >= _LONG_LECTURE_DURATION_S else 3

    system_prompt = _build_system_prompt(min_questions)
    user_prompt = _build_user_prompt(paragraphs, safe_duration, terms, min_questions)

    try:
        raw_reply = llm.complete(system_prompt, user_prompt)
    except Exception as exc:
        _LOGGER.warning("Summarize LLM call failed (%s)", type(exc).__name__)
        return Summary(
            overall="",
            sections=[],
            keywords=[],
            questions=[],
            warnings=["Không thể tạo tóm tắt và mục lục qua dịch vụ LLM; bạn vẫn có thể xem bản chép lời."],
        )

    try:
        data = _parse_json_object(raw_reply)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        _LOGGER.warning("Summarize JSON parse failed (%s)", type(exc).__name__)
        return Summary(
            overall="",
            sections=[],
            keywords=[],
            questions=[],
            warnings=["Phản hồi tóm tắt từ LLM không đúng định dạng JSON; đã bỏ qua phần tóm tắt."],
        )

    raw_overall = data.get("overall")
    overall = _nfc(raw_overall).strip() if isinstance(raw_overall, str) else ""
    sections = _parse_sections(data.get("sections"), safe_duration)
    keywords = _parse_string_list(data.get("keywords"), dedupe=True)
    questions = _parse_string_list(data.get("questions"), dedupe=True)

    warnings: list[str] = []
    if safe_duration >= _LONG_LECTURE_DURATION_S and len(questions) < _MIN_LONG_LECTURE_QUESTIONS:
        warnings.append(
            f"Bài giảng từ 30 phút trở lên yêu cầu ít nhất {_MIN_LONG_LECTURE_QUESTIONS} câu hỏi ôn tập "
            f"(LLM chỉ trả về {len(questions)} câu)."
        )

    return Summary(
        overall=overall,
        sections=sections,
        keywords=keywords,
        questions=questions,
        warnings=warnings,
    )
