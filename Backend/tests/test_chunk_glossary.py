"""Kiểm thử trích xuất slide trước cắt xén, nén outline 4 tầng và xác thực slide_refs (Task 2)."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from chunk_glossary import (
    CHUNK_ANALYSIS_PROMPT_VERSION,
    DEFAULT_CHUNK_CACHE_DIR,
    ChunkAnalysis,
    ChunkAnalysisResult,
    SignalTracker,
    SlideOutlineResult,
    TranscriptChunk,
    analyze_chunks,
    build_slide_outline,
    build_slide_terms_map,
    build_transcript_chunks,
    normalize_signal_key,
    verify_slide_refs,
)
from config import load_config
from dynamic_glossary import (
    RawSignal,
    extract_context_doc_text,
    extract_context_doc_with_slides,
    extract_local_ranked_terms_from_text,
)
from schemas import DetectedTopic, LectureMetadata, Segment, SlideEntry, Term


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
    assert verify_slide_refs(["[S70-73]", " [S5] ", "[bad]", "[S70", "S70]"], 80, group_map) == [
        5,
        70,
        71,
        72,
        73,
    ]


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


class _FakeLLM:
    def __init__(self, responses: list[str | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []
        self._lock = threading.Lock()

    def complete(self, system: str, prompt: str) -> str:
        with self._lock:
            idx = len(self.calls)
            self.calls.append((system, prompt))
            item = self._responses[idx] if idx < len(self._responses) else "{}"
        if isinstance(item, Exception):
            raise item
        return item


def test_build_transcript_chunks_non_overlapping_and_clean_raw_text() -> None:
    sig_names = [f"SIG{i:02d}" for i in range(15)]
    segs: list[Segment] = []
    for i in range(20):
        # ~250 chars per segment => ~5,000 chars total
        if i == 0:
            body = "Trong đoạn mở đầu chúng ta dùng " + " ".join(sig_names) + " cho hệ thống vận hành."
        else:
            body = f"Đoạn số {i:02d} trình bày quy trình quản lý dữ liệu kho hàng và đồng bộ thông tin."
        filler = " Nội dung mô tả chi tiết các bước kiểm thử và tối ưu tốc độ xử lý bài giảng thực tế." * 2
        segs.append(Segment(id=i + 100, start=float(i * 10), end=float((i + 1) * 10), text=(body + filler)[:255]))

    signals = [
        RawSignal(
            text=name,
            count=3 if idx < 10 else 1,
            reasons=["weird_latin", "repeat"] if idx < 10 else ["weird_latin"],
            min_prob=0.20 + idx * 0.02 if idx < 10 else 0.85,
            segment_ids=[100],
        )
        for idx, name in enumerate(sig_names)
    ]

    chunks = build_transcript_chunks(segs, signals, chars_target=2000, max_markers=10)

    assert len(chunks) >= 2
    for chunk in chunks[:-1]:
        assert 1800 <= len(chunk.raw_text) <= 2200
        assert "[[" not in chunk.raw_text

    seen_indices: list[int] = []
    for chunk in chunks:
        assert "[[" not in chunk.raw_text
        seen_indices.extend(chunk.segment_indices)
    assert seen_indices == list(range(20))

    chunk0 = chunks[0]
    assert len(chunk0.signals) == 15
    assert len(chunk0.marked_signal_keys) == 10
    assert len(chunk0.skipped_top_n_keys) == 5
    for idx in range(10):
        assert normalize_signal_key(sig_names[idx]) in chunk0.marked_signal_keys
        assert f"[[{sig_names[idx]}|x3|p{0.20 + idx * 0.02:.2f}]]" in chunk0.marked_text
    for idx in range(10, 15):
        assert normalize_signal_key(sig_names[idx]) in chunk0.skipped_top_n_keys
        assert f"[[{sig_names[idx]}|" not in chunk0.marked_text
    # No nested "[[" inside markers
    assert chunk0.marked_text.count("[[") == 10
    assert chunk0.marked_text.count("]]") == 10


def test_signal_tracker_option_a_corroboration_and_partition_invariant() -> None:
    signals = [
        RawSignal(text="VL3", count=2, reasons=["weird_latin", "repeat"], min_prob=0.35, segment_ids=[0]),
        RawSignal(text="WMS", count=2, reasons=["weird_latin", "repeat"], min_prob=0.40, segment_ids=[0]),
        RawSignal(text="FOO9", count=2, reasons=["weird_latin", "repeat"], min_prob=0.42, segment_ids=[0]),
        RawSignal(text="Gamini", count=1, reasons=["low_prob"], min_prob=0.30, segment_ids=[0]),
        RawSignal(text="GhostX", count=1, reasons=["weird_latin"], min_prob=0.45, segment_ids=[0]),
        RawSignal(text="TopSkip", count=1, reasons=["weird_latin"], min_prob=0.80, segment_ids=[0]),
        RawSignal(text="FailSig", count=1, reasons=["weird_latin"], min_prob=0.33, segment_ids=[1]),
    ]

    chunk0 = TranscriptChunk(
        chunk_id=0,
        start_sec=0.0,
        end_sec=10.0,
        segment_indices=[0],
        segment_ids=[0],
        raw_text="Bài giảng sử dụng VL3, WMS, FOO9, Gamini và TopSkip trong quy trình kho.",
        marked_text="Bài giảng sử dụng [[VL3|x2|p0.35]], [[WMS|x2|p0.40]], [[FOO9|x2|p0.42]], [[Gamini|x1|p0.30]] và TopSkip trong quy trình kho.",
        signals=signals[:6],
        marked_signal_keys={"vl3", "wms", "foo9", "gamini", "ghostx"},
        skipped_top_n_keys={"topskip"},
    )
    chunk1 = TranscriptChunk(
        chunk_id=1,
        start_sec=10.0,
        end_sec=20.0,
        segment_indices=[1],
        segment_ids=[1],
        raw_text="Đoạn tiếp theo nhắc tới FailSig trong hệ thống.",
        marked_text="Đoạn tiếp theo nhắc tới [[FailSig|x1|p0.33]] trong hệ thống.",
        signals=[signals[6]],
        marked_signal_keys={"failsig"},
        skipped_top_n_keys=set(),
    )

    corroborated = [Term(term="WMS", variants=[], source="metadata")]
    tracker = SignalTracker(signals, corroborated_terms=corroborated, slide_terms_map={})
    tracker.mark_skipped_top_n([chunk0, chunk1])
    tracker.apply_chunk_analysis(
        chunk0,
        ChunkAnalysis(
            chunk_id=0,
            chunk_topic="Kho vận",
            subtopics=["kho vận"],
            slide_refs=[],
            resolved_terms=[
                {"raw_form": "VL3", "canonical": "Veo 3", "keep_english": True, "evidence": "sử dụng VL3", "confidence": "high"},
                {"raw_form": "WMS", "canonical": "WMS", "keep_english": True, "evidence": "WMS", "confidence": "high"},
                {"raw_form": "FOO9", "canonical": "FOO9", "keep_english": True, "evidence": "FOO9", "confidence": "high"},
                {"raw_form": "Gamini", "canonical": "Gemini", "keep_english": True, "evidence": "Gamini", "confidence": "low"},
                {"raw_form": "GhostX", "canonical": "GhostPro", "keep_english": True, "evidence": "GhostX", "confidence": "high"},
            ],
            related_terms=["FOO9", "cross-docking"],
            continues_previous=None,
        ),
    )
    tracker.record_chunk_failed(chunk1)

    resolved_terms, unresolved_signals = tracker.finalize()
    resolved_names = {t.term for t in resolved_terms}
    assert resolved_names == {"Veo 3", "WMS"}

    reason_by_key = {normalize_signal_key(s.text): s.unresolved_reason for s in unresolved_signals}
    assert reason_by_key == {
        "foo9": "uncorroborated_identity",
        "gamini": "low_confidence",
        "ghostx": "failed_verification",
        "topskip": "skipped_top_n",
        "failsig": "chunk_failed",
    }

    # Partition invariant
    assert tracker.resolved_initial & tracker.unresolved_initial == set()
    assert len(tracker.resolved_initial) + len(tracker.unresolved_initial) == len(tracker.initial_keys)
    assert "foo9" in tracker.blocked_related_keys

    # Also verify analyze_chunks keeps FOO9 out of both resolved_terms and related_terms
    cfg = load_config(BACKEND_DIR / "config.yaml")
    cfg.mode = "web"
    cfg.glossary.chunk_batch_size = 1
    llm = _FakeLLM(
        [
            json.dumps(
                {
                    "chunks": [
                        {
                            "chunk_id": 0,
                            "chunk_topic": "Kho vận",
                            "continues_previous": False,
                            "subtopics": ["kho vận"],
                            "slide_refs": [],
                            "resolved_terms": [
                                {"raw_form": "VL3", "canonical": "Veo 3", "keep_english": True, "evidence": "dùng VL3", "confidence": "high"},
                                {"raw_form": "FOO9", "canonical": "FOO9", "keep_english": True, "evidence": "FOO9", "confidence": "high"},
                            ],
                            "related_terms": ["FOO9", "cross-docking"],
                        }
                    ]
                }
            )
        ]
    )
    res = analyze_chunks(
        [Segment(id=0, start=0.0, end=5.0, text="Hôm nay mình dùng VL3 và FOO9 trong kho vận. " * 6)],
        [
            RawSignal(text="VL3", count=2, reasons=["weird_latin"], min_prob=0.35, segment_ids=[0]),
            RawSignal(text="FOO9", count=2, reasons=["weird_latin"], min_prob=0.40, segment_ids=[0]),
        ],
        DetectedTopic(domain_slug="cntt", domain_label="CNTT", topic_summary="Demo"),
        LectureMetadata(),
        [],
        llm,
        cfg,
    )
    assert {t.term for t in res.resolved_terms} == {"Veo 3"}
    assert [t.term for t in res.related_terms] == ["cross-docking"]
    assert [s.text for s in res.unresolved_signals] == ["FOO9"]
    assert res.unresolved_signals[0].unresolved_reason == "uncorroborated_identity"


def test_signal_tracker_multi_chunk_same_raw_form_resolved_once() -> None:
    sig = RawSignal(text="VL3", count=3, reasons=["weird_latin", "repeat"], min_prob=0.30, segment_ids=[0, 1])
    chunk0 = TranscriptChunk(
        chunk_id=0,
        start_sec=0.0,
        end_sec=10.0,
        segment_indices=[0],
        segment_ids=[0],
        raw_text="Trong phần đầu có nhắc VL3 nhưng bị nhiễu.",
        marked_text="Trong phần đầu có nhắc [[VL3|x3|p0.30]] nhưng bị nhiễu.",
        signals=[sig],
        marked_signal_keys={"vl3"},
        skipped_top_n_keys=set(),
    )
    chunk1 = TranscriptChunk(
        chunk_id=1,
        start_sec=10.0,
        end_sec=20.0,
        segment_indices=[1],
        segment_ids=[1],
        raw_text="Sau đó mình demo VL3 để tạo video từ mô tả.",
        marked_text="Sau đó mình demo [[VL3|x3|p0.30]] để tạo video từ mô tả.",
        signals=[sig],
        marked_signal_keys={"vl3"},
        skipped_top_n_keys=set(),
    )

    tracker = SignalTracker([sig], corroborated_terms=[], slide_terms_map={})
    tracker.mark_skipped_top_n([chunk0, chunk1])
    tracker.record_chunk_failed(chunk0)
    tracker.apply_chunk_analysis(
        chunk1,
        ChunkAnalysis(
            chunk_id=1,
            chunk_topic="Tạo video AI",
            subtopics=["video AI"],
            slide_refs=[],
            resolved_terms=[
                {"raw_form": "VL3", "canonical": "Veo 3", "keep_english": True, "evidence": "demo VL3", "confidence": "high"}
            ],
            related_terms=[],
            continues_previous=True,
        ),
    )

    resolved_terms, unresolved_signals = tracker.finalize()
    assert len(resolved_terms) == 1
    assert resolved_terms[0].term == "Veo 3"
    assert resolved_terms[0].variants == ["VL3"]
    assert unresolved_signals == []
    assert tracker.resolved_initial == {"vl3"}
    assert tracker.unresolved_initial == set()


def test_analyze_chunks_short_chunk_skip_batching_and_cache_privacy(tmp_path: Path) -> None:
    short_seg = Segment(id=0, start=0.0, end=2.0, text="Xin chào mọi người.")
    normal_seg_1 = Segment(
        id=1,
        start=2.0,
        end=60.0,
        text=("Trong phần này chúng ta phân tích hệ thống quản lý kho hàng WMS và quy trình tối ưu hóa dữ liệu vận hành. " * 22).strip(),
    )
    normal_seg_2 = Segment(
        id=2,
        start=60.0,
        end=120.0,
        text=("Tiếp theo chúng ta tìm hiểu về tối ưu hóa tồn kho và luồng dữ liệu đặt hàng theo thời gian thực. " * 20).strip(),
    )
    assert len(short_seg.text) < 150
    assert len(normal_seg_1.text) > 2100

    signals = [RawSignal(text="WMS", count=22, reasons=["weird_latin", "repeat"], min_prob=0.41, segment_ids=[1])]
    topic = DetectedTopic(domain_slug="logistic", domain_label="Logistics", topic_summary="Quản lý kho")
    metadata = LectureMetadata(title="Bài giảng Logistics")

    batch_response = json.dumps(
        {
            "chunks": [
                {
                    "chunk_id": 1,
                    "chunk_topic": "Quản lý kho WMS",
                    "continues_previous": True,
                    "subtopics": ["quản lý kho"],
                    "slide_refs": [],
                    "resolved_terms": [
                        {
                            "raw_form": "WMS",
                            "canonical": "WMS",
                            "keep_english": True,
                            "evidence": "hệ thống quản lý kho hàng WMS",
                            "confidence": "high",
                        }
                    ],
                    "related_terms": ["putaway"],
                },
                {
                    "chunk_id": 2,
                    "chunk_topic": "Tối ưu tồn kho",
                    "continues_previous": True,
                    "subtopics": ["tối ưu tồn kho"],
                    "slide_refs": [],
                    "resolved_terms": [],
                    "related_terms": ["cross-docking"],
                },
            ]
        },
        ensure_ascii=False,
    )

    # 1) experiment mode: writes cache without evidence/raw_text; first run without WMS in corroborated_terms
    cfg_exp = load_config(BACKEND_DIR / "config.yaml")
    cfg_exp.mode = "experiment"
    cfg_exp.glossary.chunk_chars_target = 2000
    cache_dir = tmp_path / "cache"
    llm_exp_1 = _FakeLLM([batch_response])

    res1 = analyze_chunks(
        [short_seg, normal_seg_1, normal_seg_2],
        signals,
        topic,
        metadata,
        [],
        llm_exp_1,
        cfg_exp,
        chunk_cache_dir=cache_dir,
    )

    assert len(res1.chunks) == 3
    assert isinstance(res1, ChunkAnalysisResult)
    assert isinstance(CHUNK_ANALYSIS_PROMPT_VERSION, str) and CHUNK_ANALYSIS_PROMPT_VERSION
    assert DEFAULT_CHUNK_CACHE_DIR.parts[-2:] == ("cache", "chunk_analysis")
    assert len(llm_exp_1.calls) == 1
    assert res1.stats["chunks_skipped_short"] == 1
    assert res1.stats["chunks_llm_called"] == 2
    assert res1.stats["chunks_cached"] == 0
    assert res1.analyses[1].continues_previous is True
    # Without corroboration, WMS identity stays unresolved
    assert res1.resolved_terms == []
    assert len(res1.unresolved_signals) == 1
    assert res1.unresolved_signals[0].unresolved_reason == "uncorroborated_identity"

    cache_files = list(cache_dir.glob("*.json"))
    assert len(cache_files) == 2
    for cache_file in cache_files:
        raw_json = cache_file.read_text(encoding="utf-8")
        assert '"evidence"' not in raw_json
        assert "Xin chào mọi người" not in raw_json
        assert "quản lý kho hàng WMS và quy trình tối ưu hóa" not in raw_json
        assert "tối ưu hóa tồn kho và luồng dữ liệu đặt hàng" not in raw_json

    # Second run in experiment mode hits cache (0 LLM calls) and recomputes Option A against updated corroborated_terms
    llm_exp_2 = _FakeLLM([])
    res2 = analyze_chunks(
        [short_seg, normal_seg_1, normal_seg_2],
        signals,
        topic,
        metadata,
        [Term(term="WMS", variants=[], source="metadata")],
        llm_exp_2,
        cfg_exp,
        chunk_cache_dir=cache_dir,
    )
    assert len(llm_exp_2.calls) == 0
    assert res2.stats["chunks_cached"] == 2
    assert res2.stats["chunks_llm_called"] == 0
    assert [t.term for t in res2.resolved_terms] == ["WMS"]
    assert res2.unresolved_signals == []

    # 2) web mode: NEVER writes cache files (NFR-07/NFR-08)
    cfg_web = load_config(BACKEND_DIR / "config.yaml")
    cfg_web.mode = "web"
    cfg_web.glossary.chunk_chars_target = 2000
    web_cache_dir = tmp_path / "web_cache"
    llm_web = _FakeLLM([batch_response])
    res_web = analyze_chunks(
        [short_seg, normal_seg_1, normal_seg_2],
        signals,
        topic,
        metadata,
        [Term(term="WMS", variants=[], source="metadata")],
        llm_web,
        cfg_web,
        chunk_cache_dir=web_cache_dir,
    )
    assert len(llm_web.calls) == 1
    assert not web_cache_dir.exists() or list(web_cache_dir.iterdir()) == []
    assert [t.term for t in res_web.resolved_terms] == ["WMS"]


def test_analyze_chunks_llm_none_or_malformed_json_preserves_all_signals() -> None:
    segs = [
        Segment(
            id=0,
            start=0.0,
            end=30.0,
            text=("Trong bài giảng này chúng ta tìm hiểu thuật ngữ VL3 và WMS trong quy trình tự động hóa kho. " * 4).strip(),
        )
    ]
    signals = [
        RawSignal(text="VL3", count=4, reasons=["weird_latin", "repeat"], min_prob=0.35, segment_ids=[0]),
        RawSignal(text="WMS", count=4, reasons=["weird_latin", "repeat"], min_prob=0.40, segment_ids=[0]),
    ]
    topic = DetectedTopic(domain_slug="cntt", domain_label="CNTT", topic_summary="Demo")
    metadata = LectureMetadata()
    cfg = load_config(BACKEND_DIR / "config.yaml")
    cfg.mode = "web"

    res_none = analyze_chunks(segs, signals, topic, metadata, [], None, cfg)
    assert res_none.resolved_terms == []
    assert len(res_none.unresolved_signals) == 2
    assert all(s.unresolved_reason == "chunk_failed" for s in res_none.unresolved_signals)
    assert len(res_none.warnings) == 1
    assert "LLM" in res_none.warnings[0]

    res_bad = analyze_chunks(segs, signals, topic, metadata, [], _FakeLLM(["not json"]), cfg)
    assert res_bad.resolved_terms == []
    assert len(res_bad.unresolved_signals) == 2
    assert all(s.unresolved_reason == "chunk_failed" for s in res_bad.unresolved_signals)
    assert len(res_bad.warnings) == 1
    assert "LLM" in res_bad.warnings[0]


def test_build_transcript_chunks_longest_first_no_nested_markers_and_no_prob() -> None:
    segs = [Segment(id=0, start=0.0, end=5.0, text="Hôm nay mình dùng Veo 3 và Veo để dựng video.")]
    signals = [
        RawSignal(text="Veo", count=3, reasons=["weird_latin", "repeat"], min_prob=None, segment_ids=[0]),
        RawSignal(text="Veo 3", count=2, reasons=["weird_latin"], min_prob=None, segment_ids=[0]),
    ]
    chunks = build_transcript_chunks(segs, signals, chars_target=2000, max_markers=10)
    assert len(chunks) == 1
    marked = chunks[0].marked_text
    assert "[[Veo 3|x2]]" in marked
    assert "[[Veo|x3]]" in marked
    assert marked.count("[[") == 2
    assert marked.count("]]") == 2
    assert "[[" not in chunks[0].raw_text


def test_analyze_chunks_partial_batch_omission_and_canonical_term_fallback(tmp_path: Path) -> None:
    segs = [
        Segment(id=0, start=0.0, end=30.0, text=("Giới thiệu phần mềm VL3 trong kiến trúc hệ thống dữ liệu lớn. " * 40).strip()),
        Segment(id=1, start=30.0, end=60.0, text=("Tiếp theo là phần phân tích sự cố FailSig trong quá trình truyền tải. " * 4).strip()),
    ]
    signals = [
        RawSignal(text="VL3", count=5, reasons=["weird_latin", "repeat"], min_prob=0.35, segment_ids=[0]),
        RawSignal(text="FailSig", count=2, reasons=["weird_latin", "repeat"], min_prob=0.40, segment_ids=[1]),
    ]
    cfg = load_config(BACKEND_DIR / "config.yaml")
    cfg.mode = "experiment"
    cfg.glossary.chunk_chars_target = 2000
    cfg.glossary.chunk_batch_size = 4
    cache_dir = tmp_path / "partial_cache"

    # Bare list response omitting chunk_id=1 and using legacy "canonical_term"
    llm = _FakeLLM(
        [
            json.dumps(
                [
                    {
                        "chunk_id": 0,
                        "chunk_topic": "Kiến trúc dữ liệu",
                        "continues_previous": False,
                        "subtopics": ["kiến trúc dữ liệu"],
                        "slide_refs": ["S1"],
                        "resolved_terms": [
                            {
                                "raw_form": "VL3",
                                "canonical_term": "Veo 3",
                                "keep_english": True,
                                "evidence": "phần mềm VL3",
                                "confidence": "high",
                            }
                        ],
                        "related_terms": ["BigQuery"],
                    }
                ]
            )
        ]
    )
    meta = LectureMetadata(slides=[SlideEntry(index=1, title_words=["Kiến trúc"], ranked_terms=["BigQuery"])])
    res = analyze_chunks(
        segs,
        signals,
        DetectedTopic(domain_slug="cntt", domain_label="CNTT", topic_summary="Demo"),
        meta,
        [],
        llm,
        cfg,
        chunk_cache_dir=cache_dir,
    )

    assert [t.term for t in res.resolved_terms] == ["Veo 3"]
    assert res.analyses[0].slide_refs == [1]
    assert [s.text for s in res.unresolved_signals] == ["FailSig"]
    assert res.unresolved_signals[0].unresolved_reason == "chunk_failed"
    assert res.stats["chunks_failed"] == 1
    assert len(list(cache_dir.glob("*.json"))) == 1
    assert len(res.warnings) == 1


def test_analyze_chunks_concurrent_multi_batch_preserves_order() -> None:
    segs = [
        Segment(id=i, start=float(i * 30), end=float((i + 1) * 30), text=(f"Đoạn {i} thảo luận kỹ thuật T{i}A trong hệ thống phân tán. " * 35).strip())
        for i in range(3)
    ]
    signals = [
        RawSignal(text=f"T{i}A", count=3, reasons=["weird_latin", "repeat"], min_prob=0.35, segment_ids=[i])
        for i in range(3)
    ]
    cfg = load_config(BACKEND_DIR / "config.yaml")
    cfg.mode = "web"
    cfg.glossary.chunk_batch_size = 1
    cfg.llm.max_concurrency = 2

    def _resp(cid: int) -> str:
        return json.dumps(
            {
                "chunks": [
                    {
                        "chunk_id": cid,
                        "chunk_topic": f"Topic {cid}",
                        "continues_previous": cid > 0,
                        "subtopics": [f"sub-{cid}"],
                        "slide_refs": [],
                        "resolved_terms": [
                            {
                                "raw_form": f"T{cid}A",
                                "canonical": f"Tech{cid}",
                                "keep_english": True,
                                "confidence": "high",
                            }
                        ],
                        "related_terms": [],
                    }
                ]
            }
        )

    class _IdBasedFakeLLM:
        def __init__(self) -> None:
            self.call_count = 0
            self._lock = threading.Lock()

        def complete(self, system: str, prompt: str) -> str:
            with self._lock:
                self.call_count += 1
            for cid in range(3):
                if f"--- Chunk {cid} (" in prompt:
                    return _resp(cid)
            return "{}"

    llm = _IdBasedFakeLLM()
    res = analyze_chunks(
        segs,
        signals,
        DetectedTopic(domain_slug="cntt", domain_label="CNTT", topic_summary="Demo"),
        LectureMetadata(),
        [],
        llm,
        cfg,
    )
    assert llm.call_count == 3
    assert [a.chunk_id for a in res.analyses] == [0, 1, 2]
    assert [a.chunk_topic for a in res.analyses] == ["Topic 0", "Topic 1", "Topic 2"]
    assert {t.term for t in res.resolved_terms} == {"Tech0", "Tech1", "Tech2"}
    assert res.unresolved_signals == []


def test_analyze_chunks_retries_single_chunk_when_batch_fails() -> None:
    segs = [
        Segment(id=i, start=float(i * 30), end=float((i + 1) * 30), text=(f"Đoạn {i} nói về S{i}X trong hệ thống. " * 40).strip())
        for i in range(2)
    ]
    signals = [
        RawSignal(text=f"S{i}X", count=3, reasons=["weird_latin"], min_prob=0.35, segment_ids=[i])
        for i in range(2)
    ]
    cfg = load_config(BACKEND_DIR / "config.yaml")
    cfg.mode = "web"
    cfg.glossary.chunk_chars_target = 2000
    cfg.glossary.chunk_batch_size = 2
    cfg.llm.max_concurrency = 1

    class _BatchFailSingleOkLLM:
        def __init__(self) -> None:
            self.calls = 0

        def complete(self, system: str, prompt: str) -> str:
            self.calls += 1
            if "--- Chunk 0 (" in prompt and "--- Chunk 1 (" in prompt:
                return "{invalid json"
            cid = 0 if "--- Chunk 0 (" in prompt else 1
            return json.dumps(
                {
                    "chunks": [
                        {
                            "chunk_id": cid,
                            "chunk_topic": f"Topic {cid}",
                            "continues_previous": cid > 0,
                            "subtopics": [],
                            "slide_refs": [],
                            "resolved_terms": [
                                {
                                    "raw_form": f"S{cid}X",
                                    "canonical": f"Skill{cid}",
                                    "keep_english": True,
                                    "confidence": "high",
                                }
                            ],
                            "related_terms": [],
                        }
                    ]
                }
            )

    llm = _BatchFailSingleOkLLM()
    res = analyze_chunks(
        segs,
        signals,
        DetectedTopic(domain_slug="cntt", domain_label="CNTT", topic_summary="Demo"),
        LectureMetadata(),
        [],
        llm,
        cfg,
    )
    assert llm.calls == 3  # 1 lần batch hỏng + 2 lần thử lại riêng từng chunk
    assert res.stats["chunks_failed"] == 0
    assert {t.term for t in res.resolved_terms} == {"Skill0", "Skill1"}

