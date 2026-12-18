"""Các kiểu dữ liệu dùng chung cho toàn bộ pipeline Backend (spec.md – Hợp đồng dữ liệu)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Word:
    start: float
    end: float
    text: str
    probability: float | None = None


@dataclass
class Segment:
    id: int
    start: float
    end: float
    text: str
    words: list[Word] | None = None


@dataclass
class Term:
    term: str
    variants: list[str]
    keep_english: bool = True
    vi_equivalent: str | None = None
    source: str = "builtin"  # builtin | user | wiki | asr_raw | doc | metadata | user_correction | asr_raw_high | llm_domain | related_terms
    source_title: str | None = None
    source_page: str | None = None
    retrieved_at: str | None = None
    score: float | None = None


@dataclass
class Replacement:
    segment_id: int
    original: str
    replaced: str
    score: float


@dataclass
class Paragraph:
    start: float
    end: float
    text: str


@dataclass
class VariantEvidence:
    variant: str
    segment_id: int
    sentence: str
    replaced: str
    match_count: int


@dataclass
class Candidate:
    term: Term
    evidence: list[VariantEvidence]
    status: str = "unverified"  # unverified | approved
    flags: list[str] = field(default_factory=list)


@dataclass
class SlideEntry:
    index: int
    title_words: list[str]
    ranked_terms: list[str]


@dataclass
class LectureMetadata:
    topic: str | None = None
    title: str | None = None
    description: str | None = None
    speaker: str | None = None
    company: str | None = None
    slide_text: str | None = None
    slide_filename: str | None = None
    slides: list[SlideEntry] = field(default_factory=list)
    slide_source_kind: str | None = None


@dataclass
class DetectedTopic:
    domain_slug: str
    domain_label: str
    topic_summary: str
    subtopics: list[str] = field(default_factory=list)


@dataclass
class SuspiciousItem:
    segment_id: int
    text: str
    start: float
    end: float
    reason: str
    confidence: float | None = None


@dataclass
class TermCorrectionSuggestion:
    original: str
    replacement: str
    keep_english: bool = True
    occurrences: int = 1


def validate_segments(segments: list[Segment]) -> None:
    """Kiểm tra tính hợp lệ của danh sách đoạn: start >= 0, end > start và start tăng dần."""
    prev_start: float | None = None
    for seg in segments:
        if seg.start < 0:
            raise ValueError(f"Mốc start của đoạn id={seg.id} không được âm ({seg.start}).")
        if seg.end <= seg.start:
            raise ValueError(
                f"Mốc kết thúc phải lớn hơn mốc bắt đầu ở đoạn id={seg.id} "
                f"(start={seg.start}, end={seg.end})."
            )
        if prev_start is not None and seg.start < prev_start:
            raise ValueError(
                f"Mốc start không tăng dần tại đoạn id={seg.id} "
                f"({seg.start} < {prev_start})."
            )
        if seg.words is not None:
            for word in seg.words:
                if word.start < 0 or word.end < word.start:
                    raise ValueError(
                        f"Mốc thời gian mức từ không hợp lệ ở đoạn id={seg.id}: "
                        f"{word.text!r} ({word.start}..{word.end})."
                    )
                if word.probability is not None and not (0.0 <= word.probability <= 1.0):
                    raise ValueError(
                        f"Xác suất mức từ không hợp lệ ở đoạn id={seg.id}: "
                        f"{word.text!r} (probability={word.probability})."
                    )
        prev_start = seg.start
