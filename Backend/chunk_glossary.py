"""Phân tích thuật ngữ mức chunk và nén dàn ý slide 4 tầng cho Nguồn 3 (Stage 1)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import unicodedata
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from config import Config
from llm_client import LLMClient
from schemas import DetectedTopic, LectureMetadata, Segment, SlideEntry, Term

if TYPE_CHECKING:
    from dynamic_glossary import RawSignal

CHUNK_ANALYSIS_PROMPT_VERSION = "v1"
DEFAULT_CHUNK_CACHE_DIR = Path(__file__).resolve().parent / "cache" / "chunk_analysis"

_LOGGER = logging.getLogger(__name__)

_SLIDE_REF_RE = re.compile(r"\s*s?\s*(\d+)\s*(?:[-–]\s*s?\s*(\d+))?\s*", re.IGNORECASE)
_COMMON_SLIDE_TERM_RATIO_PCT = 60
_OUTLINE_TIERS: tuple[tuple[int, int, int], ...] = (
    (0, 10, 5),
    (1, 10, 3),
    (2, 5, 3),
)
_SHORT_CHUNK_CHARS = 150
_STRIP_TERM_CHARS = " \t\r\n.,;:!?()[]{}\"\'"
_CORROBORATED_SOURCES = frozenset({"user", "metadata", "doc", "user_correction", "builtin"})
UNRESOLVED_REASON_PRIORITY: dict[str, int] = {
    "failed_verification": 5,
    "uncorroborated_identity": 4,
    "low_confidence": 3,
    "chunk_failed": 2,
    "skipped_top_n": 1,
    "not_decoded": 0,
}

_CHUNK_SYSTEM_PROMPT = (
    "Bạn là chuyên gia phân tích bài giảng và chuẩn hóa thuật ngữ chuyên ngành trong bản ghi âm ASR tiếng Việt.\n"
    "Trong văn bản mỗi chunk, các ứng viên nghi ngờ có thể được đánh dấu nội tuyến dạng "
    "[[bề mặt|xN|p0.XX]] hoặc [[bề mặt|xN]] (xN là số lần xuất hiện, p0.XX là xác suất thấp nhất của ASR).\n"
    "Hãy trả về DUY NHẤT một đối tượng JSON theo mẫu:\n"
    "{\n"
    '  "chunks": [\n'
    "    {\n"
    '      "chunk_id": 0,\n'
    '      "chunk_topic": "chủ đề ngắn gọn của đoạn",\n'
    '      "continues_previous": false,\n'
    '      "subtopics": ["tiểu chủ đề 1", "tiểu chủ đề 2"],\n'
    '      "slide_refs": [1, 2],\n'
    '      "resolved_terms": [\n'
    "        {\n"
    '          "raw_form": "cụm từ gốc xuất hiện trong chunk (KHÔNG kèm dấu [[...|...]])",\n'
    '          "canonical": "thuật ngữ chuẩn xác",\n'
    '          "keep_english": true,\n'
    '          "evidence": "trích đoạn ngắn nguyên văn trong chunk",\n'
    '          "confidence": "high"\n'
    "        }\n"
    "      ],\n"
    '      "related_terms": ["thuật ngữ liên quan không có trong resolved_terms"]\n'
    "    }\n"
    "  ]\n"
    "}\n\n"
    "Quy tắc bắt buộc:\n"
    "1. Trả về đúng đủ mọi chunk_id được cung cấp.\n"
    "2. raw_form PHẢI tồn tại nguyên văn theo ranh giới từ trong chunk tương ứng (bỏ phần bọc [[...|x...|p...]]). Không tự bịa raw_form.\n"
    "3. Chỉ đặt confidence=\"high\" khi ngữ cảnh hoặc dàn ý slide khẳng định chắc chắn thuật ngữ chuẩn; nếu phân vân đặt \"low\" hoặc bỏ qua.\n"
    "4. continues_previous là true nếu chunk tiếp tục cùng chủ đề với chunk ngay trước đó, false nếu chuyển chủ đề mới, hoặc null cho chunk 0.\n"
    "5. slide_refs chỉ chứa các số trang/slide hợp lệ từ dàn ý slide (hoặc [] nếu không có slide phù hợp).\n"
    "6. Không lặp lại thuật ngữ đã có trong resolved_terms vào related_terms. Chỉ xuất JSON thuần hợp lệ."
)


@dataclass
class SlideOutlineResult:
    outline_text: str
    group_map: dict[int, list[int]]
    tier_used: int
    total_slides: int
    outline_hash: str


@dataclass
class TranscriptChunk:
    chunk_id: int
    start_sec: float
    end_sec: float
    segment_indices: list[int]
    segment_ids: list[int]
    raw_text: str
    marked_text: str
    signals: list[RawSignal]
    marked_signal_keys: set[str]
    skipped_top_n_keys: set[str]


@dataclass
class ChunkAnalysis:
    chunk_id: int
    chunk_topic: str
    subtopics: list[str]
    slide_refs: list[int]
    resolved_terms: list[dict[str, Any]]
    related_terms: list[str]
    continues_previous: bool | None = None


@dataclass
class ChunkAnalysisResult:
    chunks: list[TranscriptChunk]
    analyses: list[ChunkAnalysis]
    resolved_terms: list[Term]
    related_terms: list[Term]
    unresolved_signals: list[RawSignal]
    slide_terms_map: dict[int, list[str]]
    stats: dict[str, Any]
    warnings: list[str]


def _get_dg_helpers():
    # Nạp lười để tránh vòng lặp import khi dynamic_glossary gọi chunk_glossary ở Task 4
    from dynamic_glossary import _is_keep_english, _strip_json_fences

    return _is_keep_english, _strip_json_fences


def normalize_signal_key(text: str) -> str:
    """Chuẩn hóa khóa tín hiệu theo NFC, gom khoảng trắng và casefold."""
    if not isinstance(text, str):
        return ""
    return " ".join(_nfc(text).split()).casefold()


def _clean_term_text(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    return " ".join(_nfc(raw).split()).strip(_STRIP_TERM_CHARS)


def _dedupe_clean_strings(items: Any) -> list[str]:
    if not isinstance(items, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for raw in items:
        if not isinstance(raw, str):
            continue
        cleaned = _nfc(raw).strip()
        key = normalize_signal_key(cleaned)
        if key and key not in seen:
            seen.add(key)
            result.append(cleaned)
    return result


def _word_boundary_pattern(clean_text: str) -> re.Pattern[str]:
    parts = clean_text.split()
    body = r"\s+".join(re.escape(part) for part in parts)
    return re.compile(rf"(?<!\w){body}(?!\w)", re.IGNORECASE)


def _raw_form_in_text(clean_raw: str, raw_text: str) -> bool:
    if not clean_raw or not any(ch.isalnum() for ch in clean_raw):
        return False
    normalized = " ".join(_nfc(raw_text).split())
    return bool(_word_boundary_pattern(clean_raw).search(normalized))


def _format_signal_marker(surface: str, sig: RawSignal) -> str:
    if sig.min_prob is not None:
        return f"[[{surface}|x{sig.count}|p{sig.min_prob:.2f}]]"
    return f"[[{surface}|x{sig.count}]]"


def _inject_inline_markers(raw_text: str, top_signals: list[RawSignal]) -> tuple[str, set[str]]:
    if not raw_text or not top_signals:
        return raw_text, set()

    ordered = sorted(
        top_signals,
        key=lambda s: (-len(_clean_term_text(s.text)), normalize_signal_key(s.text)),
    )
    spans: list[tuple[int, int, str, str]] = []
    marked_keys: set[str] = set()

    for sig in ordered:
        clean = _clean_term_text(sig.text)
        if not clean or not any(ch.isalnum() for ch in clean):
            continue
        key = normalize_signal_key(sig.text)
        pattern = _word_boundary_pattern(clean)
        for match in pattern.finditer(raw_text):
            start, end = match.span()
            if any(not (end <= s_start or start >= s_end) for s_start, s_end, _, _ in spans):
                continue
            spans.append((start, end, _format_signal_marker(match.group(0), sig), key))
            marked_keys.add(key)

    if not spans:
        return raw_text, set()

    spans.sort(key=lambda item: (item[0], item[1]))
    parts: list[str] = []
    cursor = 0
    for start, end, replacement, _ in spans:
        parts.append(raw_text[cursor:start])
        parts.append(replacement)
        cursor = end
    parts.append(raw_text[cursor:])
    return "".join(parts), marked_keys


def build_transcript_chunks(
    raw_segments: list[Segment],
    signals: list[RawSignal],
    *,
    chars_target: int = 2000,
    max_markers: int = 10,
) -> list[TranscriptChunk]:
    """Gom các segment liên tiếp theo ngưỡng ký tự và gắn marker nội tuyến cho top-N tín hiệu."""
    if not raw_segments:
        return []

    target_min = max(1, int(chars_target * 0.9))
    target_max = max(target_min, int(chars_target * 1.1))

    groups: list[list[tuple[int, Segment, str]]] = []
    buf: list[tuple[int, Segment, str]] = []
    buf_chars = 0

    for idx, seg in enumerate(raw_segments):
        seg_text = _nfc(seg.text).strip() if isinstance(seg.text, str) else ""
        sep_len = 1 if (buf and seg_text and buf_chars > 0) else 0
        add_chars = len(seg_text) + sep_len
        if buf and (buf_chars >= target_min or (seg_text and buf_chars + add_chars > target_max)):
            groups.append(buf)
            buf = []
            buf_chars = 0
            add_chars = len(seg_text)
        buf.append((idx, seg, seg_text))
        if seg_text:
            buf_chars += add_chars
    if buf:
        groups.append(buf)

    sig_entries: list[tuple[RawSignal, set[int], str]] = [
        (sig, set(sig.segment_ids), _clean_term_text(sig.text))
        for sig in signals
    ]

    marker_cap = max(0, max_markers)
    chunks: list[TranscriptChunk] = []
    for chunk_id, group in enumerate(groups):
        segment_indices = [idx for idx, _, _ in group]
        segment_ids = [seg.id for _, seg, _ in group]
        chunk_seg_id_set = set(segment_ids)
        start_sec = float(group[0][1].start)
        end_sec = float(group[-1][1].end)
        raw_text = "\n".join(text for _, _, text in group if text)

        chunk_signals: list[RawSignal] = []
        for sig, sig_seg_ids, clean in sig_entries:
            if sig_seg_ids:
                if chunk_seg_id_set & sig_seg_ids:
                    chunk_signals.append(sig)
            elif raw_text and _raw_form_in_text(clean, raw_text):
                chunk_signals.append(sig)

        ranked = sorted(
            chunk_signals,
            key=lambda s: (
                -(1 if s.count >= 2 else 0),
                -len(s.reasons),
                s.min_prob if s.min_prob is not None else 1.0,
                -s.count,
                normalize_signal_key(s.text),
            ),
        )
        top_signals = ranked[:marker_cap]
        skipped_signals = ranked[marker_cap:]
        marked_text, marked_keys = _inject_inline_markers(raw_text, top_signals)
        skipped_keys = {
            key
            for sig in skipped_signals
            if (key := normalize_signal_key(sig.text))
        }

        chunks.append(
            TranscriptChunk(
                chunk_id=chunk_id,
                start_sec=start_sec,
                end_sec=end_sec,
                segment_indices=segment_indices,
                segment_ids=segment_ids,
                raw_text=raw_text,
                marked_text=marked_text,
                signals=ranked,
                marked_signal_keys=marked_keys,
                skipped_top_n_keys=skipped_keys,
            )
        )

    return chunks


class SignalTracker:
    """Theo dõi toàn bộ tín hiệu Lượt 1 và kiểm chứng Option A (zero-drop invariant)."""

    def __init__(
        self,
        signals: list[RawSignal],
        corroborated_terms: list[Term] | None = None,
        slide_terms_map: dict[int, list[str]] | None = None,
    ) -> None:
        self.initial_keys: set[str] = set()
        self.pending: dict[str, RawSignal] = {}
        self.resolved_initial: set[str] = set()
        self._best_reason: dict[str, str] = {}
        self._resolved_by_canonical: dict[str, Term] = {}
        self._resolved_term_keys: set[str] = set()
        self._uncorroborated_identity_keys: set[str] = set()

        for sig in signals:
            key = normalize_signal_key(sig.text)
            if not key:
                continue
            self.initial_keys.add(key)
            if key not in self.pending:
                self.pending[key] = replace(
                    sig,
                    reasons=list(sig.reasons),
                    segment_ids=list(sig.segment_ids),
                    unresolved_reason=None,
                )
            else:
                existing = self.pending[key]
                existing.count = max(existing.count, sig.count)
                for reason in sig.reasons:
                    if reason not in existing.reasons:
                        existing.reasons.append(reason)
                if sig.min_prob is not None and (
                    existing.min_prob is None or sig.min_prob < existing.min_prob
                ):
                    existing.min_prob = sig.min_prob
                existing.segment_ids = sorted(set(existing.segment_ids) | set(sig.segment_ids))

        self.corroborated_keys: set[str] = set()
        for term in corroborated_terms or ():
            if term.source not in _CORROBORATED_SOURCES:
                continue
            tkey = normalize_signal_key(term.term)
            if tkey:
                self.corroborated_keys.add(tkey)
            for variant in term.variants:
                vkey = normalize_signal_key(variant)
                if vkey:
                    self.corroborated_keys.add(vkey)

        for terms_list in (slide_terms_map or {}).values():
            for raw_term in terms_list:
                skey = normalize_signal_key(raw_term)
                if skey:
                    self.corroborated_keys.add(skey)

    @property
    def unresolved_initial(self) -> set[str]:
        return set(self.pending.keys())

    @property
    def blocked_related_keys(self) -> set[str]:
        return self._resolved_term_keys | self._uncorroborated_identity_keys

    def _record_reason(self, key: str, reason: str) -> None:
        if key not in self.pending:
            return
        prev = self._best_reason.get(key)
        if prev is None or UNRESOLVED_REASON_PRIORITY.get(reason, 0) > UNRESOLVED_REASON_PRIORITY.get(prev, 0):
            self._best_reason[key] = reason

    def mark_skipped_top_n(self, chunks: list[TranscriptChunk]) -> None:
        """Gắn nhãn skipped_top_n cho các tín hiệu chỉ nằm ngoài top-N ở mọi chunk xuất hiện."""
        ever_marked: set[str] = set()
        ever_skipped: set[str] = set()
        for chunk in chunks:
            ever_marked.update(chunk.marked_signal_keys)
            ever_skipped.update(chunk.skipped_top_n_keys)
        for key in ever_skipped - ever_marked:
            self._record_reason(key, "skipped_top_n")

    def record_chunk_failed(self, chunk: TranscriptChunk) -> None:
        """Gắn nhãn chunk_failed cho mọi tín hiệu nằm trong chunk lỗi hoặc bị thiếu."""
        for sig in chunk.signals:
            key = normalize_signal_key(sig.text)
            if key:
                self._record_reason(key, "chunk_failed")

    def apply_chunk_analysis(self, chunk: TranscriptChunk, analysis: ChunkAnalysis) -> None:
        """Kiểm chứng phản hồi resolved_terms của một chunk và cập nhật trạng thái tín hiệu."""
        is_keep_english, _ = _get_dg_helpers()
        for item in analysis.resolved_terms:
            if not isinstance(item, dict):
                continue
            raw_val = item.get("raw_form")
            canon_val = (
                item.get("canonical")
                if isinstance(item.get("canonical"), str)
                else item.get("canonical_term")
            )
            clean_raw = _clean_term_text(raw_val)
            clean_canon = _clean_term_text(canon_val)
            if (
                not clean_raw
                or len(clean_raw) < 2
                or clean_raw.isdigit()
                or not clean_canon
                or len(clean_canon) < 2
                or clean_canon.isdigit()
                or not any(ch.isalnum() for ch in clean_canon)
            ):
                continue

            raw_key = normalize_signal_key(clean_raw)
            canon_key = normalize_signal_key(clean_canon)

            if not _raw_form_in_text(clean_raw, chunk.raw_text):
                self._record_reason(raw_key, "failed_verification")
                continue

            confidence = str(item.get("confidence") or "").strip().lower()
            if confidence != "high":
                self._record_reason(raw_key, "low_confidence")
                continue

            if canon_key == raw_key and canon_key not in self.corroborated_keys:
                self._uncorroborated_identity_keys.add(canon_key)
                self._record_reason(raw_key, "uncorroborated_identity")
                continue

            self.pending.pop(raw_key, None)
            if raw_key in self.initial_keys:
                self.resolved_initial.add(raw_key)

            self._resolved_term_keys.add(raw_key)
            self._resolved_term_keys.add(canon_key)

            raw_keep = item.get("keep_english")
            keep_english = raw_keep if isinstance(raw_keep, bool) else is_keep_english(clean_canon)
            variants = [clean_raw] if raw_key != canon_key else []
            existing = self._resolved_by_canonical.get(canon_key)
            if existing is None:
                self._resolved_by_canonical[canon_key] = Term(
                    term=clean_canon,
                    variants=variants,
                    keep_english=keep_english,
                    source="asr_raw_high",
                )
            else:
                existing_vkeys = {normalize_signal_key(v) for v in existing.variants}
                for var in variants:
                    vkey = normalize_signal_key(var)
                    if vkey not in existing_vkeys:
                        existing_vkeys.add(vkey)
                        existing.variants.append(var)

    def finalize(self) -> tuple[list[Term], list[RawSignal]]:
        """Trả về (resolved_terms, unresolved_signals) với unresolved_reason cho mọi tín hiệu còn lại."""
        unresolved = [
            replace(
                sig,
                reasons=list(sig.reasons),
                segment_ids=list(sig.segment_ids),
                unresolved_reason=self._best_reason.get(key, "not_decoded"),
            )
            for key, sig in self.pending.items()
        ]
        return list(self._resolved_by_canonical.values()), unresolved


def _chunk_cache_key(raw_text: str, domain_label: str, outline_hash: str) -> str:
    payload = f"{raw_text}\0{_nfc(domain_label).strip()}\0{outline_hash}\0{CHUNK_ANALYSIS_PROMPT_VERSION}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _sanitize_chunk_analysis_dict(
    entry: dict[str, Any],
    chunk_id: int,
    outline_res: SlideOutlineResult,
    max_related: int,
) -> ChunkAnalysis:
    raw_topic = entry.get("chunk_topic")
    chunk_topic = _nfc(raw_topic).strip() if isinstance(raw_topic, str) else ""
    raw_cont = entry.get("continues_previous")
    continues_previous = raw_cont if isinstance(raw_cont, bool) else None
    subtopics = _dedupe_clean_strings(entry.get("subtopics"))
    slide_refs = verify_slide_refs(
        entry.get("slide_refs"),
        outline_res.total_slides,
        outline_res.group_map,
    )

    cleaned_resolved: list[dict[str, Any]] = []
    resolved_block_keys: set[str] = set()
    raw_resolved = entry.get("resolved_terms")
    if isinstance(raw_resolved, list):
        for item in raw_resolved:
            if not isinstance(item, dict):
                continue
            item_copy = dict(item)
            if not isinstance(item_copy.get("canonical"), str) and isinstance(
                item_copy.get("canonical_term"), str
            ):
                item_copy["canonical"] = item_copy["canonical_term"]
            for field_name in ("raw_form", "canonical", "evidence", "confidence"):
                if isinstance(item_copy.get(field_name), str):
                    item_copy[field_name] = _nfc(item_copy[field_name]).strip()
            cleaned_resolved.append(item_copy)

            rf = _clean_term_text(item_copy.get("raw_form"))
            cn = _clean_term_text(item_copy.get("canonical"))
            if rf:
                resolved_block_keys.add(normalize_signal_key(rf))
            if cn:
                resolved_block_keys.add(normalize_signal_key(cn))

    related_terms: list[str] = []
    if max_related > 0 and isinstance(entry.get("related_terms"), list):
        seen_rel: set[str] = set()
        for raw_rel in entry["related_terms"]:
            clean_rel = _clean_term_text(raw_rel)
            if (
                len(clean_rel) < 2
                or clean_rel.isdigit()
                or not any(ch.isalnum() for ch in clean_rel)
            ):
                continue
            rkey = normalize_signal_key(clean_rel)
            if rkey in resolved_block_keys or rkey in seen_rel:
                continue
            seen_rel.add(rkey)
            related_terms.append(clean_rel)
            if len(related_terms) >= max_related:
                break

    return ChunkAnalysis(
        chunk_id=chunk_id,
        chunk_topic=chunk_topic,
        subtopics=subtopics,
        slide_refs=slide_refs,
        resolved_terms=cleaned_resolved,
        related_terms=related_terms,
        continues_previous=continues_previous,
    )


def _read_chunk_cache(
    cache_file: Path,
    chunk_id: int,
    outline_res: SlideOutlineResult,
    max_related: int,
) -> ChunkAnalysis | None:
    if not cache_file.exists():
        return None
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("version") != CHUNK_ANALYSIS_PROMPT_VERSION:
        return None
    return _sanitize_chunk_analysis_dict(data, chunk_id, outline_res, max_related)


def _write_chunk_cache(cache_file: Path, analysis: ChunkAnalysis) -> None:
    # NFR-07/NFR-08: loại bỏ hoàn toàn evidence (trích dẫn transcript) trước khi lưu đĩa
    payload = {
        "version": CHUNK_ANALYSIS_PROMPT_VERSION,
        "chunk_topic": analysis.chunk_topic,
        "continues_previous": analysis.continues_previous,
        "subtopics": analysis.subtopics,
        "slide_refs": analysis.slide_refs,
        "resolved_terms": [
            {k: v for k, v in item.items() if k != "evidence"}
            for item in analysis.resolved_terms
        ],
        "related_terms": analysis.related_terms,
    }
    tmp_path: Path | None = None
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        fd, raw_tmp = tempfile.mkstemp(
            dir=cache_file.parent,
            prefix=f".{cache_file.stem}.",
            suffix=".tmp",
        )
        tmp_path = Path(raw_tmp)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False))
        os.replace(tmp_path, cache_file)
        tmp_path = None
    except OSError as exc:
        _LOGGER.warning("Unable to write chunk analysis cache (%s)", type(exc).__name__)
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _build_chunk_batch_prompt(
    batch: list[TranscriptChunk],
    topic: DetectedTopic,
    metadata: LectureMetadata,
    outline_res: SlideOutlineResult,
) -> str:
    lines: list[str] = [
        f"Lĩnh vực: {_nfc(topic.domain_label).strip()} (slug: {topic.domain_slug})",
    ]
    if isinstance(topic.topic_summary, str) and topic.topic_summary.strip():
        lines.append(f"Tóm tắt chủ đề: {_nfc(topic.topic_summary).strip()}")
    if topic.subtopics:
        lines.append("Tiểu chủ đề: " + ", ".join(_nfc(s).strip() for s in topic.subtopics[:15] if s))

    meta_parts = [
        f"{label}: {_nfc(val).strip()}"
        for label, val in (
            ("Tiêu đề", metadata.title),
            ("Chủ đề gợi ý", metadata.topic),
            ("Diễn giả", metadata.speaker),
            ("Công ty", metadata.company),
        )
        if isinstance(val, str) and val.strip()
    ]
    if meta_parts:
        lines.append("Ngữ cảnh bài giảng: " + "; ".join(meta_parts))

    if outline_res.outline_text:
        lines.append("Dàn ý slide/tài liệu:\n" + outline_res.outline_text)

    lines.append("Danh sách các chunk cần phân tích:")
    for chunk in batch:
        lines.append(
            f"\n--- Chunk {chunk.chunk_id} ({chunk.start_sec:.1f}s - {chunk.end_sec:.1f}s) ---\n"
            f"{chunk.marked_text}"
        )
    return "\n".join(lines)


def _call_and_parse_batch_once(
    batch: list[TranscriptChunk],
    topic: DetectedTopic,
    metadata: LectureMetadata,
    outline_res: SlideOutlineResult,
    llm: LLMClient,
    max_related: int,
) -> tuple[dict[int, ChunkAnalysis], bool]:
    _, strip_json_fences = _get_dg_helpers()
    user_prompt = _build_chunk_batch_prompt(batch, topic, metadata, outline_res)
    try:
        raw_response = llm.complete(_CHUNK_SYSTEM_PROMPT, user_prompt)
        parsed = json.loads(strip_json_fences(raw_response))
        if isinstance(parsed, dict):
            raw_chunks = parsed.get("chunks")
            if not isinstance(raw_chunks, list):
                raise ValueError("Missing chunks list in JSON response")
        elif isinstance(parsed, list):
            raw_chunks = parsed
        else:
            raise ValueError("JSON root must be dict or list")
    except Exception as exc:
        # NFR-08: chỉ ghi tên loại ngoại lệ, tuyệt đối không ghi transcript/thuật ngữ
        _LOGGER.warning("Chunk analysis LLM batch failed (%s)", type(exc).__name__)
        return {}, True

    batch_ids = {c.chunk_id for c in batch}
    parsed_by_id: dict[int, ChunkAnalysis] = {}
    for entry in raw_chunks:
        if not isinstance(entry, dict):
            continue
        raw_id = entry.get("chunk_id")
        if isinstance(raw_id, int) and not isinstance(raw_id, bool):
            cid = raw_id
        elif isinstance(raw_id, str) and raw_id.strip().isdigit():
            cid = int(raw_id.strip())
        elif raw_id is None and len(batch) == 1:
            cid = batch[0].chunk_id
        else:
            continue

        if cid not in batch_ids or cid in parsed_by_id:
            continue
        parsed_by_id[cid] = _sanitize_chunk_analysis_dict(entry, cid, outline_res, max_related)

    return parsed_by_id, len(parsed_by_id) < len(batch)


def _call_and_parse_batch(
    batch: list[TranscriptChunk],
    topic: DetectedTopic,
    metadata: LectureMetadata,
    outline_res: SlideOutlineResult,
    llm: LLMClient,
    max_related: int,
) -> tuple[dict[int, ChunkAnalysis], bool]:
    parsed, had_error = _call_and_parse_batch_once(batch, topic, metadata, outline_res, llm, max_related)
    if not had_error or len(batch) == 1:
        return parsed, had_error
    # Một batch lỗi/thiếu chunk: thử lại riêng từng chunk còn thiếu thay vì mất cả batch.
    # Nếu LLM hỏng hẳn (vd. 403) thì các lần thử lại thất bại ngay nhờ circuit breaker trong llm_client.
    for chunk in batch:
        if chunk.chunk_id in parsed:
            continue
        single, _ = _call_and_parse_batch_once([chunk], topic, metadata, outline_res, llm, max_related)
        parsed.update(single)
    return parsed, len(parsed) < len(batch)


def _empty_analysis(chunk_id: int, *, continues_previous: bool | None) -> ChunkAnalysis:
    return ChunkAnalysis(
        chunk_id=chunk_id,
        chunk_topic="",
        subtopics=[],
        slide_refs=[],
        resolved_terms=[],
        related_terms=[],
        continues_previous=continues_previous,
    )


def analyze_chunks(
    raw_segments: list[Segment],
    signals: list[RawSignal],
    topic: DetectedTopic,
    metadata: LectureMetadata,
    corroborated_terms: list[Term],
    llm: LLMClient | None,
    cfg: Config,
    *,
    chunk_cache_dir: Path | None = None,
) -> ChunkAnalysisResult:
    """Phân tích thuật ngữ theo chunk với outline slide, cache theo mode và SignalTracker."""
    is_keep_english, _ = _get_dg_helpers()
    slides = list(metadata.slides or [])
    slide_terms_map = build_slide_terms_map(slides)
    outline_res = build_slide_outline(slides, max_chars=cfg.glossary.slide_outline_max_chars)

    chunks = build_transcript_chunks(
        raw_segments,
        signals,
        chars_target=cfg.glossary.chunk_chars_target,
        max_markers=cfg.glossary.chunk_max_markers,
    )
    tracker = SignalTracker(
        signals,
        corroborated_terms=corroborated_terms,
        slide_terms_map=slide_terms_map,
    )
    tracker.mark_skipped_top_n(chunks)

    cache_enabled = cfg.mode == "experiment"
    cache_dir = Path(chunk_cache_dir) if chunk_cache_dir is not None else DEFAULT_CHUNK_CACHE_DIR
    max_related = cfg.glossary.chunk_max_related_terms

    analyses_by_id: dict[int, ChunkAnalysis] = {}
    cache_keys_by_id: dict[int, str] = {}
    pending_chunks: list[TranscriptChunk] = []
    chunks_skipped_short = 0
    chunks_cached = 0
    chunks_llm_called = 0
    chunks_failed = 0
    warnings: list[str] = []

    for chunk in chunks:
        if len(chunk.raw_text.strip()) < _SHORT_CHUNK_CHARS and not chunk.signals:
            chunks_skipped_short += 1
            analyses_by_id[chunk.chunk_id] = _empty_analysis(chunk.chunk_id, continues_previous=True)
            continue

        if cache_enabled:
            ckey = _chunk_cache_key(chunk.raw_text, topic.domain_label, outline_res.outline_hash)
            cache_keys_by_id[chunk.chunk_id] = ckey
            cached = _read_chunk_cache(cache_dir / f"{ckey}.json", chunk.chunk_id, outline_res, max_related)
            if cached is not None:
                chunks_cached += 1
                analyses_by_id[chunk.chunk_id] = cached
                continue

        pending_chunks.append(chunk)

    failed_chunk_ids: set[int] = set()
    if pending_chunks:
        if llm is None:
            chunks_failed = len(pending_chunks)
            for chunk in pending_chunks:
                failed_chunk_ids.add(chunk.chunk_id)
                analyses_by_id[chunk.chunk_id] = _empty_analysis(chunk.chunk_id, continues_previous=None)
            warnings.append(
                "Không có LLM khả dụng để phân tích thuật ngữ theo chunk; giữ lại toàn bộ tín hiệu để đánh dấu nghi ngờ."
            )
        else:
            batch_size = max(1, cfg.glossary.chunk_batch_size)
            batches = [
                pending_chunks[pos : pos + batch_size]
                for pos in range(0, len(pending_chunks), batch_size)
            ]
            chunks_llm_called = len(pending_chunks)
            max_workers = max(1, cfg.llm.max_concurrency)

            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                batch_outcomes = list(
                    executor.map(
                        lambda b: _call_and_parse_batch(b, topic, metadata, outline_res, llm, max_related),
                        batches,
                    )
                )

            any_batch_error = False
            for batch, (parsed_map, had_error) in zip(batches, batch_outcomes):
                if had_error:
                    any_batch_error = True
                for chunk in batch:
                    parsed_analysis = parsed_map.get(chunk.chunk_id)
                    if parsed_analysis is None:
                        chunks_failed += 1
                        failed_chunk_ids.add(chunk.chunk_id)
                        analyses_by_id[chunk.chunk_id] = _empty_analysis(chunk.chunk_id, continues_previous=None)
                        continue
                    # Lưu cache trước khi chạy SignalTracker để thay đổi Nguồn 1/4 vẫn đánh giá lại Option A
                    if cache_enabled:
                        ckey = cache_keys_by_id.get(chunk.chunk_id)
                        if ckey:
                            _write_chunk_cache(cache_dir / f"{ckey}.json", parsed_analysis)
                    analyses_by_id[chunk.chunk_id] = parsed_analysis

            if any_batch_error or failed_chunk_ids:
                warnings.append(
                    "Không thể gọi LLM hoặc phân tích đầy đủ phản hồi chunk; giữ lại các tín hiệu bị ảnh hưởng để đánh dấu nghi ngờ."
                )

    ordered_analyses = [analyses_by_id[chunk.chunk_id] for chunk in chunks]
    for chunk, analysis in zip(chunks, ordered_analyses):
        if chunk.chunk_id in failed_chunk_ids:
            tracker.record_chunk_failed(chunk)
        else:
            tracker.apply_chunk_analysis(chunk, analysis)

    resolved_terms, unresolved_signals = tracker.finalize()

    blocked_keys = tracker.blocked_related_keys
    related_terms: list[Term] = []
    seen_related_keys: set[str] = set()
    for analysis in ordered_analyses:
        filtered_chunk_related: list[str] = []
        for rel in analysis.related_terms:
            rkey = normalize_signal_key(rel)
            if not rkey or rkey in blocked_keys:
                continue
            filtered_chunk_related.append(rel)
            if rkey not in seen_related_keys:
                seen_related_keys.add(rkey)
                related_terms.append(
                    Term(
                        term=rel,
                        variants=[],
                        keep_english=is_keep_english(rel),
                        source="related_terms",
                    )
                )
        analysis.related_terms = filtered_chunk_related

    reason_counts = Counter(sig.unresolved_reason or "not_decoded" for sig in unresolved_signals)
    stats: dict[str, Any] = {
        "enabled": True,
        "chunks_total": len(chunks),
        "chunks_cached": chunks_cached,
        "chunks_llm_called": chunks_llm_called,
        "chunks_skipped_short": chunks_skipped_short,
        "chunks_failed": chunks_failed,
        "slides_total": outline_res.total_slides,
        "slide_outline_tier": outline_res.tier_used,
        "resolved_terms_count": len(resolved_terms),
        "related_terms_count": len(related_terms),
        "unresolved_by_reason": dict(sorted(reason_counts.items())),
    }

    return ChunkAnalysisResult(
        chunks=chunks,
        analyses=ordered_analyses,
        resolved_terms=resolved_terms,
        related_terms=related_terms,
        unresolved_signals=unresolved_signals,
        slide_terms_map=slide_terms_map,
        stats=stats,
        warnings=warnings,
    )


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_slide_terms_map(slides: list[SlideEntry]) -> dict[int, list[str]]:
    """Giữ nguyên toàn bộ ánh xạ slide_index -> ranked_terms cho Stage 2 (không lọc hay cắt)."""
    return {entry.index: list(entry.ranked_terms) for entry in slides}


def _format_outline_line(header: str, title_words: list[str], terms: list[str]) -> str:
    title = " ".join(_nfc(w).strip() for w in title_words if isinstance(w, str) and w.strip())
    terms_str = ", ".join(terms)
    if title and terms_str:
        return f"{header} {title} | {terms_str}"
    if title:
        return f"{header} {title}"
    if terms_str:
        return f"{header} {terms_str}"
    return header


def _build_tier3_outline(
    ordered_slides: list[SlideEntry],
    filtered_by_idx: dict[int, list[str]],
    max_chars: int,
    total_slides: int,
) -> SlideOutlineResult:
    n_slides = len(ordered_slides)
    for group_size in range(2, max(2, n_slides) + 1):
        lines: list[str] = []
        group_map: dict[int, list[int]] = {}
        for pos in range(0, n_slides, group_size):
            chunk = ordered_slides[pos : pos + group_size]
            a, b = chunk[0].index, chunk[-1].index
            header = f"[S{a}]" if a == b else f"[S{a}-{b}]"

            seen_terms: set[str] = set()
            unique_terms: list[str] = []
            for entry in chunk:
                for term in filtered_by_idx.get(entry.index, ()):
                    key = term.casefold()
                    if key not in seen_terms:
                        seen_terms.add(key)
                        unique_terms.append(term)
                        if len(unique_terms) >= 4:
                            break
                if len(unique_terms) >= 4:
                    break

            lines.append(_format_outline_line(header, chunk[0].title_words[:5], unique_terms))
            indices = list(range(a, b + 1))
            for k in indices:
                group_map[k] = indices

        outline_text = "\n".join(lines)
        if len(outline_text) <= max_chars:
            return SlideOutlineResult(
                outline_text=outline_text,
                group_map=group_map,
                tier_used=3,
                total_slides=total_slides,
                outline_hash=_sha256_text(outline_text),
            )

    # Dự phòng khi max_chars quá nhỏ: giữ đầy đủ dải [S1-N] thay vì cắt mất slide cuối
    a, b = ordered_slides[0].index, ordered_slides[-1].index
    minimal = f"[S{a}]" if a == b else f"[S{a}-{b}]"
    if max_chars <= 0:
        minimal = ""
    elif len(minimal) > max_chars:
        minimal = minimal[:max_chars]
    indices = list(range(a, b + 1))
    return SlideOutlineResult(
        outline_text=minimal,
        group_map={k: indices for k in indices},
        tier_used=3,
        total_slides=total_slides,
        outline_hash=_sha256_text(minimal),
    )


def build_slide_outline(slides: list[SlideEntry], max_chars: int = 3500) -> SlideOutlineResult:
    """Nén dàn ý slide theo 4 tầng sao cho <= max_chars và không bao giờ cắt bỏ các slide cuối."""
    if not slides:
        return SlideOutlineResult(
            outline_text="",
            group_map={},
            tier_used=0,
            total_slides=0,
            outline_hash=_sha256_text(""),
        )

    ordered_slides = sorted(slides, key=lambda s: s.index)
    total_slides = max(s.index for s in ordered_slides)

    common_keys: set[str] = set()
    n_slides = len(ordered_slides)
    if n_slides >= 3:
        doc_freq: Counter[str] = Counter()
        for slide in ordered_slides:
            slide_keys = {
                _nfc(t).strip().casefold()
                for t in slide.ranked_terms
                if isinstance(t, str) and t.strip()
            }
            doc_freq.update(slide_keys)
        common_keys = {
            key
            for key, count in doc_freq.items()
            if count * 100 >= _COMMON_SLIDE_TERM_RATIO_PCT * n_slides
        }

    filtered_by_idx: dict[int, list[str]] = {
        slide.index: [
            _nfc(t).strip()
            for t in slide.ranked_terms
            if isinstance(t, str)
            and t.strip()
            and _nfc(t).strip().casefold() not in common_keys
        ]
        for slide in ordered_slides
    }

    for tier, max_title_words, max_terms in _OUTLINE_TIERS:
        lines = [
            _format_outline_line(
                f"[S{slide.index}]",
                slide.title_words[:max_title_words],
                filtered_by_idx[slide.index][:max_terms],
            )
            for slide in ordered_slides
        ]
        outline_text = "\n".join(lines)
        if len(outline_text) <= max_chars:
            return SlideOutlineResult(
                outline_text=outline_text,
                group_map={},
                tier_used=tier,
                total_slides=total_slides,
                outline_hash=_sha256_text(outline_text),
            )

    return _build_tier3_outline(ordered_slides, filtered_by_idx, max_chars, total_slides)


def verify_slide_refs(
    raw_refs: Any,
    total_slides: int,
    group_map: dict[int, list[int]],
) -> list[int]:
    """Chuẩn hóa, kiểm tra biên [1..total_slides] và bung nhóm nén cho slide_refs từ LLM."""
    if total_slides <= 0 or not raw_refs or isinstance(raw_refs, (str, bytes, dict)):
        return []
    try:
        items = list(raw_refs)
    except TypeError:
        return []

    verified: set[int] = set()
    for item in items:
        if isinstance(item, bool):
            continue
        if isinstance(item, int):
            candidates: tuple[int, ...] | range = (item,) if 1 <= item <= total_slides else ()
        elif isinstance(item, str):
            text = item.strip()
            if len(text) >= 2 and text.startswith("[") and text.endswith("]"):
                text = text[1:-1]
            match = _SLIDE_REF_RE.fullmatch(text)
            if not match:
                continue
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) is not None else start
            if start > end:
                continue
            lo = max(1, start)
            hi = min(total_slides, end)
            candidates = range(lo, hi + 1) if lo <= hi else ()
        else:
            continue

        for idx in candidates:
            mapped = group_map.get(idx)
            if mapped:
                for g in mapped:
                    if isinstance(g, int) and not isinstance(g, bool) and 1 <= g <= total_slides:
                        verified.add(g)
            else:
                verified.add(idx)

    return sorted(verified)
