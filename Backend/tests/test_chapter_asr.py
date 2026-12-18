"""Kiểm thử Stage 2: gom chương và cắt khoảng lặng mềm thuần Python (Task 5)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from chapter_asr import (
    ChapterCut,
    ChapterPlan,
    group_chunks_into_chapters,
    plan_chapter_audio_cuts,
)
from chunk_glossary import ChunkAnalysis, TranscriptChunk
from config import Config
from schemas import Segment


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
