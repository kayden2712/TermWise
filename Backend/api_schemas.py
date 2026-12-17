"""Schema Pydantic cho API FastAPI và ngoại lệ HTTP tiếng Việt (Task 15a)."""

from __future__ import annotations

import unicodedata
from typing import Any, Literal

from pydantic import BaseModel, Field

from errors import UserError
from schemas import (
    DetectedTopic,
    Paragraph,
    Replacement,
    Segment,
    SuspiciousItem,
    TermCorrectionSuggestion,
    Word,
)
from summarize import Section, Summary


def normalize_nfc(text: str) -> str:
    """Chuẩn hóa chuỗi tiếng Việt sang Unicode NFC."""
    return unicodedata.normalize("NFC", text)


def _nfc_opt(text: str | None) -> str | None:
    if text is None:
        return None
    cleaned = normalize_nfc(text).strip()
    return cleaned if cleaned else None


class APIError(UserError):
    """Lỗi hướng người dùng kèm mã trạng thái HTTP để tầng API trả JSON thống nhất."""

    def __init__(self, message_vi: str, hint_vi: str = "", status_code: int = 400) -> None:
        super().__init__(message_vi=message_vi, hint_vi=hint_vi)
        self.status_code = status_code


class ErrorResponse(BaseModel):
    message_vi: str
    hint_vi: str = ""


class DomainItem(BaseModel):
    id: str
    name: str
    term_count: int


class DomainsResponse(BaseModel):
    domains: list[DomainItem]


class SessionCreateResponse(BaseModel):
    session_id: str


class FileUploadResponse(BaseModel):
    duration: float
    filename: str = ""


class TermsUploadResponse(BaseModel):
    count: int


class ContextDocUploadResponse(BaseModel):
    filename: str
    char_count: int


class DeleteContextDocResponse(BaseModel):
    deleted: bool = True


class JobQueuedResponse(BaseModel):
    status: str = "queued"
    session_id: str


class RunRequest(BaseModel):
    topic: str | None = None
    title: str | None = None
    description: str | None = None
    speaker: str | None = None
    company: str | None = None
    keep_original: bool = True
    read_mode: Literal["smooth", "verbatim"] = "smooth"


class StatusResponse(BaseModel):
    stage: str
    progress: float
    error: ErrorResponse | None = None
    state: str = "idle"
    job_type: str | None = None


class WordDTO(BaseModel):
    start: float
    end: float
    text: str
    probability: float | None = None

    def to_word(self) -> Word:
        return Word(
            start=float(self.start),
            end=float(self.end),
            text=normalize_nfc(self.text),
            probability=float(self.probability) if self.probability is not None else None,
        )

    @classmethod
    def from_word(cls, w: Word) -> WordDTO:
        return cls(
            start=w.start,
            end=w.end,
            text=normalize_nfc(w.text),
            probability=w.probability,
        )


class SegmentDTO(BaseModel):
    id: int
    start: float
    end: float
    text: str
    words: list[WordDTO] | None = None

    def to_segment(self) -> Segment:
        return Segment(
            id=int(self.id),
            start=float(self.start),
            end=float(self.end),
            text=normalize_nfc(self.text),
            words=[w.to_word() for w in self.words] if self.words is not None else None,
        )

    @classmethod
    def from_segment(cls, seg: Segment) -> SegmentDTO:
        return cls(
            id=seg.id,
            start=seg.start,
            end=seg.end,
            text=normalize_nfc(seg.text),
            words=[WordDTO.from_word(w) for w in seg.words] if seg.words is not None else None,
        )


class ParagraphDTO(BaseModel):
    start: float
    end: float
    text: str

    def to_paragraph(self) -> Paragraph:
        return Paragraph(
            start=float(self.start),
            end=float(self.end),
            text=normalize_nfc(self.text),
        )

    @classmethod
    def from_paragraph(cls, p: Paragraph) -> ParagraphDTO:
        return cls(start=p.start, end=p.end, text=normalize_nfc(p.text))


class ReplacementDTO(BaseModel):
    segment_id: int
    original: str
    replaced: str
    score: float

    @classmethod
    def from_replacement(cls, rep: Replacement) -> ReplacementDTO:
        return cls(
            segment_id=rep.segment_id,
            original=normalize_nfc(rep.original),
            replaced=normalize_nfc(rep.replaced),
            score=rep.score,
        )


class SectionDTO(BaseModel):
    start: float
    title: str
    note: str
    detail: str

    @classmethod
    def from_section(cls, sec: Section) -> SectionDTO:
        return cls(
            start=sec.start,
            title=normalize_nfc(sec.title),
            note=normalize_nfc(sec.note),
            detail=normalize_nfc(sec.detail),
        )


class SummaryDTO(BaseModel):
    overall: str = ""
    sections: list[SectionDTO] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @classmethod
    def from_summary(cls, summary: Summary | None) -> SummaryDTO:
        if summary is None:
            return cls()
        return cls(
            overall=normalize_nfc(summary.overall),
            sections=[SectionDTO.from_section(s) for s in summary.sections],
            keywords=[normalize_nfc(k) for k in summary.keywords],
            questions=[normalize_nfc(q) for q in summary.questions],
            warnings=[normalize_nfc(w) for w in summary.warnings],
        )


class DetectedTopicDTO(BaseModel):
    domain_slug: str
    domain_label: str
    topic_summary: str = ""
    subtopics: list[str] = Field(default_factory=list)

    @classmethod
    def from_detected_topic(cls, dt: DetectedTopic) -> DetectedTopicDTO:
        return cls(
            domain_slug=normalize_nfc(dt.domain_slug),
            domain_label=normalize_nfc(dt.domain_label),
            topic_summary=normalize_nfc(dt.topic_summary),
            subtopics=[normalize_nfc(s) for s in dt.subtopics],
        )


class SuspiciousItemDTO(BaseModel):
    segment_id: int
    text: str
    start: float
    end: float
    reason: str
    confidence: float | None = None

    @classmethod
    def from_suspicious_item(cls, item: SuspiciousItem) -> SuspiciousItemDTO:
        return cls(
            segment_id=item.segment_id,
            text=normalize_nfc(item.text),
            start=item.start,
            end=item.end,
            reason=normalize_nfc(item.reason),
            confidence=item.confidence,
        )


class TermCorrectionSuggestionDTO(BaseModel):
    original: str
    replacement: str
    keep_english: bool = True
    occurrences: int = 1

    @classmethod
    def from_suggestion(cls, item: TermCorrectionSuggestion) -> TermCorrectionSuggestionDTO:
        return cls(
            original=normalize_nfc(item.original),
            replacement=normalize_nfc(item.replacement),
            keep_english=bool(item.keep_english),
            occurrences=int(item.occurrences),
        )


class ResultResponse(BaseModel):
    raw: list[SegmentDTO]
    processed: list[SegmentDTO]
    paragraphs: list[ParagraphDTO]
    replacements: list[ReplacementDTO]
    summary: SummaryDTO
    warnings: list[str]
    duration: float
    files: list[str]
    rtf: dict[str, float]
    detected_topic: DetectedTopicDTO | None = None
    suspicious: list[SuspiciousItemDTO] = Field(default_factory=list)
    glossary_stats: dict[str, int] = Field(default_factory=dict)


class EditsRequest(BaseModel):
    segments: list[SegmentDTO]
    paragraphs: list[ParagraphDTO]


class EditsResponse(BaseModel):
    segments: list[SegmentDTO]
    paragraphs: list[ParagraphDTO]
    updated: bool = True
    suggested_terms: list[TermCorrectionSuggestionDTO] = Field(default_factory=list)
    suggested_domain: str = ""


class SaveGlossaryTermItem(BaseModel):
    original: str | None = None
    term: str
    keep_english: bool = True


class SaveGlossaryTermsRequest(BaseModel):
    terms: list[SaveGlossaryTermItem]


class SaveGlossaryTermsResponse(BaseModel):
    domain: str
    saved_count: int
    total_terms: int


class DeleteSessionResponse(BaseModel):
    deleted: bool = True
    session_id: str


class EvalTocItemDTO(BaseModel):
    start: float = Field(allow_inf_nan=False, ge=0.0)
    title: str = Field(max_length=500)


class EvalScoreRequest(BaseModel):
    session_id: str | None = Field(default=None, max_length=128)
    hyp_text: str | None = Field(default=None, max_length=2_000_000)
    hyp_subtitle: str | None = Field(default=None, max_length=2_000_000)
    hyp_summary: str | None = Field(default=None, max_length=2_000_000)
    hyp_toc: list[EvalTocItemDTO] | None = Field(default=None, max_length=200)
    ref_text: str | None = Field(default=None, max_length=2_000_000)
    ref_subtitle: str | None = Field(default=None, max_length=2_000_000)
    ref_terms_csv: str | None = Field(default=None, max_length=2_000_000)
    ref_summary: str | None = Field(default=None, max_length=2_000_000)
    ref_toc: list[EvalTocItemDTO] | None = Field(default=None, max_length=200)


class EvalScoreResponse(BaseModel):
    wer: float | None = None
    terms: dict[str, Any] | None = None
    timing: dict[str, Any] | None = None
    summary: dict[str, Any] | None = None
    label_warnings: list[str] = Field(default_factory=list)
    meta: dict[str, Any] = Field(default_factory=dict)


class ExperimentRunSummaryDTO(BaseModel):
    run_id: str
    created_at: str | None = None
    split: str | None = None
    num_items: int | None = None
    configs: list[str] = Field(default_factory=list)


class ExperimentsListResponse(BaseModel):
    runs: list[ExperimentRunSummaryDTO] = Field(default_factory=list)
