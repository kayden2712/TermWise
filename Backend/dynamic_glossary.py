"""Trích xuất tài liệu ngữ cảnh và thuật ngữ động (Nguồn 1: metadata & slide)."""

from __future__ import annotations

import json
import logging
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from docx import Document
from pypdf import PdfReader

from errors import UserError
from llm_client import LLMClient
from schemas import LectureMetadata, Term

_LOGGER = logging.getLogger(__name__)

SUPPORTED_CONTEXT_DOC_EXTENSIONS = frozenset({".txt", ".md", ".pdf", ".docx", ".pptx"})

_MAX_PPTX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
_PPTX_SLIDE_RE = re.compile(r"^ppt/slides/slide(\d+)\.xml$")
_DRAWINGML_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_A_P_TAG = f"{{{_DRAWINGML_NS}}}p"
_A_T_TAG = f"{{{_DRAWINGML_NS}}}t"

_METADATA_LLM_MIN_CHARS = 40
_METADATA_LLM_MAX_TERMS = 60
_METADATA_LLM_SLIDE_MAX_CHARS = 8000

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
    except (zipfile.BadZipFile, ET.ParseError, OSError):
        raise UserError(
            message_vi=f"Không thể đọc tệp PowerPoint '{target.name}' (tệp có thể bị hỏng).",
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


def _parse_metadata_llm_response(raw_response: str) -> list[dict[str, Any]]:
    cleaned = _nfc(raw_response).strip()
    fence_match = _FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    parsed = json.loads(cleaned)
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
            items = _parse_metadata_llm_response(response)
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
