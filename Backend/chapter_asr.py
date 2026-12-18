"""Stage 2: gom chương theo chủ đề và cắt ranh giới khoảng lặng mềm thuần Python."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from rapidfuzz import fuzz

from chunk_glossary import ChunkAnalysis, TranscriptChunk, normalize_signal_key
from config import Config
from schemas import Segment

_TOPIC_FUZZY_THRESHOLD = 75.0
_TOPIC_EARLY_CLOSE_RATIO = 0.6
_TOPIC_MAX_CHAPTER_RATIO = 1.15
_MICRO_CHAPTER_RATIO = 0.35
_MICRO_MERGE_MAX_RATIO = 1.5
_FLOAT_EPS = 1e-9


@dataclass
class ChapterPlan:
    chapter_id: int
    chunk_ids: list[int]
    start_sec: float
    end_sec: float
    segment_indices: list[int]
    raw_text: str
    slide_refs: list[int]
    chunk_topics: list[str]
    subtopics: list[str]
    related_terms: list[str]
    same_topic_as_previous: bool
    topic_total_duration_sec: float


@dataclass
class ChapterCut:
    chapter_id: int
    audio_start_sec: float
    audio_end_sec: float
    ideal_cut_sec: float | None
    used_fallback_overlap: bool


def _dedupe_texts(items: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in items:
        if not isinstance(raw, str):
            continue
        cleaned = unicodedata.normalize("NFC", raw).strip()
        key = normalize_signal_key(cleaned)
        if key and key not in seen:
            seen.add(key)
            result.append(cleaned)
    return result


def _empty_analysis(chunk_id: int) -> ChunkAnalysis:
    return ChunkAnalysis(
        chunk_id=chunk_id,
        chunk_topic="",
        subtopics=[],
        slide_refs=[],
        resolved_terms=[],
        related_terms=[],
        continues_previous=None,
    )


def _chunks_share_topic(prev: ChunkAnalysis, curr: ChunkAnalysis) -> bool:
    if isinstance(curr.continues_previous, bool):
        return curr.continues_previous

    prev_topic = normalize_signal_key(prev.chunk_topic)
    curr_topic = normalize_signal_key(curr.chunk_topic)
    if prev_topic and curr_topic:
        if (
            prev_topic == curr_topic
            or float(fuzz.ratio(prev_topic, curr_topic)) >= _TOPIC_FUZZY_THRESHOLD
        ):
            return True

    prev_subtopics = {k for s in prev.subtopics if (k := normalize_signal_key(s))}
    curr_subtopics = {k for s in curr.subtopics if (k := normalize_signal_key(s))}
    if prev_subtopics & curr_subtopics:
        return True

    if set(prev.slide_refs) & set(curr.slide_refs):
        return True

    return False


def _build_chapter_plan(
    chapter_id: int,
    pairs: list[tuple[TranscriptChunk, ChunkAnalysis]],
    *,
    same_topic_as_previous: bool,
    topic_total_duration_sec: float,
) -> ChapterPlan:
    chunks = [c for c, _ in pairs]
    analyses = [a for _, a in pairs]

    seen_segs: set[int] = set()
    segment_indices: list[int] = []
    for chunk in chunks:
        for idx in chunk.segment_indices:
            if idx not in seen_segs:
                seen_segs.add(idx)
                segment_indices.append(idx)

    raw_text = "\n".join(c.raw_text for c in chunks if isinstance(c.raw_text, str) and c.raw_text)
    slide_refs = sorted({ref for a in analyses for ref in a.slide_refs})
    chunk_topics = _dedupe_texts([a.chunk_topic for a in analyses])
    subtopics = _dedupe_texts([s for a in analyses for s in a.subtopics])
    related_terms = _dedupe_texts([t for a in analyses for t in a.related_terms])

    return ChapterPlan(
        chapter_id=chapter_id,
        chunk_ids=[c.chunk_id for c in chunks],
        start_sec=float(chunks[0].start_sec),
        end_sec=float(chunks[-1].end_sec),
        segment_indices=segment_indices,
        raw_text=raw_text,
        slide_refs=slide_refs,
        chunk_topics=chunk_topics,
        subtopics=subtopics,
        related_terms=related_terms,
        same_topic_as_previous=same_topic_as_previous,
        topic_total_duration_sec=float(topic_total_duration_sec),
    )


def _merge_trailing_micro_chapter(
    specs: list[tuple[list[tuple[TranscriptChunk, ChunkAnalysis]], bool, float]],
    target: float,
) -> None:
    while len(specs) >= 2:
        last_pairs, _, _ = specs[-1]
        prev_pairs, prev_same_topic, prev_topic_dur = specs[-2]
        last_dur = float(last_pairs[-1][0].end_sec) - float(last_pairs[0][0].start_sec)
        merged_dur = float(last_pairs[-1][0].end_sec) - float(prev_pairs[0][0].start_sec)
        if last_dur < _MICRO_CHAPTER_RATIO * target and merged_dur <= _MICRO_MERGE_MAX_RATIO * target:
            specs[-2] = (prev_pairs + last_pairs, prev_same_topic, prev_topic_dur)
            specs.pop()
        else:
            break


def group_chunks_into_chapters(
    chunks: list[TranscriptChunk],
    analyses: list[ChunkAnalysis],
    cfg: Config,
) -> list[ChapterPlan]:
    """Gom các chunk liên tiếp theo mạch chủ đề và độ dài mục tiêu thành danh sách ChapterPlan."""
    if not chunks:
        return []

    analysis_by_id = {a.chunk_id: a for a in analyses}
    aligned = [
        (chunk, analysis_by_id.get(chunk.chunk_id) or _empty_analysis(chunk.chunk_id))
        for chunk in chunks
    ]

    # Bước 1: tách thành các dải chủ đề liên tiếp để tính đúng topic_total_duration_sec của cả mạch.
    topic_runs: list[list[tuple[TranscriptChunk, ChunkAnalysis]]] = [[aligned[0]]]
    for pair in aligned[1:]:
        prev_analysis = topic_runs[-1][-1][1]
        if _chunks_share_topic(prev_analysis, pair[1]):
            topic_runs[-1].append(pair)
        else:
            topic_runs.append([pair])

    target = float(cfg.asr.chapter_target_sec)
    chapter_specs: list[tuple[list[tuple[TranscriptChunk, ChunkAnalysis]], bool, float]] = []

    # Bước 2: chia các dải chủ đề dài theo ngưỡng mục tiêu, đóng sớm ở ranh giới dải chủ đề.
    for run in topic_runs:
        run_total_sec = max(0.0, float(run[-1][0].end_sec) - float(run[0][0].start_sec))
        run_specs: list[tuple[list[tuple[TranscriptChunk, ChunkAnalysis]], bool, float]] = []
        buf: list[tuple[TranscriptChunk, ChunkAnalysis]] = []

        for pair in run:
            if buf:
                cur_dur = float(buf[-1][0].end_sec) - float(buf[0][0].start_sec)
                next_dur = float(pair[0].end_sec) - float(buf[0][0].start_sec)
                if (
                    cur_dur >= _TOPIC_EARLY_CLOSE_RATIO * target
                    and next_dur > _TOPIC_MAX_CHAPTER_RATIO * target
                ):
                    run_specs.append((buf, len(run_specs) > 0, run_total_sec))
                    buf = []
            buf.append(pair)

        if buf:
            run_specs.append((buf, len(run_specs) > 0, run_total_sec))

        _merge_trailing_micro_chapter(run_specs, target)
        chapter_specs.extend(run_specs)

    # Bước 3: gộp micro-chapter ở cuối bài nếu vẫn giữ độ dài trong ngưỡng cho phép.
    _merge_trailing_micro_chapter(chapter_specs, target)

    return [
        _build_chapter_plan(
            chapter_id,
            pairs,
            same_topic_as_previous=same_topic,
            topic_total_duration_sec=topic_dur,
        )
        for chapter_id, (pairs, same_topic, topic_dur) in enumerate(chapter_specs)
    ]


def plan_chapter_audio_cuts(
    chapters: list[ChapterPlan],
    raw_segments: list[Segment],
    total_audio_sec: float,
    cfg: Config,
) -> list[ChapterCut]:
    """Tìm điểm cắt tại khe lặng lớn nhất quanh biên chương; fallback chồng lấn nếu nói liên tục."""
    if not chapters:
        return []

    total_sec = max(0.0, float(total_audio_sec))
    if len(chapters) == 1:
        return [
            ChapterCut(
                chapter_id=chapters[0].chapter_id,
                audio_start_sec=0.0,
                audio_end_sec=total_sec,
                ideal_cut_sec=None,
                used_fallback_overlap=False,
            )
        ]

    ordered_segs = sorted(raw_segments, key=lambda seg: (seg.start, seg.end))
    window = float(cfg.asr.chapter_cut_search_window_sec)
    min_silence = float(cfg.asr.chapter_min_silence_sec)
    pad = float(cfg.asr.chapter_pad_sec)
    half_overlap = float(cfg.asr.chapter_fallback_overlap_sec) / 2.0

    starts = [0.0] * len(chapters)
    ends = [total_sec] * len(chapters)
    ideal_cuts: list[float | None] = [None] * len(chapters)
    fallbacks = [False] * len(chapters)

    for idx in range(len(chapters) - 1):
        t_ideal = float(chapters[idx].end_sec)
        win_lo = t_ideal - window - _FLOAT_EPS
        win_hi = t_ideal + window + _FLOAT_EPS

        best_candidate: tuple[float, float] | None = None
        for seg_idx in range(len(ordered_segs) - 1):
            left_end = float(ordered_segs[seg_idx].end)
            right_start = float(ordered_segs[seg_idx + 1].start)
            gap = right_start - left_end
            if gap + _FLOAT_EPS < min_silence:
                continue
            mid = (left_end + right_start) / 2.0
            if not (win_lo <= mid <= win_hi):
                continue
            if best_candidate is None:
                best_candidate = (gap, mid)
            else:
                best_gap, best_mid = best_candidate
                if (-round(gap, 6), abs(mid - t_ideal)) < (
                    -round(best_gap, 6),
                    abs(best_mid - t_ideal),
                ):
                    best_candidate = (gap, mid)

        if best_candidate is not None:
            _, mid = best_candidate
            cut_end = mid + pad
            cut_start = mid - pad
            used_fallback = False
        else:
            cut_end = t_ideal + half_overlap
            cut_start = t_ideal - half_overlap
            used_fallback = True

        ends[idx] = min(total_sec, max(0.0, cut_end))
        starts[idx + 1] = min(total_sec, max(0.0, cut_start))
        ideal_cuts[idx + 1] = t_ideal
        fallbacks[idx + 1] = used_fallback

    return [
        ChapterCut(
            chapter_id=ch.chapter_id,
            audio_start_sec=starts[i],
            audio_end_sec=ends[i],
            ideal_cut_sec=ideal_cuts[i],
            used_fallback_overlap=fallbacks[i],
        )
        for i, ch in enumerate(chapters)
    ]
