"""Schema Pydantic cho API FastAPI và ngoại lệ HTTP tiếng Việt (Task 15a)."""

from __future__ import annotations

import unicodedata
from typing import Literal

from pydantic import BaseModel, Field

from errors import UserError
from schemas import Candidate, Paragraph, Replacement, Segment, Term, VariantEvidence, Word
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


class DocUploadResponse(BaseModel):
    chars: int


class PrepareRequest(BaseModel):
    topic: str | None = None
    use_wiki: bool = False
    use_transcript: bool = False


class JobQueuedResponse(BaseModel):
    status: str = "queued"
    session_id: str


class TermDTO(BaseModel):
    term: str
    variants: list[str] = Field(default_factory=list)
    keep_english: bool = True
    vi_equivalent: str | None = None
    source: str = "user"
    source_title: str | None = None
    source_page: str | None = None
    retrieved_at: str | None = None
    score: float | None = None

    def to_term(self) -> Term:
        return Term(
            term=normalize_nfc(self.term).strip(),
            variants=[
                normalize_nfc(v).strip()
                for v in self.variants
                if isinstance(v, str) and normalize_nfc(v).strip()
            ],
            keep_english=bool(self.keep_english),
            vi_equivalent=_nfc_opt(self.vi_equivalent),
            source=_nfc_opt(self.source) or "user",
            source_title=_nfc_opt(self.source_title),
            source_page=_nfc_opt(self.source_page),
            retrieved_at=_nfc_opt(self.retrieved_at),
            score=float(self.score) if self.score is not None else None,
        )

    @classmethod
    def from_term(cls, item: Term) -> TermDTO:
        return cls(
            term=normalize_nfc(item.term),
            variants=[normalize_nfc(v) for v in item.variants],
            keep_english=bool(item.keep_english),
            vi_equivalent=_nfc_opt(item.vi_equivalent),
            source=normalize_nfc(item.source),
            source_title=_nfc_opt(item.source_title),
            source_page=_nfc_opt(item.source_page),
            retrieved_at=_nfc_opt(item.retrieved_at),
            score=item.score,
        )


class VariantEvidenceDTO(BaseModel):
    variant: str
    segment_id: int
    sentence: str
    replaced: str
    match_count: int

    @classmethod
    def from_evidence(cls, ev: VariantEvidence) -> VariantEvidenceDTO:
        return cls(
            variant=normalize_nfc(ev.variant),
            segment_id=ev.segment_id,
            sentence=normalize_nfc(ev.sentence),
            replaced=normalize_nfc(ev.replaced),
            match_count=ev.match_count,
        )


class CandidateDTO(BaseModel):
    term: TermDTO
    evidence: list[VariantEvidenceDTO] = Field(default_factory=list)
    status: str = "unverified"
    flags: list[str] = Field(default_factory=list)

    @classmethod
    def from_candidate(cls, cand: Candidate) -> CandidateDTO:
        return cls(
            term=TermDTO.from_term(cand.term),
            evidence=[VariantEvidenceDTO.from_evidence(e) for e in cand.evidence],
            status=normalize_nfc(cand.status),
            flags=[normalize_nfc(f) for f in cand.flags],
        )


class CandidatesResponse(BaseModel):
    candidates: list[CandidateDTO]
    warnings: list[str] = Field(default_factory=list)


class SaveGlossaryRequest(BaseModel):
    domain: str
    approved_terms: list[TermDTO] = Field(default_factory=list)


class SaveGlossaryResponse(BaseModel):
    domain: str
    saved_count: int
    filename: str


class RunRequest(BaseModel):
    domain: str | None = None
    skip: bool = False
    keep_original: bool = True
    approved_terms: list[TermDTO] = Field(default_factory=list)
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

    def to_word(self) -> Word:
        return Word(start=float(self.start), end=float(self.end), text=normalize_nfc(self.text))

    @classmethod
    def from_word(cls, w: Word) -> WordDTO:
        return cls(start=w.start, end=w.end, text=normalize_nfc(w.text))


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


class EditsRequest(BaseModel):
    segments: list[SegmentDTO]
    paragraphs: list[ParagraphDTO]


class EditsResponse(BaseModel):
    segments: list[SegmentDTO]
    paragraphs: list[ParagraphDTO]
    updated: bool = True


class DeleteSessionResponse(BaseModel):
    deleted: bool = True
    session_id: str
