"""Kiểm thử trích xuất slide trước cắt xén, nén outline 4 tầng và xác thực slide_refs (Task 2)."""

from __future__ import annotations

import hashlib
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from chunk_glossary import (
    SlideOutlineResult,
    build_slide_outline,
    build_slide_terms_map,
    verify_slide_refs,
)
from dynamic_glossary import (
    extract_context_doc_text,
    extract_context_doc_with_slides,
    extract_local_ranked_terms_from_text,
)
from schemas import LectureMetadata, SlideEntry


def _make_pptx(out_path: Path, slide_texts: list[str]) -> Path:
    with zipfile.ZipFile(out_path, "w") as zf:
        for idx, body in enumerate(slide_texts, start=1):
            paras = "".join(f"<a:p><a:r><a:t>{line}</a:t></a:r></a:p>" for line in body.splitlines())
            xml = (
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                f"<p:cSld><p:spTree><p:sp><p:txBody>{paras}</p:txBody></p:sp></p:spTree></p:cSld></p:sld>"
            )
            zf.writestr(f"ppt/slides/slide{idx}.xml", xml.encode("utf-8"))
    return out_path


def _make_wav(out_path: Path) -> Path:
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
            "sine=frequency=440:sample_rate=16000:duration=1.0",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(out_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return out_path


def test_extract_context_doc_with_slides_preserves_markers_and_trailing_slides_past_max_chars(
    tmp_path: Path,
) -> None:
    slide_texts: list[str] = []
    filler = "Nội dung bài giảng phân tích quy trình vận hành kho bãi hiện đại và tối ưu hệ thống. " * 6
    for i in range(1, 81):
        code = "SLIDE80CODE" if i == 80 else f"CODE{i:02d}"
        slide_texts.append(f"Chủ đề {i} với {code}\n{filler}")

    pptx = _make_pptx(tmp_path / "deck80.pptx", slide_texts)
    text, slides = extract_context_doc_with_slides(pptx, max_chars=30000)

    assert len(text) <= 30000
    assert "[Slide 1]" in text
    assert len(slides) == 80
    assert slides[79].index == 80
    assert "SLIDE80CODE" in slides[79].ranked_terms
    assert extract_context_doc_text(pptx, max_chars=30000) == text


def test_build_slide_outline_60pct_filter_and_4_tier_compression_never_truncates_tail() -> None:
    slides = [
        SlideEntry(
            index=i,
            title_words=["Architecture", "Overview", "Module", f"Section{i:02d}", "Design", "Guide"],
            ranked_terms=["ACME", f"TERM{i:02d}"],
        )
        for i in range(1, 81)
    ]

    res = build_slide_outline(slides, max_chars=3500)

    assert isinstance(res, SlideOutlineResult)
    assert len(res.outline_text) <= 3500
    assert "ACME" not in res.outline_text
    assert res.tier_used == 3
    assert res.total_slides == 80
    last_line = res.outline_text.splitlines()[-1]
    assert last_line.startswith("[S") and "80]" in last_line
    assert 80 in res.group_map[80]
    assert res.outline_hash == hashlib.sha256(res.outline_text.encode("utf-8")).hexdigest()

    terms_map = build_slide_terms_map(slides)
    assert terms_map[80] == ["ACME", "TERM80"]


def test_build_slide_outline_tiers_0_to_2_empty_and_small_deck() -> None:
    empty_res = build_slide_outline([], max_chars=3500)
    assert empty_res.outline_text == ""
    assert empty_res.tier_used == 0
    assert empty_res.total_slides == 0
    assert empty_res.group_map == {}

    # When len(slides) < 3, 60% filter is not applied
    two_slides = [
        SlideEntry(index=1, title_words=[f"W{k}" for k in range(12)], ranked_terms=["ACME", "T1", "T2", "T3", "T4", "T5"]),
        SlideEntry(index=2, title_words=[f"X{k}" for k in range(12)], ranked_terms=["ACME", "U1", "U2", "U3", "U4", "U5"]),
    ]
    res_t0 = build_slide_outline(two_slides, max_chars=3500)
    assert res_t0.tier_used == 0
    assert "ACME" in res_t0.outline_text
    assert "T5" not in res_t0.outline_text  # <= 5 terms (ACME, T1..T4)
    assert "W10" not in res_t0.outline_text  # title <= 10 words

    # Tier 1 triggers when Tier 0 (> 3 terms) overflows max_chars, while <= 3 terms fits
    tier0_len = len(res_t0.outline_text)
    res_t1 = build_slide_outline(two_slides, max_chars=tier0_len - 1)
    assert res_t1.tier_used == 1
    assert "T3" not in res_t1.outline_text  # <= 3 terms (ACME, T1, T2)
    assert "W9" in res_t1.outline_text  # title still <= 10 words

    # Tier 2 triggers when Tier 1 (title 10w) overflows, while title <= 5w fits
    tier1_len = len(res_t1.outline_text)
    res_t2 = build_slide_outline(two_slides, max_chars=tier1_len - 1)
    assert res_t2.tier_used == 2
    assert "W5" not in res_t2.outline_text  # title <= 5 words

    # Tiny max_chars fallback preserves full range [S1-2] without dropping tail
    res_tiny = build_slide_outline(two_slides, max_chars=10)
    assert res_tiny.tier_used == 3
    assert res_tiny.outline_text == "[S1-2]"
    assert res_tiny.group_map == {1: [1, 2], 2: [1, 2]}


def test_verify_slide_refs_expands_ranges_and_drops_invalid() -> None:
    group_map = {70: [70, 71, 72, 73], 71: [70, 71, 72, 73]}
    assert verify_slide_refs([4, "S70-71", "S40-S42", 999, -1, "bad"], 80, group_map) == [
        4,
        40,
        41,
        42,
        70,
        71,
        72,
        73,
    ]
    assert verify_slide_refs([], 80, group_map) == []
    assert verify_slide_refs(None, 80, group_map) == []
    assert verify_slide_refs([1], 0, {}) == []
    assert verify_slide_refs([True, "S5-3", "S0-2"], 80, {}) == [1, 2]


def test_extract_local_ranked_terms_from_text_orders_acronyms_first_and_dedupes() -> None:
    terms = extract_local_ranked_terms_from_text(
        "The cross-docking and FastAPI with Supply Chain plus WMS, wms, and SLIDE80CODE."
    )
    assert terms.index("WMS") < terms.index("cross-docking")
    assert terms.index("SLIDE80CODE") < terms.index("FastAPI")
    assert sum(1 for t in terms if t.casefold() == "wms") == 1
    assert "The" not in terms
    assert "and" not in [t.casefold() for t in terms]
    assert "Supply Chain" in terms


def test_cli_runner_slide_populates_metadata_slides_and_kind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import runner

    wav = _make_wav(tmp_path / "talk.wav")
    pptx = _make_pptx(tmp_path / "slides.pptx", ["Intro WMS", "Chi tiết SLIDECODE2"])
    out_dir = tmp_path / "out"
    captured: dict[str, LectureMetadata] = {}

    def _fake_pipeline(**kwargs):
        captured["metadata"] = kwargs["metadata"]
        return runner.RunResult(
            raw=[],
            processed=[],
            paragraphs=[],
            replacements=[],
            warnings=[],
            files={},
            rtf={},
        )

    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setattr(runner, "run_two_pass_pipeline", _fake_pipeline)

    exit_code = runner.main([str(wav), "--out", str(out_dir), "--slide", str(pptx)])
    assert exit_code == 0
    meta = captured["metadata"]
    assert meta.slide_source_kind == "pptx"
    assert len(meta.slides) == 2
    assert "SLIDECODE2" in meta.slides[1].ranked_terms


def test_job_worker_passes_slides_and_kind_to_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import jobs
    from api_schemas import RunRequest
    from config import load_config
    from runner import RunResult
    from session import SessionManager

    cfg = load_config()
    mgr = SessionManager(tmp_path / "sessions")
    sess = mgr.create_session()
    wav = _make_wav(sess.session_dir / "audio.wav")
    sess.audio_path = wav
    sess.audio_filename = "audio.wav"
    sess.context_doc_slides = [SlideEntry(index=1, title_words=["Intro"], ranked_terms=["WMS"])]
    sess.context_doc_kind = "pptx"

    captured: dict[str, LectureMetadata] = {}

    def _fake_pipeline(*args, **kwargs):
        captured["metadata"] = kwargs["metadata"]
        return RunResult(
            raw=[],
            processed=[],
            paragraphs=[],
            replacements=[],
            warnings=[],
            files={},
            rtf={},
        )

    monkeypatch.setattr(jobs, "run_two_pass_pipeline", _fake_pipeline)
    worker = jobs.JobWorker(mgr, cfg, tmp_path / "glossaries")
    worker._execute_run(jobs._RunJob(session_id=sess.session_id, request=RunRequest()))

    meta = captured["metadata"]
    assert meta.slide_source_kind == "pptx"
    assert meta.slides == [SlideEntry(index=1, title_words=["Intro"], ranked_terms=["WMS"])]
