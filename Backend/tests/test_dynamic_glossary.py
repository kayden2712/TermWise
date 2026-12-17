"""Kiểm thử trích xuất tài liệu ngữ cảnh (.txt/.md/.pdf/.docx/.pptx) và thuật ngữ Nguồn 1 (metadata)."""

from __future__ import annotations

import logging
import sys
import unicodedata
import zipfile
import zlib
from pathlib import Path

import docx
import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from dynamic_glossary import (
    SUPPORTED_CONTEXT_DOC_EXTENSIONS,
    extract_context_doc_text,
    extract_metadata_terms,
)
from errors import UserError
from schemas import LectureMetadata


class FakeLLM:
    """LLM giả cho unit test offline."""

    def __init__(self, responses: list[str | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, prompt: str) -> str:
        idx = len(self.calls)
        self.calls.append((system, prompt))
        item = self._responses[idx] if idx < len(self._responses) else "[]"
        if isinstance(item, Exception):
            raise item
        return item


def _build_minimal_text_pdf(text: str) -> bytes:
    """Tạo tệp PDF tối giản có lớp văn bản để pypdf đọc."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream_data = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Length "
        + str(len(stream_data)).encode("ascii")
        + b" >>\nstream\n"
        + stream_data
        + b"\nendstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    header = b"%PDF-1.4\n"
    offsets: list[int] = []
    body = bytearray()
    pos = len(header)
    for obj in objects:
        offsets.append(pos)
        body.extend(obj)
        pos += len(obj)

    xref_pos = pos
    xref_lines = [f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii")]
    for off in offsets:
        xref_lines.append(f"{off:010d} 00000 n \n".encode("ascii"))
    trailer = (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_pos}\n%%EOF\n"
    ).encode("ascii")
    return header + bytes(body) + b"".join(xref_lines) + trailer


def test_supported_context_doc_extensions() -> None:
    assert SUPPORTED_CONTEXT_DOC_EXTENSIONS == frozenset(
        {".txt", ".md", ".pdf", ".docx", ".pptx"}
    )


def test_extract_context_doc_pptx_sorted_and_zip_bomb_blocked(tmp_path: Path) -> None:
    pptx = tmp_path / "deck.pptx"
    with zipfile.ZipFile(pptx, "w") as zf:
        zf.writestr(
            "ppt/slides/slide2.xml",
            '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            "<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>WMS và TMS</a:t></a:r>"
            "</a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>",
        )
        zf.writestr(
            "ppt/slides/slide1.xml",
            '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            "<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Incoterms FOB</a:t></a:r>"
            "</a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>",
        )
    text = extract_context_doc_text(pptx, max_chars=5000)
    assert text.index("Incoterms FOB") < text.index("WMS và TMS")

    # Review Focus #1: zip bomb (> 50 MB uncompressed or path traversal) -> UserError
    bomb = tmp_path / "bomb.pptx"
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("ppt/slides/slide1.xml", "A" * (51 * 1024 * 1024))
    with pytest.raises(UserError):
        extract_context_doc_text(bomb, max_chars=5000)

    bad_entry = tmp_path / "traversal.pptx"
    with zipfile.ZipFile(bad_entry, "w") as zf:
        zf.writestr("../evil.xml", "x")
    with pytest.raises(UserError):
        extract_context_doc_text(bad_entry, max_chars=5000)

    abs_entry = tmp_path / "abs.pptx"
    with zipfile.ZipFile(abs_entry, "w") as zf:
        zf.writestr("/etc/passwd", "x")
    with pytest.raises(UserError):
        extract_context_doc_text(abs_entry, max_chars=5000)


def test_extract_context_doc_pptx_numeric_sort_over_10_and_empty_raises(tmp_path: Path) -> None:
    pptx = tmp_path / "many.pptx"
    with zipfile.ZipFile(pptx, "w") as zf:
        zf.writestr(
            "ppt/slides/slide10.xml",
            '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            "<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>SlideTen</a:t></a:r>"
            "</a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>",
        )
        zf.writestr(
            "ppt/slides/slide2.xml",
            '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            "<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>SlideTwo</a:t></a:r>"
            "</a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>",
        )
    text = extract_context_doc_text(pptx, max_chars=5000)
    assert text.index("SlideTwo") < text.index("SlideTen")

    empty_pptx = tmp_path / "empty_slides.pptx"
    with zipfile.ZipFile(empty_pptx, "w") as zf:
        zf.writestr(
            "ppt/slides/slide1.xml",
            '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            "<p:cSld><p:spTree/></p:cSld></p:sld>",
        )
    with pytest.raises(UserError):
        extract_context_doc_text(empty_pptx, max_chars=5000)


def test_extract_context_doc_txt_md_pdf_docx_and_errors(tmp_path: Path) -> None:
    # .txt with UTF-8 BOM + NFD -> NFC + truncation
    nfd = unicodedata.normalize("NFD", "Tiếng Việt logistics FIFO")
    txt_file = tmp_path / "notes.txt"
    txt_file.write_bytes(b"\xef\xbb\xbf" + nfd.encode("utf-8"))
    extracted_txt = extract_context_doc_text(txt_file, max_chars=15)
    assert extracted_txt == unicodedata.normalize("NFC", "Tiếng Việt logi")
    assert unicodedata.is_normalized("NFC", extracted_txt)

    # .md
    md_file = tmp_path / "outline.md"
    md_file.write_text("# Supply Chain\n\nIncoterms CIF", encoding="utf-8")
    assert "Incoterms CIF" in extract_context_doc_text(md_file, max_chars=500)

    # .docx with paragraph + table
    docx_file = tmp_path / "handout.docx"
    doc = docx.Document()
    doc.add_paragraph("Quản trị kho WMS")
    tbl = doc.add_table(rows=1, cols=2)
    tbl.cell(0, 0).text = "SKU"
    tbl.cell(0, 1).text = "3PL"
    doc.save(str(docx_file))
    docx_text = extract_context_doc_text(docx_file, max_chars=500)
    assert "Quản trị kho WMS" in docx_text
    assert "SKU" in docx_text
    assert "3PL" in docx_text

    # .pdf
    pdf_file = tmp_path / "slides.pdf"
    pdf_file.write_bytes(_build_minimal_text_pdf("Cross-docking FCL"))
    assert "Cross-docking FCL" in extract_context_doc_text(pdf_file, max_chars=500)

    # Errors: missing, unsupported, empty, corrupt
    with pytest.raises(UserError):
        extract_context_doc_text(tmp_path / "missing.txt", max_chars=500)

    bad_ext = tmp_path / "image.png"
    bad_ext.write_bytes(b"PNG")
    with pytest.raises(UserError):
        extract_context_doc_text(bad_ext, max_chars=500)

    empty_txt = tmp_path / "empty.txt"
    empty_txt.write_text("   \n\t ", encoding="utf-8")
    with pytest.raises(UserError):
        extract_context_doc_text(empty_txt, max_chars=500)

    corrupt_pdf = tmp_path / "broken.pdf"
    corrupt_pdf.write_bytes(b"not a valid pdf")
    with pytest.raises(UserError):
        extract_context_doc_text(corrupt_pdf, max_chars=500)

    corrupt_docx = tmp_path / "broken.docx"
    corrupt_docx.write_bytes(b"not a docx")
    with pytest.raises(UserError):
        extract_context_doc_text(corrupt_docx, max_chars=500)

    corrupt_pptx = tmp_path / "broken.pptx"
    corrupt_pptx.write_bytes(b"not a pptx")
    with pytest.raises(UserError):
        extract_context_doc_text(corrupt_pptx, max_chars=500)


def test_extract_context_doc_pptx_corrupt_stream_and_encrypted_raise_user_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pptx = tmp_path / "valid_shell.pptx"
    with zipfile.ZipFile(pptx, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "ppt/slides/slide1.xml",
            '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            "<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Hello</a:t></a:r>"
            "</a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>",
        )

    for exc in (
        RuntimeError("File 'ppt/slides/slide1.xml' is encrypted, password required for extraction"),
        zlib.error("Error -3 while decompressing data"),
        EOFError("Compressed file ended before the end-of-stream marker was reached"),
    ):
        def _raise_open(self, *args, _exc=exc, **kwargs):  # type: ignore[no-untyped-def]
            raise _exc

        monkeypatch.setattr(zipfile.ZipFile, "open", _raise_open)
        with pytest.raises(UserError):
            extract_context_doc_text(pptx, max_chars=500)


def test_extract_metadata_terms_local_and_llm_tagged_metadata(
    caplog: pytest.LogCaptureFixture,
) -> None:
    meta = LectureMetadata(
        title="Quản trị 3PL tại Viettel Post",
        description="Quy trình cross-docking và B/L",
        speaker="Nguyễn Văn An",
        company="Gemadept",
    )
    terms, warns = extract_metadata_terms(meta, llm=None)
    names = {t.term for t in terms}
    assert {"3PL", "cross-docking", "Gemadept"} <= names
    assert all(t.source == "metadata" for t in terms)
    assert warns == []

    # With slide_text and LLM returning canonical JSON terms (<= 60)
    meta_with_slide = LectureMetadata(
        topic="Logistics",
        title="Quản trị 3PL tại Viettel Post",
        description="Quy trình cross-docking và vận đơn B/L",
        speaker="Nguyễn Văn An",
        company="Gemadept",
        slide_text="Hệ thống WMS kết nối TMS và mã HS Code khi thông quan.",
        slide_filename="deck.pptx",
    )
    llm_payload = (
        '```json\n'
        '[{"term": "HS Code", "keep_english": true, "vi_equivalent": "mã hàng hóa"}, '
        '{"term": "Viettel Post", "keep_english": true}]\n'
        '```'
    )
    fake_llm = FakeLLM([llm_payload])
    with caplog.at_level(logging.DEBUG):
        terms_llm, warns_llm = extract_metadata_terms(meta_with_slide, llm=fake_llm)

    assert len(fake_llm.calls) == 1
    assert warns_llm == []
    names_llm = {t.term for t in terms_llm}
    assert {"3PL", "cross-docking", "Gemadept", "WMS", "TMS", "HS Code", "Viettel Post"} <= names_llm
    assert all(t.source == "metadata" for t in terms_llm)

    # NFR-08: never log raw metadata or slide text
    joined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "Viettel Post" not in joined_logs
    assert "Gemadept" not in joined_logs
    assert "thông quan" not in joined_logs


def test_extract_metadata_terms_llm_error_warns_gracefully_and_short_skips_llm() -> None:
    short_meta = LectureMetadata(title="WMS")
    llm_unused = FakeLLM(["[]"])
    terms_short, warns_short = extract_metadata_terms(short_meta, llm=llm_unused)
    assert llm_unused.calls == []
    assert any(t.term == "WMS" for t in terms_short)
    assert warns_short == []

    long_meta = LectureMetadata(
        title="Quản trị chuỗi cung ứng hiện đại và vận hành kho bãi thông minh",
        description="Ứng dụng WMS, TMS và các chỉ số KPI trong giao nhận chặng cuối.",
    )
    failing_llm = FakeLLM([RuntimeError("network down")])
    terms_fb, warns_fb = extract_metadata_terms(long_meta, llm=failing_llm)
    assert len(failing_llm.calls) == 1
    assert {"WMS", "TMS", "KPI"} <= {t.term for t in terms_fb}
    assert all(t.source == "metadata" for t in terms_fb)
    assert len(warns_fb) == 1

    bad_json_llm = FakeLLM(["{invalid json"])
    terms_bad_json, warns_bad_json = extract_metadata_terms(long_meta, llm=bad_json_llm)
    assert {"WMS", "TMS", "KPI"} <= {t.term for t in terms_bad_json}
    assert len(warns_bad_json) == 1

    # CamelCase local extraction + LLM 60-term limit
    many_json = "[" + ", ".join(f'{{"term": "Term{i:02d}"}}' for i in range(75)) + "]"
    cap_meta = LectureMetadata(
        title="Xây dựng FastAPI và GraphQL cho hệ thống logistics",
        description="Triển khai kiến trúc microservices với Redis và PostgreSQL.",
    )
    terms_cap, warns_cap = extract_metadata_terms(cap_meta, llm=FakeLLM([many_json]))
    assert warns_cap == []
    names_cap = {t.term for t in terms_cap}
    assert {"FastAPI", "GraphQL", "Term00", "Term59"} <= names_cap
    assert "Term60" not in names_cap
