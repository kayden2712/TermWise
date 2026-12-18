"""Kiểm thử Stage 2: gom chương, cắt khoảng lặng mềm và định tuyến thuật ngữ theo chương (Task 5-6)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from chapter_asr import (
    ChapterBiasPlan,
    ChapterCut,
    ChapterPlan,
    group_chunks_into_chapters,
    plan_chapter_audio_cuts,
    route_chapter_terms,
    should_use_chapter_bias,
)
from chunk_glossary import ChunkAnalysis, TranscriptChunk
from config import Config
from schemas import LectureMetadata, Segment, Term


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
