from __future__ import annotations

import sys
import unicodedata
from pathlib import Path

from docx import Document

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from export import export_docx, export_txt
from schemas import Paragraph


def test_export_txt_utf8_vietnamese_and_nfc(tmp_path: Path) -> None:
    out_file = tmp_path / "nested" / "reading.txt"
    nfd_text = unicodedata.normalize("NFD", "Đệ quy và ngăn xếp")
    paragraphs = [
        Paragraph(start=0.0, end=5.0, text=nfd_text),
        Paragraph(start=5.0, end=12.0, text="Giữ nguyên thuật ngữ Python và API."),
    ]

    export_txt(paragraphs, out_file)

    content = out_file.read_text(encoding="utf-8")
    assert "Đệ quy và ngăn xếp" in content
    assert content == unicodedata.normalize("NFC", content)
    assert "Giữ nguyên thuật ngữ Python và API." in content


def test_export_docx_has_title_and_exact_paragraph_count(tmp_path: Path) -> None:
    out_file = tmp_path / "nested" / "reading.docx"
    title = "Bài 3: Đệ quy và ngăn xếp"
    paragraphs = [
        Paragraph(start=0.0, end=6.0, text="Đệ quy là kỹ thuật hàm tự gọi lại chính nó."),
        Paragraph(start=6.0, end=14.0, text="Ngăn xếp lưu trữ các khung gọi hàm theo LIFO."),
        Paragraph(start=14.0, end=20.0, text="Ví dụ cài đặt bằng Python."),
    ]

    export_docx(paragraphs, title=title, path=out_file)

    doc = Document(str(out_file))
    non_empty = [p.text for p in doc.paragraphs if p.text.strip()]
    assert non_empty[0] == title
    assert len(non_empty) == 1 + len(paragraphs)
    assert non_empty[1:] == [p.text for p in paragraphs]


def test_export_empty_paragraphs_succeeds(tmp_path: Path) -> None:
    """Review Focus #3: empty paragraph list produces valid UTF-8 .txt and titled .docx."""
    txt_path = tmp_path / "empty.txt"
    docx_path = tmp_path / "empty.docx"

    export_txt([], txt_path)
    assert txt_path.read_text(encoding="utf-8") == ""

    export_docx([], title="Bài giảng trống", path=docx_path)
    doc = Document(str(docx_path))
    texts = [p.text for p in doc.paragraphs if p.text.strip()]
    assert texts == ["Bài giảng trống"]


def test_export_skips_blank_paragraphs_and_normalizes_docx_nfc(tmp_path: Path) -> None:
    txt_path = tmp_path / "blank.txt"
    docx_path = tmp_path / "blank.docx"
    nfd_title = unicodedata.normalize("NFD", "Tiêu đề tiếng Việt")
    nfd_body = unicodedata.normalize("NFD", "  Đoạn văn bản thứ nhất.  ")
    paragraphs = [
        Paragraph(start=0.0, end=2.0, text="   \n\t "),
        Paragraph(start=2.0, end=5.0, text=nfd_body),
        Paragraph(start=5.0, end=6.0, text=""),
        Paragraph(start=6.0, end=9.0, text="Đoạn văn bản thứ hai."),
    ]

    export_txt(paragraphs, txt_path)
    assert txt_path.read_text(encoding="utf-8") == "Đoạn văn bản thứ nhất.\n\nĐoạn văn bản thứ hai."

    export_docx(paragraphs, title=nfd_title, path=docx_path)
    doc = Document(str(docx_path))
    texts = [p.text for p in doc.paragraphs if p.text.strip()]
    assert texts == ["Tiêu đề tiếng Việt", "Đoạn văn bản thứ nhất.", "Đoạn văn bản thứ hai."]
    assert all(t == unicodedata.normalize("NFC", t) for t in texts)


def test_export_docx_blank_title_omits_heading(tmp_path: Path) -> None:
    docx_path = tmp_path / "no_title.docx"
    paragraphs = [Paragraph(start=0.0, end=3.0, text="Nội dung không tiêu đề.")]

    export_docx(paragraphs, title="   ", path=docx_path)

    doc = Document(str(docx_path))
    texts = [p.text for p in doc.paragraphs if p.text.strip()]
    assert texts == ["Nội dung không tiêu đề."]
