"""Kiểm thử Stage 2: gom chương, cắt khoảng lặng mềm và định tuyến thuật ngữ theo chương (Task 5-6)."""

from __future__ import annotations

import sys
import wave
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from chapter_asr import (
    ChapterBiasPlan,
    ChapterCut,
    ChapterPlan,
    group_chunks_into_chapters,
    load_wav_mono_16k_float32,
    plan_chapter_audio_cuts,
    route_chapter_terms,
    run_chapter_pass2,
    should_use_chapter_bias,
    stitch_chapter_segments,
)
from chunk_glossary import ChunkAnalysis, TranscriptChunk
from config import Config
from dynamic_glossary import DynamicGlossaryBundle
from errors import PipelineCancelled
from schemas import DetectedTopic, LectureMetadata, Segment, Term, Word, validate_segments


def _make_chunk(chunk_id: int, start_sec: float, end_sec: float, text: str | None = None) -> TranscriptChunk:
    raw = text if text is not None else f"Nội dung đoạn {chunk_id}."
    return TranscriptChunk(
        chunk_id=chunk_id,
        start_sec=start_sec,
        end_sec=end_sec,
        segment_indices=[chunk_id * 2, chunk_id * 2 + 1],
        segment_ids=[chunk_id * 2 + 1, chunk_id * 2 + 2],
        raw_text=raw,
        marked_text=raw,
        signals=[],
        marked_signal_keys=set(),
        skipped_top_n_keys=set(),
    )


def _make_analysis(
    chunk_id: int,
    *,
    chunk_topic: str = "",
    continues_previous: bool | None = None,
    subtopics: list[str] | None = None,
    slide_refs: list[int] | None = None,
    related_terms: list[str] | None = None,
) -> ChunkAnalysis:
    return ChunkAnalysis(
        chunk_id=chunk_id,
        chunk_topic=chunk_topic,
        subtopics=list(subtopics or ()),
        slide_refs=list(slide_refs or ()),
        resolved_terms=[],
        related_terms=list(related_terms or ()),
        continues_previous=continues_previous,
    )


def test_group_chunks_into_chapters_respects_topic_switch_and_10min_split() -> None:
    cfg = Config()
    # 12 chunk x 120s = 24 phút: 0..5 chủ đề A (720s > 600s), 6..11 chủ đề B (720s > 600s)
    chunks = [_make_chunk(i, i * 120.0, (i + 1) * 120.0) for i in range(12)]
    analyses = [
        _make_analysis(
            i,
            chunk_topic="Kiến trúc Kubernetes" if i < 6 else "Tối ưu PostgreSQL",
            continues_previous=(True if i < 6 else (False if i == 6 else True)),
            subtopics=["Pod & Service"] if i < 6 else ["B-Tree Index"],
            slide_refs=[i + 1],
            related_terms=["kubelet"] if i < 6 else ["VACUUM"],
        )
        for i in range(12)
    ]

    chapters = group_chunks_into_chapters(chunks, analyses, cfg)

    assert len(chapters) == 4
    assert all(isinstance(ch, ChapterPlan) for ch in chapters)
    assert [ch.chapter_id for ch in chapters] == [0, 1, 2, 3]

    # Chủ đề A tách thành ~480s + ~240s, cùng topic_total_duration_sec = 720s
    assert chapters[0].chunk_ids == [0, 1, 2, 3]
    assert (chapters[0].end_sec - chapters[0].start_sec) == pytest.approx(480.0)
    assert chapters[0].same_topic_as_previous is False
    assert chapters[0].topic_total_duration_sec == pytest.approx(720.0)

    assert chapters[1].chunk_ids == [4, 5]
    assert (chapters[1].end_sec - chapters[1].start_sec) == pytest.approx(240.0)
    assert chapters[1].same_topic_as_previous is True
    assert chapters[1].topic_total_duration_sec == pytest.approx(720.0)

    # Chuyển chủ đề tại chunk 6 bắt đầu chương mới với same_topic_as_previous=False
    assert chapters[2].chunk_ids == [6, 7, 8, 9]
    assert chapters[2].same_topic_as_previous is False
    assert chapters[2].topic_total_duration_sec == pytest.approx(720.0)
    assert chapters[2].slide_refs == [7, 8, 9, 10]
    assert chapters[2].related_terms == ["VACUUM"]

    assert chapters[3].chunk_ids == [10, 11]
    assert chapters[3].same_topic_as_previous is True
    assert chapters[3].topic_total_duration_sec == pytest.approx(720.0)

    # Fallback khi continues_previous=None: khớp chunk_topic / subtopics / slide_refs, không gộp 2 topic rỗng
    fb_chunks = [_make_chunk(i, i * 150.0, (i + 1) * 150.0) for i in range(6)]
    fb_analyses = [
        _make_analysis(0, chunk_topic="Microservices Architecture", continues_previous=None),
        _make_analysis(1, chunk_topic="Microservice Architecture", continues_previous=None),  # fuzz >= 75
        _make_analysis(2, chunk_topic="Kênh phân phối", subtopics=["gRPC Gateway"], continues_previous=None),
        _make_analysis(3, chunk_topic="Khác tiêu đề", subtopics=["grpc gateway"], slide_refs=[9], continues_previous=None),
        _make_analysis(4, chunk_topic="Chuyển slide", slide_refs=[9, 10], continues_previous=None),
        _make_analysis(5, chunk_topic="", subtopics=[], slide_refs=[], continues_previous=None),
    ]
    fb_chapters = group_chunks_into_chapters(fb_chunks, fb_analyses, cfg)
    assert [ch.chunk_ids for ch in fb_chapters] == [[0, 1], [2, 3, 4], [5]]
    assert all(ch.same_topic_as_previous is False for ch in fb_chapters)

    # Hai chunk rỗng liên tiếp (chunk lỗi) không tự ghép thành cùng chủ đề
    empty_chunks = [_make_chunk(0, 0.0, 200.0), _make_chunk(1, 200.0, 400.0)]
    empty_analyses = [_make_analysis(0), _make_analysis(1)]
    empty_chapters = group_chunks_into_chapters(empty_chunks, empty_analyses, cfg)
    assert [ch.chunk_ids for ch in empty_chapters] == [[0], [1]]

    # Chương cuối ngắn (< 0.35 * 420 = 147s) được gộp vào chương trước khi tổng <= 1.5 * 420 = 630s
    short_tail_chunks = [
        _make_chunk(0, 0.0, 120.0),
        _make_chunk(1, 120.0, 240.0),
        _make_chunk(2, 240.0, 360.0),
        _make_chunk(3, 360.0, 480.0),
        _make_chunk(4, 480.0, 580.0),  # 100s < 147s, tổng 580s <= 630s
    ]
    short_tail_analyses = [
        _make_analysis(i, chunk_topic="A", continues_previous=(True if i < 4 else False))
        for i in range(5)
    ]
    merged_tail = group_chunks_into_chapters(short_tail_chunks, short_tail_analyses, cfg)
    assert len(merged_tail) == 1
    assert merged_tail[0].chunk_ids == [0, 1, 2, 3, 4]
    assert merged_tail[0].end_sec == pytest.approx(580.0)

    # Nếu tổng vượt 1.5 * target (630s) thì KHÔNG gộp chương cuối ngắn
    over_cap_chunks = [
        _make_chunk(0, 0.0, 240.0),
        _make_chunk(1, 240.0, 540.0),  # 240s < 0.6*420 nên gộp thành 540s
        _make_chunk(2, 540.0, 640.0),  # 100s < 147s nhưng 640s > 630s
    ]
    over_cap_analyses = [
        _make_analysis(0, chunk_topic="A"),
        _make_analysis(1, chunk_topic="A", continues_previous=True),
        _make_analysis(2, chunk_topic="B", continues_previous=False),
    ]
    kept_tail = group_chunks_into_chapters(over_cap_chunks, over_cap_analyses, cfg)
    assert len(kept_tail) == 2
    assert kept_tail[0].chunk_ids == [0, 1]
    assert kept_tail[1].chunk_ids == [2]

    # Trong cùng mạch chủ đề 600s (5 x 120s), phần dư 120s < 147s gộp lại thành 1 chương 600s
    ten_min_chunks = [_make_chunk(i, i * 120.0, (i + 1) * 120.0) for i in range(5)]
    ten_min_analyses = [_make_analysis(i, chunk_topic="A", continues_previous=True) for i in range(5)]
    ten_min_chapters = group_chunks_into_chapters(ten_min_chunks, ten_min_analyses, cfg)
    assert len(ten_min_chapters) == 1
    assert ten_min_chapters[0].chunk_ids == [0, 1, 2, 3, 4]
    assert ten_min_chapters[0].same_topic_as_previous is False

    assert group_chunks_into_chapters([], [], cfg) == []


def test_plan_chapter_audio_cuts_picks_largest_silence_gap_and_pads() -> None:
    cfg = Config()
    chapters = [
        ChapterPlan(
            chapter_id=0,
            chunk_ids=[0, 1],
            start_sec=0.0,
            end_sec=420.0,
            segment_indices=[0, 1],
            raw_text="ch0",
            slide_refs=[],
            chunk_topics=["A"],
            subtopics=[],
            related_terms=[],
            same_topic_as_previous=False,
            topic_total_duration_sec=420.0,
        ),
        ChapterPlan(
            chapter_id=1,
            chunk_ids=[2, 3],
            start_sec=420.0,
            end_sec=840.0,
            segment_indices=[2, 3],
            raw_text="ch1",
            slide_refs=[],
            chunk_topics=["B"],
            subtopics=[],
            related_terms=[],
            same_topic_as_previous=False,
            topic_total_duration_sec=420.0,
        ),
    ]
    # Tạo các segment quanh [390, 450]: khe 0.5s tại 405s và khe 1.4s tại 432s
    raw_segments = [
        Segment(id=1, start=389.0, end=404.75, text="s1"),
        Segment(id=2, start=405.25, end=431.30, text="s2"),  # khe trước = 0.5s, mid=405.0
        Segment(id=3, start=432.70, end=455.0, text="s3"),   # khe trước = 1.4s, mid=432.0
    ]

    cuts = plan_chapter_audio_cuts(chapters, raw_segments, 840.0, cfg)

    assert len(cuts) == 2
    assert all(isinstance(c, ChapterCut) for c in cuts)
    assert cuts[0].chapter_id == 0
    assert cuts[0].audio_start_sec == pytest.approx(0.0)
    assert cuts[0].audio_end_sec == pytest.approx(432.0 + 0.2)
    assert cuts[0].ideal_cut_sec is None
    assert cuts[0].used_fallback_overlap is False

    assert cuts[1].chapter_id == 1
    assert cuts[1].audio_start_sec == pytest.approx(432.0 - 0.2)
    assert cuts[1].audio_end_sec == pytest.approx(840.0)
    assert cuts[1].ideal_cut_sec == pytest.approx(420.0)
    assert cuts[1].used_fallback_overlap is False

    # Khi hai khe cùng độ rộng (chỉ lệch sai số float), ưu tiên khe gần t_ideal=420.0 hơn
    tie_segments = [
        Segment(id=1, start=390.0, end=405.0, text="t1"),
        Segment(id=2, start=406.0, end=422.0, text="t2"),    # gap=1.0, mid=405.5 (|diff|=14.5)
        Segment(id=3, start=423.0, end=445.0, text="t3"),    # gap=1.0, mid=422.5 (|diff|=2.5)
    ]
    tie_cuts = plan_chapter_audio_cuts(chapters, tie_segments, 840.0, cfg)
    assert tie_cuts[0].audio_end_sec == pytest.approx(422.5 + 0.2)
    assert tie_cuts[1].audio_start_sec == pytest.approx(422.5 - 0.2)


def test_plan_chapter_audio_cuts_fallback_overlap_when_no_silence() -> None:
    cfg = Config()
    chapters = [
        ChapterPlan(
            chapter_id=0,
            chunk_ids=[0],
            start_sec=0.0,
            end_sec=420.0,
            segment_indices=[0],
            raw_text="ch0",
            slide_refs=[],
            chunk_topics=["A"],
            subtopics=[],
            related_terms=[],
            same_topic_as_previous=False,
            topic_total_duration_sec=420.0,
        ),
        ChapterPlan(
            chapter_id=1,
            chunk_ids=[1],
            start_sec=420.0,
            end_sec=840.0,
            segment_indices=[1],
            raw_text="ch1",
            slide_refs=[],
            chunk_topics=["B"],
            subtopics=[],
            related_terms=[],
            same_topic_as_previous=False,
            topic_total_duration_sec=420.0,
        ),
    ]
    # Lời nói liên tục quanh [390, 450] với khe <= 0.1s (< chapter_min_silence_sec=0.4)
    raw_segments = [
        Segment(id=idx + 1, start=385.0 + idx * 5.0, end=389.9 + idx * 5.0, text=f"seg {idx}")
        for idx in range(15)
    ]

    cuts = plan_chapter_audio_cuts(chapters, raw_segments, 840.0, cfg)

    assert len(cuts) == 2
    assert cuts[0].audio_start_sec == pytest.approx(0.0)
    assert cuts[0].audio_end_sec == pytest.approx(420.75)
    assert cuts[0].ideal_cut_sec is None
    assert cuts[0].used_fallback_overlap is False

    assert cuts[1].audio_start_sec == pytest.approx(419.25)
    assert cuts[1].audio_end_sec == pytest.approx(840.0)
    assert cuts[1].ideal_cut_sec == pytest.approx(420.0)
    assert cuts[1].used_fallback_overlap is True

    # Biên suy biến: rỗng, 1 chương, và kẹp mốc cắt trong [0.0, total_audio_sec]
    assert plan_chapter_audio_cuts([], raw_segments, 840.0, cfg) == []
    single_cuts = plan_chapter_audio_cuts([chapters[0]], raw_segments, 420.0, cfg)
    assert single_cuts == [
        ChapterCut(
            chapter_id=0,
            audio_start_sec=0.0,
            audio_end_sec=420.0,
            ideal_cut_sec=None,
            used_fallback_overlap=False,
        )
    ]

    near_edge_chapters = [
        ChapterPlan(
            chapter_id=0,
            chunk_ids=[0],
            start_sec=0.0,
            end_sec=0.2,
            segment_indices=[0],
            raw_text="a",
            slide_refs=[],
            chunk_topics=[],
            subtopics=[],
            related_terms=[],
            same_topic_as_previous=False,
            topic_total_duration_sec=0.2,
        ),
        ChapterPlan(
            chapter_id=1,
            chunk_ids=[1],
            start_sec=0.2,
            end_sec=0.4,
            segment_indices=[1],
            raw_text="b",
            slide_refs=[],
            chunk_topics=[],
            subtopics=[],
            related_terms=[],
            same_topic_as_previous=False,
            topic_total_duration_sec=0.2,
        ),
    ]
    clamped = plan_chapter_audio_cuts(near_edge_chapters, [], 0.5, cfg)
    assert clamped[0].audio_end_sec == pytest.approx(0.5)
    assert clamped[1].audio_start_sec == pytest.approx(0.0)
    assert clamped[1].used_fallback_overlap is True


def test_group_chunks_into_chapters_merges_internal_micro_chapter() -> None:
    cfg = Config()
    # Micro-chapter ở giữa (< 0.35 * 420 = 147s): gộp vào chương trước khi tổng <= 630s
    chunks = [
        _make_chunk(0, 0.0, 200.0, "Đoạn A."),
        _make_chunk(1, 200.0, 260.0, "Đoạn B ngắn."),
        _make_chunk(2, 260.0, 500.0, "Đoạn C."),
    ]
    analyses = [
        _make_analysis(0, chunk_topic="Topic A", subtopics=["Sub A"], slide_refs=[1], related_terms=["TermA"], continues_previous=False),
        _make_analysis(1, chunk_topic="Topic B", subtopics=["Sub B"], slide_refs=[2], related_terms=["TermB"], continues_previous=False),
        _make_analysis(2, chunk_topic="Topic C", subtopics=["Sub C"], slide_refs=[3], related_terms=["TermC"], continues_previous=False),
    ]
    merged_prev = group_chunks_into_chapters(chunks, analyses, cfg)
    assert [ch.chapter_id for ch in merged_prev] == [0, 1]
    assert [ch.chunk_ids for ch in merged_prev] == [[0, 1], [2]]
    assert merged_prev[0].end_sec == pytest.approx(260.0)
    assert merged_prev[0].topic_total_duration_sec == pytest.approx(260.0)
    assert merged_prev[0].segment_indices == [0, 1, 2, 3]
    assert merged_prev[0].raw_text == "Đoạn A.\nĐoạn B ngắn."
    assert merged_prev[0].slide_refs == [1, 2]
    assert merged_prev[0].chunk_topics == ["Topic A", "Topic B"]
    assert merged_prev[0].subtopics == ["Sub A", "Sub B"]
    assert merged_prev[0].related_terms == ["TermA", "TermB"]
    assert merged_prev[0].same_topic_as_previous is False

    # Khi gộp vào chương trước vượt 1.5 * target (630s), gộp vào chương sau nếu <= 630s
    fwd_chunks = [
        _make_chunk(0, 0.0, 580.0, "Đoạn A dài."),
        _make_chunk(1, 580.0, 660.0, "Đoạn B ngắn."),
        _make_chunk(2, 660.0, 900.0, "Đoạn C."),
    ]
    fwd_analyses = [
        _make_analysis(0, chunk_topic="Topic A", continues_previous=False),
        _make_analysis(1, chunk_topic="Topic B", slide_refs=[5], related_terms=["TermB"], continues_previous=False),
        _make_analysis(2, chunk_topic="Topic C", slide_refs=[6], related_terms=["TermC"], continues_previous=False),
    ]
    merged_next = group_chunks_into_chapters(fwd_chunks, fwd_analyses, cfg)
    assert [ch.chapter_id for ch in merged_next] == [0, 1]
    assert [ch.chunk_ids for ch in merged_next] == [[0], [1, 2]]
    assert merged_next[1].start_sec == pytest.approx(580.0)
    assert merged_next[1].end_sec == pytest.approx(900.0)
    assert merged_next[1].topic_total_duration_sec == pytest.approx(320.0)
    assert merged_next[1].slide_refs == [5, 6]
    assert merged_next[1].related_terms == ["TermB", "TermC"]

    # 200s + 200s vẫn giữ tách đôi vì 200s >= 147s
    pair_chapters = group_chunks_into_chapters(
        [_make_chunk(0, 0.0, 200.0), _make_chunk(1, 200.0, 400.0)],
        [_make_analysis(0), _make_analysis(1)],
        cfg,
    )
    assert [ch.chunk_ids for ch in pair_chapters] == [[0], [1]]


def test_plan_chapter_audio_cuts_ignores_overlap_false_silence_and_never_inverts() -> None:
    cfg = Config()
    two_chapters = [_make_chapter(0), replace(_make_chapter(1), start_sec=420.0, end_sec=840.0)]

    # Các segment chồng lấn [400, 415], [405, 407], [408, 440]: [407, 408] KHÔNG phải khoảng lặng thật
    overlapping_segs = [
        Segment(id=1, start=400.0, end=415.0, text="s1"),
        Segment(id=2, start=405.0, end=407.0, text="s2"),
        Segment(id=3, start=408.0, end=440.0, text="s3"),
    ]
    cuts_overlap = plan_chapter_audio_cuts(two_chapters, overlapping_segs, 840.0, cfg)
    assert cuts_overlap[1].used_fallback_overlap is True
    assert cuts_overlap[0].audio_end_sec == pytest.approx(420.75)
    assert cuts_overlap[1].audio_start_sec == pytest.approx(419.25)

    # Khi có khoảng lặng thật sau cụm chồng lấn ([415, 415.8]), mid phải tính từ max_end=415.0 -> 415.4
    real_gap_after_overlap = [
        Segment(id=1, start=400.0, end=415.0, text="s1"),
        Segment(id=2, start=405.0, end=407.0, text="s2"),
        Segment(id=3, start=408.0, end=414.0, text="s3"),
        Segment(id=4, start=415.8, end=440.0, text="s4"),
    ]
    cuts_real_gap = plan_chapter_audio_cuts(two_chapters, real_gap_after_overlap, 840.0, cfg)
    assert cuts_real_gap[1].used_fallback_overlap is False
    assert cuts_real_gap[0].audio_end_sec == pytest.approx(415.4 + 0.2)
    assert cuts_real_gap[1].audio_start_sec == pytest.approx(415.4 - 0.2)

    # Chương giữa ngắn hơn 2 * window (10s < 60s): không bao giờ đảo audio_start_sec > audio_end_sec
    short_mid_chapters = [
        replace(_make_chapter(0), start_sec=0.0, end_sec=420.0),
        replace(_make_chapter(1), start_sec=420.0, end_sec=430.0),
        replace(_make_chapter(2), start_sec=430.0, end_sec=840.0),
    ]
    # Khoảng lặng lớn nằm ở 445s (> chapters[1].end_sec=430.0) không được kéo cut_0 vượt quá chương 1
    segs_after_mid = [
        Segment(id=1, start=385.0, end=444.0, text="s1"),
        Segment(id=2, start=446.0, end=460.0, text="s2"),
    ]
    cuts_short_mid = plan_chapter_audio_cuts(short_mid_chapters, segs_after_mid, 840.0, cfg)
    assert all(c.audio_start_sec <= c.audio_end_sec for c in cuts_short_mid)
    assert cuts_short_mid[1].used_fallback_overlap is True
    assert cuts_short_mid[1].audio_start_sec == pytest.approx(419.25)
    assert cuts_short_mid[1].audio_end_sec == pytest.approx(445.2)
    assert cuts_short_mid[2].audio_start_sec == pytest.approx(444.8)

    # Hai mốc cắt trùng/sát nhau (< 2 * pad) vẫn giữ audio_start_sec <= audio_end_sec
    tight_chapters = [
        replace(_make_chapter(0), start_sec=0.0, end_sec=420.0),
        replace(_make_chapter(1), start_sec=420.0, end_sec=420.2),
        replace(_make_chapter(2), start_sec=420.2, end_sec=840.0),
    ]
    cuts_tight_fallback = plan_chapter_audio_cuts(tight_chapters, [], 840.0, cfg)
    assert all(c.audio_start_sec <= c.audio_end_sec for c in cuts_tight_fallback)

    shared_gap_segs = [
        Segment(id=1, start=385.0, end=419.5, text="s1"),
        Segment(id=2, start=420.7, end=460.0, text="s2"),
    ]
    cuts_tight_silence = plan_chapter_audio_cuts(tight_chapters, shared_gap_segs, 840.0, cfg)
    assert all(c.audio_start_sec <= c.audio_end_sec for c in cuts_tight_silence)
    assert cuts_tight_silence[1].audio_start_sec == pytest.approx(419.9)
    assert cuts_tight_silence[1].audio_end_sec == pytest.approx(420.3)



def _make_chapter(
    chapter_id: int = 0,
    *,
    raw_text: str = "Nội dung chương",
    slide_refs: list[int] | None = None,
    chunk_topics: list[str] | None = None,
    subtopics: list[str] | None = None,
    related_terms: list[str] | None = None,
    same_topic_as_previous: bool = False,
    topic_total_duration_sec: float = 420.0,
) -> ChapterPlan:
    return ChapterPlan(
        chapter_id=chapter_id,
        chunk_ids=[0, 1],
        start_sec=0.0,
        end_sec=420.0,
        segment_indices=[0, 1],
        raw_text=raw_text,
        slide_refs=list(slide_refs or ()),
        chunk_topics=list(chunk_topics or ()),
        subtopics=list(subtopics or ()),
        related_terms=list(related_terms or ()),
        same_topic_as_previous=same_topic_as_previous,
        topic_total_duration_sec=topic_total_duration_sec,
    )


def test_should_use_chapter_bias_guards_and_excludes_llm_domain() -> None:
    cfg = Config()
    cfg.asr.enable_chapter_bias = True
    cfg.glossary.use_two_pass = True
    cfg.glossary.use_asr = True
    cfg.glossary.enable_chunk_analysis = True

    ten_certain = [Term(term=f"Term{i}", variants=[], source="builtin") for i in range(10)]
    llm_only = [Term(term=f"Domain{i}", variants=[], source="llm_domain") for i in range(100)]

    # 10 certain (<30) và 600s (<1200s) dù có 100 llm_domain vẫn không kích hoạt
    assert should_use_chapter_bias(
        cfg, duration_s=600.0, certain_terms=ten_certain, chunk_count=4
    ) == (False, "below_threshold")
    assert should_use_chapter_bias(
        cfg, duration_s=600.0, certain_terms=ten_certain + llm_only, chunk_count=4
    ) == (False, "below_threshold")
    assert should_use_chapter_bias(
        cfg,
        duration_s=1200.0,
        certain_terms=[Term(term=f"T{i}", variants=[], source="builtin") for i in range(30)],
        chunk_count=4,
    ) == (False, "below_threshold")

    # Kích hoạt khi duration_s > 1200 hoặc certain_terms > 30
    assert should_use_chapter_bias(
        cfg, duration_s=1300.0, certain_terms=ten_certain, chunk_count=4
    ) == (True, "triggered")
    thirty_one = [Term(term=f"Term{i}", variants=[], source="metadata") for i in range(31)]
    assert should_use_chapter_bias(
        cfg, duration_s=600.0, certain_terms=thirty_one, chunk_count=2
    ) == (True, "triggered")

    # Kiểm tra thứ tự các điều kiện chặn
    cfg_disabled = Config()
    cfg_disabled.asr.enable_chapter_bias = False
    assert should_use_chapter_bias(
        cfg_disabled, duration_s=1800.0, certain_terms=thirty_one, chunk_count=5
    ) == (False, "chapter_bias_disabled")

    cfg_no_twopass = Config()
    cfg_no_twopass.asr.enable_chapter_bias = True
    cfg_no_twopass.glossary.use_two_pass = False
    assert should_use_chapter_bias(
        cfg_no_twopass, duration_s=1800.0, certain_terms=thirty_one, chunk_count=5
    ) == (False, "two_pass_disabled")

    cfg_no_asr = Config()
    cfg_no_asr.asr.enable_chapter_bias = True
    cfg_no_asr.glossary.use_asr = False
    assert should_use_chapter_bias(
        cfg_no_asr, duration_s=1800.0, certain_terms=thirty_one, chunk_count=5
    ) == (False, "use_asr_disabled")

    cfg_no_chunk = Config()
    cfg_no_chunk.asr.enable_chapter_bias = True
    cfg_no_chunk.glossary.enable_chunk_analysis = False
    assert should_use_chapter_bias(
        cfg_no_chunk, duration_s=1800.0, certain_terms=thirty_one, chunk_count=5
    ) == (False, "chunk_analysis_disabled")

    assert should_use_chapter_bias(
        cfg, duration_s=1800.0, certain_terms=thirty_one, chunk_count=1
    ) == (False, "insufficient_chunks")


def test_route_chapter_terms_slide_refs_beats_lexical_miss_and_ranks_overflow() -> None:
    cfg = Config()
    cfg.asr.bias = "both"
    cfg.asr.prompt_max_chars = 400
    cfg.asr.hotwords_max_chars = 200
    cfg.asr.hotwords_max_terms = 30

    proper_nouns = [
        "Maersk Line",
        "Rotterdam Port",
        "Hapag Lloyd",
        "CMA CGM",
        "Evergreen Marine",
        "Singapore Terminal",
        "Hamburg Sud",
        "Antwerp Hub",
        "Busan Terminal",
        "Port Klang",
        "Yang Ming",
        "Cosco Shipping",
        "Ningbo Port",
        "Kaohsiung Hub",
        "Tanjung Pelepas",
        "Laem Chabang",
    ]
    slide_terms_map = {
        5: ["WMS", "FCL", "LCL", *proper_nouns[:8]],
        6: ["WMS", "TEU", *proper_nouns[8:]],
    }

    global_users = [
        Term(term="ERP", variants=[], source="user"),
        Term(term="EDI", variants=[], source="user"),
        Term(term="SKU", variants=[], source="user"),
    ]
    confirmed_wms = Term(term="WMS", variants=[], source="metadata")
    certain_terms = [*global_users, confirmed_wms]

    matching_llm = Term(term="Container", variants=[], source="llm_domain")
    unrelated_llm = Term(term="QuantumLedger", variants=[], source="llm_domain")
    all_terms = [*certain_terms, matching_llm, unrelated_llm]

    chapter = _make_chapter(
        chapter_id=0,
        raw_text="hôm nay nói về wờ mờ ét và ép xê lờ với lờ xê lờ và tê e u",
        slide_refs=[5, 6],
        chunk_topics=["Quản lý kho bãi"],
        subtopics=["Nhập xuất container"],
        related_terms=["putaway", "cross-docking"],
    )
    metadata = LectureMetadata(speaker="Dr. Minh", company="VinaLog")

    plan = route_chapter_terms(
        chapter,
        all_terms=all_terms,
        certain_terms=certain_terms,
        slide_terms_map=slide_terms_map,
        metadata=metadata,
        topic_label="Logistics",
        cfg=cfg,
    )

    assert isinstance(plan, ChapterBiasPlan)
    assert plan.chapter_id == 0
    assert plan.tail_applied is False
    # 5 global core + 15 chapter evidenced = 20 evidenced terms (5/16 proper nouns bị cắt ở trần 15)
    assert len(plan.evidenced_terms) == 20
    assert all(t.source not in {"llm_domain", "related_terms"} for t in plan.evidenced_terms)
    evidenced_names = [t.term for t in plan.evidenced_terms]
    for required in ("Dr. Minh", "VinaLog", "ERP", "EDI", "SKU", "WMS", "FCL", "LCL", "TEU"):
        assert required in evidenced_names
    kept_proper_nouns = [name for name in proper_nouns if name in evidenced_names]
    assert len(kept_proper_nouns) == 11

    # Hotwords chứa WMS & viết tắt, tuyệt đối không chứa llm_domain / related_terms
    assert plan.hotwords is not None
    for required in ("WMS", "FCL", "LCL", "TEU"):
        assert required in plan.hotwords
    for excluded in ("Container", "QuantumLedger", "putaway", "cross-docking"):
        assert excluded not in plan.hotwords

    # Prompt chứa WMS, viết tắt, và chỉ đặt llm_domain + related_terms ở phần đuôi (sau evidenced)
    assert plan.initial_prompt is not None
    assert len(plan.initial_prompt) <= cfg.asr.prompt_max_chars
    for required in ("WMS", "FCL", "LCL", "TEU"):
        assert required in plan.initial_prompt
    assert "QuantumLedger" not in plan.initial_prompt

    prompt_only_names = [t.term for t in plan.prompt_only_terms]
    assert prompt_only_names == ["Container", "putaway", "cross-docking"]
    last_evidenced_pos = max(plan.initial_prompt.index(t) for t in ("WMS", "FCL", "LCL", "TEU"))
    assert plan.initial_prompt.index("Container") > last_evidenced_pos
    assert plan.initial_prompt.index("putaway") > plan.initial_prompt.index("Container")
    assert plan.initial_prompt.index("cross-docking") > plan.initial_prompt.index("Container")

    # Kênh thứ cấp (không slide): lexical/fuzzy >= 72, asr_raw_high qua raw_form, và chặn từ tiếng Việt có dấu
    lex_chapter = _make_chapter(
        chapter_id=1,
        raw_text="đây là cách làm đúng với kubernetis và VL3 trên hệ thống",
        slide_refs=[],
        chunk_topics=["Hạ tầng container"],
        subtopics=[],
        related_terms=[],
    )
    k8s = Term(term="Kubernetes", variants=[], source="builtin")
    veo3 = Term(term="Veo 3", variants=["VL3"], source="asr_raw_high")
    cache_llm = Term(term="Cache", variants=[], keep_english=True, source="llm_domain")
    lex_plan = route_chapter_terms(
        lex_chapter,
        all_terms=[k8s, veo3, cache_llm],
        certain_terms=[k8s, veo3],
        slide_terms_map={},
        metadata=LectureMetadata(),
        topic_label=None,
        cfg=cfg,
    )
    lex_evidenced = {t.term for t in lex_plan.evidenced_terms}
    assert "Kubernetes" in lex_evidenced
    assert "Veo 3" in lex_evidenced
    assert "Cache" not in {t.term for t in lex_plan.prompt_only_terms}


def test_route_chapter_terms_tail_rule_and_bias_modes() -> None:
    cfg = Config()
    cfg.asr.bias = "both"
    cfg.asr.prompt_max_chars = 400
    cfg.asr.hotwords_max_chars = 200
    cfg.asr.chapter_same_topic_tail_chars = 80
    cfg.asr.chapter_tail_min_topic_sec = 600.0

    prev_text = (
        "Ở phần mở đầu chúng ta đã phân tích cấu trúc kho bãi hiện đại và "
        "cách tối ưu luồng nhập hàng bằng mã vạch và quy trình kiểm kê định kỳ."
    )
    certain = [
        Term(term="WMS", variants=[], source="metadata"),
        Term(term="RFID", variants=[], source="user"),
    ]
    llm_terms = [
        Term(term=f"DomainConcept{i}", variants=[], source="llm_domain")
        for i in range(15)
    ]
    all_terms = certain + llm_terms

    # 1. Chuyển chủ đề (same_topic_as_previous=False): KHÔNG gắn tail dù có prev_pass2_text
    ch_switch = _make_chapter(
        chapter_id=1,
        raw_text="hệ thống WMS và RFID dùng kiểm kê định kỳ",
        chunk_topics=["Kiểm kê kho"],
        subtopics=["DomainConcept0"],
        same_topic_as_previous=False,
        topic_total_duration_sec=900.0,
    )
    switch_plan = route_chapter_terms(
        ch_switch,
        all_terms=all_terms,
        certain_terms=certain,
        slide_terms_map={},
        metadata=LectureMetadata(),
        topic_label="Logistics",
        cfg=cfg,
        prev_pass2_text=prev_text,
    )
    assert switch_plan.tail_applied is False
    assert "kiểm kê định kỳ." not in (switch_plan.initial_prompt or "")

    # 2. Cùng chủ đề nhưng tổng thời lượng <= 600s (450s và biên 600s): KHÔNG gắn tail
    for dur in (450.0, 600.0):
        ch_short_topic = _make_chapter(
            chapter_id=1,
            raw_text="hệ thống WMS và RFID",
            same_topic_as_previous=True,
            topic_total_duration_sec=dur,
        )
        short_plan = route_chapter_terms(
            ch_short_topic,
            all_terms=all_terms,
            certain_terms=certain,
            slide_terms_map={},
            metadata=LectureMetadata(),
            topic_label="Logistics",
            cfg=cfg,
            prev_pass2_text=prev_text,
        )
        assert short_plan.tail_applied is False

    # 3. Cùng chủ đề > 600s (720s) với bias="both": gắn tail <= 80 ký tự cắt đúng ranh giới từ
    ch_long_same = _make_chapter(
        chapter_id=1,
        raw_text="hệ thống WMS và RFID " + " ".join(f"DomainConcept{i}" for i in range(15)),
        related_terms=["putaway", "slotting", "cross-docking"],
        same_topic_as_previous=True,
        topic_total_duration_sec=720.0,
    )
    both_plan = route_chapter_terms(
        ch_long_same,
        all_terms=all_terms,
        certain_terms=certain,
        slide_terms_map={},
        metadata=LectureMetadata(),
        topic_label="Logistics",
        cfg=cfg,
        prev_pass2_text=prev_text,
    )
    assert both_plan.tail_applied is True
    assert both_plan.hotwords is not None
    assert "DomainConcept" not in both_plan.hotwords
    assert "putaway" not in both_plan.hotwords
    assert both_plan.initial_prompt is not None
    assert len(both_plan.initial_prompt) <= cfg.asr.prompt_max_chars
    assert "WMS" in both_plan.initial_prompt
    assert "RFID" in both_plan.initial_prompt
    # Tail xuất hiện nguyên vẹn ở cuối, độ dài <= 80, không cắt ngang từ ("hiện" -> bỏ "iện", bắt đầu từ "đại")
    expected_tail = "đại và cách tối ưu luồng nhập hàng bằng mã vạch và quy trình kiểm kê định kỳ."
    assert len(expected_tail) <= cfg.asr.chapter_same_topic_tail_chars
    assert both_plan.initial_prompt.endswith(expected_tail)
    assert "iện đại" not in both_plan.initial_prompt

    # 4. Cùng trường hợp với bias="hotwords": suppress initial_prompt và tail
    cfg_hw = Config()
    cfg_hw.asr.bias = "hotwords"
    hw_plan = route_chapter_terms(
        ch_long_same,
        all_terms=all_terms,
        certain_terms=certain,
        slide_terms_map={},
        metadata=LectureMetadata(),
        topic_label="Logistics",
        cfg=cfg_hw,
        prev_pass2_text=prev_text,
    )
    assert hw_plan.initial_prompt is None
    assert hw_plan.tail_applied is False
    assert hw_plan.hotwords is not None and "WMS" in hw_plan.hotwords
    assert "DomainConcept" not in hw_plan.hotwords
    assert "putaway" not in hw_plan.hotwords

    # 5. Cùng trường hợp với bias="initial_prompt": hotwords is None, tail_applied is True
    cfg_prompt = Config()
    cfg_prompt.asr.bias = "initial_prompt"
    prompt_plan = route_chapter_terms(
        ch_long_same,
        all_terms=all_terms,
        certain_terms=certain,
        slide_terms_map={},
        metadata=LectureMetadata(),
        topic_label="Logistics",
        cfg=cfg_prompt,
        prev_pass2_text=prev_text,
    )
    assert prompt_plan.hotwords is None
    assert prompt_plan.tail_applied is True
    assert prompt_plan.initial_prompt is not None
    assert prompt_plan.initial_prompt.endswith(expected_tail)
    assert len(prompt_plan.initial_prompt) <= cfg_prompt.asr.prompt_max_chars

    # 6. Ngân sách prompt chặt: giữ core, nhường chỗ cho tail trước soft terms, không cắt ngang thuật ngữ
    cfg_tight = Config()
    cfg_tight.asr.bias = "initial_prompt"
    cfg_tight.asr.prompt_max_chars = 110
    tight_plan = route_chapter_terms(
        ch_long_same,
        all_terms=all_terms,
        certain_terms=certain,
        slide_terms_map={},
        metadata=LectureMetadata(),
        topic_label=None,
        cfg=cfg_tight,
        prev_pass2_text=prev_text,
    )
    assert tight_plan.tail_applied is True
    assert tight_plan.initial_prompt is not None
    assert len(tight_plan.initial_prompt) <= 110
    assert "RFID" in tight_plan.initial_prompt and "WMS" in tight_plan.initial_prompt
    assert tight_plan.initial_prompt.endswith(expected_tail)
    terms_part = tight_plan.initial_prompt[: -len(expected_tail)].rstrip(". ")
    assert all(tok in {"RFID", "WMS"} or tok.startswith("DomainConcept") for tok in terms_part.split(", "))

    # 7. use_asr=False: trả về (None, None) và tail_applied=False
    cfg_no_asr = Config()
    cfg_no_asr.glossary.use_asr = False
    no_asr_plan = route_chapter_terms(
        ch_long_same,
        all_terms=all_terms,
        certain_terms=certain,
        slide_terms_map={},
        metadata=LectureMetadata(),
        topic_label="Logistics",
        cfg=cfg_no_asr,
        prev_pass2_text=prev_text,
    )
    assert no_asr_plan.initial_prompt is None
    assert no_asr_plan.hotwords is None
    assert no_asr_plan.tail_applied is False


def _write_pcm16_wav(
    path: Path,
    duration_s: float = 20.0,
    sample_rate: int = 16000,
    channels: int = 1,
    amplitude: int = 1200,
) -> Path:
    n_frames = int(round(duration_s * sample_rate))
    samples = np.full(n_frames * channels, amplitude, dtype=np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples.tobytes())
    return path


def test_load_wav_mono_16k_float32_and_numpy_slicing_offsets_segments_and_words(tmp_path: Path) -> None:
    wav_path = _write_pcm16_wav(tmp_path / "lecture_20s.wav", duration_s=20.0, sample_rate=16000, channels=1)
    loaded = load_wav_mono_16k_float32(wav_path)
    assert isinstance(loaded, np.ndarray)
    assert loaded.dtype == np.float32
    assert loaded.ndim == 1
    assert len(loaded) == 20 * 16000
    assert float(loaded[0]) == pytest.approx(1200 / 32768.0)

    # Kiểm tra fallback PyAV khi WAV không phải 16 kHz mono
    stereo_wav = _write_pcm16_wav(tmp_path / "stereo_44k.wav", duration_s=1.0, sample_rate=44100, channels=2)
    stereo_loaded = load_wav_mono_16k_float32(stereo_wav)
    assert isinstance(stereo_loaded, np.ndarray)
    assert stereo_loaded.dtype == np.float32
    assert stereo_loaded.ndim == 1
    assert abs(len(stereo_loaded) - 16000) <= 64

    cfg = Config()
    cfg.mode = "web"
    cfg.asr.bias = "both"
    cfg.asr.chapter_target_sec = 8.0

    chunks = [
        _make_chunk(0, 0.0, 10.0, text="Chương một nói về quản lý kho WMS và FCL."),
        _make_chunk(1, 10.0, 20.0, text="Chương hai nói về đối tác 3PL và EDI."),
    ]
    analyses = [
        _make_analysis(0, chunk_topic="Quản lý kho", continues_previous=False, slide_refs=[1]),
        _make_analysis(1, chunk_topic="Vận tải đối tác", continues_previous=False, slide_refs=[2]),
    ]
    pass1_segments = [
        Segment(id=0, start=0.0, end=9.5, text="Chương một nói về quản lý kho."),
        Segment(id=1, start=10.5, end=20.0, text="Chương hai nói về đối tác vận tải."),
    ]
    terms = [
        Term(term="ERP", variants=[], source="user"),
        Term(term="WMS", variants=[], source="builtin"),
        Term(term="FCL", variants=[], source="builtin"),
        Term(term="3PL", variants=[], source="builtin"),
        Term(term="EDI", variants=[], source="builtin"),
    ]
    bundle = DynamicGlossaryBundle(
        topic=DetectedTopic(
            domain_slug="logistics",
            domain_label="Logistics",
            topic_summary="Kho vận",
            subtopics=[],
        ),
        all_terms=list(terms),
        certain_terms=list(terms),
        unresolved_signals=[],
        stats={},
        warnings=[],
        chunk_analyses=analyses,
        chunks=chunks,
        slide_terms_map={1: ["WMS", "FCL"], 2: ["3PL", "EDI"]},
    )

    recorded: list[dict[str, object]] = []

    class NumpyRecordingBackend:
        def transcribe(
            self,
            wav,
            initial_prompt: str | None = None,
            hotwords: str | None = None,
            *,
            pipeline: str | None = None,
            word_timestamps: bool | None = None,
        ) -> list[Segment]:
            idx = len(recorded)
            recorded.append(
                {
                    "wav": wav,
                    "len": len(wav),
                    "initial_prompt": initial_prompt,
                    "hotwords": hotwords,
                    "pipeline": pipeline,
                    "word_timestamps": word_timestamps,
                }
            )
            return [
                Segment(
                    id=0,
                    start=1.0,
                    end=2.5,
                    text=f"Nội dung chương {idx}",
                    words=[
                        Word(start=1.0, end=1.5, text="WMS", probability=0.9),
                        Word(start=1.6, end=2.5, text=f"chương{idx}", probability=0.95),
                    ],
                )
            ]

    merged, chapter_stats, cut_dedup_elapsed_s = run_chapter_pass2(
        wav_path,
        duration_s=20.0,
        pass1_segments=pass1_segments,
        bundle=bundle,
        all_terms=terms,
        certain_terms=terms,
        metadata=LectureMetadata(),
        cfg=cfg,
        backend=NumpyRecordingBackend(),
    )

    assert len(recorded) == 2
    for rec in recorded:
        arr = rec["wav"]
        assert isinstance(arr, np.ndarray)
        assert arr.dtype == np.float32
        assert arr.ndim == 1
        assert rec["word_timestamps"] is True

    # Silence cut tại mid=10.0s, pad=0.2s -> cut[0]=[0.0, 10.2], cut[1]=[9.8, 20.0]
    assert recorded[0]["len"] == int(round(10.2 * 16000))
    assert recorded[1]["len"] == int(round((20.0 - 9.8) * 16000))

    # Hai chương nhận hotwords và initial_prompt riêng theo slide của chương
    assert recorded[0]["hotwords"] != recorded[1]["hotwords"]
    assert recorded[0]["initial_prompt"] != recorded[1]["initial_prompt"]
    assert "WMS" in str(recorded[0]["hotwords"])
    assert "3PL" in str(recorded[1]["hotwords"])

    # Segment.start/end và Word.start/end của chương 1 đều được cộng +9.8s
    validate_segments(merged)
    assert [s.id for s in merged] == [0, 1]
    assert merged[1].start == pytest.approx(1.0 + 9.8)
    assert merged[1].end == pytest.approx(2.5 + 9.8)
    assert merged[1].words is not None
    assert merged[1].words[0].start == pytest.approx(1.0 + 9.8)
    assert merged[1].words[0].end == pytest.approx(1.5 + 9.8)
    assert merged[1].words[0].probability == pytest.approx(0.9)
    assert merged[1].words[1].start == pytest.approx(1.6 + 9.8)
    assert merged[1].words[1].end == pytest.approx(2.5 + 9.8)

    assert cut_dedup_elapsed_s >= 0.0
    assert chapter_stats["triggered"] is True
    assert chapter_stats["skip_reason"] is None
    assert chapter_stats["chapters_count"] == 2
    assert chapter_stats["silence_cuts"] == 1
    assert chapter_stats["fallback_overlap_cuts"] == 0
    assert chapter_stats["rtf_cut_dedup"] >= 0.0


def test_stitch_chapter_segments_dedups_fallback_overlap_boundary() -> None:
    cuts = [
        ChapterCut(chapter_id=0, audio_start_sec=0.0, audio_end_sec=10.75, ideal_cut_sec=None, used_fallback_overlap=False),
        ChapterCut(chapter_id=1, audio_start_sec=9.25, audio_end_sec=20.0, ideal_cut_sec=10.0, used_fallback_overlap=True),
    ]
    ch0_segs = [
        Segment(
            id=0,
            start=0.5,
            end=4.0,
            text="Phần mở đầu bài giảng.",
            words=[Word(start=0.5, end=4.0, text="Mở đầu", probability=0.95)],
        ),
        Segment(
            id=1,
            start=9.5,
            end=10.6,
            text="Hôm nay ta học hệ thống WMS",
            words=[
                Word(start=9.5, end=10.0, text="Hôm", probability=0.9),
                Word(start=10.1, end=10.6, text="WMS", probability=0.88),
            ],
        ),
    ]
    # Chương 1 bắt đầu tại 9.25s: lặp câu biên (bản đầy đủ hơn kéo dài tới 10.85s) rồi tới câu mới
    ch1_segs = [
        Segment(
            id=0,
            start=0.25,
            end=1.6,
            text="Hôm nay ta học hệ thống WMS hiện đại.",
            words=[
                Word(start=0.25, end=0.8, text="Hôm", probability=0.91),
                Word(start=0.9, end=1.6, text="đại.", probability=0.93),
            ],
        ),
        Segment(
            id=1,
            start=2.0,
            end=5.0,
            text="Tiếp theo là phần chuẩn FCL.",
            words=[Word(start=2.0, end=5.0, text="FCL", probability=0.9)],
        ),
    ]

    merged = stitch_chapter_segments([(cuts[0], ch0_segs), (cuts[1], ch1_segs)])

    validate_segments(merged)
    assert [s.id for s in merged] == [0, 1, 2]
    assert [s.text for s in merged] == [
        "Phần mở đầu bài giảng.",
        "Hôm nay ta học hệ thống WMS hiện đại.",
        "Tiếp theo là phần chuẩn FCL.",
    ]
    assert merged[1].start == pytest.approx(9.5)
    assert merged[1].end == pytest.approx(10.85)
    assert merged[1].words is not None
    assert merged[1].words[0].start == pytest.approx(9.5)
    assert merged[1].words[-1].end == pytest.approx(10.85)
    assert merged[2].start == pytest.approx(11.25)
    assert merged[2].end == pytest.approx(14.25)


def test_run_chapter_pass2_cache_experiment_vs_web_mode(tmp_path: Path) -> None:
    wav_path = _write_pcm16_wav(tmp_path / "cache_test.wav", duration_s=20.0)
    chunks = [
        _make_chunk(0, 0.0, 10.0, text="Đoạn một về WMS."),
        _make_chunk(1, 10.0, 20.0, text="Đoạn hai về FCL."),
    ]
    analyses = [
        _make_analysis(0, chunk_topic="WMS", continues_previous=False, slide_refs=[1]),
        _make_analysis(1, chunk_topic="FCL", continues_previous=False, slide_refs=[2]),
    ]
    pass1_segments = [
        Segment(id=0, start=0.0, end=9.5, text="Đoạn một."),
        Segment(id=1, start=10.5, end=20.0, text="Đoạn hai."),
    ]
    terms = [
        Term(term="WMS", variants=[], source="metadata"),
        Term(term="FCL", variants=[], source="metadata"),
    ]
    bundle = DynamicGlossaryBundle(
        topic=DetectedTopic(domain_slug="logistics", domain_label="Logistics", topic_summary="", subtopics=[]),
        all_terms=terms,
        certain_terms=terms,
        unresolved_signals=[],
        stats={},
        warnings=[],
        chunk_analyses=analyses,
        chunks=chunks,
        slide_terms_map={1: ["WMS"], 2: ["FCL"]},
    )

    class CountingBackend:
        def __init__(self) -> None:
            self.calls = 0

        def transcribe(
            self,
            wav,
            initial_prompt: str | None = None,
            hotwords: str | None = None,
            *,
            pipeline: str | None = None,
            word_timestamps: bool | None = None,
        ) -> list[Segment]:
            idx = self.calls
            self.calls += 1
            return [
                Segment(
                    id=0,
                    start=0.5,
                    end=2.0,
                    text=f"Chương {idx}",
                    words=[Word(start=0.5, end=2.0, text=f"C{idx}", probability=0.9)],
                )
            ]

    cfg_exp = Config()
    cfg_exp.mode = "experiment"
    cfg_exp.asr.chapter_target_sec = 8.0
    exp_cache = tmp_path / "asr_cache"
    backend_exp = CountingBackend()

    first, _, _ = run_chapter_pass2(
        wav_path,
        duration_s=20.0,
        pass1_segments=pass1_segments,
        bundle=bundle,
        all_terms=terms,
        certain_terms=terms,
        metadata=LectureMetadata(),
        cfg=cfg_exp,
        backend=backend_exp,
        cache_dir=exp_cache,
    )
    assert backend_exp.calls == 2
    assert len(list(exp_cache.glob("*.json"))) == 2

    backend_exp_second = CountingBackend()
    second, _, _ = run_chapter_pass2(
        wav_path,
        duration_s=20.0,
        pass1_segments=pass1_segments,
        bundle=bundle,
        all_terms=terms,
        certain_terms=terms,
        metadata=LectureMetadata(),
        cfg=cfg_exp,
        backend=backend_exp_second,
        cache_dir=exp_cache,
    )
    assert backend_exp_second.calls == 0
    assert second == first

    # Chế độ web không được ghi bất kỳ tệp nào vào cache_dir
    cfg_web = Config()
    cfg_web.mode = "web"
    cfg_web.asr.chapter_target_sec = 8.0
    web_cache = tmp_path / "web_asr_cache"
    backend_web = CountingBackend()

    run_chapter_pass2(
        wav_path,
        duration_s=20.0,
        pass1_segments=pass1_segments,
        bundle=bundle,
        all_terms=terms,
        certain_terms=terms,
        metadata=LectureMetadata(),
        cfg=cfg_web,
        backend=backend_web,
        cache_dir=web_cache,
    )
    assert backend_web.calls == 2
    assert not web_cache.exists() or list(web_cache.iterdir()) == []

    # Hủy ngang qua cancel_check phải dừng ngay không gọi hết các chương
    backend_cancel = CountingBackend()
    with pytest.raises(PipelineCancelled):
        run_chapter_pass2(
            wav_path,
            duration_s=20.0,
            pass1_segments=pass1_segments,
            bundle=bundle,
            all_terms=terms,
            certain_terms=terms,
            metadata=LectureMetadata(),
            cfg=cfg_web,
            backend=backend_cancel,
            cancel_check=lambda: True,
        )
    assert backend_cancel.calls == 0


def test_run_chapter_pass2_wires_prev_pass2_text_tail_and_default_cache_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asr as asr_mod

    default_cache = tmp_path / "default_asr_cache"
    monkeypatch.setattr(asr_mod, "DEFAULT_RESULTS_CACHE_DIR", default_cache)

    wav_path = _write_pcm16_wav(tmp_path / "tail_20s.wav", duration_s=20.0)
    chunks = [
        _make_chunk(0, 0.0, 10.0, text="Đoạn mở đầu kiểm kê định kỳ."),
        _make_chunk(1, 10.0, 20.0, text="Đoạn tiếp theo kiểm kê định kỳ."),
    ]
    analyses = [
        _make_analysis(0, chunk_topic="Kiểm kê kho", continues_previous=True),
        _make_analysis(1, chunk_topic="Kiểm kê kho", continues_previous=True),
    ]
    pass1_segments = [
        Segment(id=0, start=0.0, end=9.5, text="Pass 1 đoạn đầu"),
        Segment(id=1, start=10.5, end=20.0, text="Pass 1 đoạn sau"),
    ]
    terms = [Term(term="WMS", variants=[], source="metadata")]
    bundle = DynamicGlossaryBundle(
        topic=DetectedTopic(domain_slug="logistics", domain_label="Logistics", topic_summary="", subtopics=[]),
        all_terms=terms,
        certain_terms=terms,
        unresolved_signals=[],
        stats={},
        warnings=[],
        chunk_analyses=analyses,
        chunks=chunks,
        slide_terms_map={},
    )

    cfg = Config()
    cfg.mode = "experiment"
    cfg.asr.bias = "both"
    cfg.asr.chapter_target_sec = 8.0
    cfg.asr.chapter_tail_min_topic_sec = 15.0
    cfg.asr.chapter_same_topic_tail_chars = 80

    prompts_seen: list[str | None] = []

    class TailPass2Backend:
        def transcribe(
            self,
            wav,
            initial_prompt: str | None = None,
            hotwords: str | None = None,
            *,
            pipeline: str | None = None,
            word_timestamps: bool | None = None,
        ) -> list[Segment]:
            idx = len(prompts_seen)
            prompts_seen.append(initial_prompt)
            text = (
                "Phần đầu đã giới thiệu quy trình kiểm kê định kỳ."
                if idx == 0
                else "Phần tiếp theo mở rộng tối ưu kho."
            )
            return [Segment(id=0, start=0.5, end=2.0, text=text)]

    merged, stats, _ = run_chapter_pass2(
        wav_path,
        duration_s=20.0,
        pass1_segments=pass1_segments,
        bundle=bundle,
        all_terms=terms,
        certain_terms=terms,
        metadata=LectureMetadata(),
        cfg=cfg,
        backend=TailPass2Backend(),
        cache_dir=None,
    )

    assert len(prompts_seen) == 2
    assert prompts_seen[1] is not None
    assert "quy trình kiểm kê định kỳ." in prompts_seen[1]
    assert "Pass 1" not in prompts_seen[1]
    assert stats["tail_context_used_count"] == 1
    assert len(list(default_cache.glob("*.json"))) == 2
    assert len(merged) == 2
