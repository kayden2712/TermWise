"""Trích xuất ứng viên thuật ngữ và biến thể từ bản ASR thô và tài liệu tham khảo (Task 13b)."""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from config import Config
from errors import UserError
from glossary import apply_rules, strip_diacritics
from llm_client import CachedLLM, LLMClient
from schemas import Candidate, Segment, Term, VariantEvidence

_LOGGER = logging.getLogger(__name__)
_PROBE_SENTINEL = "__TERMWISE_PROBE__"
_MANY_MATCHES_FLAG = "khớp nhiều đoạn"
_EXTRA_MATCH_THRESHOLD = 3
_SUPPORTED_DOC_EXTENSIONS = {".txt", ".md", ".pdf"}
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL | re.IGNORECASE)


@dataclass
class _VerifiedOccurrence:
    variant: str
    segment_id: int
    sentence: str
    replaced: str


@dataclass
class _RawProposal:
    term: str
    keep_english: bool
    variants: list[tuple[str, int]]


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def extract_doc_text(path: Path, max_chars: int) -> str:
    """Đọc tài liệu .txt, .md hoặc .pdf, chuẩn hóa Unicode NFC và cắt tối đa max_chars."""
    target = Path(path)
    if not target.exists() or not target.is_file():
        raise UserError(
            message_vi=f"Không tìm thấy tệp tài liệu '{target.name}'.",
            hint_vi="Kiểm tra lại đường dẫn tệp .txt, .md hoặc .pdf và thử lại.",
        )

    suffix = target.suffix.lower()
    if suffix not in _SUPPORTED_DOC_EXTENSIONS:
        raise UserError(
            message_vi=f"Định dạng tài liệu '{suffix or '(không có đuôi)'}' không được hỗ trợ.",
            hint_vi="Chỉ hỗ trợ tệp tài liệu .txt, .md hoặc .pdf.",
        )

    if suffix in {".txt", ".md"}:
        try:
            raw_text = target.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            raise UserError(
                message_vi=f"Không thể đọc tệp tài liệu '{target.name}' với mã hóa UTF-8.",
                hint_vi="Hãy lưu lại tệp dưới dạng UTF-8 hoặc UTF-8 BOM.",
            ) from None
        text = _nfc(raw_text).strip()
    else:
        try:
            reader = PdfReader(str(target))
            pages_text: list[str] = []
            for page in reader.pages:
                extracted = page.extract_text() or ""
                if extracted.strip():
                    pages_text.append(extracted)
        except Exception:
            raise UserError(
                message_vi=f"Không thể đọc tệp PDF '{target.name}' (tệp có thể bị hỏng hoặc được bảo vệ).",
                hint_vi="Kiểm tra lại tệp PDF hoặc chuyển tài liệu sang .txt/.md.",
            ) from None

        text = _nfc("\n".join(pages_text)).strip()
        if not text:
            raise UserError(
                message_vi=f"Không trích xuất được chữ từ tệp PDF '{target.name}' (có thể là PDF quét ảnh).",
                hint_vi="Hãy dùng tệp PDF có lớp văn bản hoặc chuyển sang định dạng .txt/.md.",
            )

    if max_chars <= 0:
        return ""
    if len(text) > max_chars:
        return text[:max_chars].rstrip()
    return text


def _split_raw_blocks(raw: list[Segment], block_chars: int) -> list[str]:
    """Chia danh sách đoạn ASR thành các khối văn bản có độ dài <= block_chars."""
    limit = max(1, block_chars)
    blocks: list[str] = []
    current_lines: list[str] = []
    current_len = 0

    for seg in raw:
        line = f"[{seg.id}] {_nfc(seg.text).strip()}"
        if len(line) > limit:
            if current_lines:
                blocks.append("\n".join(current_lines))
                current_lines = []
                current_len = 0
            for start in range(0, len(line), limit):
                blocks.append(line[start : start + limit])
            continue

        added_len = len(line) if not current_lines else 1 + len(line)
        if current_lines and current_len + added_len > limit:
            blocks.append("\n".join(current_lines))
            current_lines = [line]
            current_len = len(line)
        else:
            current_lines.append(line)
            current_len += added_len

    if current_lines:
        blocks.append("\n".join(current_lines))
    return blocks


def _build_extraction_system_prompt(topic: str | None, doc_text: str | None) -> str:
    parts = [
        (
            "Bạn là trợ lý trích xuất thuật ngữ chuyên ngành từ bản ghi âm bài giảng tiếng Việt.\n"
            "Hãy trả về DUY NHẤT một mảng JSON hợp lệ theo đúng cấu trúc:\n"
            '[{"term": "tên thuật ngữ chuẩn", "keep_english": true, '
            '"variants": [{"text": "cách viết sai trong bản thô", "segment_id": 0}]}]\n\n'
            "Quy tắc bắt buộc:\n"
            "1. Chỉ đề xuất thuật ngữ thực sự xuất hiện trong bản ghi âm hoặc tài liệu tham khảo được cung cấp.\n"
            "2. Mọi biến thể trong 'variants' phải trích nguyên văn từ đúng đoạn có 'segment_id' tương ứng trong bản ghi âm.\n"
            "3. Cấm tự bịa thêm biến thể không thấy trong bản ghi âm.\n"
            "4. Không dịch thuật ngữ chuyên ngành nước ngoài sang tiếng Việt (đặt keep_english=true cho thuật ngữ giữ nguyên).\n"
            "5. Nếu thuật ngữ đã xuất hiện đúng dạng chuẩn và không có biến thể sai, để 'variants': [].\n"
            "6. Tài liệu tham khảo (nếu có) chỉ dùng làm ngữ cảnh gợi ý thuật ngữ, KHÔNG dùng làm bằng chứng biến thể."
        )
    ]
    if topic and _nfc(topic).strip():
        parts.append(f"Chủ đề bài giảng: {_nfc(topic).strip()}")
    if doc_text and _nfc(doc_text).strip():
        parts.append(
            "Tài liệu tham khảo (chỉ gợi ý thuật ngữ, không dùng làm bằng chứng biến thể):\n"
            + _nfc(doc_text).strip()
        )
    return "\n\n".join(parts)


def _parse_llm_proposals(raw_response: str) -> list[dict[str, Any]]:
    cleaned = _nfc(raw_response).strip()
    fence_match = _FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    parsed = json.loads(cleaned)
    if not isinstance(parsed, list):
        raise ValueError("JSON root must be a list")
    return [item for item in parsed if isinstance(item, dict)]


def _term_in_text_boundary(term: str, text: str, *, fold_diacritics: bool = False) -> bool:
    if not term or not text:
        return False
    haystack = _nfc(text)
    needle = _nfc(term).strip()
    if fold_diacritics:
        haystack = strip_diacritics(haystack)
        needle = strip_diacritics(needle)
    pattern = re.compile(rf"(?<!\w){re.escape(needle)}(?!\w)", re.IGNORECASE)
    return pattern.search(haystack) is not None


def _term_in_raw(canonical: str, keep_english: bool, raw: list[Segment], threshold: float) -> bool:
    probe = Term(term=_PROBE_SENTINEL, variants=[canonical], keep_english=keep_english)
    _, reps = apply_rules(raw, [probe], threshold=threshold)
    if reps:
        return True
    for seg in raw:
        if _term_in_text_boundary(canonical, seg.text, fold_diacritics=not keep_english):
            return True
    return False


def _verify_variant_in_segment(
    canonical: str,
    variant_text: str,
    keep_english: bool,
    seg: Segment,
    threshold: float,
) -> _VerifiedOccurrence | None:
    probe = Term(term=_PROBE_SENTINEL, variants=[variant_text], keep_english=keep_english)
    _, probe_reps = apply_rules([seg], [probe], threshold=threshold)
    if not probe_reps:
        return None

    target_term = Term(term=canonical, variants=[variant_text], keep_english=keep_english)
    updated_segs, apply_reps = apply_rules([seg], [target_term], threshold=threshold)
    if not apply_reps:
        return None

    return _VerifiedOccurrence(
        variant=variant_text,
        segment_id=seg.id,
        sentence=_nfc(seg.text),
        replaced=updated_segs[0].text,
    )


def _index_existing_terms(existing: list[Term]) -> dict[str, set[str]]:
    by_key: dict[str, set[str]] = {}
    for item in existing:
        key = _nfc(item.term).strip().lower()
        if not key:
            continue
        variants_set = by_key.setdefault(key, set())
        for var in item.variants:
            cleaned = _nfc(var).strip().lower()
            if cleaned:
                variants_set.add(cleaned)
    return by_key


def _append_warning(warnings: list[str], message: str) -> None:
    if message not in warnings:
        warnings.append(message)


def _collect_proposals(
    blocks: list[str],
    system_prompt: str,
    client: LLMClient,
    warnings: list[str],
) -> list[_RawProposal]:
    proposals_by_key: dict[str, _RawProposal] = {}

    for block_idx, block_text in enumerate(blocks):
        try:
            response = client.complete(system_prompt, block_text)
        except Exception as exc:
            _LOGGER.warning(
                "Candidate extraction LLM call failed on block %d (%s)",
                block_idx,
                type(exc).__name__,
            )
            _append_warning(
                warnings,
                "Không thể trích xuất ứng viên thuật ngữ từ một phần bản ghi qua LLM; đã bỏ qua phần này.",
            )
            continue

        try:
            items = _parse_llm_proposals(response)
        except (ValueError, json.JSONDecodeError) as exc:
            _LOGGER.warning(
                "Candidate extraction JSON parse failed on block %d (%s)",
                block_idx,
                type(exc).__name__,
            )
            _append_warning(
                warnings,
                "Phản hồi JSON trích xuất ứng viên thuật ngữ không hợp lệ; đã bỏ qua phần này.",
            )
            continue

        for item in items:
            raw_term = item.get("term")
            if not isinstance(raw_term, str):
                continue
            canonical = _nfc(raw_term).strip()
            if not canonical:
                continue

            raw_keep = item.get("keep_english", True)
            keep_english = raw_keep if isinstance(raw_keep, bool) else True

            key = canonical.lower()
            proposal = proposals_by_key.get(key)
            if proposal is None:
                proposal = _RawProposal(term=canonical, keep_english=keep_english, variants=[])
                proposals_by_key[key] = proposal

            raw_variants = item.get("variants")
            if isinstance(raw_variants, list):
                for entry in raw_variants:
                    if not isinstance(entry, dict):
                        continue
                    v_text_raw = entry.get("text")
                    seg_id = entry.get("segment_id")
                    if not isinstance(v_text_raw, str):
                        continue
                    if not isinstance(seg_id, int) or isinstance(seg_id, bool):
                        continue
                    v_text = _nfc(v_text_raw).strip()
                    if v_text:
                        proposal.variants.append((v_text, seg_id))

    return list(proposals_by_key.values())


def _build_candidate(
    proposal: _RawProposal,
    raw: list[Segment],
    seg_by_id: dict[int, Segment],
    clean_doc: str,
    existing_map: dict[str, set[str]],
    cfg: Config,
) -> Candidate | None:
    term_key = proposal.term.lower()
    is_existing = term_key in existing_map
    existing_variants = existing_map.get(term_key, set())

    # 1. Kiểm chứng từng biến thể trên đúng đoạn segment_id bằng lõi apply_rules
    verified_by_variant: dict[str, list[_VerifiedOccurrence]] = {}
    variant_display: dict[str, str] = {}
    seen_pair: set[tuple[str, int]] = set()

    for v_text, seg_id in proposal.variants:
        v_key = v_text.lower()
        if is_existing and v_key in existing_variants:
            continue
        if (v_key, seg_id) in seen_pair:
            continue
        seg = seg_by_id.get(seg_id)
        if seg is None:
            continue
        occ = _verify_variant_in_segment(
            canonical=proposal.term,
            variant_text=v_text,
            keep_english=proposal.keep_english,
            seg=seg,
            threshold=cfg.glossary.fuzzy_threshold,
        )
        if occ is None:
            continue
        seen_pair.add((v_key, seg_id))
        variant_display.setdefault(v_key, occ.variant)
        verified_by_variant.setdefault(v_key, []).append(occ)

    if is_existing:
        if not verified_by_variant:
            return None
        in_raw = True
        in_doc = False
    else:
        in_raw = _term_in_raw(
            proposal.term,
            proposal.keep_english,
            raw,
            cfg.glossary.fuzzy_threshold,
        )
        in_doc = bool(clean_doc) and _term_in_text_boundary(proposal.term, clean_doc)
        if not verified_by_variant and not in_raw and not in_doc:
            return None

    # 2. Tính match_count trên toàn bản thô và gắn cờ nếu khớp >= 3 đoạn ngoài bằng chứng
    flags: list[str] = []
    evidence_list: list[VariantEvidence] = []
    variants_list: list[str] = []

    for v_key, occurrences in verified_by_variant.items():
        display_variant = variant_display[v_key]
        variants_list.append(display_variant)

        probe = Term(
            term=_PROBE_SENTINEL,
            variants=[display_variant],
            keep_english=proposal.keep_english,
        )
        _, all_reps = apply_rules(raw, [probe], threshold=cfg.glossary.fuzzy_threshold)
        matched_seg_ids = {rep.segment_id for rep in all_reps}
        match_count = len(matched_seg_ids)

        cited_seg_ids = {occ.segment_id for occ in occurrences}
        extra_matches = len(matched_seg_ids - cited_seg_ids)
        if extra_matches >= _EXTRA_MATCH_THRESHOLD and _MANY_MATCHES_FLAG not in flags:
            flags.append(_MANY_MATCHES_FLAG)

        for occ in occurrences[: cfg.transcript.max_examples]:
            evidence_list.append(
                VariantEvidence(
                    variant=occ.variant,
                    segment_id=occ.segment_id,
                    sentence=occ.sentence,
                    replaced=occ.replaced,
                    match_count=match_count,
                )
            )

    source = "doc" if (not evidence_list and not in_raw and in_doc) else "asr_raw"
    term_obj = Term(
        term=proposal.term,
        variants=variants_list,
        keep_english=proposal.keep_english,
        source=source,
    )
    return Candidate(
        term=term_obj,
        evidence=evidence_list,
        status="unverified",
        flags=flags,
    )


def extract_candidates(
    raw: list[Segment],
    topic: str | None,
    doc_text: str | None,
    existing: list[Term],
    llm: LLMClient,
    cfg: Config,
    *,
    cache_dir: Path | None = None,
) -> tuple[list[Candidate], list[str]]:
    """Trích xuất ứng viên thuật ngữ từ bản ASR thô & tài liệu, kiểm bằng chứng bằng apply_rules."""
    if not raw:
        return [], []

    client: LLMClient = (
        llm
        if isinstance(llm, CachedLLM)
        else CachedLLM(llm, model=cfg.llm.model, cache_dir=cache_dir, mode=cfg.mode)
    )
    clean_doc = _nfc(doc_text).strip() if doc_text else ""
    system_prompt = _build_extraction_system_prompt(topic, clean_doc or None)
    blocks = _split_raw_blocks(raw, cfg.transcript.block_chars)

    warnings: list[str] = []
    proposals = _collect_proposals(blocks, system_prompt, client, warnings)
    if not proposals:
        return [], warnings

    seg_by_id = {seg.id: seg for seg in raw}
    existing_map = _index_existing_terms(existing)

    candidates: list[Candidate] = []
    for proposal in proposals:
        cand = _build_candidate(
            proposal=proposal,
            raw=raw,
            seg_by_id=seg_by_id,
            clean_doc=clean_doc,
            existing_map=existing_map,
            cfg=cfg,
        )
        if cand is not None:
            candidates.append(cand)
            if len(candidates) >= cfg.transcript.max_candidates:
                break

    return candidates, warnings
