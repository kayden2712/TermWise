"""Trích xuất tài liệu ngữ cảnh và thuật ngữ động (Nguồn 1: metadata/slide & Nguồn 2: LLM domain)."""

from __future__ import annotations

import json
import logging
import re
import unicodedata
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from docx import Document
from pypdf import PdfReader

from errors import UserError
from glossary import strip_diacritics
from llm_client import LLMClient
from schemas import DetectedTopic, LectureMetadata, Segment, Term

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


def _extract_pptx(target: Path) -> str:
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
            slides_text: list[str] = []
            for _, info in slide_entries:
                with zf.open(info, "r") as handle:
                    raw_xml = handle.read(remaining_bytes + 1)
                if len(raw_xml) > remaining_bytes:
                    raise UserError(
                        message_vi=f"Tệp '{target.name}' vượt quá giới hạn giải nén an toàn (50 MB).",
                        hint_vi="Hãy giảm dung lượng slide hoặc chuyển sang .pdf/.txt.",
                    )
                remaining_bytes -= len(raw_xml)
                slide_text = _extract_pptx_slide_text(raw_xml)
                if slide_text:
                    slides_text.append(slide_text)
    except UserError:
        raise
    except Exception:
        raise UserError(
            message_vi=f"Không thể đọc tệp PowerPoint '{target.name}' (tệp có thể bị hỏng hoặc được bảo vệ).",
            hint_vi="Kiểm tra lại tệp .pptx hoặc chuyển sang .pdf/.txt.",
        ) from None

    text = _nfc("\n".join(slides_text)).strip()
    if not text:
        raise UserError(
            message_vi=f"Không trích xuất được chữ từ tệp '{target.name}' (slide có thể chỉ chứa ảnh).",
            hint_vi="Hãy dùng slide có văn bản hoặc xuất sang .pdf/.txt.",
        )
    return text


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


def _extract_pdf(target: Path) -> str:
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
    return text


def extract_context_doc_text(path: Path, max_chars: int) -> str:
    """Trích xuất văn bản từ .txt/.md/.pdf/.docx/.pptx, chuẩn hóa NFC và cắt tối đa max_chars."""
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
        text = _extract_pdf(target)
    elif suffix == ".docx":
        text = _extract_docx(target)
    else:
        text = _extract_pptx(target)

    if max_chars <= 0:
        return ""
    if len(text) > max_chars:
        return text[:max_chars].rstrip()
    return text


def _is_keep_english(term: str) -> bool:
    return not bool(_VIETNAMESE_DIACRITICS_RE.search(term))


def _add_term_entry(
    store: dict[str, Term],
    raw_term: str,
    *,
    keep_english: bool | None = None,
    vi_equivalent: str | None = None,
) -> None:
    cleaned = _nfc(raw_term).strip(" \t\r\n.,;:!?()[]{}\"'")
    if len(cleaned) < 2:
        return
    if cleaned.isdigit():
        return
    key = cleaned.lower()
    if key in _COMMON_ENGLISH_SKIP:
        return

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
        text = _nfc(raw_field)

        for match in _ACRONYM_OR_ALNUM_RE.finditer(text):
            _add_term_entry(store, match.group(0), keep_english=True)

        for match in _HYPHENATED_FOREIGN_RE.finditer(text):
            _add_term_entry(store, match.group(0), keep_english=True)

        for match in _CAMELCASE_RE.finditer(text):
            _add_term_entry(store, match.group(0), keep_english=True)

        for match in _MULTI_CAP_PHRASE_RE.finditer(text):
            phrase = match.group(0).strip()
            # Tránh gom cả chữ cái đầu câu tiếng Việt đi kèm tên riêng (vd: "Quản trị" không khớp, nhưng kiểm tra độ dài)
            _add_term_entry(store, phrase)

        for match in _FOREIGN_LATIN_WORD_RE.finditer(text):
            word = match.group(0)
            if _VIETNAMESE_DIACRITICS_RE.search(word):
                continue
            if word[0].isupper() or _FOREIGN_LETTER_HINT_RE.search(word):
                _add_term_entry(store, word, keep_english=True)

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
    raw_desc = _nfc(metadata.description).strip() if isinstance(metadata.description, str) else ""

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
        topic_summary=raw_desc or raw_title,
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
