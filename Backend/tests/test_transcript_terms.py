"""Kiểm thử Task 13b & Task 6 (raw pass): trích ứng viên từ bản thô/tài liệu và cache lượt thô."""

from __future__ import annotations

import json
import logging
import shutil
import socket
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest
from pypdf import PdfWriter

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import asr as asr_module
from config import load_config
from errors import UserError
from llm_client import CachedLLM
from runner import run_pipeline, run_raw_pass
from schemas import Candidate, Segment, Term, VariantEvidence
from transcript_terms import extract_candidates, extract_doc_text


class FakeLLM:
    """LLM giả cho test, ghi lại lời gọi và không dùng mạng."""

    def __init__(self, responses: list[str | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, prompt: str) -> str:
        idx = len(self.calls)
        self.calls.append((system, prompt))
        if idx < len(self._responses):
            item = self._responses[idx]
        elif self._responses:
            item = self._responses[-1]
        else:
            item = "[]"
        if isinstance(item, Exception):
            raise item
        return item


class FakeASR:
    def __init__(self, segments: list[Segment]) -> None:
        self._segments = segments
        self.calls: list[tuple[str | None, str | None, str | None]] = []

    def transcribe(
        self,
        wav: Path,
        initial_prompt: str | None = None,
        hotwords: str | None = None,
        *,
        pipeline: str | None = None,
    ) -> list[Segment]:
        self.calls.append((initial_prompt, hotwords, pipeline))
        return list(self._segments)


def _create_sample_wav(out_path: Path, duration_s: float = 2.0) -> Path:
    proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=44100:duration={duration_s}",
            "-filter:a",
            "volume=-14dB",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(out_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"FFmpeg tạo mẫu thất bại: {proc.stderr}"
    return out_path


def _build_minimal_text_pdf(text: str) -> bytes:
    """Tạo tệp PDF hợp lệ tối giản có lớp văn bản để pypdf trích xuất."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream_data = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n"
        ),
        (
            f"4 0 obj\n<< /Length {len(stream_data)} >>\nstream\n".encode("ascii")
            + stream_data
            + b"\nendstream\nendobj\n"
        ),
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(out)


def test_config_and_schemas_for_transcript(tmp_path: Path) -> None:
    cfg = load_config()
    assert cfg.glossary.use_transcript is False
    assert cfg.transcript.max_candidates == 100
    assert cfg.transcript.block_chars == 6000
    assert cfg.transcript.max_examples == 3
    assert cfg.transcript.max_doc_chars == 30000
    assert cfg.transcript.max_doc_mb == 20

    ev = VariantEvidence(
        variant="pai thon",
        segment_id=0,
        sentence="Hoc pai thon.",
        replaced="Hoc Python.",
        match_count=1,
    )
    cand = Candidate(term=Term(term="Python", variants=["pai thon"], source="asr_raw"), evidence=[ev])
    assert cand.status == "unverified"
    assert cand.flags == []

    bad_cfg_file = tmp_path / "bad_transcript.yaml"
    bad_cfg_file.write_text("transcript:\n  max_candidates: 0\n", encoding="utf-8")
    with pytest.raises(UserError):
        load_config(bad_cfg_file)


def test_hallucinated_variant_dropped_real_variant_kept(tmp_path: Path) -> None:
    cfg = load_config()
    cfg.mode = "web"
    raw = [
        Segment(id=0, start=0.0, end=2.0, text="Hôm nay học pai thon cơ bản."),
        Segment(id=1, start=2.0, end=4.0, text="Đoạn này nói về lập trình."),
    ]
    payload = json.dumps(
        [
            {
                "term": "Python",
                "keep_english": True,
                "variants": [
                    {"text": "pai thon", "segment_id": 0},
                    {"text": "biến thể bịa", "segment_id": 1},
                ],
            },
            {
                "term": "GhostTerm",
                "keep_english": True,
                "variants": [{"text": "gốt tơm", "segment_id": 1}],
            },
        ],
        ensure_ascii=False,
    )
    llm = FakeLLM([payload])

    candidates, warnings = extract_candidates(
        raw=raw,
        topic="Lập trình",
        doc_text=None,
        existing=[],
        llm=llm,
        cfg=cfg,
        cache_dir=tmp_path / "llm_cache",
    )

    assert warnings == []
    assert len(candidates) == 1
    cand = candidates[0]
    assert cand.status == "unverified"
    assert cand.term.term == "Python"
    assert cand.term.source == "asr_raw"
    assert cand.term.variants == ["pai thon"]
    assert len(cand.evidence) == 1
    ev = cand.evidence[0]
    assert ev.variant == "pai thon"
    assert ev.segment_id == 0
    assert ev.sentence == "Hôm nay học pai thon cơ bản."
    assert ev.replaced == "Hôm nay học Python cơ bản."
    assert ev.match_count == 1


def test_hallucinated_variant_on_canonical_segment_is_dropped() -> None:
    cfg = load_config()
    cfg.mode = "web"
    raw = [Segment(id=0, start=0.0, end=2.0, text="Hôm nay học Python cơ bản.")]
    payload = json.dumps(
        [
            {
                "term": "Python",
                "keep_english": True,
                "variants": [{"text": "biến thể không có thật", "segment_id": 0}],
            }
        ],
        ensure_ascii=False,
    )
    llm = FakeLLM([payload])

    candidates, warnings = extract_candidates(raw, None, None, [], llm, cfg)

    assert warnings == []
    assert len(candidates) == 1
    assert candidates[0].term.term == "Python"
    assert candidates[0].term.variants == []
    assert candidates[0].evidence == []
    assert candidates[0].status == "unverified"


def test_canonical_term_in_raw_or_doc_kept_hallucinated_dropped() -> None:
    cfg = load_config()
    cfg.mode = "web"
    raw = [Segment(id=0, start=0.0, end=3.0, text="Mở đầu với Docker trên Linux.")]
    doc_text = "Tài liệu hướng dẫn Kubernetes và Docker."
    payload = json.dumps(
        [
            {"term": "Docker", "keep_english": True, "variants": []},
            {"term": "Kubernetes", "keep_english": True, "variants": []},
            {"term": "HallucinatedFramework", "keep_english": True, "variants": []},
        ],
        ensure_ascii=False,
    )
    llm = FakeLLM([payload])

    candidates, warnings = extract_candidates(raw, "DevOps", doc_text, [], llm, cfg)

    assert warnings == []
    by_term = {c.term.term: c for c in candidates}
    assert set(by_term.keys()) == {"Docker", "Kubernetes"}
    assert by_term["Docker"].term.source == "asr_raw"
    assert by_term["Kubernetes"].term.source == "doc"
    assert all(c.status == "unverified" for c in candidates)


def test_deduplicate_against_existing_terms() -> None:
    cfg = load_config()
    cfg.mode = "web"
    raw = [
        Segment(id=0, start=0.0, end=2.0, text="Học pai thon và a pi ai rồi dùng Redis."),
    ]
    existing = [
        Term(term="Python", variants=["pai thon"]),
        Term(term="API", variants=["ây pi ai"]),
    ]
    payload = json.dumps(
        [
            {
                "term": "python",
                "keep_english": True,
                "variants": [{"text": "pai thon", "segment_id": 0}],
            },
            {
                "term": "API",
                "keep_english": True,
                "variants": [
                    {"text": "ây pi ai", "segment_id": 0},
                    {"text": "a pi ai", "segment_id": 0},
                ],
            },
            {
                "term": "Redis",
                "keep_english": True,
                "variants": [],
            },
        ],
        ensure_ascii=False,
    )
    llm = FakeLLM([payload])

    candidates, warnings = extract_candidates(raw, None, None, existing, llm, cfg)

    assert warnings == []
    by_term = {c.term.term: c for c in candidates}
    assert "python" not in by_term
    assert "Python" not in by_term
    assert "API" in by_term
    assert by_term["API"].term.variants == ["a pi ai"]
    assert len(by_term["API"].evidence) == 1
    assert by_term["API"].evidence[0].variant == "a pi ai"
    assert "Redis" in by_term


def test_extra_matches_flag_and_max_examples_cap() -> None:
    cfg = load_config()
    cfg.mode = "web"
    cfg.transcript.max_examples = 3

    raw = [
        Segment(id=i, start=float(i), end=float(i + 1), text=f"Đoạn {i} nói về pai thon và rít đít.")
        for i in range(5)
    ]
    payload = json.dumps(
        [
            {
                "term": "Python",
                "keep_english": True,
                "variants": [{"text": "pai thon", "segment_id": 0}],
            },
            {
                "term": "Redis",
                "keep_english": True,
                "variants": [{"text": "rít đít", "segment_id": i} for i in range(5)],
            },
        ],
        ensure_ascii=False,
    )
    llm = FakeLLM([payload])

    candidates, warnings = extract_candidates(raw, None, None, [], llm, cfg)

    assert warnings == []
    by_term = {c.term.term: c for c in candidates}
    assert "khớp nhiều đoạn" in by_term["Python"].flags
    assert by_term["Python"].evidence[0].match_count == 5

    assert len(by_term["Redis"].evidence) == 3
    assert "khớp nhiều đoạn" not in by_term["Redis"].flags


def test_corrupt_json_and_exception_return_empty_with_warning() -> None:
    cfg = load_config()
    cfg.mode = "web"
    raw = [Segment(id=0, start=0.0, end=2.0, text="Bài giảng về Python.")]

    for bad_resp in ["{không phải json", "```json\n[{broken\n```", RuntimeError("network down")]:
        llm = FakeLLM([bad_resp])
        candidates, warnings = extract_candidates(raw, None, None, [], llm, cfg)
        assert candidates == []
        assert len(warnings) == 1
        assert warnings[0]

    # JSON hợp lệ nằm trong markdown fence vẫn đọc được
    fenced_ok = '```json\n[{"term": "Python", "keep_english": true, "variants": []}]\n```'
    candidates_ok, warnings_ok = extract_candidates(raw, None, None, [], FakeLLM([fenced_ok]), cfg)
    assert warnings_ok == []
    assert [c.term.term for c in candidates_ok] == ["Python"]


def test_block_splitting_and_max_candidates_cap() -> None:
    cfg = load_config()
    cfg.mode = "web"
    cfg.transcript.block_chars = 80
    cfg.transcript.max_candidates = 2

    raw = [
        Segment(id=i, start=float(i), end=float(i + 1), text=f"Thuật ngữ Term{i} xuất hiện trong đoạn này.")
        for i in range(8)
    ]
    responses = [
        json.dumps([{"term": f"Term{i}", "keep_english": True, "variants": []} for i in range(8)])
    ]
    llm = FakeLLM(responses)

    candidates, warnings = extract_candidates(raw, None, None, [], llm, cfg)

    assert warnings == []
    assert len(llm.calls) >= 2
    for _, prompt_block in llm.calls:
        assert len(prompt_block) <= cfg.transcript.block_chars
    assert len(candidates) <= cfg.transcript.max_candidates


def test_socket_blocked_no_network_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    def _deny_socket(*args, **kwargs):
        raise AssertionError("Không được mở socket mạng khi trích ứng viên!")

    monkeypatch.setattr(socket, "socket", _deny_socket)

    cfg = load_config()
    cfg.mode = "web"
    raw = [Segment(id=0, start=0.0, end=2.0, text="Giới thiệu về pai thon.")]
    llm = FakeLLM(
        [json.dumps([{"term": "Python", "keep_english": True, "variants": [{"text": "pai thon", "segment_id": 0}]}])]
    )

    candidates, warnings = extract_candidates(raw, "Lập trình", None, [], llm, cfg)
    assert warnings == []
    assert len(candidates) == 1


def test_extract_doc_text_formats_and_scanned_pdf_error(tmp_path: Path) -> None:
    # .txt với BOM và NFD -> chuẩn NFC và cắt max_chars
    nfd_text = unicodedata.normalize("NFD", "Tiếng Việt về Python và thuật toán.")
    txt_file = tmp_path / "notes.txt"
    txt_file.write_bytes(b"\xef\xbb\xbf" + nfd_text.encode("utf-8"))
    out_txt = extract_doc_text(txt_file, max_chars=15)
    assert unicodedata.is_normalized("NFC", out_txt)
    assert len(out_txt) <= 15
    assert out_txt.startswith("Tiếng Việt")

    # .md
    md_file = tmp_path / "slides.md"
    md_file.write_text("# Giới thiệu Docker\nNội dung bài học.", encoding="utf-8")
    out_md = extract_doc_text(md_file, max_chars=100)
    assert "Giới thiệu Docker" in out_md

    # PDF có lớp văn bản
    pdf_ok = tmp_path / "lecture.pdf"
    pdf_ok.write_bytes(_build_minimal_text_pdf("Lecture about Python and API"))
    out_pdf = extract_doc_text(pdf_ok, max_chars=18)
    assert "Lecture about" in out_pdf
    assert len(out_pdf) <= 18

    # PDF quét ảnh / trang trắng không có văn bản -> UserError tiếng Việt
    pdf_blank = tmp_path / "scanned.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with pdf_blank.open("wb") as fh:
        writer.write(fh)
    with pytest.raises(UserError) as exc_blank:
        extract_doc_text(pdf_blank, max_chars=1000)
    assert exc_blank.value.message_vi

    # PDF hỏng & định dạng không hỗ trợ & thiếu tệp -> UserError
    pdf_corrupt = tmp_path / "broken.pdf"
    pdf_corrupt.write_bytes(b"not a pdf")
    with pytest.raises(UserError):
        extract_doc_text(pdf_corrupt, max_chars=1000)

    bad_ext = tmp_path / "file.docx"
    bad_ext.write_text("abc", encoding="utf-8")
    with pytest.raises(UserError):
        extract_doc_text(bad_ext, max_chars=1000)

    with pytest.raises(UserError):
        extract_doc_text(tmp_path / "missing.txt", max_chars=1000)


def test_raw_pass_cache_and_session_cleanup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wav_src = _create_sample_wav(tmp_path / "lecture.wav", duration_s=2.0)
    raw_segs = [Segment(id=0, start=0.0, end=1.8, text="Hôm nay học pai thon.")]

    # 1. Experiment mode: lần 2 không gọi lại backend
    exp_cache = tmp_path / "exp_asr_cache"
    cfg_exp = load_config()
    cfg_exp.mode = "experiment"
    fake_exp = FakeASR(raw_segs)
    out1 = run_raw_pass(wav_src, tmp_path / "exp_out", cfg_exp, asr_backend=fake_exp, cache_dir=exp_cache)
    out2 = run_raw_pass(wav_src, tmp_path / "exp_out", cfg_exp, asr_backend=fake_exp, cache_dir=exp_cache)
    assert out1 == raw_segs
    assert out2 == raw_segs
    assert fake_exp.calls == [(None, None, "batched")]

    # 2. Web mode: lưu cache lượt thô chỉ trong thư mục phiên (out_dir), KHÔNG vào results/
    default_results_dir = tmp_path / "results_asr_cache"
    monkeypatch.setattr(asr_module, "DEFAULT_RESULTS_CACHE_DIR", default_results_dir)
    session_dir = tmp_path / "session_web_123"
    cfg_web = load_config()
    cfg_web.mode = "web"
    fake_web = FakeASR(raw_segs)

    web1 = run_raw_pass(wav_src, session_dir, cfg_web, asr_backend=fake_web)
    web2 = run_raw_pass(wav_src, session_dir, cfg_web, asr_backend=fake_web)
    assert web1 == raw_segs
    assert web2 == raw_segs
    assert fake_web.calls == [(None, None, "batched")]
    assert not default_results_dir.exists()
    assert any(session_dir.iterdir())

    # Xóa thư mục phiên (DELETE) sẽ xóa sạch lượt thô
    shutil.rmtree(session_dir)
    assert not session_dir.exists()

    # 3a. Cross-pipeline no-reuse (mặc định raw_pipeline='batched' != main_pipeline='standard')
    fake_pipe_cross = FakeASR(raw_segs)
    run_pipeline(
        input_path=wav_src,
        out_dir=tmp_path / "pipe_cross_no_reuse",
        cfg=cfg_web,
        terms=None,
        asr_backend=fake_pipe_cross,
        precomputed_raw=web1,
    )
    assert fake_pipe_cross.calls == [(None, None, "standard")]

    # 3b. Same-pipeline reuse (standard == standard) khi không có terms hoặc use_asr=False
    cfg_same = load_config()
    cfg_same.mode = "web"
    cfg_same.asr.raw_pipeline = "standard"
    cfg_same.asr.main_pipeline = "standard"

    fake_pipe_no_asr = FakeASR(raw_segs)
    res_reused = run_pipeline(
        input_path=wav_src,
        out_dir=tmp_path / "pipe_reused",
        cfg=cfg_same,
        terms=None,
        asr_backend=fake_pipe_no_asr,
        precomputed_raw=web1,
    )
    assert res_reused.raw == web1
    assert fake_pipe_no_asr.calls == []

    # Khi use_asr=False và cùng pipeline dù có terms vẫn tái sử dụng precomputed_raw
    cfg_same_no_asr = load_config()
    cfg_same_no_asr.mode = "web"
    cfg_same_no_asr.asr.raw_pipeline = "standard"
    cfg_same_no_asr.asr.main_pipeline = "standard"
    cfg_same_no_asr.glossary.use_asr = False
    fake_pipe_disabled = FakeASR(raw_segs)
    run_pipeline(
        input_path=wav_src,
        out_dir=tmp_path / "pipe_no_asr",
        cfg=cfg_same_no_asr,
        terms=[Term(term="Python", variants=["pai thon"])],
        asr_backend=fake_pipe_disabled,
        precomputed_raw=web1,
    )
    assert fake_pipe_disabled.calls == []

    # Khi use_asr=True VÀ có terms với bias='hotwords' thì phải chạy lại ASR với hotwords="Python"
    cfg_web_with_asr = load_config()
    cfg_web_with_asr.mode = "web"
    cfg_web_with_asr.glossary.use_asr = True
    assert cfg_web_with_asr.asr.bias == "hotwords"
    fake_pipe_rerun = FakeASR(raw_segs)
    run_pipeline(
        input_path=wav_src,
        out_dir=tmp_path / "pipe_rerun",
        cfg=cfg_web_with_asr,
        terms=[Term(term="Python", variants=["pai thon"])],
        asr_backend=fake_pipe_rerun,
        precomputed_raw=web1,
    )
    assert fake_pipe_rerun.calls == [(None, "Python", "standard")]


def test_no_lecture_text_in_logs(caplog: pytest.LogCaptureFixture) -> None:
    secret_lecture = "BÍ_MẬT_BÀI_GIẢNG_KHÔNG_ĐƯỢC_LOG"
    secret_doc = "TÀI_LIỆU_MẬT_KHÔNG_ĐƯỢC_LOG"
    cfg = load_config()
    cfg.mode = "web"
    raw = [Segment(id=0, start=0.0, end=2.0, text=f"Nội dung {secret_lecture} và pai thon.")]

    with caplog.at_level(logging.DEBUG):
        extract_candidates(
            raw=raw,
            topic="Chủ đề bí mật",
            doc_text=secret_doc,
            existing=[],
            llm=FakeLLM(["{broken json", RuntimeError("boom")]),
            cfg=cfg,
        )
        extract_candidates(
            raw=raw,
            topic="Chủ đề bí mật",
            doc_text=secret_doc,
            existing=[],
            llm=FakeLLM([RuntimeError("fail")]),
            cfg=cfg,
        )

    assert secret_lecture not in caplog.text
    assert secret_doc not in caplog.text
