"""Xuất bản đọc tiếng Việt sạch dạng .txt và .docx (FR-33, FR-34)."""

from __future__ import annotations

import unicodedata
from pathlib import Path

from docx import Document

from schemas import Paragraph


def _normalize_text(text: str) -> str:
    """Chuẩn hóa Unicode NFC và cắt khoảng trắng hai đầu."""
    return unicodedata.normalize("NFC", text.strip())


def _non_empty_texts(paragraphs: list[Paragraph]) -> list[str]:
    """Lấy danh sách nội dung đoạn đã chuẩn hóa NFC, bỏ qua đoạn rỗng."""
    texts: list[str] = []
    for paragraph in paragraphs:
        cleaned = _normalize_text(paragraph.text)
        if cleaned:
            texts.append(cleaned)
    return texts


def export_txt(paragraphs: list[Paragraph], path: Path) -> None:
    """Xuất danh sách đoạn văn ra tệp .txt mã hóa UTF-8 chuẩn NFC."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    content = "\n\n".join(_non_empty_texts(paragraphs))
    target.write_text(content, encoding="utf-8")


def export_docx(paragraphs: list[Paragraph], title: str, path: Path) -> None:
    """Xuất danh sách đoạn văn và tiêu đề ra tệp .docx chuẩn NFC."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    doc = Document()
    normalized_title = _normalize_text(title)
    if normalized_title:
        doc.add_heading(normalized_title, level=1)

    for text in _non_empty_texts(paragraphs):
        doc.add_paragraph(text)

    doc.save(str(target))
