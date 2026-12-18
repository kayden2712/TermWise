"""Stage 2: gom chương theo chủ đề, cắt khoảng lặng mềm và định tuyến thuật ngữ thuần Python."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
import time
import unicodedata
import wave
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import numpy as np
from rapidfuzz import fuzz

import asr as _asr
from asr import ASRBackend
from chunk_glossary import ChunkAnalysis, TranscriptChunk, normalize_signal_key
from config import Config
from dynamic_glossary import DynamicGlossaryBundle, _ACRONYM_OR_ALNUM_RE, _is_keep_english
from errors import PipelineCancelled
from glossary import (
    _VIETNAMESE_DIACRITICS_RE,
    _normalize_match_text,
    _prioritize_terms,
    _source_priority,
    build_asr_bias_inputs,
    build_asr_prompt,
)
from schemas import LectureMetadata, Segment, Term

_LOGGER = logging.getLogger(__name__)
_TOPIC_FUZZY_THRESHOLD = 75.0
_TOPIC_EARLY_CLOSE_RATIO = 0.6
_TOPIC_MAX_CHAPTER_RATIO = 1.15
_MICRO_CHAPTER_RATIO = 0.35
_MICRO_MERGE_MAX_RATIO = 1.5
_FLOAT_EPS = 1e-9

_GLOBAL_CORE_MAX_TERMS = 5
_CHAPTER_EVIDENCED_MAX_TERMS = 15
_LEXICAL_FUZZY_THRESHOLD = 72.0
_LEXICAL_MIN_FUZZY_CHARS = 4
_LEXICAL_MAX_NGRAM_WORDS = 4
_GLOBAL_CORE_SOURCES = frozenset({"user", "metadata", "user_correction"})
_NON_EVIDENCED_SOURCES = frozenset({"llm_domain", "related_terms"})
_CONFIRMED_SOURCES = frozenset(
    {"user", "metadata", "doc", "asr_raw", "user_correction", "builtin", "asr_raw_high"}
)
_WORD_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)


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


@dataclass
class ChapterBiasPlan:
    chapter_id: int
    evidenced_terms: list[Term]
    prompt_only_terms: list[Term]
    initial_prompt: str | None
    hotwords: str | None
    tail_applied: bool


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


def _spec_duration(pairs: list[tuple[TranscriptChunk, ChunkAnalysis]]) -> float:
    return float(pairs[-1][0].end_sec) - float(pairs[0][0].start_sec)


def _merge_micro_chapters(
    specs: list[tuple[list[tuple[TranscriptChunk, ChunkAnalysis]], bool, float]],
    target: float,
) -> None:
    if target <= 0.0:
        return
    idx = 0
    while idx < len(specs) and len(specs) >= 2:
        pairs, same_topic, topic_dur = specs[idx]
        if _spec_duration(pairs) >= _MICRO_CHAPTER_RATIO * target:
            idx += 1
            continue

        merged = False
        if idx > 0:
            prev_pairs, prev_same_topic, prev_topic_dur = specs[idx - 1]
            merged_dur = float(pairs[-1][0].end_sec) - float(prev_pairs[0][0].start_sec)
            if merged_dur <= _MICRO_MERGE_MAX_RATIO * target:
                specs[idx - 1] = (
                    prev_pairs + pairs,
                    prev_same_topic,
                    max(prev_topic_dur, topic_dur, merged_dur),
                )
                specs.pop(idx)
                idx = max(0, idx - 1)
                merged = True

        if not merged and idx + 1 < len(specs):
            next_pairs, next_same_topic, next_topic_dur = specs[idx + 1]
            merged_dur = float(next_pairs[-1][0].end_sec) - float(pairs[0][0].start_sec)
            if merged_dur <= _MICRO_MERGE_MAX_RATIO * target:
                specs[idx + 1] = (
                    pairs + next_pairs,
                    same_topic or next_same_topic,
                    max(topic_dur, next_topic_dur, merged_dur),
                )
                specs.pop(idx)
                merged = True

        if not merged:
            idx += 1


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

        _merge_micro_chapters(run_specs, target)
        chapter_specs.extend(run_specs)

    # Bước 3: gộp micro-chapter (cả ở giữa và cuối bài) vào chương liền kề trong ngưỡng cho phép.
    _merge_micro_chapters(chapter_specs, target)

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
    pad = max(0.0, float(cfg.asr.chapter_pad_sec))
    half_overlap = max(0.0, float(cfg.asr.chapter_fallback_overlap_sec) / 2.0)

    # Dùng max_end lũy tiến để các segment Pass 1 chồng lấn không tạo khe lặng giả.
    silence_gaps: list[tuple[float, float]] = []
    if len(ordered_segs) >= 2:
        max_end = float(ordered_segs[0].end)
        for seg_idx in range(len(ordered_segs) - 1):
            max_end = max(max_end, float(ordered_segs[seg_idx].end))
            right_start = float(ordered_segs[seg_idx + 1].start)
            gap = right_start - max_end
            if gap + _FLOAT_EPS >= min_silence:
                silence_gaps.append((gap, (max_end + right_start) / 2.0))

    starts = [0.0] * len(chapters)
    ends = [total_sec] * len(chapters)
    ideal_cuts: list[float | None] = [None] * len(chapters)
    fallbacks = [False] * len(chapters)
    prev_cut_mid = 0.0

    for idx in range(len(chapters) - 1):
        t_ideal = float(chapters[idx].end_sec)
        next_end = max(prev_cut_mid, float(chapters[idx + 1].end_sec))
        win_lo = max(t_ideal - window - _FLOAT_EPS, prev_cut_mid)
        win_hi = min(t_ideal + window + _FLOAT_EPS, next_end)

        best_candidate: tuple[float, float] | None = None
        if win_lo <= win_hi:
            for gap, mid in silence_gaps:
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
            _, cut_mid = best_candidate
            cut_end = cut_mid + pad
            cut_start = cut_mid - pad
            used_fallback = False
        else:
            cut_mid = min(max(t_ideal, prev_cut_mid), next_end)
            cut_end = cut_mid + half_overlap
            cut_start = cut_mid - half_overlap
            used_fallback = True

        prev_cut_mid = cut_mid
        ends[idx] = min(total_sec, max(0.0, cut_end))
        starts[idx + 1] = min(total_sec, max(0.0, cut_start))
        ideal_cuts[idx + 1] = t_ideal
        fallbacks[idx + 1] = used_fallback

    for idx in range(len(chapters)):
        if starts[idx] > ends[idx]:
            starts[idx] = ends[idx]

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


def should_use_chapter_bias(
    cfg: Config,
    *,
    duration_s: float,
    certain_terms: list[Term],
    chunk_count: int,
) -> tuple[bool, str]:
    """Kiểm tra điều kiện kích hoạt Stage 2 theo thứ tự cấu hình và ngưỡng bài giảng."""
    if not cfg.asr.enable_chapter_bias:
        return False, "chapter_bias_disabled"
    if not cfg.glossary.use_two_pass:
        return False, "two_pass_disabled"
    if not cfg.glossary.use_asr:
        return False, "use_asr_disabled"
    if not cfg.glossary.enable_chunk_analysis:
        return False, "chunk_analysis_disabled"
    if chunk_count < 2:
        return False, "insufficient_chunks"

    evidenced_count = sum(
        1
        for item in certain_terms
        if (item.source or "").strip().lower() not in _NON_EVIDENCED_SOURCES
    )
    if (
        duration_s > float(cfg.asr.chapter_trigger_min_duration_sec)
        or evidenced_count > cfg.asr.chapter_trigger_min_terms
    ):
        return True, "triggered"
    return False, "below_threshold"


def _is_acronym_or_alnum_code(text: str) -> bool:
    return any(
        len(m.group(0)) >= 2 and any(ch.isalpha() for ch in m.group(0))
        for m in _ACRONYM_OR_ALNUM_RE.finditer(text)
    )


def _build_chapter_haystack(
    chapter: ChapterPlan,
) -> tuple[str, str, dict[int, dict[str, bool]]]:
    raw_parts = [chapter.raw_text, *chapter.chunk_topics, *chapter.subtopics]
    raw_joined = " ".join(
        unicodedata.normalize("NFC", part).strip()
        for part in raw_parts
        if isinstance(part, str) and part.strip()
    )
    norm_joined = _normalize_match_text(raw_joined)
    tokens = [
        (_normalize_match_text(tok), bool(_VIETNAMESE_DIACRITICS_RE.search(tok)))
        for tok in _WORD_TOKEN_RE.findall(raw_joined)
    ]
    tokens = [(norm, has_viet) for norm, has_viet in tokens if norm]

    ngrams_by_wc: dict[int, dict[str, bool]] = {}
    for wc in range(1, _LEXICAL_MAX_NGRAM_WORDS + 1):
        if len(tokens) < wc:
            break
        bucket = ngrams_by_wc.setdefault(wc, {})
        for idx in range(len(tokens) - wc + 1):
            window = tokens[idx : idx + wc]
            gram = " ".join(tok_norm for tok_norm, _ in window)
            no_viet = not any(has_viet for _, has_viet in window)
            bucket[gram] = bucket.get(gram, False) or no_viet

    return raw_joined.lower(), norm_joined, ngrams_by_wc


def _match_term_to_chapter(
    term: Term,
    raw_lower: str,
    norm_joined: str,
    ngrams_by_wc: dict[int, dict[str, bool]],
) -> float:
    if not raw_lower:
        return 0.0

    best_score = 0.0
    for pattern in (term.term, *term.variants):
        if not isinstance(pattern, str):
            continue
        cleaned = unicodedata.normalize("NFC", pattern).strip()
        pat_norm = _normalize_match_text(cleaned)
        if not pat_norm:
            continue

        is_ascii_pat = not bool(_VIETNAMESE_DIACRITICS_RE.search(cleaned))
        guard_viet = is_ascii_pat and term.keep_english
        target_text = raw_lower if guard_viet else norm_joined
        if pat_norm in target_text and re.search(rf"(?<!\w){re.escape(pat_norm)}(?!\w)", target_text):
            return 100.0

        pat_words = _WORD_TOKEN_RE.findall(pat_norm)
        pat_gram = " ".join(pat_words)
        if not pat_gram:
            continue

        wc = len(pat_words)
        exact_bucket = ngrams_by_wc.get(wc, {})
        if pat_gram in exact_bucket and (not guard_viet or exact_bucket[pat_gram]):
            return 100.0

        if len(pat_gram) < _LEXICAL_MIN_FUZZY_CHARS:
            continue

        for target_wc in {max(1, wc - 1), wc, wc + 1}:
            for ngram, no_viet in ngrams_by_wc.get(target_wc, {}).items():
                if guard_viet and not no_viet:
                    continue
                if len(ngram) < _LEXICAL_MIN_FUZZY_CHARS:
                    continue
                if 200 * min(len(ngram), len(pat_gram)) < int(_LEXICAL_FUZZY_THRESHOLD) * (
                    len(ngram) + len(pat_gram)
                ):
                    continue
                score = float(fuzz.ratio(pat_gram, ngram))
                if score >= _LEXICAL_FUZZY_THRESHOLD and score > best_score:
                    best_score = score

    return best_score


def _trim_tail_word_boundary(text: str | None, max_chars: int) -> str:
    if not isinstance(text, str) or max_chars <= 0:
        return ""
    cleaned = " ".join(unicodedata.normalize("NFC", text).split())
    if not cleaned:
        return ""
    if len(cleaned) <= max_chars:
        return cleaned
    candidate = cleaned[-max_chars:]
    # Tránh cắt ngang chữ đầu tiên của đoạn nối nếu vị trí cắt rơi vào giữa một từ.
    if not cleaned[-max_chars - 1].isspace() and not candidate[0].isspace():
        space_idx = candidate.find(" ")
        if space_idx == -1:
            return ""
        candidate = candidate[space_idx:]
    return candidate.strip()


def route_chapter_terms(
    chapter: ChapterPlan,
    *,
    all_terms: list[Term],
    certain_terms: list[Term],
    slide_terms_map: dict[int, list[str]],
    metadata: LectureMetadata,
    topic_label: str | None,
    cfg: Config,
    prev_pass2_text: str | None = None,
) -> ChapterBiasPlan:
    """Định tuyến thuật ngữ trọng tâm theo chương và ghép nối đuôi cùng chủ đề có điều kiện."""
    evidenced_pool_input = [
        item
        for item in certain_terms
        if (item.source or "").strip().lower() not in _NON_EVIDENCED_SOURCES
    ]
    certain_by_key: dict[str, Term] = {}
    confirmed_keys: set[str] = set()
    for item in evidenced_pool_input:
        key = normalize_signal_key(item.term)
        if not key:
            continue
        existing = certain_by_key.get(key)
        if existing is None or _source_priority(item.source) < _source_priority(existing.source):
            certain_by_key[key] = item
        if (item.source or "").strip().lower() in _CONFIRMED_SOURCES:
            confirmed_keys.add(key)
            for var in item.variants:
                vkey = normalize_signal_key(var)
                if vkey:
                    confirmed_keys.add(vkey)

    seen_keys: set[str] = set()
    global_core: list[Term] = []

    for raw_meta in (metadata.speaker, metadata.company):
        if not isinstance(raw_meta, str):
            continue
        cleaned = unicodedata.normalize("NFC", raw_meta).strip()
        key = normalize_signal_key(cleaned)
        if not key or key in seen_keys:
            continue
        term_obj = certain_by_key.get(key) or Term(
            term=cleaned,
            variants=[],
            keep_english=_is_keep_english(cleaned),
            source="metadata",
        )
        seen_keys.add(key)
        global_core.append(term_obj)
        if len(global_core) >= _GLOBAL_CORE_MAX_TERMS:
            break

    if len(global_core) < _GLOBAL_CORE_MAX_TERMS:
        core_candidates = sorted(
            [
                item
                for item in evidenced_pool_input
                if (item.source or "").strip().lower() in _GLOBAL_CORE_SOURCES
            ],
            key=lambda item: (
                _source_priority(item.source),
                not _is_acronym_or_alnum_code(item.term),
            ),
        )
        for item in core_candidates:
            key = normalize_signal_key(item.term)
            if not key or key in seen_keys:
                continue
            seen_keys.add(key)
            global_core.append(item)
            if len(global_core) >= _GLOBAL_CORE_MAX_TERMS:
                break

    # Kênh chính: tra trực tiếp slide_refs -> slide_terms_map
    chapter_evidenced: list[Term] = []
    slide_freq: Counter[str] = Counter()
    slide_display: dict[str, str] = {}
    slide_first_pos: dict[str, int] = {}
    pos = 0
    for ref in dict.fromkeys(chapter.slide_refs):
        per_slide_seen: set[str] = set()
        for raw_term in slide_terms_map.get(ref, ()):
            if not isinstance(raw_term, str):
                continue
            cleaned = unicodedata.normalize("NFC", raw_term).strip()
            key = normalize_signal_key(cleaned)
            if (
                not key
                or len(cleaned) < 2
                or cleaned.isdigit()
                or not any(ch.isalnum() for ch in cleaned)
                or key in seen_keys
                or key in per_slide_seen
            ):
                continue
            per_slide_seen.add(key)
            slide_freq[key] += 1
            if key not in slide_display:
                slide_display[key] = cleaned
                slide_first_pos[key] = pos
                pos += 1

    ranked_slide_keys = sorted(
        slide_freq.keys(),
        key=lambda k: (
            -(1 if k in confirmed_keys else 0),
            -(1 if _is_acronym_or_alnum_code(slide_display[k]) else 0),
            -slide_freq[k],
            slide_first_pos[k],
        ),
    )
    for key in ranked_slide_keys:
        if len(chapter_evidenced) >= _CHAPTER_EVIDENCED_MAX_TERMS:
            break
        term_obj = certain_by_key.get(key) or Term(
            term=slide_display[key],
            variants=[],
            keep_english=_is_keep_english(slide_display[key]),
            source="metadata",
        )
        seen_keys.add(key)
        chapter_evidenced.append(term_obj)

    haystack: tuple[str, str, dict[int, dict[str, bool]]] | None = None

    def _get_haystack() -> tuple[str, str, dict[int, dict[str, bool]]]:
        nonlocal haystack
        if haystack is None:
            haystack = _build_chapter_haystack(chapter)
        return haystack

    # Kênh thứ cấp: khớp từ vựng + chủ đề chunk trên phần certain_terms còn lại (ưu tiên giữ asr_raw_high khớp chunk)
    if len(chapter_evidenced) < _CHAPTER_EVIDENCED_MAX_TERMS:
        raw_lower, norm_joined, ngrams_by_wc = _get_haystack()
        lex_matches: list[tuple[float, int, int, int, Term]] = []
        for idx, item in enumerate(evidenced_pool_input):
            key = normalize_signal_key(item.term)
            if not key or key in seen_keys:
                continue
            score = _match_term_to_chapter(item, raw_lower, norm_joined, ngrams_by_wc)
            if score >= _LEXICAL_FUZZY_THRESHOLD:
                prio = _source_priority(item.source)
                tier = 0 if prio <= 2 else (1 if (item.source or "").strip().lower() == "asr_raw_high" else 2)
                lex_matches.append((-score, tier, prio, idx, item))

        lex_matches.sort(key=lambda entry: entry[:4])
        for _, _, _, _, item in lex_matches:
            if len(chapter_evidenced) >= _CHAPTER_EVIDENCED_MAX_TERMS:
                break
            key = normalize_signal_key(item.term)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            chapter_evidenced.append(item)

    evidenced_terms = global_core + chapter_evidenced

    # Ngữ cảnh mềm chỉ vào initial_prompt: llm_domain khớp chương (hạng 5) + related_terms (hạng 6)
    raw_lower, norm_joined, ngrams_by_wc = _get_haystack()
    llm_matches: list[tuple[float, int, Term]] = []
    for idx, item in enumerate(all_terms):
        if (item.source or "").strip().lower() != "llm_domain":
            continue
        key = normalize_signal_key(item.term)
        if not key or key in seen_keys:
            continue
        score = _match_term_to_chapter(item, raw_lower, norm_joined, ngrams_by_wc)
        if score >= _LEXICAL_FUZZY_THRESHOLD:
            llm_matches.append((-score, idx, item))

    llm_matches.sort(key=lambda entry: entry[:2])
    matched_llm_domain: list[Term] = []
    for _, _, item in llm_matches:
        key = normalize_signal_key(item.term)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        matched_llm_domain.append(item)

    related_prompt_terms: list[Term] = []
    for raw_rel in chapter.related_terms:
        if not isinstance(raw_rel, str):
            continue
        cleaned = unicodedata.normalize("NFC", raw_rel).strip()
        key = normalize_signal_key(cleaned)
        if not key or key in seen_keys:
            continue
        seen_keys.add(key)
        related_prompt_terms.append(
            Term(
                term=cleaned,
                variants=[],
                keep_english=_is_keep_english(cleaned),
                source="related_terms",
            )
        )

    prompt_only_terms = matched_llm_domain + related_prompt_terms
    combined_terms = evidenced_terms + prompt_only_terms

    if not cfg.glossary.use_asr:
        return ChapterBiasPlan(
            chapter_id=chapter.chapter_id,
            evidenced_terms=evidenced_terms,
            prompt_only_terms=prompt_only_terms,
            initial_prompt=None,
            hotwords=None,
            tail_applied=False,
        )

    want_tail = (
        cfg.asr.bias in {"initial_prompt", "both"}
        and chapter.same_topic_as_previous
        and float(chapter.topic_total_duration_sec) > float(cfg.asr.chapter_tail_min_topic_sec)
        and cfg.asr.chapter_same_topic_tail_chars > 0
        and isinstance(prev_pass2_text, str)
        and bool(prev_pass2_text.strip())
    )

    tail = ""
    core_prefix = ""
    if want_tail:
        if global_core or (isinstance(topic_label, str) and topic_label.strip()):
            core_prefix = build_asr_prompt(
                _prioritize_terms(global_core),
                max_chars=cfg.asr.prompt_max_chars,
                topic_label=topic_label,
            )
        sep_reserve = 2 if (core_prefix or combined_terms) else 0
        remaining_after_core = cfg.asr.prompt_max_chars - len(core_prefix) - sep_reserve
        if remaining_after_core > 0:
            tail = _trim_tail_word_boundary(
                prev_pass2_text,
                min(cfg.asr.chapter_same_topic_tail_chars, remaining_after_core),
            )

    if tail:
        terms_budget = cfg.asr.prompt_max_chars - len(tail) - (2 if (core_prefix or combined_terms) else 0)
        if combined_terms and terms_budget > 0:
            prompt_cfg = replace(cfg, asr=replace(cfg.asr, prompt_max_chars=terms_budget))
            prompt_body, hotwords = build_asr_bias_inputs(
                combined_terms,
                prompt_cfg,
                topic_label=topic_label,
                evidenced_hotwords_only=True,
            )
        else:
            prompt_body = core_prefix or None
            _, hotwords = build_asr_bias_inputs(
                combined_terms,
                cfg,
                topic_label=topic_label,
                evidenced_hotwords_only=True,
            )

        if prompt_body:
            clean_body = prompt_body.rstrip()
            sep = " " if clean_body.endswith((".", "!", "?")) else ". "
            initial_prompt = f"{clean_body}{sep}{tail}"
        else:
            initial_prompt = tail
        tail_applied = True
    else:
        initial_prompt, hotwords = build_asr_bias_inputs(
            combined_terms,
            cfg,
            topic_label=topic_label,
            evidenced_hotwords_only=True,
        )
        tail_applied = False

    return ChapterBiasPlan(
        chapter_id=chapter.chapter_id,
        evidenced_terms=evidenced_terms,
        prompt_only_terms=prompt_only_terms,
        initial_prompt=initial_prompt,
        hotwords=hotwords,
        tail_applied=tail_applied,
    )


def load_wav_mono_16k_float32(wav_path: Path) -> np.ndarray:
    """Nạp âm thanh 16 kHz mono float32 vào RAM (ưu tiên stdlib wave cho PCM16, fallback PyAV)."""
    path = Path(wav_path)
    try:
        with wave.open(str(path), "rb") as wf:
            if (
                wf.getnchannels() == 1
                and wf.getsampwidth() == 2
                and wf.getframerate() == 16000
                and wf.getcomptype() == "NONE"
            ):
                frames = wf.readframes(wf.getnframes())
                if not frames:
                    return np.zeros(0, dtype=np.float32)
                if len(frames) % 2 == 0:
                    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    except (wave.Error, EOFError, OSError):
        pass
    return _asr._decode_audio_compat(path, sampling_rate=16000)


def stitch_chapter_segments(
    chapter_outputs: list[tuple[ChapterCut, list[Segment]]],
) -> list[Segment]:
    """Cộng mốc thời gian theo chương, khử lặp vùng biên/chồng lấn và chuẩn hóa thứ tự đoạn."""
    if not chapter_outputs:
        return []
    ordered = sorted(chapter_outputs, key=lambda item: (item[0].audio_start_sec, item[0].chapter_id))
    return _asr.merge_chunks([(cut.audio_start_sec, segs) for cut, segs in ordered])


def _build_chapter_cache_key(
    wav_sha256: str,
    cut: ChapterCut,
    cfg: Config,
    pipeline: str,
    initial_prompt: str | None,
    hotwords: str | None,
    *,
    fw_version: str,
) -> str:
    payload = {
        "audio_sha256": wav_sha256,
        "start_ms": int(round(cut.audio_start_sec * 1000)),
        "end_ms": int(round(cut.audio_end_sec * 1000)),
        "backend": cfg.asr.backend,
        "model": cfg.asr.model,
        "pipeline": pipeline,
        "batch_size": cfg.asr.batch_size if pipeline == "batched" else None,
        "compute_type": cfg.asr.compute_type,
        "beam_size": cfg.asr.beam_size,
        "word_timestamps": True,
        "initial_prompt": unicodedata.normalize("NFC", initial_prompt) if initial_prompt else "",
        "hotwords": unicodedata.normalize("NFC", hotwords) if hotwords else "",
        "faster_whisper_version": fw_version,
        "seed": cfg.seed,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _write_chapter_cache(
    cache_file: Path,
    *,
    cfg: Config,
    pipeline: str,
    fw_version: str,
    segments: list[Segment],
) -> None:
    payload = {
        "backend": cfg.asr.backend,
        "model": cfg.asr.model,
        "pipeline": pipeline,
        "batch_size": cfg.asr.batch_size if pipeline == "batched" else None,
        "compute_type": cfg.asr.compute_type,
        "beam_size": cfg.asr.beam_size,
        "word_timestamps": True,
        "faster_whisper_version": fw_version,
        "segments": _asr._serialize_segments(segments),
    }
    tmp_path: Path | None = None
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        fd, raw_tmp = tempfile.mkstemp(
            dir=cache_file.parent,
            prefix=f".{cache_file.stem}.",
            suffix=".tmp",
        )
        tmp_path = Path(raw_tmp)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2))
        os.replace(tmp_path, cache_file)
        tmp_path = None
    except OSError as exc:
        _LOGGER.warning("Unable to write chapter ASR cache (%s)", type(exc).__name__)
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def run_chapter_pass2(
    wav_path: Path,
    *,
    duration_s: float,
    pass1_segments: list[Segment],
    bundle: DynamicGlossaryBundle,
    all_terms: list[Term],
    certain_terms: list[Term],
    metadata: LectureMetadata,
    cfg: Config,
    backend: ASRBackend,
    cache_dir: Path | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> tuple[list[Segment], dict[str, Any], float]:
    """Chạy ASR Pass 2 trên lát cắt numpy trong RAM theo từng chương và ghép kết quả."""
    if cancel_check is not None and cancel_check():
        raise PipelineCancelled("Tác vụ đã bị hủy theo yêu cầu.")

    cut_dedup_elapsed_s = 0.0
    t_cut0 = time.perf_counter()
    audio = load_wav_mono_16k_float32(wav_path)
    actual_audio_sec = len(audio) / 16000.0 if len(audio) > 0 else max(0.0, float(duration_s))
    chapters = group_chunks_into_chapters(bundle.chunks, bundle.chunk_analyses, cfg)
    cuts = plan_chapter_audio_cuts(chapters, pass1_segments, actual_audio_sec, cfg)
    cut_dedup_elapsed_s += time.perf_counter() - t_cut0

    active_pipeline = cfg.asr.main_pipeline
    use_cache = cfg.mode == "experiment"
    wav_sha256 = _asr._hash_file_sha256(Path(wav_path)) if use_cache else ""
    cache_root = Path(cache_dir) if cache_dir is not None else _asr.DEFAULT_RESULTS_CACHE_DIR
    fw_version = _asr._get_faster_whisper_version() if use_cache else ""

    slide_terms_map = (
        bundle.slide_terms_map
        if bundle.slide_terms_map
        else {s.index: list(s.ranked_terms) for s in metadata.slides}
    )
    topic_label = bundle.topic.domain_label if bundle.topic and bundle.topic.domain_label else None

    chapter_outputs: list[tuple[ChapterCut, list[Segment]]] = []
    prev_pass2_text: str | None = None
    tail_context_used_count = 0

    for chapter, cut in zip(chapters, cuts):
        if cancel_check is not None and cancel_check():
            raise PipelineCancelled("Tác vụ đã bị hủy theo yêu cầu.")

        bias_plan = route_chapter_terms(
            chapter,
            all_terms=all_terms,
            certain_terms=certain_terms,
            slide_terms_map=slide_terms_map,
            metadata=metadata,
            topic_label=topic_label,
            cfg=cfg,
            prev_pass2_text=prev_pass2_text,
        )
        if bias_plan.tail_applied:
            tail_context_used_count += 1

        chapter_segs: list[Segment] | None = None
        cache_file: Path | None = None
        if use_cache:
            cache_key = _build_chapter_cache_key(
                wav_sha256,
                cut,
                cfg,
                active_pipeline,
                bias_plan.initial_prompt,
                bias_plan.hotwords,
                fw_version=fw_version,
            )
            cache_file = cache_root / f"chapter_asr_{cache_key[:24]}.json"
            if cache_file.exists():
                try:
                    cached_json = json.loads(cache_file.read_text(encoding="utf-8"))
                    chapter_segs = _asr._deserialize_segments(cached_json.get("segments"))
                except (OSError, json.JSONDecodeError, AttributeError):
                    chapter_segs = None

        if chapter_segs is None:
            t_slice0 = time.perf_counter()
            start_idx = max(0, min(len(audio), int(round(cut.audio_start_sec * 16000))))
            end_idx = max(start_idx, min(len(audio), int(round(cut.audio_end_sec * 16000))))
            audio_slice = audio[start_idx:end_idx]
            cut_dedup_elapsed_s += time.perf_counter() - t_slice0

            if len(audio_slice) == 0:
                chapter_segs = []
            else:
                chapter_segs = _asr._invoke_backend_transcribe(
                    backend,
                    audio_slice,
                    bias_plan.initial_prompt,
                    bias_plan.hotwords,
                    active_pipeline,
                    word_timestamps=True,
                )

            if use_cache and cache_file is not None:
                _write_chapter_cache(
                    cache_file,
                    cfg=cfg,
                    pipeline=active_pipeline,
                    fw_version=fw_version,
                    segments=chapter_segs,
                )

        chapter_outputs.append((cut, chapter_segs))
        joined = " ".join(s.text.strip() for s in chapter_segs if s.text and s.text.strip())
        prev_pass2_text = joined or None

    t_stitch0 = time.perf_counter()
    merged_segments = stitch_chapter_segments(chapter_outputs)
    cut_dedup_elapsed_s += time.perf_counter() - t_stitch0

    internal_cuts = [c for c in cuts if c.ideal_cut_sec is not None]
    fallback_overlap_cuts = sum(1 for c in internal_cuts if c.used_fallback_overlap)
    silence_cuts = len(internal_cuts) - fallback_overlap_cuts
    rtf_cut_dedup = round(cut_dedup_elapsed_s / duration_s, 6) if duration_s > 0.0 else 0.0

    chapter_stats: dict[str, Any] = {
        "enabled": True,
        "triggered": True,
        "skip_reason": None,
        "chapters_count": len(chapters),
        "silence_cuts": silence_cuts,
        "fallback_overlap_cuts": fallback_overlap_cuts,
        "tail_context_used_count": tail_context_used_count,
        "rtf_cut_dedup": rtf_cut_dedup,
    }
    return merged_segments, chapter_stats, cut_dedup_elapsed_s
