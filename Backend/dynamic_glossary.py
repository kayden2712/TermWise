"""Trích xuất tài liệu ngữ cảnh và thuật ngữ động (Nguồn 1: metadata/slide & Nguồn 2: LLM domain)."""

from __future__ import annotations

import difflib
import json
import logging
import re
import unicodedata
import uuid
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from docx import Document
from pypdf import PdfReader
from rapidfuzz import fuzz

from config import Config
from errors import UserError
from glossary import apply_rules, load_glossary, merge_terms, strip_diacritics
from llm_client import LLMClient
from schemas import (
    DetectedTopic,
    LectureMetadata,
    Replacement,
    Segment,
    SlideEntry,
    SuspiciousItem,
    Term,
    TermCorrectionSuggestion,
    Word,
)

_LOGGER = logging.getLogger(__name__)

SUPPORTED_CONTEXT_DOC_EXTENSIONS = frozenset({".txt", ".md", ".pdf", ".docx", ".pptx"})
DEFAULT_LLM_DOMAIN_CACHE_DIR = Path(__file__).resolve().parent / "cache" / "domain_llm"

_MAX_PPTX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
_PPTX_SLIDE_RE = re.compile(r"^ppt/slides/slide(\d+)\.xml$")
_DRAWINGML_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_A_P_TAG = f"{{{_DRAWINGML_NS}}}p"
_A_T_TAG = f"{{{_DRAWINGML_NS}}}t"

_METADATA_LLM_MIN_CHARS = 40
_METADATA_LLM_MAX_TERMS = 60
_METADATA_LLM_SLIDE_MAX_CHARS = 8000
_DETECT_TOPIC_SLIDE_MAX_CHARS = 2000
_DETECT_TOPIC_MAX_SUBTOPICS = 20
_LLM_DOMAIN_SUPPLEMENTAL_MIN_NEW_SUBTOPICS = 2
_LLM_DOMAIN_SUPPLEMENTAL_MAX_TERMS = 40

_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL | re.IGNORECASE)
_VIETNAMESE_DIACRITICS_RE = re.compile(
    r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]",
    re.IGNORECASE,
)

# Các mẫu trích thuật ngữ cục bộ cho Nguồn 1
_ACRONYM_OR_ALNUM_RE = re.compile(
    r"(?<!\w)(?:[A-Z0-9]*[A-Z][A-Z0-9]*(?:[/-][A-Z0-9]+)*|[A-Za-z]+\d+[A-Za-z0-9]*|\d+[A-Za-z]+[A-Za-z0-9]*)(?!\w)"
)
_HYPHENATED_FOREIGN_RE = re.compile(r"(?<!\w)[A-Za-z]{2,}(?:-[A-Za-z0-9]{2,})+(?!\w)")
_CAMELCASE_RE = re.compile(
    r"(?<!\w)(?:[a-z]+[A-Z][A-Za-z0-9]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*)(?!\w)"
)
_MULTI_CAP_PHRASE_RE = re.compile(
    r"(?<!\w)[A-ZĐ][A-Za-zÀ-ỹà-ỹ0-9-]{1,}(?:\s+[A-ZĐ][A-Za-zÀ-ỹà-ỹ0-9-]{1,})+(?!\w)"
)
_FOREIGN_LATIN_WORD_RE = re.compile(r"(?<!\w)[A-Za-z]{3,}(?!\w)")
_FOREIGN_LETTER_HINT_RE = re.compile(r"[fjwzFJWZ]|(?:tion|sion|ment|ness|ing|ware|flow|chain|dock|port)$", re.IGNORECASE)
_SLIDE_PAGE_MARKER_RE = re.compile(
    r"(?m)^\[(?:Slide|Page)\s+\d+\]\s*$|\n?\[(?:Slide|Page)(?:\s+\d*)?\Z"
)
_COMMON_ENGLISH_SKIP = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "into",
        "over",
        "under",
        "about",
    }
)


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _validate_zip_entries_safe(zf: zipfile.ZipFile, filename: str) -> None:
    """Chặn path traversal và zip bomb (> 50 MB giải nén) trước khi đọc .pptx."""
    total_size = 0
    for info in zf.infolist():
        raw_name = info.filename or ""
        normalized = raw_name.replace("\\", "/")
        parts = normalized.split("/")
        if (
            not normalized
            or "\x00" in raw_name
            or normalized.startswith("/")
            or ".." in parts
            or (len(normalized) >= 2 and normalized[1] == ":" and normalized[0].isalpha())
        ):
            raise UserError(
                message_vi=f"Tệp '{filename}' chứa đường dẫn nội bộ không an toàn.",
                hint_vi="Hãy kiểm tra lại tệp .pptx hoặc xuất lại từ PowerPoint/LibreOffice.",
            )
        if info.file_size < 0:
            raise UserError(
                message_vi=f"Tệp '{filename}' có kích thước mục nén không hợp lệ.",
                hint_vi="Hãy kiểm tra lại tệp .pptx.",
            )
        total_size += info.file_size
        if total_size > _MAX_PPTX_UNCOMPRESSED_BYTES:
            raise UserError(
                message_vi=f"Tệp '{filename}' vượt quá giới hạn giải nén an toàn (50 MB).",
                hint_vi="Hãy giảm dung lượng slide hoặc chuyển sang .pdf/.txt.",
            )


def _extract_pptx_slide_text(xml_bytes: bytes) -> str:
    """Trích toàn bộ chữ trong các thẻ <a:t> của một slide .pptx."""
    root = ET.fromstring(xml_bytes)
    paragraphs: list[str] = []
    for para in root.iter(_A_P_TAG):
        runs = [node.text for node in para.iter(_A_T_TAG) if node.text]
        joined = "".join(runs).strip()
        if joined:
            paragraphs.append(joined)
    if paragraphs:
        return "\n".join(paragraphs)
    # Dự phòng nếu slide có <a:t> không nằm trong <a:p>
    loose = [node.text.strip() for node in root.iter(_A_T_TAG) if node.text and node.text.strip()]
    return "\n".join(loose)


def _build_slide_entry(index: int, cleaned_text: str) -> SlideEntry:
    first_line = next((ln.strip() for ln in cleaned_text.splitlines() if ln.strip()), "")
    return SlideEntry(
        index=index,
        title_words=first_line.split(),
        ranked_terms=extract_local_ranked_terms_from_text(cleaned_text),
    )


def _extract_pptx(target: Path) -> tuple[str, list[SlideEntry]]:
    try:
        with zipfile.ZipFile(target, "r") as zf:
            _validate_zip_entries_safe(zf, target.name)
            slide_entries: list[tuple[int, zipfile.ZipInfo]] = []
            for info in zf.infolist():
                match = _PPTX_SLIDE_RE.match(info.filename.replace("\\", "/"))
                if match:
                    slide_entries.append((int(match.group(1)), info))

            slide_entries.sort(key=lambda item: item[0])
            remaining_bytes = _MAX_PPTX_UNCOMPRESSED_BYTES
            blocks: list[str] = []
            slides: list[SlideEntry] = []
            for slide_num, info in slide_entries:
                with zf.open(info, "r") as handle:
                    raw_xml = handle.read(remaining_bytes + 1)
                if len(raw_xml) > remaining_bytes:
                    raise UserError(
                        message_vi=f"Tệp '{target.name}' vượt quá giới hạn giải nén an toàn (50 MB).",
                        hint_vi="Hãy giảm dung lượng slide hoặc chuyển sang .pdf/.txt.",
                    )
                remaining_bytes -= len(raw_xml)
                slide_text = _nfc(_extract_pptx_slide_text(raw_xml)).strip()
                if slide_text:
                    blocks.append(f"[Slide {slide_num}]\n{slide_text}")
                    slides.append(_build_slide_entry(slide_num, slide_text))
    except UserError:
        raise
    except Exception:
        raise UserError(
            message_vi=f"Không thể đọc tệp PowerPoint '{target.name}' (tệp có thể bị hỏng hoặc được bảo vệ).",
            hint_vi="Kiểm tra lại tệp .pptx hoặc chuyển sang .pdf/.txt.",
        ) from None

    text = "\n".join(blocks).strip()
    if not text:
        raise UserError(
            message_vi=f"Không trích xuất được chữ từ tệp '{target.name}' (slide có thể chỉ chứa ảnh).",
            hint_vi="Hãy dùng slide có văn bản hoặc xuất sang .pdf/.txt.",
        )
    return text, slides


def _extract_docx(target: Path) -> str:
    try:
        doc = Document(str(target))
        parts: list[str] = []
        for para in doc.paragraphs:
            cleaned = para.text.strip()
            if cleaned:
                parts.append(cleaned)
        for table in doc.tables:
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells if cell.text and cell.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
    except Exception:
        raise UserError(
            message_vi=f"Không thể đọc tệp Word '{target.name}' (tệp có thể bị hỏng).",
            hint_vi="Kiểm tra lại tệp .docx hoặc chuyển sang .txt/.md.",
        ) from None

    text = _nfc("\n".join(parts)).strip()
    if not text:
        raise UserError(
            message_vi=f"Tệp Word '{target.name}' không có nội dung văn bản.",
            hint_vi="Hãy kiểm tra lại nội dung tệp .docx.",
        )
    return text


def _extract_pdf(target: Path) -> tuple[str, list[SlideEntry]]:
    try:
        reader = PdfReader(str(target))
        blocks: list[str] = []
        slides: list[SlideEntry] = []
        for page_num, page in enumerate(reader.pages, start=1):
            extracted = _nfc(page.extract_text() or "").strip()
            if extracted:
                blocks.append(f"[Page {page_num}]\n{extracted}")
                slides.append(_build_slide_entry(page_num, extracted))
    except Exception:
        raise UserError(
            message_vi=f"Không thể đọc tệp PDF '{target.name}' (tệp có thể bị hỏng hoặc được bảo vệ).",
            hint_vi="Kiểm tra lại tệp PDF hoặc chuyển tài liệu sang .txt/.md.",
        ) from None

    text = "\n".join(blocks).strip()
    if not text:
        raise UserError(
            message_vi=f"Không trích xuất được chữ từ tệp PDF '{target.name}' (có thể là PDF quét ảnh).",
            hint_vi="Hãy dùng tệp PDF có lớp văn bản hoặc chuyển sang định dạng .txt/.md.",
        )
    return text, slides


def extract_context_doc_with_slides(path: Path, max_chars: int) -> tuple[str, list[SlideEntry]]:
    """Trích xuất văn bản và toàn bộ danh sách SlideEntry trước khi cắt văn bản theo max_chars."""
    target = Path(path)
    if not target.exists() or not target.is_file():
        raise UserError(
            message_vi=f"Không tìm thấy tệp tài liệu '{target.name}'.",
            hint_vi="Kiểm tra lại đường dẫn tệp và thử lại.",
        )

    suffix = target.suffix.lower()
    if suffix not in SUPPORTED_CONTEXT_DOC_EXTENSIONS:
        raise UserError(
            message_vi=f"Định dạng tài liệu '{suffix or '(không có đuôi)'}' không được hỗ trợ.",
            hint_vi="Chỉ hỗ trợ tệp .txt, .md, .pdf, .docx hoặc .pptx.",
        )

    slides: list[SlideEntry] = []
    if suffix in {".txt", ".md"}:
        try:
            raw_text = target.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError):
            raise UserError(
                message_vi=f"Không thể đọc tệp tài liệu '{target.name}' với mã hóa UTF-8.",
                hint_vi="Hãy lưu lại tệp dưới dạng UTF-8 hoặc UTF-8 BOM.",
            ) from None
        text = _nfc(raw_text).strip()
        if not text:
            raise UserError(
                message_vi=f"Tệp tài liệu '{target.name}' đang trống.",
                hint_vi="Hãy chọn tệp có nội dung văn bản.",
            )
    elif suffix == ".pdf":
        text, slides = _extract_pdf(target)
    elif suffix == ".docx":
        text = _extract_docx(target)
    else:
        text, slides = _extract_pptx(target)

    if max_chars <= 0:
        return "", slides
    if len(text) > max_chars:
        return text[:max_chars].rstrip(), slides
    return text, slides


def extract_context_doc_text(path: Path, max_chars: int) -> str:
    """Trích xuất văn bản từ .txt/.md/.pdf/.docx/.pptx, chuẩn hóa NFC và cắt tối đa max_chars."""
    text, _ = extract_context_doc_with_slides(path, max_chars)
    return text


def _is_keep_english(term: str) -> bool:
    return not bool(_VIETNAMESE_DIACRITICS_RE.search(term))


def _clean_local_term(raw_term: str) -> str | None:
    cleaned = _nfc(raw_term).strip(" \t\r\n.,;:!?()[]{}\"'")
    if len(cleaned) < 2 or cleaned.isdigit() or cleaned.lower() in _COMMON_ENGLISH_SKIP:
        return None
    return cleaned


def _iter_local_term_candidates(text: str) -> list[tuple[str, bool | None]]:
    """Trích ứng viên thuật ngữ theo bucket ưu tiên: viết tắt/mã số trước, rồi cụm/tên riêng."""
    normalized = _SLIDE_PAGE_MARKER_RE.sub("", _nfc(text))
    candidates: list[tuple[str, bool | None]] = []

    for regex in (_ACRONYM_OR_ALNUM_RE, _HYPHENATED_FOREIGN_RE, _CAMELCASE_RE):
        for match in regex.finditer(normalized):
            cleaned = _clean_local_term(match.group(0))
            if cleaned is not None:
                candidates.append((cleaned, True))

    for match in _MULTI_CAP_PHRASE_RE.finditer(normalized):
        phrase = match.group(0).strip()
        if all(_is_ascii_or_viet_stopword(w) for w in phrase.split()):
            continue
        cleaned = _clean_local_term(phrase)
        if cleaned is not None:
            candidates.append((cleaned, None))

    for match in _FOREIGN_LATIN_WORD_RE.finditer(normalized):
        word = match.group(0)
        if _VIETNAMESE_DIACRITICS_RE.search(word):
            continue
        lower_word = word.lower()
        if lower_word in _VIETNAMESE_STOPWORDS or lower_word in _COMMON_ENGLISH_SKIP:
            continue
        if (word[0].isupper() and _is_weird_latin_token(word)) or _FOREIGN_LETTER_HINT_RE.search(word):
            cleaned = _clean_local_term(word)
            if cleaned is not None:
                candidates.append((cleaned, True))

    return candidates


def extract_local_ranked_terms_from_text(text: str) -> list[str]:
    """Trích thuật ngữ cục bộ ưu tiên viết tắt/mã số rồi cụm/tên riêng, khử trùng lặp không phân biệt hoa thường."""
    if not isinstance(text, str) or not text.strip():
        return []
    seen: set[str] = set()
    ranked: list[str] = []
    for term, _ in _iter_local_term_candidates(text):
        key = term.casefold()
        if key not in seen:
            seen.add(key)
            ranked.append(term)
    return ranked


def _add_term_entry(
    store: dict[str, Term],
    raw_term: str,
    *,
    keep_english: bool | None = None,
    vi_equivalent: str | None = None,
) -> None:
    cleaned = _clean_local_term(raw_term)
    if cleaned is None:
        return
    key = cleaned.lower()

    resolved_keep = _is_keep_english(cleaned) if keep_english is None else keep_english
    cleaned_vi = _nfc(vi_equivalent).strip() if isinstance(vi_equivalent, str) and vi_equivalent.strip() else None

    existing = store.get(key)
    if existing is None:
        store[key] = Term(
            term=cleaned,
            variants=[],
            keep_english=resolved_keep,
            vi_equivalent=cleaned_vi,
            source="metadata",
        )
    elif existing.vi_equivalent is None and cleaned_vi is not None:
        existing.vi_equivalent = cleaned_vi


def _extract_local_metadata_candidates(metadata: LectureMetadata) -> dict[str, Term]:
    store: dict[str, Term] = {}

    # Diễn giả và tên công ty nguyên cụm (nếu người dùng cung cấp)
    for field_val in (metadata.company, metadata.speaker):
        if isinstance(field_val, str) and field_val.strip():
            _add_term_entry(store, field_val)

    text_fields = [
        metadata.topic,
        metadata.title,
        metadata.description,
        metadata.speaker,
        metadata.company,
        metadata.slide_text,
    ]
    for raw_field in text_fields:
        if not isinstance(raw_field, str) or not raw_field.strip():
            continue
        for term, keep_eng in _iter_local_term_candidates(raw_field):
            _add_term_entry(store, term, keep_english=keep_eng)

    return store


def _build_metadata_llm_context(metadata: LectureMetadata) -> str:
    lines: list[str] = []
    labeled_fields = (
        ("Chủ đề gợi ý", metadata.topic),
        ("Tiêu đề", metadata.title),
        ("Mô tả", metadata.description),
        ("Diễn giả", metadata.speaker),
        ("Công ty/Tổ chức", metadata.company),
    )
    for label, value in labeled_fields:
        if isinstance(value, str) and value.strip():
            lines.append(f"{label}: {_nfc(value).strip()}")

    if isinstance(metadata.slide_text, str) and metadata.slide_text.strip():
        slide_excerpt = _nfc(metadata.slide_text).strip()[:_METADATA_LLM_SLIDE_MAX_CHARS]
        lines.append(f"Nội dung slide/tài liệu:\n{slide_excerpt}")

    return "\n".join(lines)


def _strip_json_fences(raw_response: str) -> str:
    cleaned = _nfc(raw_response).strip()
    fence_match = _FENCE_RE.match(cleaned)
    if fence_match:
        return fence_match.group(1).strip()
    return cleaned


def _parse_llm_term_list(raw_response: str) -> list[dict[str, Any]]:
    parsed = json.loads(_strip_json_fences(raw_response))
    if isinstance(parsed, dict) and isinstance(parsed.get("terms"), list):
        parsed = parsed["terms"]
    if not isinstance(parsed, list):
        raise ValueError("JSON root must be a list")
    return [item for item in parsed if isinstance(item, dict)]


def extract_metadata_terms(
    metadata: LectureMetadata,
    llm: LLMClient | None = None,
) -> tuple[list[Term], list[str]]:
    """Trích thuật ngữ Nguồn 1 từ metadata bài giảng & slide (cục bộ + tùy chọn LLM)."""
    store = _extract_local_metadata_candidates(metadata)
    warnings: list[str] = []

    combined_context = _build_metadata_llm_context(metadata)
    if llm is not None and len(combined_context) > _METADATA_LLM_MIN_CHARS:
        system_prompt = (
            "Bạn là trợ lý trích xuất thuật ngữ chuyên ngành từ metadata và slide bài giảng.\n"
            f"Hãy trả về DUY NHẤT một mảng JSON tối đa {_METADATA_LLM_MAX_TERMS} phần tử theo dạng:\n"
            '[{"term": "tên thuật ngữ hoặc tên riêng chuẩn", "keep_english": true, '
            '"vi_equivalent": "nghĩa tiếng Việt ngắn hoặc null"}]\n\n'
            "Quy tắc:\n"
            "1. Chỉ trích thuật ngữ chuyên ngành, viết tắt, tên công ty, sản phẩm, diễn giả xuất hiện trong ngữ cảnh.\n"
            "2. Không tự bịa thêm thuật ngữ không liên quan.\n"
            "3. Đặt keep_english=true cho thuật ngữ/tên riêng nước ngoài cần giữ nguyên dạng chuẩn."
        )
        try:
            response = llm.complete(system_prompt, combined_context)
            items = _parse_llm_term_list(response)
            llm_count = 0
            for item in items:
                if llm_count >= _METADATA_LLM_MAX_TERMS:
                    break
                raw_term = item.get("term")
                if not isinstance(raw_term, str) or not raw_term.strip():
                    continue
                raw_keep = item.get("keep_english")
                keep_english = raw_keep if isinstance(raw_keep, bool) else None
                raw_vi = item.get("vi_equivalent")
                vi_eq = raw_vi if isinstance(raw_vi, str) else None
                _add_term_entry(store, raw_term, keep_english=keep_english, vi_equivalent=vi_eq)
                llm_count += 1
        except Exception as exc:
            # NFR-08: chỉ ghi tên loại ngoại lệ, không ghi metadata hay slide text vào log
            _LOGGER.warning("Metadata term extraction LLM call skipped (%s)", type(exc).__name__)
            warnings.append(
                "Không thể gọi LLM rút trích thêm thuật ngữ từ metadata/slide; đang dùng kết quả tách cục bộ."
            )

    return list(store.values()), warnings


def sanitize_domain_slug(raw: str) -> str:
    """Chuẩn hóa tên/mã lĩnh vực thành slug ASCII an toàn cho tên tệp."""
    if not isinstance(raw, str):
        raise UserError(
            message_vi="Tên lĩnh vực không hợp lệ.",
            hint_vi="Hãy nhập tên lĩnh vực dạng văn bản không rỗng.",
        )

    normalized = _nfc(raw).strip()
    if not normalized:
        raise UserError(
            message_vi="Tên lĩnh vực không được để trống.",
            hint_vi="Hãy nhập tên lĩnh vực hợp lệ bằng chữ hoặc số.",
        )

    if "/" in normalized or "\\" in normalized or ".." in normalized or "\x00" in normalized:
        raise UserError(
            message_vi="Tên lĩnh vực chứa ký tự đường dẫn không được phép.",
            hint_vi="Không dùng '/', '\\\\', '..' hoặc ký tự điều khiển trong tên lĩnh vực.",
        )

    ascii_lower = strip_diacritics(normalized).lower()
    slug = _SLUG_NON_ALNUM_RE.sub("_", ascii_lower).strip("_")
    if not slug:
        raise UserError(
            message_vi="Tên lĩnh vực không chứa ký tự chữ hoặc số hợp lệ.",
            hint_vi="Hãy đặt tên lĩnh vực có ít nhất một chữ cái hoặc chữ số.",
        )
    return slug


def _sample_char_slices(full_text: str, slice_chars: int) -> dict[str, str]:
    start_slice = full_text[:slice_chars].rstrip()
    end_slice = full_text[-slice_chars:].lstrip()
    mid_lo = max(slice_chars, (len(full_text) - slice_chars) // 2)
    mid_hi = min(len(full_text) - slice_chars, mid_lo + slice_chars)
    mid_slice = full_text[mid_lo:mid_hi].strip()
    return {"start": start_slice, "middle": mid_slice, "end": end_slice}


def _take_segments_forward(seg_texts: list[str], limit_chars: int) -> tuple[list[str], int]:
    chosen: list[str] = []
    cur_len = 0
    idx = 0
    while idx < len(seg_texts):
        seg = seg_texts[idx]
        add_len = len(seg) + (1 if chosen else 0)
        if cur_len + add_len > limit_chars:
            break
        chosen.append(seg)
        cur_len += add_len
        idx += 1
    return chosen, idx


def _take_segments_backward(seg_texts: list[str], min_idx: int, limit_chars: int) -> tuple[list[str], int]:
    chosen_rev: list[str] = []
    cur_len = 0
    idx = len(seg_texts) - 1
    while idx >= min_idx:
        seg = seg_texts[idx]
        add_len = len(seg) + (1 if chosen_rev else 0)
        if cur_len + add_len > limit_chars:
            break
        chosen_rev.append(seg)
        cur_len += add_len
        idx -= 1
    chosen_rev.reverse()
    return chosen_rev, idx + 1


def _take_segments_middle(
    seg_texts: list[str],
    lo_idx: int,
    hi_idx: int,
    full_len: int,
    limit_chars: int,
) -> list[str]:
    if lo_idx >= hi_idx:
        return []

    target_char = full_len // 2
    acc = 0
    mid_idx = (lo_idx + hi_idx) // 2
    for idx, seg in enumerate(seg_texts):
        acc += len(seg) + (1 if idx > 0 else 0)
        if acc >= target_char:
            mid_idx = max(lo_idx, min(hi_idx - 1, idx))
            break

    if len(seg_texts[mid_idx]) > limit_chars:
        return []

    selected_lo = mid_idx
    selected_hi = mid_idx + 1
    cur_len = len(seg_texts[mid_idx])

    left = mid_idx - 1
    right = mid_idx + 1
    prefer_left = True
    while left >= lo_idx or right < hi_idx:
        added = False
        candidates = (
            [("left", left), ("right", right)] if prefer_left else [("right", right), ("left", left)]
        )
        for side, cand_idx in candidates:
            if side == "left" and cand_idx >= lo_idx:
                add_len = len(seg_texts[cand_idx]) + 1
                if cur_len + add_len <= limit_chars:
                    selected_lo = cand_idx
                    cur_len += add_len
                    left -= 1
                    added = True
                    break
                left = lo_idx - 1
            elif side == "right" and cand_idx < hi_idx:
                add_len = len(seg_texts[cand_idx]) + 1
                if cur_len + add_len <= limit_chars:
                    selected_hi = cand_idx + 1
                    cur_len += add_len
                    right += 1
                    added = True
                    break
                right = hi_idx
        if not added:
            break
        prefer_left = not prefer_left

    return seg_texts[selected_lo:selected_hi]


def sample_transcript(raw_segments: list[Segment], slice_chars: int = 1500) -> dict[str, str]:
    """Lấy tối đa 3 lát cắt đầu/giữa/cuối rời nhau từ danh sách đoạn transcript thô."""
    if slice_chars <= 0:
        return {"start": "", "middle": "", "end": ""}

    seg_texts = [
        _nfc(seg.text).strip()
        for seg in raw_segments
        if isinstance(seg.text, str) and seg.text.strip()
    ]
    if not seg_texts:
        return {"start": "", "middle": "", "end": ""}

    full_text = "\n".join(seg_texts)
    if len(full_text) <= slice_chars * 3:
        return {"start": full_text, "middle": "", "end": ""}

    start_texts, start_end = _take_segments_forward(seg_texts, slice_chars)
    end_texts, end_start = _take_segments_backward(seg_texts, start_end, slice_chars)
    middle_texts = _take_segments_middle(seg_texts, start_end, end_start, len(full_text), slice_chars)

    if start_texts and middle_texts and end_texts:
        return {
            "start": "\n".join(start_texts),
            "middle": "\n".join(middle_texts),
            "end": "\n".join(end_texts),
        }

    return _sample_char_slices(full_text, slice_chars)


def _dedupe_clean_strings(items: Any, *, limit: int | None = None) -> list[str]:
    if not isinstance(items, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for raw in items:
        if not isinstance(raw, str):
            continue
        cleaned = _nfc(raw).strip()
        key = cleaned.casefold()
        if cleaned and key not in seen:
            seen.add(key)
            result.append(cleaned)
            if limit is not None and len(result) >= limit:
                break
    return result


def _build_fallback_topic(metadata: LectureMetadata) -> DetectedTopic:
    raw_topic = _nfc(metadata.topic).strip() if isinstance(metadata.topic, str) else ""
    raw_title = _nfc(metadata.title).strip() if isinstance(metadata.title, str) else ""

    fb_slug = "chung"
    fb_label = raw_title or "Tổng quát"
    if raw_topic:
        try:
            fb_slug = sanitize_domain_slug(raw_topic)
            fb_label = raw_topic
        except UserError:
            pass

    return DetectedTopic(
        domain_slug=fb_slug,
        domain_label=fb_label,
        topic_summary="",
        subtopics=[],
    )


def _build_topic_detection_prompt(
    samples: dict[str, str],
    metadata: LectureMetadata,
    existing_domains: list[str],
) -> str:
    parts: list[str] = []
    meta_lines: list[str] = []
    for label, value in (
        ("Chủ đề gợi ý", metadata.topic),
        ("Tiêu đề", metadata.title),
        ("Mô tả", metadata.description),
        ("Diễn giả", metadata.speaker),
        ("Công ty/Tổ chức", metadata.company),
    ):
        if isinstance(value, str) and value.strip():
            meta_lines.append(f"{label}: {_nfc(value).strip()}")

    if isinstance(metadata.slide_text, str) and metadata.slide_text.strip():
        slide_head = _nfc(metadata.slide_text).strip()[:_DETECT_TOPIC_SLIDE_MAX_CHARS]
        meta_lines.append(f"Đoạn đầu slide/tài liệu:\n{slide_head}")

    if meta_lines:
        parts.append("Thông tin bài giảng:\n" + "\n".join(meta_lines))

    if existing_domains:
        parts.append("Các gói lĩnh vực đã có: " + ", ".join(existing_domains))

    slice_labels = (("start", "Đoạn đầu"), ("middle", "Đoạn giữa"), ("end", "Đoạn cuối"))
    transcript_blocks = [
        f"[{title}]\n{samples[key]}"
        for key, title in slice_labels
        if samples.get(key)
    ]
    if transcript_blocks:
        parts.append("Mẫu transcript Lượt 1:\n" + "\n\n".join(transcript_blocks))

    return "\n\n".join(parts)


def detect_topic_from_raw(
    raw_segments: list[Segment],
    metadata: LectureMetadata,
    llm: LLMClient | None,
    existing_domains: list[str] | None = None,
) -> tuple[DetectedTopic, list[str]]:
    """Nhận diện chủ đề bài giảng từ mẫu transcript Lượt 1 và metadata (có fallback an toàn)."""
    fallback = _build_fallback_topic(metadata)
    if llm is None:
        return fallback, [
            "Không có LLM khả dụng để nhận diện chủ đề tự động; đang dùng chủ đề dự phòng."
        ]

    samples = sample_transcript(raw_segments)
    clean_existing = _dedupe_clean_strings(list(existing_domains or []))
    user_prompt = _build_topic_detection_prompt(samples, metadata, clean_existing)

    system_prompt = (
        "Bạn là trợ lý phân loại chủ đề bài giảng tiếng Việt.\n"
        "Hãy trả về DUY NHẤT một đối tượng JSON theo mẫu:\n"
        '{"domain_slug": "logistics", "domain_label": "Logistics và Chuỗi cung ứng", '
        '"topic_summary": "Tóm tắt ngắn chủ đề bài giảng", "subtopics": ["WMS", "TMS", "3PL"]}\n\n'
        "Quy tắc:\n"
        "1. domain_slug là mã ASCII chữ thường không dấu, nối bằng dấu gạch dưới (vd: logistics, cntt, tai_chinh).\n"
        "2. Nếu danh sách gói lĩnh vực đã có phù hợp với nội dung hoặc chủ đề gợi ý, ưu tiên dùng đúng domain_slug đó.\n"
        "3. subtopics liệt kê các tiểu chủ đề, khái niệm hoặc mảng nghiệp vụ chính của bài giảng."
    )

    warnings: list[str] = []
    try:
        response = llm.complete(system_prompt, user_prompt)
        parsed = json.loads(_strip_json_fences(response))
        if not isinstance(parsed, dict):
            raise ValueError("JSON root must be an object")
    except Exception as exc:
        # NFR-08: chỉ ghi loại ngoại lệ, không ghi transcript hay metadata vào log
        _LOGGER.warning("Topic detection LLM call failed (%s)", type(exc).__name__)
        return fallback, ["Không thể gọi LLM nhận diện chủ đề; đang dùng chủ đề dự phòng."]

    raw_slug = parsed.get("domain_slug")
    try:
        if not isinstance(raw_slug, str):
            raise UserError(message_vi="domain_slug missing", hint_vi="")
        domain_slug = sanitize_domain_slug(raw_slug)
    except UserError:
        domain_slug = fallback.domain_slug
        warnings.append("LLM trả về mã lĩnh vực không hợp lệ; đã dùng mã lĩnh vực dự phòng.")

    raw_label = parsed.get("domain_label")
    domain_label = (
        _nfc(raw_label).strip()
        if isinstance(raw_label, str) and raw_label.strip()
        else fallback.domain_label
    )

    raw_summary = parsed.get("topic_summary")
    topic_summary = (
        _nfc(raw_summary).strip()
        if isinstance(raw_summary, str) and raw_summary.strip()
        else fallback.topic_summary
    )

    subtopics = _dedupe_clean_strings(parsed.get("subtopics"), limit=_DETECT_TOPIC_MAX_SUBTOPICS)
    return (
        DetectedTopic(
            domain_slug=domain_slug,
            domain_label=domain_label,
            topic_summary=topic_summary,
            subtopics=subtopics,
        ),
        warnings,
    )


def _resolve_domain_cache_path(cache_dir: Path | None, slug: str) -> Path:
    base_dir = Path(cache_dir) if cache_dir is not None else DEFAULT_LLM_DOMAIN_CACHE_DIR
    resolved_dir = base_dir.resolve()
    target = base_dir / f"{slug}.json"
    if target.resolve().parent != resolved_dir:
        raise UserError(
            message_vi="Đường dẫn cache lĩnh vực vượt ra ngoài thư mục cho phép.",
            hint_vi="Hãy kiểm tra lại tên lĩnh vực.",
        )
    return target


def _parse_llm_domain_terms(items: list[dict[str, Any]], *, limit: int) -> list[Term]:
    terms: list[Term] = []
    seen: set[str] = set()
    for item in items:
        raw_term = item.get("term")
        if not isinstance(raw_term, str):
            continue
        cleaned = _nfc(raw_term).strip(" \t\r\n.,;:!?()[]{}\"'")
        if len(cleaned) < 2 or cleaned.isdigit():
            continue
        key = cleaned.casefold()
        if key in seen or key in _COMMON_ENGLISH_SKIP:
            continue
        seen.add(key)

        raw_keep = item.get("keep_english")
        keep_english = raw_keep if isinstance(raw_keep, bool) else _is_keep_english(cleaned)
        raw_vi = item.get("vi_equivalent")
        vi_eq = _nfc(raw_vi).strip() if isinstance(raw_vi, str) and raw_vi.strip() else None

        terms.append(
            Term(
                term=cleaned,
                variants=[],
                keep_english=keep_english,
                vi_equivalent=vi_eq,
                source="llm_domain",
            )
        )
        if len(terms) >= limit:
            break
    return terms


def _load_llm_domain_cache(cache_path: Path) -> tuple[list[Term], list[str]] | None:
    if not cache_path.is_file():
        return None
    try:
        raw_text = cache_path.read_text(encoding="utf-8-sig")
        parsed = json.loads(raw_text)
        if not isinstance(parsed, dict) or not isinstance(parsed.get("terms"), list):
            raise ValueError("Invalid domain cache structure")

        subtopics = _dedupe_clean_strings(parsed.get("subtopics"))
        term_dicts = [item for item in parsed["terms"] if isinstance(item, dict)]
        terms: list[Term] = []
        seen: set[str] = set()
        for item in term_dicts:
            raw_term = item.get("term")
            if not isinstance(raw_term, str) or not raw_term.strip():
                continue
            cleaned = _nfc(raw_term).strip()
            key = cleaned.casefold()
            if key in seen:
                continue
            seen.add(key)
            raw_keep = item.get("keep_english")
            keep_english = raw_keep if isinstance(raw_keep, bool) else _is_keep_english(cleaned)
            raw_vi = item.get("vi_equivalent")
            vi_eq = _nfc(raw_vi).strip() if isinstance(raw_vi, str) and raw_vi.strip() else None
            raw_variants = item.get("variants")
            variants = _dedupe_clean_strings(raw_variants) if isinstance(raw_variants, list) else []
            terms.append(
                Term(
                    term=cleaned,
                    variants=variants,
                    keep_english=keep_english,
                    vi_equivalent=vi_eq,
                    source="llm_domain",
                )
            )
        return terms, subtopics
    except Exception as exc:
        _LOGGER.warning("Failed to read LLM domain cache (%s)", type(exc).__name__)
        return None


def _write_llm_domain_cache(
    cache_path: Path,
    topic: DetectedTopic,
    subtopics: list[str],
    terms: list[Term],
) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "domain_slug": topic.domain_slug,
        "domain_label": _nfc(topic.domain_label).strip(),
        "subtopics": subtopics,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "terms": [
            {
                "term": _nfc(item.term).strip(),
                "variants": [_nfc(v).strip() for v in item.variants if isinstance(v, str) and v.strip()],
                "keep_english": bool(item.keep_english),
                "vi_equivalent": (
                    _nfc(item.vi_equivalent).strip()
                    if isinstance(item.vi_equivalent, str) and item.vi_equivalent.strip()
                    else None
                ),
                "source": "llm_domain",
            }
            for item in terms
            if isinstance(item.term, str) and item.term.strip()
        ],
    }
    tmp_path = cache_path.with_name(f".{cache_path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp_path.replace(cache_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _merge_domain_terms(existing: list[Term], additions: list[Term]) -> list[Term]:
    merged: list[Term] = []
    by_key: dict[str, Term] = {}
    for item in existing:
        key = item.term.casefold()
        if key not in by_key:
            copy_item = Term(
                term=item.term,
                variants=list(item.variants),
                keep_english=item.keep_english,
                vi_equivalent=item.vi_equivalent,
                source="llm_domain",
            )
            by_key[key] = copy_item
            merged.append(copy_item)

    for item in additions:
        key = item.term.casefold()
        found = by_key.get(key)
        if found is None:
            new_item = Term(
                term=item.term,
                variants=list(item.variants),
                keep_english=item.keep_english,
                vi_equivalent=item.vi_equivalent,
                source="llm_domain",
            )
            by_key[key] = new_item
            merged.append(new_item)
        elif found.vi_equivalent is None and item.vi_equivalent is not None:
            found.vi_equivalent = item.vi_equivalent

    return merged


def _request_llm_domain_terms(
    llm: LLMClient,
    topic: DetectedTopic,
    subtopics: list[str],
    *,
    limit: int,
    existing_terms: list[str] | None = None,
) -> list[Term]:
    system_prompt = (
        "Bạn là chuyên gia biên soạn từ điển thuật ngữ chuyên ngành cho bài giảng tại Việt Nam.\n"
        f"Hãy trả về DUY NHẤT một mảng JSON tối đa {limit} phần tử theo dạng:\n"
        '[{"term": "thuật ngữ hoặc từ viết tắt", "keep_english": true, '
        '"vi_equivalent": "nghĩa tiếng Việt ngắn hoặc null"}]\n\n'
        "Quy tắc:\n"
        "1. Liệt kê thuật ngữ chuyên ngành, từ viết tắt và khái niệm cốt lõi hay gặp trong giảng dạy tại Việt Nam.\n"
        "2. Đặt keep_english=true cho thuật ngữ tiếng Anh/quốc tế thường giữ nguyên dạng chuẩn."
    )
    prompt_lines = [f"Lĩnh vực: {_nfc(topic.domain_label).strip()}"]
    if isinstance(topic.topic_summary, str) and topic.topic_summary.strip():
        prompt_lines.append(f"Mô tả chủ đề: {_nfc(topic.topic_summary).strip()}")
    if subtopics:
        prompt_lines.append("Tiểu chủ đề cần tập trung: " + ", ".join(subtopics))
    if existing_terms:
        prompt_lines.append(
            "Tránh lặp lại các thuật ngữ đã có sau: " + ", ".join(existing_terms[:60])
        )

    response = llm.complete(system_prompt, "\n".join(prompt_lines))
    items = _parse_llm_term_list(response)
    return _parse_llm_domain_terms(items, limit=limit)


def fetch_llm_domain_terms(
    topic: DetectedTopic,
    llm: LLMClient | None,
    *,
    cache_dir: Path | None = None,
    max_terms: int = 100,
) -> tuple[list[Term], list[str]]:
    """Lấy thuật ngữ Nguồn 2 từ kiến thức LLM theo lĩnh vực, có cache riêng dưới cache_dir."""
    slug = sanitize_domain_slug(topic.domain_slug)
    cache_path = _resolve_domain_cache_path(cache_dir, slug)
    if max_terms <= 0:
        return [], []

    topic_subtopics = _dedupe_clean_strings(list(topic.subtopics))
    cached = _load_llm_domain_cache(cache_path)

    if cached is not None:
        cached_terms, cached_subtopics = cached
        cached_sub_keys = {sub.casefold() for sub in cached_subtopics}
        new_subtopics = [sub for sub in topic_subtopics if sub.casefold() not in cached_sub_keys]

        if len(new_subtopics) < _LLM_DOMAIN_SUPPLEMENTAL_MIN_NEW_SUBTOPICS:
            return cached_terms[:max_terms], []

        if llm is None:
            return cached_terms[:max_terms], [
                "Không có LLM khả dụng để bổ sung thuật ngữ cho tiểu chủ đề mới; đang dùng cache hiện có."
            ]

        supp_limit = min(_LLM_DOMAIN_SUPPLEMENTAL_MAX_TERMS, max_terms)
        try:
            new_terms = _request_llm_domain_terms(
                llm,
                topic,
                new_subtopics,
                limit=supp_limit,
                existing_terms=[item.term for item in cached_terms],
            )
            existing_keys = {item.term.casefold() for item in cached_terms}
            capped_additions = [
                item for item in new_terms if item.term.casefold() not in existing_keys
            ][:_LLM_DOMAIN_SUPPLEMENTAL_MAX_TERMS]
            merged_terms = _merge_domain_terms(cached_terms, capped_additions)
            merged_subtopics = _dedupe_clean_strings(cached_subtopics + new_subtopics)
            normalized_topic = DetectedTopic(
                domain_slug=slug,
                domain_label=topic.domain_label,
                topic_summary=topic.topic_summary,
                subtopics=merged_subtopics,
            )
            _write_llm_domain_cache(cache_path, normalized_topic, merged_subtopics, merged_terms)
            return merged_terms[:max_terms], []
        except Exception as exc:
            _LOGGER.warning("Supplemental LLM domain terms fetch failed (%s)", type(exc).__name__)
            return cached_terms[:max_terms], [
                "Không thể gọi LLM bổ sung thuật ngữ cho tiểu chủ đề mới; đang dùng cache hiện có."
            ]

    if llm is None:
        return [], ["Không có LLM khả dụng để sinh thuật ngữ theo lĩnh vực."]

    try:
        terms = _request_llm_domain_terms(llm, topic, topic_subtopics, limit=max_terms)
        if terms:
            normalized_topic = DetectedTopic(
                domain_slug=slug,
                domain_label=topic.domain_label,
                topic_summary=topic.topic_summary,
                subtopics=topic_subtopics,
            )
            _write_llm_domain_cache(cache_path, normalized_topic, topic_subtopics, terms)
        return terms, []
    except Exception as exc:
        _LOGGER.warning("LLM domain terms fetch failed (%s)", type(exc).__name__)
        return [], ["Không thể gọi LLM sinh thuật ngữ theo lĩnh vực."]


_RAW_SIGNAL_MAX_DEFAULT = 50
_RAW_SIGNAL_CONTEXT_MAX_PER_TERM = 2
_RAW_SIGNAL_CONTEXT_SNIPPET_CHARS = 180
_LLM_DOMAIN_PASS1_MIN_RATIO = 75.0

_SIGNAL_TOKEN_RE = re.compile(r"[\w]+(?:[./+-][\w]+)*", re.UNICODE)
_VOWEL_GROUP_RE = re.compile(r"[aeiouy]+", re.IGNORECASE)
_FOREIGN_CONSONANT_CLUSTER_RE = re.compile(
    r"(?:str|spr|scr|spl|sch|chr|thr|bl|br|cl|cr|dr|fl|fr|gl|gr|pl|pr|sc|sk|sl|sm|sn|sp|st|sw|tw|ck|sh|xt|nk|"
    r"([bcdfghjklmnpqrstvwxz])\1|q(?![uùúụủũưừứựửữ]))",
    re.IGNORECASE,
)
_FOREIGN_SUFFIX_RE = re.compile(
    r"(?:tion|sion|ment|ness|able|ible|ology|ware|flow|chain|ing)$",
    re.IGNORECASE,
)
_FOREIGN_ASCII_ONSET_RE = re.compile(r"^p(?![h])", re.IGNORECASE)
_FOREIGN_ASCII_CODA_RE = re.compile(r"(?:(?<!n)g|(?<![cn])h|[bdfjklrsvwxz])$", re.IGNORECASE)

_VIETNAMESE_STOPWORDS = frozenset(
    {
        "a",
        "ai",
        "anh",
        "ạ",
        "ấy",
        "ba",
        "bà",
        "bài",
        "bạn",
        "bao",
        "bây",
        "bằng",
        "bắt",
        "bên",
        "bị",
        "biết",
        "bốn",
        "bởi",
        "bớt",
        "bước",
        "các",
        "cách",
        "cái",
        "cả",
        "cần",
        "chỉ",
        "chị",
        "chiếc",
        "chính",
        "chín",
        "cho",
        "chỗ",
        "chưa",
        "chúng",
        "chương",
        "có",
        "cô",
        "con",
        "còn",
        "của",
        "cùng",
        "cũng",
        "cứ",
        "đã",
        "đang",
        "đây",
        "để",
        "đến",
        "đều",
        "đi",
        "điều",
        "đó",
        "đóng",
        "đủ",
        "đưa",
        "được",
        "dạng",
        "dễ",
        "do",
        "dù",
        "dưới",
        "dùng",
        "dựng",
        "dữ",
        "em",
        "gần",
        "gì",
        "giờ",
        "giữa",
        "hai",
        "hay",
        "hết",
        "hệ",
        "họ",
        "hoặc",
        "học",
        "hôm",
        "hơn",
        "ít",
        "khi",
        "không",
        "kia",
        "lạ",
        "là",
        "lại",
        "làm",
        "lắm",
        "lần",
        "lấy",
        "lên",
        "loại",
        "lúc",
        "mà",
        "mai",
        "mang",
        "mấy",
        "mình",
        "mở",
        "mới",
        "mọi",
        "mỗi",
        "một",
        "mục",
        "muốn",
        "năm",
        "nào",
        "này",
        "nên",
        "nếu",
        "ngày",
        "ngoài",
        "người",
        "nha",
        "nhé",
        "nhiều",
        "nhiêu",
        "như",
        "nhưng",
        "những",
        "nhất",
        "nhận",
        "nó",
        "nọ",
        "nói",
        "nơi",
        "nội",
        "nữa",
        "ông",
        "ở",
        "phải",
        "phần",
        "qua",
        "quá",
        "ra",
        "rằng",
        "rất",
        "rồi",
        "sao",
        "sau",
        "sáu",
        "sẽ",
        "số",
        "sự",
        "ta",
        "tại",
        "tám",
        "tất",
        "tạo",
        "tắt",
        "tháng",
        "thấy",
        "thêm",
        "theo",
        "thế",
        "thì",
        "thôi",
        "thống",
        "thực",
        "thật",
        "tiếp",
        "toàn",
        "tôi",
        "tới",
        "trên",
        "trong",
        "trước",
        "từng",
        "từ",
        "tuy",
        "vào",
        "vài",
        "và",
        "vẫn",
        "vậy",
        "về",
        "vì",
        "ví",
        "dụ",
        "việc",
        "với",
        "vừa",
        "xây",
        "xem",
        "xong",
        "xuống",
    }
)

_VIETNAMESE_STOPWORDS_ASCII = frozenset(strip_diacritics(w) for w in _VIETNAMESE_STOPWORDS)


def _is_ascii_or_viet_stopword(word: str) -> bool:
    lower = word.lower()
    if lower in _VIETNAMESE_STOPWORDS or lower in _COMMON_ENGLISH_SKIP:
        return True
    if not _VIETNAMESE_DIACRITICS_RE.search(word):
        return lower in _VIETNAMESE_STOPWORDS_ASCII
    return False


_MEMORY_SOURCE_PRIORITY: dict[str, int] = {
    "user": 0,
    "metadata": 1,
    "user_correction": 2,
    "builtin": 3,
    "asr_raw_high": 4,
    "asr_raw": 4,
    "doc": 4,
    "llm_domain": 5,
}


@dataclass
class RawSignal:
    text: str
    count: int
    reasons: list[str] = field(default_factory=list)
    min_prob: float | None = None
    segment_ids: list[int] = field(default_factory=list)
    unresolved_reason: str | None = None


@dataclass
class DynamicGlossaryBundle:
    topic: DetectedTopic
    all_terms: list[Term]
    certain_terms: list[Term]
    unresolved_signals: list[RawSignal]
    stats: dict[str, int]
    warnings: list[str]
    chunk_analyses: list[Any] = field(default_factory=list)
    chunks: list[Any] = field(default_factory=list)
    slide_terms_map: dict[int, list[str]] = field(default_factory=dict)
    chunk_stats: dict[str, Any] = field(default_factory=dict)


CERTAIN_SOURCES = frozenset({"user", "metadata", "user_correction", "builtin", "asr_raw_high"})


def _source_rank(source: str) -> int:
    return _MEMORY_SOURCE_PRIORITY.get((source or "").strip().lower(), 6)


def _normalize_match_text(text: str) -> str:
    return " ".join(strip_diacritics(text).lower().split())


def _is_weird_latin_token(token: str) -> bool:
    """Kiểm tra dấu hiệu Latin ngoại lai / ký hiệu kỹ thuật không giống âm tiết tiếng Việt chuẩn."""
    if not token or len(token) < 2:
        return False

    has_alpha = any(ch.isalpha() for ch in token)
    has_digit = any(ch.isdigit() for ch in token)
    if has_alpha and has_digit:
        return True
    if _CAMELCASE_RE.fullmatch(token):
        return True
    if len(token) >= 2 and token.isupper() and has_alpha:
        return True
    if _HYPHENATED_FOREIGN_RE.fullmatch(token) or "+" in token or "/" in token:
        return True

    has_viet_diacritics = bool(_VIETNAMESE_DIACRITICS_RE.search(token))
    if any(ch in "fjwzFJWZ" for ch in token):
        return True
    if not has_viet_diacritics:
        if _FOREIGN_CONSONANT_CLUSTER_RE.search(token):
            return True
        if _FOREIGN_SUFFIX_RE.search(token):
            return True
        if token.isalpha():
            if _FOREIGN_ASCII_ONSET_RE.search(token) or _FOREIGN_ASCII_CODA_RE.search(token):
                return True
            stem = token.lower()
            if len(stem) > 3 and (stem.startswith("qu") or stem.startswith("gi")) and stem[2] in "aeiouy":
                stem = stem[2:]
            if len(_VOWEL_GROUP_RE.findall(stem)) >= 2:
                return True
    return False


def _segment_word_min_probs(seg: Segment) -> dict[str, float]:
    probs: dict[str, float] = {}
    if not seg.words:
        return probs
    for word in seg.words:
        if word.probability is None or not isinstance(word.text, str):
            continue
        cleaned = _nfc(word.text).strip(" \t\r\n.,;:!?()[]{}\"'")
        if not cleaned:
            continue
        key = cleaned.casefold()
        prev = probs.get(key)
        if prev is None or word.probability < prev:
            probs[key] = float(word.probability)
    return probs


def _is_mid_sentence_capitalized(seg_text: str, start_idx: int, token: str) -> bool:
    if not token or not token[0].isupper():
        return False
    prefix = seg_text[:start_idx].rstrip()
    if not prefix:
        return False
    return prefix[-1] not in ".?!:…\n"


def _preferred_surface(counts: Counter[str]) -> str:
    # Ưu tiên dạng chữ xuất hiện nhiều nhất; nếu hòa thì giữ thứ tự xuất hiện đầu tiên
    return max(counts.items(), key=lambda item: item[1])[0]


def extract_raw_signals(
    raw_segments: list[Segment],
    low_prob_threshold: float = 0.5,
    max_signals: int | None = _RAW_SIGNAL_MAX_DEFAULT,
) -> list[RawSignal]:
    """Quét transcript thô Lượt 1 (Nguồn 3) tìm token/cụm 2 từ bất thường hoặc độ tin cậy thấp."""
    if (max_signals is not None and max_signals <= 0) or not raw_segments:
        return []

    unigram_stats: dict[str, dict[str, Any]] = {}
    bigram_stats: dict[str, dict[str, Any]] = {}

    for seg in raw_segments:
        if not isinstance(seg.text, str) or not seg.text.strip():
            continue
        seg_text = _nfc(seg.text)
        word_probs = _segment_word_min_probs(seg)
        tokens_info: list[dict[str, Any]] = []

        for match in _SIGNAL_TOKEN_RE.finditer(seg_text):
            tok = match.group(0).strip("._+-/")
            if len(tok) < 2 or tok.isdigit():
                continue

            lower_tok = tok.lower()
            is_stop = lower_tok in _VIETNAMESE_STOPWORDS or lower_tok in _COMMON_ENGLISH_SKIP
            prob = word_probs.get(tok.casefold())
            is_low_prob = prob is not None and prob < low_prob_threshold
            is_weird = _is_weird_latin_token(tok)
            is_mid_cap = _is_mid_sentence_capitalized(seg_text, match.start(), tok)
            has_viet = bool(_VIETNAMESE_DIACRITICS_RE.search(tok))

            tokens_info.append(
                {
                    "text": tok,
                    "start": match.start(),
                    "end": match.end(),
                    "is_stop": is_stop,
                    "prob": prob,
                    "is_low_prob": is_low_prob,
                    "is_weird": is_weird,
                    "is_mid_cap": is_mid_cap,
                    "has_viet": has_viet,
                }
            )

            if is_stop:
                continue

            key = tok.casefold()
            entry = unigram_stats.setdefault(
                key,
                {
                    "count": 0,
                    "surfaces": Counter(),
                    "seg_ids": set(),
                    "min_prob": None,
                    "weird": False,
                    "mid_cap": False,
                    "non_ordinary": False,
                    "is_bigram": False,
                },
            )
            entry["count"] += 1
            entry["surfaces"][tok] += 1
            entry["seg_ids"].add(seg.id)
            if prob is not None and (entry["min_prob"] is None or prob < entry["min_prob"]):
                entry["min_prob"] = prob
            entry["weird"] = entry["weird"] or is_weird
            entry["mid_cap"] = entry["mid_cap"] or is_mid_cap
            if is_weird or is_mid_cap or is_low_prob:
                entry["non_ordinary"] = True

        for idx in range(len(tokens_info) - 1):
            left = tokens_info[idx]
            right = tokens_info[idx + 1]
            if left["is_stop"] or right["is_stop"]:
                continue
            gap = seg_text[left["end"] : right["start"]]
            if any(ch in ".?!:;\n" for ch in gap):
                continue

            both_no_viet = (not left["has_viet"]) and (not right["has_viet"])
            any_low_prob = left["is_low_prob"] or right["is_low_prob"]
            both_cap = left["text"][0].isupper() and right["text"][0].isupper()
            any_weird = left["is_weird"] or right["is_weird"]
            if not (both_cap or any_low_prob or (both_no_viet and any_weird)):
                continue

            phrase = f"{left['text']} {right['text']}"
            bkey = phrase.casefold()
            bentry = bigram_stats.setdefault(
                bkey,
                {
                    "count": 0,
                    "surfaces": Counter(),
                    "seg_ids": set(),
                    "min_prob": None,
                    "weird": False,
                    "mid_cap": False,
                    "non_ordinary": True,
                    "is_bigram": True,
                },
            )
            bentry["count"] += 1
            bentry["surfaces"][phrase] += 1
            bentry["seg_ids"].add(seg.id)
            for p in (left["prob"], right["prob"]):
                if p is not None and (bentry["min_prob"] is None or p < bentry["min_prob"]):
                    bentry["min_prob"] = p
            bentry["weird"] = bentry["weird"] or left["is_weird"] or right["is_weird"]
            bentry["mid_cap"] = bentry["mid_cap"] or left["is_mid_cap"]

    scored: list[tuple[float, RawSignal]] = []
    for entry in [*unigram_stats.values(), *bigram_stats.values()]:
        count = int(entry["count"])
        min_prob = entry["min_prob"]
        is_low_prob = min_prob is not None and min_prob < low_prob_threshold
        is_repeat = count >= 2 and (
            entry["weird"] or entry["mid_cap"] or is_low_prob or entry["non_ordinary"]
        )
        if entry["is_bigram"] and not is_repeat and not is_low_prob:
            continue

        reasons: list[str] = []
        score = 0.0
        if entry["weird"]:
            reasons.append("weird_latin")
            score += 2.5
        if entry["mid_cap"]:
            reasons.append("mid_cap")
            score += 1.5
        if is_low_prob and min_prob is not None:
            reasons.append("low_prob")
            score += 3.0 + max(0.0, low_prob_threshold - min_prob) * 4.0
        if is_repeat:
            reasons.append("repeat")
            score += min(count, 10) * 1.2

        if not reasons:
            continue

        surface = _preferred_surface(entry["surfaces"])
        scored.append(
            (
                score,
                RawSignal(
                    text=surface,
                    count=count,
                    reasons=reasons,
                    min_prob=round(min_prob, 4) if min_prob is not None else None,
                    segment_ids=sorted(entry["seg_ids"]),
                ),
            )
        )

    scored.sort(key=lambda item: (-item[0], -item[1].count, item[1].text.casefold()))
    selected = scored if max_signals is None else scored[:max_signals]
    return [sig for _, sig in selected]


def _collect_signal_context_snippets(
    signal: RawSignal,
    seg_by_id: dict[int, Segment],
    raw_segments: list[Segment],
    *,
    max_snippets: int = _RAW_SIGNAL_CONTEXT_MAX_PER_TERM,
) -> list[str]:
    snippets: list[str] = []
    seen_texts: set[str] = set()
    candidate_segs: list[Segment] = [seg_by_id[sid] for sid in signal.segment_ids if sid in seg_by_id]
    if not candidate_segs:
        pattern = re.compile(rf"(?<!\w){re.escape(signal.text)}(?!\w)", re.IGNORECASE)
        candidate_segs = [
            seg for seg in raw_segments if isinstance(seg.text, str) and pattern.search(_nfc(seg.text))
        ]

    for seg in candidate_segs:
        cleaned = " ".join(_nfc(seg.text).split()).strip()
        if not cleaned or cleaned in seen_texts:
            continue
        seen_texts.add(cleaned)
        if len(cleaned) > _RAW_SIGNAL_CONTEXT_SNIPPET_CHARS:
            cleaned = cleaned[:_RAW_SIGNAL_CONTEXT_SNIPPET_CHARS].rstrip() + "..."
        snippets.append(cleaned)
        if len(snippets) >= max_snippets:
            break
    return snippets


def _raw_form_exists_in_segments(raw_form: str, normalized_segments: list[str]) -> bool:
    clean = " ".join(_nfc(raw_form).split()).strip(" \t\r\n.,;:!?()[]{}\"'")
    if not clean or not any(ch.isalnum() for ch in clean):
        return False
    pattern = re.compile(rf"(?<!\w){re.escape(clean)}(?!\w)", re.IGNORECASE)
    return any(pattern.search(seg_text) for seg_text in normalized_segments)


def resolve_raw_signals(
    signals: list[RawSignal],
    raw_segments: list[Segment],
    topic: DetectedTopic,
    metadata: LectureMetadata,
    llm: LLMClient | None,
) -> tuple[list[Term], list[RawSignal], list[str]]:
    """Giải mã tín hiệu Lượt 1 bằng LLM và kiểm chứng bắt buộc raw_form tồn tại trong raw_segments."""
    if not signals:
        return [], [], []

    top_signals = signals[:_RAW_SIGNAL_MAX_DEFAULT]
    extra_signals = signals[_RAW_SIGNAL_MAX_DEFAULT:]
    if llm is None:
        return (
            [],
            list(signals),
            ["Không có LLM khả dụng để giải mã tín hiệu từ transcript Lượt 1; giữ lại để đánh dấu nghi ngờ."],
        )

    seg_by_id = {seg.id: seg for seg in raw_segments}
    meta_summary_parts = [
        f"{label}: {_nfc(val).strip()}"
        for label, val in (
            ("Tiêu đề", metadata.title),
            ("Chủ đề gợi ý", metadata.topic),
            ("Diễn giả", metadata.speaker),
            ("Công ty", metadata.company),
            ("Mô tả", metadata.description),
        )
        if isinstance(val, str) and val.strip()
    ]

    prompt_lines = [
        f"Lĩnh vực: {_nfc(topic.domain_label).strip()} (slug: {topic.domain_slug})",
    ]
    if isinstance(topic.topic_summary, str) and topic.topic_summary.strip():
        prompt_lines.append(f"Tóm tắt chủ đề: {_nfc(topic.topic_summary).strip()}")
    if topic.subtopics:
        prompt_lines.append("Tiểu chủ đề: " + ", ".join(topic.subtopics[:15]))
    if meta_summary_parts:
        prompt_lines.append("Ngữ cảnh metadata: " + "; ".join(meta_summary_parts))

    prompt_lines.append("Danh sách tín hiệu cần giải mã từ transcript thô Lượt 1:")
    for idx, sig in enumerate(top_signals, start=1):
        snippets = _collect_signal_context_snippets(sig, seg_by_id, raw_segments)
        examples_text = " | ".join(f'"{snip}"' for snip in snippets) if snippets else "(không có ngữ cảnh)"
        prompt_lines.append(
            f"{idx}. raw_form={sig.text!r} (count={sig.count}, reasons={','.join(sig.reasons)}) — Ví dụ: {examples_text}"
        )

    system_prompt = (
        "Bạn là chuyên gia chuẩn hóa thuật ngữ bị nhận diện sai hoặc viết tắt trong bản ghi âm ASR tiếng Việt.\n"
        "Hãy trả về DUY NHẤT một mảng JSON theo mẫu:\n"
        '[{"raw_form": "cụm từ gốc xuất hiện trong danh sách tín hiệu", '
        '"canonical_term": "dạng chuẩn chính xác", "keep_english": true, "confidence": "high"}]\n\n'
        "Quy tắc:\n"
        "1. raw_form BẮT BUỘC phải giữ nguyên chính xác cụm từ có thật trong danh sách tín hiệu.\n"
        "2. Chỉ đặt confidence=\"high\" khi bạn chắc chắn ngữ cảnh cho thấy raw_form là phiên âm/nghe nhầm hoặc thuật ngữ chuẩn đó.\n"
        "3. Nếu không chắc chắn, đặt confidence=\"low\" hoặc bỏ qua.\n"
        "4. Không tự bịa ra raw_form không có trong bản ghi âm."
    )

    try:
        response = llm.complete(system_prompt, "\n".join(prompt_lines))
        items = _parse_llm_term_list(response)
    except Exception as exc:
        # NFR-08: chỉ ghi loại ngoại lệ, tuyệt đối không ghi nội dung transcript/tín hiệu vào log
        _LOGGER.warning("Raw signal resolution LLM call failed (%s)", type(exc).__name__)
        return (
            [],
            list(signals),
            ["Không thể gọi LLM hoặc phân tích phản hồi giải mã tín hiệu Lượt 1; giữ lại để đánh dấu nghi ngờ."],
        )

    normalized_segments = [
        " ".join(_nfc(seg.text).split())
        for seg in raw_segments
        if isinstance(seg.text, str) and seg.text.strip()
    ]

    resolved_by_key: dict[str, Term] = {}
    resolved_signal_keys: set[str] = set()

    for item in items:
        raw_form_val = item.get("raw_form")
        canonical_val = item.get("canonical_term")
        if not isinstance(raw_form_val, str) or not isinstance(canonical_val, str):
            continue

        clean_raw = " ".join(_nfc(raw_form_val).split()).strip(" \t\r\n.,;:!?()[]{}\"'")
        clean_canonical = _nfc(canonical_val).strip(" \t\r\n.,;:!?()[]{}\"'")
        if not clean_raw or len(clean_canonical) < 2 or clean_canonical.isdigit():
            continue

        # Anti-hallucination: raw_form bắt buộc phải xuất hiện theo ranh giới từ trong raw_segments
        if not _raw_form_exists_in_segments(clean_raw, normalized_segments):
            continue

        confidence = str(item.get("confidence") or "").strip().lower()
        if confidence != "high":
            continue

        resolved_signal_keys.add(clean_raw.casefold())
        raw_keep = item.get("keep_english")
        keep_english = raw_keep if isinstance(raw_keep, bool) else _is_keep_english(clean_canonical)
        variants = [clean_raw] if clean_raw.casefold() != clean_canonical.casefold() else []

        ckey = clean_canonical.casefold()
        existing = resolved_by_key.get(ckey)
        if existing is None:
            resolved_by_key[ckey] = Term(
                term=clean_canonical,
                variants=variants,
                keep_english=keep_english,
                source="asr_raw_high",
            )
        else:
            existing_vkeys = {v.casefold() for v in existing.variants}
            for var in variants:
                if var.casefold() not in existing_vkeys:
                    existing_vkeys.add(var.casefold())
                    existing.variants.append(var)

    unresolved_signals = [
        sig for sig in top_signals if sig.text.casefold() not in resolved_signal_keys
    ] + list(extra_signals)
    return list(resolved_by_key.values()), unresolved_signals, []


def _resolve_glossary_path(glossaries_dir: Path, slug: str) -> Path:
    base_dir = Path(glossaries_dir)
    resolved_dir = base_dir.resolve()
    target = base_dir / f"{slug}.json"
    if target.resolve().parent != resolved_dir:
        raise UserError(
            message_vi="Đường dẫn gói lĩnh vực vượt ra ngoài thư mục cho phép.",
            hint_vi="Hãy kiểm tra lại tên lĩnh vực.",
        )
    return target


def list_clean_domains(glossaries_dir: Path) -> list[tuple[str, int]]:
    """Liệt kê các gói lĩnh vực có ít nhất 1 thuật ngữ sạch (loại bỏ source == 'wiki', không sửa tệp)."""
    base_dir = Path(glossaries_dir)
    if not base_dir.is_dir():
        return []

    domains: list[tuple[str, int]] = []
    for path in sorted(base_dir.glob("*.json"), key=lambda p: p.stem.lower()):
        try:
            terms = load_glossary(path)
        except UserError:
            continue
        clean_count = sum(1 for item in terms if item.source != "wiki")
        if clean_count > 0:
            domains.append((_nfc(path.stem), clean_count))
    return domains


def load_accumulated_memory(
    domain_slug: str,
    explicit_topic: str | None,
    glossaries_dir: Path,
) -> tuple[list[Term], list[str]]:
    """Nạp Bộ nhớ tích lũy (Nguồn 4) từ glossaries_dir, tự động bỏ qua các mục source == 'wiki'."""
    primary_slug = sanitize_domain_slug(domain_slug)
    candidate_slugs = [primary_slug]

    if isinstance(explicit_topic, str) and explicit_topic.strip():
        explicit_slug = sanitize_domain_slug(explicit_topic)
        if explicit_slug != primary_slug:
            candidate_slugs.append(explicit_slug)

    loaded_clean: list[Term] = []
    warnings: list[str] = []
    for slug in candidate_slugs:
        target = _resolve_glossary_path(glossaries_dir, slug)
        if not target.is_file():
            continue
        try:
            terms = load_glossary(target)
        except UserError:
            _LOGGER.warning("Failed to load accumulated memory glossary file")
            warnings.append(f"Không thể đọc gói bộ nhớ lĩnh vực '{slug}'; đã bỏ qua tệp lỗi.")
            continue
        loaded_clean.extend(item for item in terms if item.source != "wiki")

    if not loaded_clean:
        return [], warnings

    user_group = [item for item in loaded_clean if item.source == "user"]
    user_corr_group = [item for item in loaded_clean if item.source == "user_correction"]
    other_group = [
        item for item in loaded_clean if item.source not in {"user", "user_correction", "wiki"}
    ]
    return merge_terms(user_group, user_corr_group, other_group), warnings


def save_user_corrections(
    domain: str,
    items: list[dict[str, Any]],
    glossaries_dir: Path,
) -> tuple[str, int, int]:
    """Lưu chỉnh sửa người dùng xác nhận vào glossaries_dir/<slug>.json (lọc wiki cũ, ghi nguyên tử)."""
    slug = sanitize_domain_slug(domain)
    target = _resolve_glossary_path(glossaries_dir, slug)

    existing_clean: list[Term] = []
    if target.is_file():
        existing_clean = [item for item in load_glossary(target) if item.source != "wiki"]

    merged: list[Term] = []
    by_key: dict[str, Term] = {}
    for item in existing_clean:
        canonical = _nfc(item.term).strip()
        if not canonical:
            continue
        key = canonical.casefold()
        if key not in by_key:
            copied = Term(
                term=canonical,
                variants=[_nfc(v).strip() for v in item.variants if isinstance(v, str) and v.strip()],
                keep_english=bool(item.keep_english),
                vi_equivalent=(
                    _nfc(item.vi_equivalent).strip()
                    if isinstance(item.vi_equivalent, str) and item.vi_equivalent.strip()
                    else None
                ),
                source=_nfc(item.source).strip() or "builtin",
            )
            by_key[key] = copied
            merged.append(copied)

    saved_count = 0
    for raw_item in items:
        if not isinstance(raw_item, dict):
            continue
        raw_term = raw_item.get("term")
        if not isinstance(raw_term, str):
            continue
        term_clean = _nfc(raw_term).strip()
        if not term_clean:
            continue

        raw_orig = raw_item.get("original")
        orig_clean = (
            _nfc(raw_orig).strip()
            if isinstance(raw_orig, str) and raw_orig.strip()
            else ""
        )
        raw_keep = raw_item.get("keep_english")
        keep_english = raw_keep if isinstance(raw_keep, bool) else _is_keep_english(term_clean)
        raw_vi = raw_item.get("vi_equivalent")
        vi_eq = _nfc(raw_vi).strip() if isinstance(raw_vi, str) and raw_vi.strip() else None

        variant_to_add = orig_clean if orig_clean and orig_clean.casefold() != term_clean.casefold() else ""
        key = term_clean.casefold()
        existing = by_key.get(key)

        if existing is None:
            new_term = Term(
                term=term_clean,
                variants=[variant_to_add] if variant_to_add else [],
                keep_english=keep_english,
                vi_equivalent=vi_eq,
                source="user_correction",
            )
            by_key[key] = new_term
            merged.append(new_term)
            saved_count += 1
            continue

        changed = False
        if variant_to_add:
            existing_vkeys = {v.casefold() for v in existing.variants}
            if variant_to_add.casefold() not in existing_vkeys:
                existing.variants.append(variant_to_add)
                changed = True
        if _source_rank(existing.source) > _source_rank("user_correction"):
            existing.source = "user_correction"
            changed = True
        if isinstance(raw_keep, bool) and existing.keep_english != keep_english:
            existing.keep_english = keep_english
            changed = True
        if existing.vi_equivalent is None and vi_eq is not None:
            existing.vi_equivalent = vi_eq
            changed = True
        if changed:
            saved_count += 1

    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "domain": slug,
        "terms": [
            {
                "term": _nfc(item.term).strip(),
                "variants": [_nfc(v).strip() for v in item.variants if isinstance(v, str) and v.strip()],
                "keep_english": bool(item.keep_english),
                "vi_equivalent": (
                    _nfc(item.vi_equivalent).strip()
                    if isinstance(item.vi_equivalent, str) and item.vi_equivalent.strip()
                    else None
                ),
                "source": _nfc(item.source).strip() or "user_correction",
            }
            for item in merged
        ],
    }

    tmp_path = target.with_name(f".{slug}.{uuid.uuid4().hex[:8]}.json.tmp")
    try:
        tmp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp_path.replace(target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    return slug, saved_count, len(merged)


def save_session_glossary(
    domain: str,
    terms: list[Term],
    glossaries_dir: Path,
) -> tuple[str, int, int]:
    """Tự động tổng hợp và gộp gói glossary của phiên vào glossaries_dir/<slug>.json."""
    slug = sanitize_domain_slug(domain)
    if not slug:
        return "", 0, 0
    target = _resolve_glossary_path(glossaries_dir, slug)

    existing_clean: list[Term] = []
    if target.is_file():
        existing_clean = [item for item in load_glossary(target) if item.source != "wiki"]

    merged: list[Term] = []
    by_key: dict[str, Term] = {}
    for item in existing_clean:
        canonical = _nfc(item.term).strip()
        if not canonical:
            continue
        key = canonical.casefold()
        if key not in by_key:
            copied = Term(
                term=canonical,
                variants=[_nfc(v).strip() for v in item.variants if isinstance(v, str) and v.strip()],
                keep_english=bool(item.keep_english),
                vi_equivalent=(
                    _nfc(item.vi_equivalent).strip()
                    if isinstance(item.vi_equivalent, str) and item.vi_equivalent.strip()
                    else None
                ),
                source=_nfc(item.source).strip() or "builtin",
            )
            by_key[key] = copied
            merged.append(copied)

    added_count = 0
    for item in terms:
        src = _nfc(item.source).strip() or "session"
        if src == "wiki":
            continue
        canonical = _nfc(item.term).strip()
        if not canonical:
            continue
        variants = [_nfc(v).strip() for v in item.variants if isinstance(v, str) and v.strip()]
        vi_eq = (
            _nfc(item.vi_equivalent).strip()
            if isinstance(item.vi_equivalent, str) and item.vi_equivalent.strip()
            else None
        )
        key = canonical.casefold()
        existing = by_key.get(key)
        if existing is None:
            new_term = Term(
                term=canonical,
                variants=list(dict.fromkeys(variants)),
                keep_english=bool(item.keep_english),
                vi_equivalent=vi_eq,
                source=src,
            )
            by_key[key] = new_term
            merged.append(new_term)
            added_count += 1
            continue

        existing_vkeys = {v.casefold() for v in existing.variants}
        for v in variants:
            if v.casefold() != key and v.casefold() not in existing_vkeys:
                existing.variants.append(v)
                existing_vkeys.add(v.casefold())
        if existing.vi_equivalent is None and vi_eq is not None:
            existing.vi_equivalent = vi_eq
        if _source_rank(src) < _source_rank(existing.source):
            existing.source = src

    if not merged:
        return slug, 0, 0

    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "domain": slug,
        "terms": [
            {
                "term": _nfc(item.term).strip(),
                "variants": [_nfc(v).strip() for v in item.variants if isinstance(v, str) and v.strip()],
                "keep_english": bool(item.keep_english),
                "vi_equivalent": (
                    _nfc(item.vi_equivalent).strip()
                    if isinstance(item.vi_equivalent, str) and item.vi_equivalent.strip()
                    else None
                ),
                "source": _nfc(item.source).strip() or "session",
            }
            for item in merged
        ],
    }

    tmp_path = target.with_name(f".{slug}.{uuid.uuid4().hex[:8]}.json.tmp")
    try:
        tmp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp_path.replace(target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    return slug, added_count, len(merged)


def _extract_pass1_ngrams(raw_segments: list[Segment], max_n: int = 3) -> dict[int, list[str]]:
    ngrams_by_wc: dict[int, list[str]] = {}
    seen: set[tuple[int, str]] = set()
    for seg in raw_segments:
        if not isinstance(seg.text, str) or not seg.text.strip():
            continue
        norm_tokens = [
            _normalize_match_text(m.group(0))
            for m in _SIGNAL_TOKEN_RE.finditer(_nfc(seg.text))
        ]
        norm_tokens = [tok for tok in norm_tokens if tok]
        for wc in range(1, max_n + 1):
            if len(norm_tokens) < wc:
                continue
            bucket = ngrams_by_wc.setdefault(wc, [])
            for idx in range(len(norm_tokens) - wc + 1):
                ngram = " ".join(norm_tokens[idx : idx + wc])
                if (wc, ngram) not in seen:
                    seen.add((wc, ngram))
                    bucket.append(ngram)
    return ngrams_by_wc


def _prioritize_llm_domain_by_raw(
    llm_terms: list[Term],
    raw_segments: list[Segment],
) -> list[Term]:
    """Đưa các thuật ngữ llm_domain khớp/gần đúng với token ở Pass 1 lên trước nhóm còn lại."""
    if not llm_terms or not raw_segments:
        return list(llm_terms)

    ngrams_by_wc = _extract_pass1_ngrams(raw_segments, max_n=3)
    if not ngrams_by_wc:
        return list(llm_terms)

    matched: list[tuple[float, int, Term]] = []
    unmatched: list[Term] = []

    for idx, term in enumerate(llm_terms):
        norm = _normalize_match_text(term.term)
        if not norm:
            unmatched.append(term)
            continue

        wc = len(norm.split())
        best_score = 0.0
        candidate_ngrams: list[str] = []
        for target_wc in {wc, max(1, wc - 1), wc + 1}:
            candidate_ngrams.extend(ngrams_by_wc.get(target_wc, ()))

        for ngram in candidate_ngrams:
            if ngram == norm:
                best_score = 100.0
                break
            if len(norm) < 4 or len(ngram) < 4:
                continue
            if abs(len(ngram) - len(norm)) > max(2, len(norm) // 3):
                continue
            score = float(fuzz.ratio(ngram, norm))
            if score >= _LLM_DOMAIN_PASS1_MIN_RATIO and score > best_score:
                best_score = score

        if best_score >= _LLM_DOMAIN_PASS1_MIN_RATIO:
            matched.append((best_score, idx, term))
        else:
            unmatched.append(term)

    matched.sort(key=lambda item: (-item[0], item[1]))
    return [item[2] for item in matched] + unmatched


def _resolve_safe_explicit_topic_slug(raw_topic: str | None) -> str | None:
    """Chuyển metadata.topic tự do thành slug an toàn cho bộ nhớ, trả về None nếu không hợp lệ."""
    if not isinstance(raw_topic, str):
        return None
    cleaned = _nfc(raw_topic).strip()
    if not cleaned or ".." in cleaned or "\\" in cleaned or "\x00" in cleaned:
        return None
    candidate = cleaned.replace("/", " ")
    try:
        return sanitize_domain_slug(candidate)
    except UserError:
        return None


def build_dynamic_glossary(
    raw_segments: list[Segment],
    metadata: LectureMetadata,
    user_terms: list[Term],
    llm: LLMClient | None,
    cfg: Config,
    *,
    glossaries_dir: Path,
    domain_cache_dir: Path | None = None,
    chunk_cache_dir: Path | None = None,
) -> DynamicGlossaryBundle:
    """Điều phối nhận diện chủ đề và gộp glossary động theo thứ tự ưu tiên chuẩn (hỗ trợ Stage 1 theo cờ)."""
    clean_domains = [slug for slug, _ in list_clean_domains(glossaries_dir)]
    topic, topic_warnings = detect_topic_from_raw(
        raw_segments,
        metadata,
        llm,
        existing_domains=clean_domains,
    )

    metadata_terms, meta_warnings = extract_metadata_terms(metadata, llm=llm)
    safe_explicit_topic = _resolve_safe_explicit_topic_slug(metadata.topic)
    memory_terms, mem_warnings = load_accumulated_memory(
        topic.domain_slug,
        safe_explicit_topic,
        glossaries_dir,
    )

    explicit_user_group = [
        Term(
            term=_nfc(item.term).strip(),
            variants=[_nfc(v).strip() for v in item.variants if isinstance(v, str) and v.strip()],
            keep_english=bool(item.keep_english),
            vi_equivalent=(
                _nfc(item.vi_equivalent).strip()
                if isinstance(item.vi_equivalent, str) and item.vi_equivalent.strip()
                else None
            ),
            source="user",
            source_title=item.source_title,
            source_page=item.source_page,
            retrieved_at=item.retrieved_at,
            score=item.score,
        )
        for item in user_terms
        if isinstance(item.term, str) and item.term.strip()
    ]
    memory_user_group = [item for item in memory_terms if item.source == "user"]
    user_group = explicit_user_group + memory_user_group
    user_corr_group = [item for item in memory_terms if item.source == "user_correction"]
    builtin_group = [
        item for item in memory_terms if item.source not in {"user", "user_correction", "wiki"}
    ]

    related_terms: list[Term] = []
    chunk_analyses: list[Any] = []
    chunks: list[Any] = []
    slide_terms_map: dict[int, list[str]] = {}
    chunk_stats: dict[str, Any] = {"enabled": False}

    if cfg.glossary.enable_chunk_analysis:
        from chunk_glossary import analyze_chunks

        signals = extract_raw_signals(
            raw_segments,
            low_prob_threshold=cfg.asr.low_prob_threshold,
            max_signals=None,
        )
        chunk_res = analyze_chunks(
            raw_segments,
            signals,
            topic,
            metadata,
            user_group + metadata_terms + memory_terms,
            llm,
            cfg,
            chunk_cache_dir=chunk_cache_dir,
        )
        raw_high_terms = chunk_res.resolved_terms
        related_terms = chunk_res.related_terms
        unresolved_signals = chunk_res.unresolved_signals
        raw_warnings = chunk_res.warnings
        chunk_analyses = chunk_res.analyses
        chunks = chunk_res.chunks
        slide_terms_map = chunk_res.slide_terms_map
        chunk_stats = chunk_res.stats

        chunk_subtopics = [sub for analysis in chunk_analyses for sub in analysis.subtopics]
        if chunk_subtopics:
            topic.subtopics = _dedupe_clean_strings(list(topic.subtopics) + chunk_subtopics)
    else:
        signals = extract_raw_signals(
            raw_segments,
            low_prob_threshold=cfg.asr.low_prob_threshold,
        )
        raw_high_terms, unresolved_signals, raw_warnings = resolve_raw_signals(
            signals,
            raw_segments,
            topic,
            metadata,
            llm,
        )

    llm_domain_terms, domain_warnings = fetch_llm_domain_terms(
        topic,
        llm,
        cache_dir=domain_cache_dir,
        max_terms=cfg.glossary.llm_domain_max_terms,
    )
    reordered_llm_domain = _prioritize_llm_domain_by_raw(llm_domain_terms, raw_segments)

    # Thứ tự ưu tiên tuyệt đối: user > metadata > user_correction > builtin > asr_raw_high > llm_domain > related_terms
    high_priority = merge_terms(user_group, metadata_terms, user_corr_group)
    low_priority = merge_terms(builtin_group, raw_high_terms, reordered_llm_domain)
    all_terms = merge_terms(high_priority, low_priority, related_terms)
    certain_terms = [
        item for item in all_terms if (item.source or "").strip().lower() in CERTAIN_SOURCES
    ]

    stats = {
        "user": len(user_group),
        "metadata": len(metadata_terms),
        "memory": len(memory_terms),
        "asr_raw": len(raw_high_terms),
        "llm_domain": len(llm_domain_terms),
        "certain": len(certain_terms),
        "unresolved_signals": len(unresolved_signals),
        "total": len(all_terms),
    }
    if cfg.glossary.enable_chunk_analysis:
        stats["related_terms"] = len(related_terms)

    warnings = _dedupe_clean_strings(
        topic_warnings + meta_warnings + mem_warnings + raw_warnings + domain_warnings
    )

    return DynamicGlossaryBundle(
        topic=topic,
        all_terms=all_terms,
        certain_terms=certain_terms,
        unresolved_signals=unresolved_signals,
        stats=stats,
        warnings=warnings,
        chunk_analyses=chunk_analyses,
        chunks=chunks,
        slide_terms_map=slide_terms_map,
        chunk_stats=chunk_stats,
    )


_SPAN_STRIP_CHARS = " \t\r\n.,;:!?()[]{}\"'“”‘’…"
_MAX_EDIT_DIFF_SIDE_WORDS = 4
_MAX_EDIT_REWRITE_RATIO = 0.6


def apply_certain_rules(
    segments: list[Segment],
    terms: list[Term],
    *,
    threshold: float = 92.0,
) -> tuple[list[Segment], list[Replacement]]:
    """Chỉ áp dụng luật sửa tự động cho các nguồn tin cậy cao (bỏ qua llm_domain và wiki)."""
    certain = [
        item for item in terms if (item.source or "").strip().lower() in CERTAIN_SOURCES
    ]
    return apply_rules(segments, certain, threshold=threshold)


def _clean_span_token(text: str) -> str:
    return _nfc(text).strip(_SPAN_STRIP_CHARS)


def _find_phrase_in_text(tokens: list[str], proc_text: str) -> str | None:
    if not tokens or not proc_text:
        return None
    pattern = re.compile(
        r"(?<!\w)" + r"[\s,]+".join(re.escape(tok) for tok in tokens) + r"(?!\w)",
        re.IGNORECASE,
    )
    match = pattern.search(proc_text)
    return match.group(0) if match else None


def _group_low_prob_words(
    words: list[Word],
    low_prob_threshold: float,
    proc_text: str,
    seg_id: int,
) -> list[SuspiciousItem]:
    items: list[SuspiciousItem] = []
    group: list[Word] = []

    def _flush() -> None:
        if not group:
            return
        group_tokens = [_clean_span_token(w.text) for w in group]
        matched_text = _find_phrase_in_text(group_tokens, proc_text)
        if matched_text is not None:
            min_prob = min(float(w.probability) for w in group if w.probability is not None)
            items.append(
                SuspiciousItem(
                    segment_id=seg_id,
                    text=matched_text,
                    start=float(group[0].start),
                    end=float(group[-1].end),
                    reason="low_asr_prob",
                    confidence=round(min_prob, 4),
                )
            )
        group.clear()

    for word in words:
        raw_text = word.text if isinstance(word.text, str) else ""
        cleaned = _clean_span_token(raw_text)
        if not cleaned or not any(ch.isalnum() for ch in cleaned):
            continue
        if word.probability is not None and word.probability < low_prob_threshold:
            group.append(word)
        else:
            _flush()
    _flush()
    return items


def _find_word_timing(
    words: list[Word] | None,
    clean_signal: str,
    default_start: float,
    default_end: float,
) -> tuple[float, float]:
    if not words or len(clean_signal.split()) != 1:
        return default_start, default_end
    target = clean_signal.casefold()
    for word in words:
        if isinstance(word.text, str) and _clean_span_token(word.text).casefold() == target:
            return float(word.start), float(word.end)
    return default_start, default_end


def detect_suspicious_items(
    pass2_segments: list[Segment],
    processed_segments: list[Segment],
    *,
    low_prob_threshold: float,
    unresolved_signals: list[RawSignal],
    known_terms: list[Term],
    fallback_segment_ids: set[int],
    max_per_segment: int = 5,
) -> list[SuspiciousItem]:
    """Đánh dấu các vị trí nghi ngờ (fallback LLM, tín hiệu chưa giải mã, xác suất ASR thấp)."""
    if max_per_segment <= 0 or not processed_segments:
        return []

    pass2_by_id = {seg.id: seg for seg in pass2_segments}
    known_keys = {
        _nfc(t.term).strip().casefold()
        for t in known_terms
        if isinstance(t.term, str) and t.term.strip()
    }

    compiled_signals: list[tuple[RawSignal, str, re.Pattern[str]]] = []
    seen_signal_keys: set[str] = set()
    for sig in unresolved_signals:
        clean_sig = _clean_span_token(sig.text)
        if not clean_sig or not any(ch.isalnum() for ch in clean_sig):
            continue
        skey = clean_sig.casefold()
        if skey in known_keys or skey in seen_signal_keys:
            continue
        seen_signal_keys.add(skey)
        pattern = re.compile(rf"(?<!\w){re.escape(clean_sig)}(?!\w)", re.IGNORECASE)
        compiled_signals.append((sig, clean_sig, pattern))

    reason_rank = {"llm_fallback": 0, "unresolved_signal": 1, "low_asr_prob": 2}
    all_items: list[SuspiciousItem] = []

    for proc_seg in processed_segments:
        proc_text = _nfc(proc_seg.text).strip() if isinstance(proc_seg.text, str) else ""
        if not proc_text:
            continue

        pass2_seg = pass2_by_id.get(proc_seg.id)
        pass2_words = pass2_seg.words if pass2_seg is not None else None
        seg_start = float(proc_seg.start)
        seg_end = float(proc_seg.end)

        seg_candidates: list[SuspiciousItem] = []
        if proc_seg.id in fallback_segment_ids:
            seg_candidates.append(
                SuspiciousItem(
                    segment_id=proc_seg.id,
                    text=proc_text,
                    start=seg_start,
                    end=seg_end,
                    reason="llm_fallback",
                    confidence=None,
                )
            )

        unresolved_texts_in_seg: set[str] = set()
        for sig, clean_sig, pattern in compiled_signals:
            match = pattern.search(proc_text)
            if not match:
                continue
            item_start, item_end = _find_word_timing(pass2_words, clean_sig, seg_start, seg_end)
            confidence = round(float(sig.min_prob), 4) if sig.min_prob is not None else None
            matched_surface = match.group(0)
            unresolved_texts_in_seg.add(matched_surface.casefold())
            seg_candidates.append(
                SuspiciousItem(
                    segment_id=proc_seg.id,
                    text=matched_surface,
                    start=item_start,
                    end=item_end,
                    reason="unresolved_signal",
                    confidence=confidence,
                )
            )

        if pass2_words:
            low_prob_items = _group_low_prob_words(
                pass2_words,
                low_prob_threshold=low_prob_threshold,
                proc_text=proc_text,
                seg_id=proc_seg.id,
            )
            low_prob_items = [
                item
                for item in low_prob_items
                if item.text.casefold() not in unresolved_texts_in_seg
            ]
            low_prob_items.sort(
                key=lambda item: (item.confidence if item.confidence is not None else 1.0, item.start)
            )
            seg_candidates.extend(low_prob_items)

        selected = seg_candidates[:max_per_segment]
        selected.sort(key=lambda item: (item.start, reason_rank.get(item.reason, 9)))
        all_items.extend(selected)

    return all_items


def _tokenize_for_diff(text: str) -> tuple[list[str], list[str]]:
    originals: list[str] = []
    normalized: list[str] = []
    for raw in _nfc(text).split():
        cleaned = raw.strip(_SPAN_STRIP_CHARS)
        if not cleaned or not any(ch.isalnum() for ch in cleaned):
            continue
        originals.append(cleaned)
        normalized.append(cleaned.casefold())
    return originals, normalized


def extract_correction_suggestions(
    before_segments: list[Segment],
    after_segments: list[Segment],
) -> list[TermCorrectionSuggestion]:
    """Trích gợi ý cặp thuật ngữ (original -> replacement) từ diff chỉnh sửa của người dùng."""
    if not before_segments or not after_segments:
        return []

    before_by_id = {seg.id: seg for seg in before_segments}
    aggregated: dict[tuple[str, str], dict[str, Any]] = {}
    order_counter = 0

    for after_seg in after_segments:
        before_seg = before_by_id.get(after_seg.id)
        if before_seg is None:
            continue
        old_text = _nfc(before_seg.text) if isinstance(before_seg.text, str) else ""
        new_text = _nfc(after_seg.text) if isinstance(after_seg.text, str) else ""
        if old_text == new_text:
            continue

        old_orig, old_norm = _tokenize_for_diff(old_text)
        new_orig, new_norm = _tokenize_for_diff(new_text)
        if not old_norm or not new_norm:
            continue

        matcher = difflib.SequenceMatcher(None, old_norm, new_norm, autojunk=False)
        opcodes = matcher.get_opcodes()
        total_words = max(len(old_norm), len(new_norm))
        changed_words = sum(
            max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in opcodes if tag != "equal"
        )
        if changed_words / total_words > _MAX_EDIT_REWRITE_RATIO:
            continue

        for tag, i1, i2, j1, j2 in opcodes:
            if tag != "replace":
                continue
            old_len = i2 - i1
            new_len = j2 - j1
            if not (1 <= old_len <= _MAX_EDIT_DIFF_SIDE_WORDS and 1 <= new_len <= _MAX_EDIT_DIFF_SIDE_WORDS):
                continue

            orig_phrase = " ".join(old_orig[i1:i2])
            repl_phrase = " ".join(new_orig[j1:j2])
            if orig_phrase.casefold() == repl_phrase.casefold():
                continue

            key = (orig_phrase.casefold(), repl_phrase.casefold())
            entry = aggregated.get(key)
            if entry is None:
                aggregated[key] = {
                    "original": orig_phrase,
                    "replacement": repl_phrase,
                    "occurrences": 1,
                    "order": order_counter,
                }
                order_counter += 1
            else:
                entry["occurrences"] += 1

    ordered = sorted(
        aggregated.values(),
        key=lambda item: (-item["occurrences"], item["order"]),
    )
    return [
        TermCorrectionSuggestion(
            original=item["original"],
            replacement=item["replacement"],
            keep_english=_is_keep_english(item["replacement"]),
            occurrences=item["occurrences"],
        )
        for item in ordered
    ]
