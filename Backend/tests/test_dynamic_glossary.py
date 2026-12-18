"""Kiểm thử trích xuất tài liệu ngữ cảnh (.txt/.md/.pdf/.docx/.pptx) và thuật ngữ Nguồn 1 (metadata)."""

from __future__ import annotations

import json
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

from config import Config
from dynamic_glossary import (
    CERTAIN_SOURCES,
    DEFAULT_LLM_DOMAIN_CACHE_DIR,
    SUPPORTED_CONTEXT_DOC_EXTENSIONS,
    DynamicGlossaryBundle,
    RawSignal,
    apply_certain_rules,
    build_dynamic_glossary,
    detect_suspicious_items,
    detect_topic_from_raw,
    extract_context_doc_text,
    extract_context_doc_with_slides,
    extract_correction_suggestions,
    extract_metadata_terms,
    extract_raw_signals,
    fetch_llm_domain_terms,
    list_clean_domains,
    load_accumulated_memory,
    resolve_raw_signals,
    sample_transcript,
    sanitize_domain_slug,
    save_user_corrections,
)
from errors import UserError
from glossary import load_glossary
from schemas import DetectedTopic, LectureMetadata, Segment, SlideEntry, SuspiciousItem, Term, TermCorrectionSuggestion, Word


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
    pdf_text, pdf_slides = extract_context_doc_with_slides(pdf_file, max_chars=500)
    assert "[Page 1]" in pdf_text
    assert "Cross-docking FCL" in pdf_text
    assert len(pdf_slides) == 1
    assert pdf_slides[0].index == 1
    assert "FCL" in pdf_slides[0].ranked_terms
    assert extract_context_doc_text(pdf_file, max_chars=500) == pdf_text

    # .txt / .md / .docx return empty slides
    assert extract_context_doc_with_slides(txt_file, max_chars=15)[1] == []
    assert extract_context_doc_with_slides(md_file, max_chars=500)[1] == []
    assert extract_context_doc_with_slides(docx_file, max_chars=500)[1] == []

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


def test_extract_metadata_terms_skips_ascii_vietnamese_stopwords_and_headings() -> None:
    meta = LectureMetadata(
        title="Trong Khi Sau Cho Theo Ban",
        description="Trong bài học theo quy trình sau khi hoàn thành cho ban quản lý.",
        speaker="Nguyễn Văn Bình",
        company="Gemadept",
        slide_text="Theo quy định Trong hệ thống WMS, FastAPI và cross-docking được dùng cho 3PL.",
    )
    terms, warns = extract_metadata_terms(meta, llm=None)
    assert warns == []
    names = {t.term for t in terms}
    lower_names = {t.term.lower() for t in terms}

    assert {"3PL", "WMS", "FastAPI", "cross-docking", "Gemadept", "Nguyễn Văn Bình"} <= names
    for stop in ("trong", "theo", "khi", "sau", "cho", "ban"):
        assert stop not in lower_names
    assert "trong khi sau cho theo ban" not in lower_names

    # Fallback topic when llm is None must not leak metadata.description into topic_summary
    fb_topic, _ = detect_topic_from_raw(
        [Segment(id=0, start=0.0, end=1.0, text="Xin chào.")],
        LectureMetadata(topic="logistics", title="Tiêu đề mật", description="Mô tả mật"),
        None,
    )
    assert fb_topic.topic_summary == ""


def test_extract_metadata_terms_strips_synthetic_slide_page_markers(tmp_path: Path) -> None:
    pptx = tmp_path / "markers.pptx"
    with zipfile.ZipFile(pptx, "w") as zf:
        zf.writestr(
            "ppt/slides/slide1.xml",
            '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            "<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>Hệ thống WMS.</a:t></a:r>"
            "</a:p></p:txBody></p:sp></p:spTree></p:cSld></p:sld>",
        )
    slide_text, slides = extract_context_doc_with_slides(pptx, max_chars=5000)
    terms_pptx, _ = extract_metadata_terms(
        LectureMetadata(slide_text=slide_text, slides=slides, slide_source_kind="pptx"),
        llm=None,
    )
    names_pptx = {t.term.casefold() for t in terms_pptx}
    assert "wms" in names_pptx
    assert "slide" not in names_pptx

    pdf = tmp_path / "markers.pdf"
    pdf.write_bytes(_build_minimal_text_pdf("Quy trình FCL."))
    pdf_text, pdf_slides = extract_context_doc_with_slides(pdf, max_chars=5000)
    terms_pdf, _ = extract_metadata_terms(
        LectureMetadata(slide_text=pdf_text, slides=pdf_slides, slide_source_kind="pdf"),
        llm=None,
    )
    names_pdf = {t.term.casefold() for t in terms_pdf}
    assert "fcl" in names_pdf
    assert "page" not in names_pdf

    # Truncated trailing marker and real content containing Slide/Page
    terms_trunc, _ = extract_metadata_terms(
        LectureMetadata(slide_text="[Slide 1]\nHệ thống WMS.\n[Slide 2"),
        llm=None,
    )
    assert "slide" not in {t.term.casefold() for t in terms_trunc}

    terms_real, _ = extract_metadata_terms(
        LectureMetadata(slide_text="[Slide 1]\nDùng Google Slide và Landing Page cho WMS."),
        llm=None,
    )
    names_real = {t.term.casefold() for t in terms_real}
    assert "wms" in names_real
    assert ("google slide" in names_real or "slide" in names_real)
    assert ("landing page" in names_real or "page" in names_real)


def test_sanitize_domain_slug_normalizes_and_blocks_traversal() -> None:
    assert sanitize_domain_slug("logistics") == "logistics"
    assert sanitize_domain_slug("Logistics & Supply Chain") == "logistics_supply_chain"
    nfd_topic = unicodedata.normalize("NFD", "Công nghệ thông tin")
    assert sanitize_domain_slug(nfd_topic) == "cong_nghe_thong_tin"

    for bad in ("", "   ", "---", "../evil", "a/b", "a\\b", "a..b", "foo\x00bar"):
        with pytest.raises(UserError):
            sanitize_domain_slug(bad)


def test_sample_transcript_short_and_long_non_overlapping() -> None:
    short = [Segment(id=0, start=0.0, end=2.0, text="Xin chào các bạn.")]
    assert sample_transcript(short, slice_chars=1500) == {"start": "Xin chào các bạn.", "middle": "", "end": ""}

    long_segs = [Segment(id=i, start=float(i), end=float(i + 1), text=f"Đoạn số {i:03d} nội dung dài.") for i in range(60)]
    samples = sample_transcript(long_segs, slice_chars=120)
    assert samples["start"] and samples["middle"] and samples["end"]
    assert "Đoạn số 000" in samples["start"]
    assert "Đoạn số 059" in samples["end"]
    assert set(samples["start"].splitlines()).isdisjoint(samples["end"].splitlines())
    assert set(samples["start"].splitlines()).isdisjoint(samples["middle"].splitlines())
    assert set(samples["middle"].splitlines()).isdisjoint(samples["end"].splitlines())
    assert len(samples["start"]) <= 120
    assert len(samples["middle"]) <= 120
    assert len(samples["end"]) <= 120

    # Empty and single huge segment edge cases
    assert sample_transcript([], slice_chars=120) == {"start": "", "middle": "", "end": ""}
    huge = [Segment(id=0, start=0.0, end=10.0, text="A" * 200 + " " + "B" * 200 + " " + "C" * 200)]
    huge_samples = sample_transcript(huge, slice_chars=100)
    assert huge_samples["start"] and huge_samples["middle"] and huge_samples["end"]
    assert len(huge_samples["start"]) <= 100
    assert len(huge_samples["middle"]) <= 100
    assert len(huge_samples["end"]) <= 100


def test_detect_topic_and_llm_domain_cache_isolated_from_glossaries(tmp_path: Path) -> None:
    fake_llm = FakeLLM([
        '{"domain_slug": "logistics", "domain_label": "Logistics", "topic_summary": "Vận hành kho", "subtopics": ["WMS", "3PL"]}',
        '[{"term": "WMS", "keep_english": true, "vi_equivalent": "Hệ thống quản lý kho"}, {"term": "3PL", "keep_english": true}]',
    ])
    segs = [Segment(id=0, start=0.0, end=3.0, text="Hôm nay học về kho bãi và giao nhận.")]
    topic, warns = detect_topic_from_raw(segs, LectureMetadata(), fake_llm, existing_domains=["cntt"])
    assert topic.domain_slug == "logistics" and "WMS" in topic.subtopics and warns == []

    cache_dir = tmp_path / "domain_llm"
    terms1, _ = fetch_llm_domain_terms(topic, fake_llm, cache_dir=cache_dir, max_terms=100)
    assert len(terms1) == 2 and all(t.source == "llm_domain" for t in terms1)
    assert (cache_dir / "logistics.json").is_file()
    # Second call uses cache (FakeLLM only had 2 responses; would fail if called again)
    terms2, _ = fetch_llm_domain_terms(topic, fake_llm, cache_dir=cache_dir, max_terms=100)
    assert [t.term for t in terms2] == ["WMS", "3PL"]
    assert len(fake_llm.calls) == 2

    # Cache hit works even when llm is None and < 2 new subtopics
    topic_one_new = DetectedTopic(
        domain_slug="logistics",
        domain_label="Logistics",
        topic_summary="Vận hành kho",
        subtopics=["WMS", "3PL", "Incoterms"],
    )
    terms3, warns3 = fetch_llm_domain_terms(topic_one_new, None, cache_dir=cache_dir, max_terms=100)
    assert [t.term for t in terms3] == ["WMS", "3PL"]
    assert warns3 == []


def test_detect_topic_prompt_context_fallbacks_and_privacy(
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert DEFAULT_LLM_DOMAIN_CACHE_DIR.name == "domain_llm"
    assert DEFAULT_LLM_DOMAIN_CACHE_DIR.parent.name == "cache"

    long_segs = [
        Segment(id=i, start=float(i), end=float(i + 1), text=f"Đoạn số {i:03d} nội dung dài.")
        for i in range(60)
    ]
    slide_prefix = "SLIDE_HEAD_" + ("x" * 1989)
    slide_tail = "SECRET_SLIDE_TAIL_SHOULD_BE_TRUNCATED"
    meta = LectureMetadata(
        topic="Chuỗi cung ứng",
        title="Tối ưu vận hành kho",
        description="Phân tích KPI giao nhận",
        speaker="Trần Minh",
        company="VietLogix",
        slide_text=slide_prefix + slide_tail,
    )
    fake_llm = FakeLLM([
        '```json\n{"domain_slug": "Logistics & Kho", "domain_label": "Logistics", "topic_summary": "Kho vận", "subtopics": ["WMS"]}\n```'
    ])
    topic, warns = detect_topic_from_raw(long_segs, meta, fake_llm, existing_domains=["cntt", "logistics"])
    assert warns == []
    assert topic.domain_slug == "logistics_kho"
    _, user_prompt = fake_llm.calls[0]
    assert "Đoạn số 000" in user_prompt
    assert "Đoạn số 059" in user_prompt
    assert "Chuỗi cung ứng" in user_prompt
    assert "Tối ưu vận hành kho" in user_prompt
    assert "Phân tích KPI giao nhận" in user_prompt
    assert "Trần Minh" in user_prompt
    assert "VietLogix" in user_prompt
    assert "SLIDE_HEAD_" in user_prompt
    assert slide_tail not in user_prompt
    assert "cntt" in user_prompt

    # Fallback when llm is None with metadata.topic vs without metadata.topic
    fb_with_topic, warns_none1 = detect_topic_from_raw(long_segs, meta, None)
    assert fb_with_topic.domain_slug == "chuoi_cung_ung"
    assert len(warns_none1) == 1

    fb_empty, warns_none2 = detect_topic_from_raw(long_segs, LectureMetadata(title="Bài giảng mẫu"), None)
    assert fb_empty.domain_slug == "chung"
    assert fb_empty.domain_label == "Bài giảng mẫu"
    assert len(warns_none2) == 1

    # Fallback on unsafe slug, bad JSON, or exception + NFR-08 no text in logs
    secret_seg = [Segment(id=0, start=0.0, end=2.0, text="BI_MAT_TRANSCRIPT")]
    secret_meta = LectureMetadata(topic="Tài chính", slide_text="BI_MAT_SLIDE")
    with caplog.at_level(logging.DEBUG):
        t_unsafe, w_unsafe = detect_topic_from_raw(
            secret_seg, secret_meta, FakeLLM(['{"domain_slug": "../etc/passwd"}'])
        )
        t_bad_json, w_bad = detect_topic_from_raw(secret_seg, secret_meta, FakeLLM(["{not json"]))
        t_err, w_err = detect_topic_from_raw(secret_seg, secret_meta, FakeLLM([RuntimeError("boom")]))

    assert t_unsafe.domain_slug == "tai_chinh" and len(w_unsafe) == 1
    assert t_bad_json.domain_slug == "tai_chinh" and len(w_bad) == 1
    assert t_err.domain_slug == "tai_chinh" and len(w_err) == 1

    joined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "BI_MAT_TRANSCRIPT" not in joined_logs
    assert "BI_MAT_SLIDE" not in joined_logs
    assert "Tài chính" not in joined_logs


def test_fetch_llm_domain_terms_supplemental_errors_and_isolation(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    cache_dir = tmp_path / "domain_llm"
    glossaries_dir = BACKEND_DIR / "glossaries"
    glossaries_before = {p.name: p.stat().st_mtime_ns for p in glossaries_dir.glob("*.json")}

    initial_topic = DetectedTopic(
        domain_slug="logistics",
        domain_label="Logistics",
        topic_summary="Kho vận",
        subtopics=["WMS", "3PL"],
    )
    llm = FakeLLM([
        '[{"term": "WMS", "keep_english": true}, {"term": "3PL", "keep_english": true}]',
        "[" + ", ".join(f'{{"term": "Sup{i:02d}", "keep_english": true}}' for i in range(50)) + "]",
    ])
    terms1, w1 = fetch_llm_domain_terms(initial_topic, llm, cache_dir=cache_dir, max_terms=100)
    assert w1 == []
    assert [t.term for t in terms1] == ["WMS", "3PL"]

    # >= 2 new subtopics -> supplemental fetch capped at 40 new terms and cache updated
    expanded_topic = DetectedTopic(
        domain_slug="logistics",
        domain_label="Logistics",
        topic_summary="Kho vận",
        subtopics=["WMS", "3PL", "Incoterms", "Cross-docking"],
    )
    terms2, w2 = fetch_llm_domain_terms(expanded_topic, llm, cache_dir=cache_dir, max_terms=100)
    assert w2 == []
    assert len(llm.calls) == 2
    assert len(terms2) == 42  # 2 existing + 40 supplemental cap
    assert all(t.source == "llm_domain" for t in terms2)

    # Now those subtopics are cached; calling again with same expanded_topic skips LLM
    terms3, w3 = fetch_llm_domain_terms(expanded_topic, llm, cache_dir=cache_dir, max_terms=100)
    assert len(llm.calls) == 2
    assert len(terms3) == 42 and w3 == []

    # Cache miss with llm=None or error -> ([], [warning]) and no file written
    miss_topic = DetectedTopic(domain_slug="y_hoc", domain_label="Y học", topic_summary="Nội khoa", subtopics=[])
    terms_none, w_none = fetch_llm_domain_terms(miss_topic, None, cache_dir=cache_dir)
    assert terms_none == [] and len(w_none) == 1
    assert not (cache_dir / "y_hoc.json").exists()

    with caplog.at_level(logging.DEBUG):
        terms_err, w_err = fetch_llm_domain_terms(miss_topic, FakeLLM([RuntimeError("timeout")]), cache_dir=cache_dir)
    assert terms_err == [] and len(w_err) == 1
    assert not (cache_dir / "y_hoc.json").exists()
    assert "Y học" not in "\n".join(rec.getMessage() for rec in caplog.records)

    # Traversal slug rejected cleanly
    evil_topic = DetectedTopic(domain_slug="../outside", domain_label="Evil", topic_summary="")
    with pytest.raises(UserError):
        fetch_llm_domain_terms(evil_topic, llm, cache_dir=cache_dir)

    # Backend/glossaries/ untouched
    glossaries_after = {p.name: p.stat().st_mtime_ns for p in glossaries_dir.glob("*.json")}
    assert glossaries_after == glossaries_before


def test_raw_signals_detection_and_anti_hallucination_verification(
    caplog: pytest.LogCaptureFixture,
) -> None:
    segs = [
        Segment(
            id=i,
            start=float(i),
            end=float(i + 1),
            text="Hôm nay dùng VL3 và Gamini để dựng video.",
            words=[Word(start=float(i), end=float(i) + 0.5, text="Gamini", probability=0.32)],
        )
        for i in range(4)
    ]
    signals = extract_raw_signals(segs, low_prob_threshold=0.5)
    sig_texts = {s.text.lower() for s in signals}
    assert {"vl3", "gamini"} <= sig_texts
    assert all(isinstance(s, RawSignal) for s in signals)

    # Ordinary repeated Vietnamese words without weird Latin / mid-cap / low-prob are NOT flagged
    ordinary = [
        Segment(id=i, start=float(i), end=float(i + 1), text="Hôm nay bài học này rất hay.")
        for i in range(5)
    ]
    assert extract_raw_signals(ordinary, low_prob_threshold=0.5) == []

    # Review Focus #2: hallucinated raw_form rejected; malformed JSON degrades gracefully
    hallucinating_llm = FakeLLM([
        '[{"raw_form": "VL3", "canonical_term": "Veo 3", "keep_english": true, "confidence": "high"},'
        ' {"raw_form": "FakeNotInRaw", "canonical_term": "Bogus", "keep_english": true, "confidence": "high"},'
        ' {"raw_form": "VL", "canonical_term": "PartialBoundary", "keep_english": true, "confidence": "high"},'
        ' {"raw_form": "Gamini", "canonical_term": "Gemini", "keep_english": true, "confidence": "low"}]'
    ])
    resolved, unresolved, warns = resolve_raw_signals(
        signals, segs, DetectedTopic("ai", "AI", ""), LectureMetadata(), hallucinating_llm
    )
    assert [t.term for t in resolved] == ["Veo 3"]
    assert resolved[0].source == "asr_raw_high" and resolved[0].variants == ["VL3"]
    assert all("FakeNotInRaw" not in t.variants for t in resolved)
    assert all(t.term != "PartialBoundary" for t in resolved)
    assert any(u.text.lower() == "gamini" for u in unresolved)
    assert warns == []

    with caplog.at_level(logging.DEBUG):
        bad_llm = FakeLLM(["not-json"])
        resolved_bad, unresolved_bad, warns_bad = resolve_raw_signals(
            signals, segs, DetectedTopic("ai", "AI", ""), LectureMetadata(), bad_llm
        )
    assert resolved_bad == [] and len(unresolved_bad) > 0 and len(warns_bad) == 1
    joined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "Gamini" not in joined_logs
    assert "VL3" not in joined_logs

    # llm=None preserves all signals as unresolved with warning
    res_none, unres_none, w_none = resolve_raw_signals(
        signals, segs, DetectedTopic("ai", "AI", ""), LectureMetadata(), None
    )
    assert res_none == [] and len(unres_none) == len(signals) and len(w_none) == 1


def test_cumulative_memory_filters_wiki_noise_and_saves_user_corrections(tmp_path: Path) -> None:
    # Review Focus #3: legacy wiki entries excluded from memory, domain listing, and cleaned on save
    gdir = tmp_path / "glossaries"
    gdir.mkdir()
    logistic_path = gdir / "logistic.json"
    music_path = gdir / "music.json"
    logistic_raw = json.dumps({
        "domain": "logistic",
        "terms": [
            {"term": "Đế quốc La Mã", "variants": [], "keep_english": False, "source": "wiki"},
            {"term": "WMS", "variants": [], "keep_english": True, "source": "builtin"},
        ],
    })
    music_raw = json.dumps({
        "domain": "music",
        "terms": [{"term": "NBA", "variants": [], "keep_english": True, "source": "wiki"}],
    })
    logistic_path.write_text(logistic_raw, encoding="utf-8")
    music_path.write_text(music_raw, encoding="utf-8")

    assert list_clean_domains(gdir) == [("logistic", 1)]
    mem, warns = load_accumulated_memory("logistic", None, gdir)
    assert warns == []
    assert [t.term for t in mem] == ["WMS"]

    # Read operations must never mutate legacy files
    assert logistic_path.read_text(encoding="utf-8") == logistic_raw
    assert music_path.read_text(encoding="utf-8") == music_raw

    slug, saved, total = save_user_corrections(
        "logistic",
        [{"original": "lô git tích", "term": "Logistics", "keep_english": True}],
        gdir,
    )
    assert slug == "logistic" and saved == 1 and total == 2
    reloaded = load_glossary(logistic_path)
    assert all(t.source != "wiki" for t in reloaded)
    assert {t.term for t in reloaded} == {"WMS", "Logistics"}

    # Path traversal blocked on memory load & save
    with pytest.raises(UserError):
        load_accumulated_memory("../evil", None, gdir)
    with pytest.raises(UserError):
        load_accumulated_memory("logistic", "../evil", gdir)
    with pytest.raises(UserError):
        save_user_corrections("../evil", [{"original": "a", "term": "B", "keep_english": True}], gdir)


def test_build_dynamic_glossary_priority_reordering_and_certain_terms(tmp_path: Path) -> None:
    gdir = tmp_path / "glossaries"
    gdir.mkdir()
    (gdir / "logistics.json").write_text(
        json.dumps({
            "domain": "logistics",
            "terms": [
                {"term": "Đế quốc La Mã", "variants": [], "keep_english": False, "source": "wiki"},
                {"term": "3PL", "variants": ["ba pê lờ"], "keep_english": True, "source": "builtin"},
                {"term": "FOB", "variants": ["ép ô bê"], "keep_english": True, "source": "user_correction"},
                {"term": "UserTerm", "variants": ["u sờ"], "keep_english": True, "source": "user"},
            ],
        }),
        encoding="utf-8",
    )
    cache_dir = tmp_path / "domain_llm"
    segs = [
        Segment(
            id=0,
            start=0.0,
            end=2.0,
            text="Bài giảng nói về crossdocking và Incoterms cùng VL3.",
            words=[Word(start=1.0, end=1.5, text="crossdocking", probability=0.35)],
        ),
        Segment(
            id=1,
            start=2.0,
            end=4.0,
            text="Nhắc lại VL3 và crossdocking trong kho.",
            words=[Word(start=3.0, end=3.5, text="crossdocking", probability=0.38)],
        ),
    ]
    meta = LectureMetadata(title="Quản trị KPI kho vận", slide_text="Dùng hệ thống KPI.")
    user_terms = [Term(term="MyUserTerm", variants=["mai u sờ"], keep_english=True, source="user")]

    fake_llm = FakeLLM([
        # 1. detect_topic_from_raw
        '{"domain_slug": "logistics", "domain_label": "Logistics", "topic_summary": "Kho vận", "subtopics": ["WMS", "Incoterms"]}',
        # 2. extract_metadata_terms (context > 40 chars)
        '[{"term": "KPI", "keep_english": true, "vi_equivalent": "chỉ số đo lường"}]',
        # 3. resolve_raw_signals
        '[{"raw_form": "VL3", "canonical_term": "Veo 3", "keep_english": true, "confidence": "high"},'
        ' {"raw_form": "crossdocking", "canonical_term": "Cross-docking", "keep_english": true, "confidence": "low"}]',
        # 4. fetch_llm_domain_terms
        '[{"term": "Pallet", "keep_english": true},'
        ' {"term": "Forklift", "keep_english": true},'
        ' {"term": "Incoterms", "keep_english": true},'
        ' {"term": "KPI", "keep_english": true}]',
    ])

    cfg = Config()
    cfg.glossary.enable_chunk_analysis = False
    bundle = build_dynamic_glossary(
        segs,
        meta,
        user_terms,
        fake_llm,
        cfg,
        glossaries_dir=gdir,
        domain_cache_dir=cache_dir,
    )
    assert bundle.chunk_stats == {"enabled": False}
    assert isinstance(bundle, DynamicGlossaryBundle)
    assert bundle.topic.domain_slug == "logistics"

    # Wiki noise excluded; higher-priority sources keep their source over llm_domain (KPI stays metadata)
    all_names = [t.term for t in bundle.all_terms]
    assert "Đế quốc La Mã" not in all_names
    by_name = {t.term: t for t in bundle.all_terms}
    assert by_name["MyUserTerm"].source == "user"
    assert by_name["KPI"].source == "metadata"
    assert by_name["FOB"].source == "user_correction"
    assert by_name["3PL"].source == "builtin"
    assert by_name["Veo 3"].source == "asr_raw_high"
    assert by_name["Incoterms"].source == "llm_domain"
    assert by_name["Pallet"].source == "llm_domain"

    # Priority ordering in all_terms: user > metadata > user_correction > builtin > asr_raw_high > llm_domain
    assert (
        all_names.index("MyUserTerm")
        < all_names.index("KPI")
        < all_names.index("FOB")
        < all_names.index("3PL")
        < all_names.index("Veo 3")
        < all_names.index("Incoterms")
    )

    # Within llm_domain, terms matching/near Pass 1 ("Incoterms") appear before non-matching ("Pallet", "Forklift")
    llm_only = [t.term for t in bundle.all_terms if t.source == "llm_domain"]
    assert llm_only.index("Incoterms") < llm_only.index("Pallet")
    assert llm_only.index("Incoterms") < llm_only.index("Forklift")

    # certain_terms strictly excludes llm_domain
    assert all(t.source != "llm_domain" for t in bundle.certain_terms)
    assert {"MyUserTerm", "UserTerm", "KPI", "FOB", "3PL", "Veo 3"} <= {t.term for t in bundle.certain_terms}
    assert "Incoterms" not in {t.term for t in bundle.certain_terms}
    assert "Pallet" not in {t.term for t in bundle.certain_terms}

    # Unresolved signals kept for suspicious highlighting
    assert any(u.text.lower() == "crossdocking" for u in bundle.unresolved_signals)

    # Stats populated and cache isolated from glossaries_dir
    assert bundle.stats["total"] == len(bundle.all_terms)
    assert (cache_dir / "logistics.json").is_file()


def test_build_dynamic_glossary_handles_slash_in_free_text_topic(tmp_path: Path) -> None:
    gdir = tmp_path / "glossaries"
    gdir.mkdir()
    cache_dir = tmp_path / "domain_llm"
    segs = [Segment(id=0, start=0.0, end=2.0, text="Hôm nay học về UI/UX và quy trình CI/CD.")]
    meta = LectureMetadata(topic="UI/UX & CI/CD")
    fake_llm = FakeLLM([
        '{"domain_slug": "cntt", "domain_label": "CNTT", "topic_summary": "UI/UX và CI/CD", "subtopics": ["UI/UX", "CI/CD"]}',
        "[]",
        '[{"term": "Figma", "keep_english": true}]',
    ])
    bundle = build_dynamic_glossary(
        segs,
        meta,
        [],
        fake_llm,
        Config(),
        glossaries_dir=gdir,
        domain_cache_dir=cache_dir,
    )
    assert bundle.topic.domain_slug == "cntt"
    assert any(t.term == "Figma" for t in bundle.all_terms)

    # Also verify dot/traversal free-text hints don't crash build_dynamic_glossary
    for hint in ("Node.js", "../evil", "---"):
        b2 = build_dynamic_glossary(
            segs,
            LectureMetadata(topic=hint),
            [],
            None,
            Config(),
            glossaries_dir=gdir,
            domain_cache_dir=cache_dir,
        )
        assert b2.topic.domain_slug == "chung" or b2.topic.domain_slug == "node_js"


def test_apply_certain_rules_skips_llm_domain_and_preserves_diacritic_guard() -> None:
    assert CERTAIN_SOURCES == frozenset(
        {"user", "metadata", "user_correction", "builtin", "asr_raw_high"}
    )
    # Review Focus #4: llm_domain must NEVER auto-replace; Vietnamese diacritics must not be overwritten by ASCII
    segs = [Segment(id=0, start=0.0, end=2.0, text="Chúng ta dùng cách này với pai thon và Đắc cơ.")]
    terms = [
        Term(term="cache", variants=["cach"], keep_english=True, source="builtin"),
        Term(term="Docker", variants=["Đắc cơ"], keep_english=True, source="llm_domain"),
        Term(term="Python", variants=["pai thon"], keep_english=True, source="asr_raw_high"),
    ]
    updated, reps = apply_certain_rules(segs, terms, threshold=92.0)
    assert updated[0].text == "Chúng ta dùng cách này với Python và Đắc cơ."
    assert len(reps) == 1 and reps[0].replaced == "Python"

    # All 5 CERTAIN_SOURCES work; wiki & llm_domain are skipped; default threshold 92.0 is stricter than 88.0
    all_source_segs = [
        Segment(
            id=0,
            start=0.0,
            end=4.0,
            text="u_var m_var uc_var b_var ar_var wk_var ld_var",
        )
    ]
    all_source_terms = [
        Term(term="UserT", variants=["u_var"], source="user"),
        Term(term="MetaT", variants=["m_var"], source="metadata"),
        Term(term="CorrT", variants=["uc_var"], source="user_correction"),
        Term(term="BuiltT", variants=["b_var"], source="builtin"),
        Term(term="RawT", variants=["ar_var"], source="asr_raw_high"),
        Term(term="WikiT", variants=["wk_var"], source="wiki"),
        Term(term="LlmT", variants=["ld_var"], source="llm_domain"),
    ]
    updated2, reps2 = apply_certain_rules(all_source_segs, all_source_terms)
    assert updated2[0].text == "UserT MetaT CorrT BuiltT RawT wk_var ld_var"
    assert [r.replaced for r in reps2] == ["UserT", "MetaT", "CorrT", "BuiltT", "RawT"]


def test_detect_suspicious_items_and_extract_correction_suggestions() -> None:
    pass2 = [
        Segment(
            id=0,
            start=1.0,
            end=4.0,
            text="Thử VL3 với hệ thống mới.",
            words=[
                Word(start=1.2, end=1.6, text="hệ", probability=0.30),
                Word(start=1.6, end=2.0, text="thống", probability=0.40),
            ],
        ),
        Segment(id=1, start=4.0, end=6.0, text="Đoạn bị fallback."),
    ]
    processed = [
        Segment(id=0, start=1.0, end=4.0, text="Thử VL3 với hệ thống mới."),
        Segment(id=1, start=4.0, end=6.0, text="Đoạn bị fallback."),
    ]
    unresolved = [RawSignal(text="VL3", count=3, reasons=["repeated"], min_prob=None, segment_ids=[0])]
    items = detect_suspicious_items(
        pass2,
        processed,
        low_prob_threshold=0.5,
        unresolved_signals=unresolved,
        known_terms=[],
        fallback_segment_ids={1},
    )
    assert all(isinstance(it, SuspiciousItem) for it in items)
    reasons = {it.reason for it in items}
    assert reasons == {"low_asr_prob", "unresolved_signal", "llm_fallback"}
    low_prob_item = next(it for it in items if it.reason == "low_asr_prob")
    assert "hệ thống" in low_prob_item.text  # consecutive low-prob words merged
    assert low_prob_item.start == pytest.approx(1.2)
    assert low_prob_item.end == pytest.approx(2.0)
    assert low_prob_item.confidence == pytest.approx(0.30)

    edited = [
        Segment(id=0, start=1.0, end=4.0, text="Thử Veo 3 với hệ thống mới."),
        Segment(id=1, start=4.0, end=6.0, text="Đoạn bị fallback!"),  # punctuation only -> ignored
    ]
    suggestions = extract_correction_suggestions(processed, edited)
    assert len(suggestions) == 1
    assert isinstance(suggestions[0], TermCorrectionSuggestion)
    assert suggestions[0].original == "VL3"
    assert suggestions[0].replacement == "Veo 3"
    assert suggestions[0].keep_english is True
    assert suggestions[0].occurrences == 1


def test_detect_suspicious_items_filters_resolved_known_and_caps_per_segment() -> None:
    pass2 = [
        Segment(
            id=0,
            start=0.0,
            end=10.0,
            text="pai thon w1 w2 w3 w4 w5 w6 WMS",
            words=[
                Word(start=0.1, end=0.4, text="pai", probability=0.20),
                Word(start=0.4, end=0.7, text="thon", probability=0.25),
                Word(start=1.0, end=1.2, text="w1", probability=0.45),
                Word(start=2.0, end=2.2, text="ok", probability=0.95),
                Word(start=2.5, end=2.7, text="w2", probability=0.15),
                Word(start=3.0, end=3.2, text="ok2", probability=0.95),
                Word(start=3.5, end=3.7, text="w3", probability=0.35),
                Word(start=4.0, end=4.2, text="ok3", probability=0.95),
                Word(start=4.5, end=4.7, text="w4", probability=0.40),
                Word(start=5.0, end=5.2, text="ok4", probability=0.95),
                Word(start=5.5, end=5.7, text="w5", probability=0.10),
                Word(start=6.0, end=6.2, text="ok5", probability=0.95),
                Word(start=6.5, end=6.7, text="w6", probability=0.20),
            ],
        )
    ]
    # "pai thon" was fixed to "Python", so it must NOT be flagged
    processed = [Segment(id=0, start=0.0, end=10.0, text="Python w1 w2 w3 w4 w5 w6 WMS")]
    unresolved = [
        RawSignal(text="WMS", count=2, reasons=["weird_latin"], min_prob=None, segment_ids=[0]),
        RawSignal(text="pai thon", count=2, reasons=["weird_latin"], min_prob=0.20, segment_ids=[0]),
        RawSignal(text="XYZ9", count=2, reasons=["weird_latin"], min_prob=None, segment_ids=[0]),
    ]
    known = [Term(term="WMS", variants=[], keep_english=True, source="metadata")]

    items = detect_suspicious_items(
        pass2,
        processed,
        low_prob_threshold=0.5,
        unresolved_signals=unresolved,
        known_terms=known,
        fallback_segment_ids={0},
        max_per_segment=5,
    )
    assert len(items) == 5
    texts = {it.text for it in items}
    assert "pai thon" not in texts
    assert "WMS" not in texts
    assert "XYZ9" not in texts
    assert any(it.reason == "llm_fallback" for it in items)
    # Highest prob low_asr_prob ("w1" at 0.45 and "w4" at 0.40) dropped when capping to 5
    low_prob_texts = {it.text for it in items if it.reason == "low_asr_prob"}
    assert {"w5", "w2", "w6", "w3"} == low_prob_texts


def test_extract_correction_suggestions_filtering_aggregation_and_diacritics() -> None:
    before = [
        Segment(id=0, start=0.0, end=2.0, text="Dùng wms và lo gi tic để quản lý kho."),
        Segment(id=1, start=2.0, end=4.0, text="Hôm nay học về lo gi tic và chuỗi cung ứng."),
        Segment(id=2, start=4.0, end=6.0, text="Câu này sẽ bị viết lại hoàn toàn luôn."),
        Segment(id=3, start=6.0, end=8.0, text="Cụm một hai ba bốn năm quá dài trong câu này rồi."),
        Segment(id=4, start=8.0, end=10.0, text="Sửa sang cụm tiếng Việt có dấu chỗ sai nhé bạn."),
    ]
    after = [
        # "wms" -> "WMS" (case only -> ignored), "lo gi tic" -> "Logistics"
        Segment(id=0, start=0.0, end=2.0, text="Dùng WMS và Logistics để quản lý kho."),
        # Second occurrence of "lo gi tic" -> "Logistics"
        Segment(id=1, start=2.0, end=4.0, text="Hôm nay học về Logistics và chuỗi cung ứng!"),
        # >60% words changed -> ignored
        Segment(id=2, start=4.0, end=6.0, text="Phần nội dung mới thay thế toàn bộ đoạn cũ."),
        # >4 words replaced on one side (5 words -> 1 word) -> ignored
        Segment(id=3, start=6.0, end=8.0, text="Cụm X quá dài trong câu này rồi."),
        # Replacement with Vietnamese diacritics -> keep_english=False
        Segment(id=4, start=8.0, end=10.0, text="Sửa sang cụm tiếng Việt có dấu chuẩn xác nhé bạn."),
    ]
    suggestions = extract_correction_suggestions(before, after)
    by_pair = {(s.original, s.replacement): s for s in suggestions}
    assert ("wms", "WMS") not in by_pair
    assert by_pair[("lo gi tic", "Logistics")].occurrences == 2
    assert by_pair[("lo gi tic", "Logistics")].keep_english is True
    assert by_pair[("chỗ sai", "chuẩn xác")].occurrences == 1
    assert by_pair[("chỗ sai", "chuẩn xác")].keep_english is False
    assert len(suggestions) == 2


def test_extract_raw_signals_max_signals_none_returns_all_over_50() -> None:
    segs = [
        Segment(id=i, start=float(i), end=float(i) + 0.8, text=f"Dùng mã ZQX{i:03d} và ZQX{i:03d}.")
        for i in range(60)
    ]
    capped = extract_raw_signals(segs, max_signals=50)
    unbounded = extract_raw_signals(segs, max_signals=None)
    assert len(capped) == 50
    assert len(unbounded) >= 60
    assert unbounded[0].unresolved_reason is None


def test_build_dynamic_glossary_stage1_chunk_analysis_subtopic_feedback_and_certain_terms(
    tmp_path: Path,
) -> None:
    gdir = tmp_path / "glossaries"
    gdir.mkdir()
    cache_dir = tmp_path / "domain_llm"
    chunk_cache_dir = tmp_path / "chunk_cache"
    segs = [
        Segment(id=0, start=0.0, end=2.0, text="Bài giảng nói về VL3 và hệ thống FOO9 trong kho."),
        Segment(id=1, start=2.0, end=4.0, text="Nhắc lại VL3 cùng mã FOO9 khi kiểm kho."),
    ]
    meta = LectureMetadata(
        title="Quản trị kho vận nâng cao",
        slide_text="Hệ thống WMS và quản lý kho bãi hiện đại.",
        slides=[SlideEntry(index=1, title_words=["Kho", "vận"], ranked_terms=["WMS"])],
    )
    user_terms = [Term(term="MyUserTerm", variants=[], keep_english=True, source="user")]
    chunk_reply = json.dumps(
        {
            "chunks": [
                {
                    "chunk_id": 0,
                    "chunk_topic": "Quản lý kho vận",
                    "continues_previous": None,
                    "subtopics": ["putaway", "cross-docking"],
                    "slide_refs": [1],
                    "resolved_terms": [
                        {
                            "raw_form": "VL3",
                            "canonical": "Veo 3",
                            "keep_english": True,
                            "evidence": "nói về VL3",
                            "confidence": "high",
                        },
                        {
                            "raw_form": "FOO9",
                            "canonical": "FOO9",
                            "keep_english": True,
                            "evidence": "hệ thống FOO9",
                            "confidence": "high",
                        },
                    ],
                    "related_terms": ["putaway", "FOO9"],
                }
            ]
        },
        ensure_ascii=False,
    )
    fake_llm = FakeLLM([
        '{"domain_slug": "logistics", "domain_label": "Logistics", "topic_summary": "Kho vận", "subtopics": ["WMS"]}',
        '[{"term": "WMS", "keep_english": true, "vi_equivalent": "quản lý kho"}]',
        chunk_reply,
        '[{"term": "Forklift", "keep_english": true}, {"term": "Pallet", "keep_english": true}]',
    ])

    cfg = Config()
    cfg.mode = "experiment"
    cfg.glossary.enable_chunk_analysis = True

    bundle = build_dynamic_glossary(
        segs,
        meta,
        user_terms,
        fake_llm,
        cfg,
        glossaries_dir=gdir,
        domain_cache_dir=cache_dir,
        chunk_cache_dir=chunk_cache_dir,
    )

    # Chunk subtopics merged into topic.subtopics BEFORE fetch_llm_domain_terms was called
    assert "putaway" in bundle.topic.subtopics
    assert "cross-docking" in bundle.topic.subtopics
    assert len(fake_llm.calls) == 4
    nguon2_prompt = fake_llm.calls[3][1]
    assert "putaway" in nguon2_prompt
    assert "cross-docking" in nguon2_prompt

    all_names = [t.term for t in bundle.all_terms]
    by_name = {t.term: t for t in bundle.all_terms}
    assert by_name["Veo 3"].source == "asr_raw_high"
    assert by_name["Forklift"].source == "llm_domain"
    assert by_name["putaway"].source == "related_terms"
    assert all_names.index("Veo 3") < all_names.index("Forklift") < all_names.index("putaway")

    # certain_terms strictly excludes llm_domain, related_terms, and uncorroborated FOO9
    certain_names = {t.term for t in bundle.certain_terms}
    assert all(t.source in CERTAIN_SOURCES for t in bundle.certain_terms)
    assert {"MyUserTerm", "WMS", "Veo 3"} <= certain_names
    assert "Forklift" not in certain_names
    assert "putaway" not in certain_names
    assert "FOO9" not in certain_names

    # Uncorroborated identity FOO9 stays unresolved and NOT in all_terms -> still flagged suspicious
    assert "FOO9" not in all_names
    assert any(
        sig.text == "FOO9" and sig.unresolved_reason == "uncorroborated_identity"
        for sig in bundle.unresolved_signals
    )
    suspicious = detect_suspicious_items(
        segs,
        segs,
        low_prob_threshold=0.5,
        unresolved_signals=bundle.unresolved_signals,
        known_terms=bundle.all_terms,
        fallback_segment_ids=set(),
    )
    assert any(item.reason == "unresolved_signal" and item.text == "FOO9" for item in suspicious)

    # Stage 1 bundle diagnostics and cache forwarding
    assert len(bundle.chunk_analyses) == 1
    assert len(bundle.chunks) == 1
    assert bundle.slide_terms_map == {1: ["WMS"]}
    assert bundle.chunk_stats["enabled"] is True
    assert bundle.chunk_stats["chunks_total"] == 1
    assert bundle.stats["related_terms"] == 1
    assert len(list(chunk_cache_dir.glob("*.json"))) == 1
