"""Các kiểu dữ liệu dùng chung cho toàn bộ pipeline Backend (spec.md – Hợp đồng dữ liệu)."""

from __future__ import annotations

import math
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
    avg_logprob: float | None = None
    no_speech_prob: float | None = None


@dataclass
class Term:
    term: str
    variants: list[str]
    keep_english: bool = True
    vi_equivalent: str | None = None
    source: str = "builtin"  # builtin | user | wiki | asr_raw | doc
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
        if seg.no_speech_prob is not None and not (0.0 <= seg.no_speech_prob <= 1.0):
            raise ValueError(
                f"Xác suất không có tiếng nói không hợp lệ ở đoạn id={seg.id}: "
                f"no_speech_prob={seg.no_speech_prob}."
            )
        if seg.avg_logprob is not None and not math.isfinite(seg.avg_logprob):
            raise ValueError(
                f"Giá trị avg_logprob phải hữu hạn ở đoạn id={seg.id}: "
                f"avg_logprob={seg.avg_logprob}."
            )
        prev_start = seg.start
