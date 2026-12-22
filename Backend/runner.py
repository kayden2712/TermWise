"""Điều phối pipeline chạy thông đầu cuối và CLI (Task 6: FR-20, FR-42, FR-47, NFR-01)."""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.metadata
import json
import logging
import os
import re
import sys
import tempfile
import time
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from asr import (
    ASRBackend,
    _deserialize_segments,
    _hash_file_sha256,
    _serialize_segments,
    get_backend,
    run_asr,
)
from chapter_asr import run_chapter_pass2, should_use_chapter_bias
from config import Config, load_config
from dynamic_glossary import (
    DynamicGlossaryBundle,
    RawSignal,
    apply_certain_rules,
    build_dynamic_glossary,
    detect_suspicious_items,
    extract_context_doc_with_slides,
    extract_metadata_terms,
    fetch_llm_domain_terms,
    load_accumulated_memory,
    sanitize_domain_slug,
    save_session_glossary,
)
from errors import PipelineCancelled, UserError
from export import export_docx, export_txt
from glossary import (
    apply_rules,
    build_asr_bias_inputs,
    can_reuse_raw_pass,
    load_domain_terms,
    load_user_terms,
    merge_terms,
    save_replacements,
)
from llm_client import CachedLLM, LLMClient, ModelCooldowns, OpenAICompatibleLLM
from llm_postprocess import build_verbatim_paragraphs, run_flow1_detailed, run_flow2
from preprocess import prepare_audio, validate_input
from schemas import (
    DetectedTopic,
    LectureMetadata,
    Paragraph,
    Replacement,
    Segment,
    SlideEntry,
    SuspiciousItem,
    Term,
)
from subtitle import build_cues, to_srt, to_vtt
from summarize import Summary, summarize

_LOGGER = logging.getLogger(__name__)
DEFAULT_GLOSSARIES_DIR = Path(__file__).resolve().parent / "glossaries"


@dataclass
class RunResult:
    raw: list[Segment]
    processed: list[Segment]
    paragraphs: list[Paragraph]
    replacements: list[Replacement]
    warnings: list[str]
    files: dict[str, Path]
    rtf: dict[str, float]
    summary: Summary | None = None
    detected_topic: DetectedTopic | None = None
    suspicious: list[SuspiciousItem] = field(default_factory=list)
    glossary_stats: dict[str, int] = field(default_factory=dict)
    chunk_stats: dict[str, Any] = field(default_factory=dict)
    chapter_stats: dict[str, Any] = field(default_factory=dict)


def _pkg_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "not-installed"


def _notify(
    on_progress: Callable[[str, float], None] | None,
    stage: str,
    progress: float,
) -> None:
    if on_progress is not None:
        on_progress(stage, progress)


def _check_cancelled(cancel_check: Callable[[], bool] | None) -> None:
    if cancel_check is not None and cancel_check():
        raise PipelineCancelled("Tác vụ đã bị hủy theo yêu cầu.")


def _clone_term_keep_flag(term: Term, keep_original: bool) -> Term:
    return Term(
        term=unicodedata.normalize("NFC", term.term).strip(),
        variants=[unicodedata.normalize("NFC", v).strip() for v in term.variants if isinstance(v, str) and v.strip()],
        keep_english=term.keep_english if keep_original else False,
        vi_equivalent=term.vi_equivalent,
        source=term.source,
        source_title=term.source_title,
        source_page=term.source_page,
        retrieved_at=term.retrieved_at,
        score=term.score,
    )


def _resolve_safe_topic_slug(raw_topic: str | None) -> str | None:
    if not isinstance(raw_topic, str):
        return None
    cleaned = unicodedata.normalize("NFC", raw_topic).strip()
    if not cleaned or ".." in cleaned or "\\" in cleaned or "\x00" in cleaned:
        return None
    try:
        return sanitize_domain_slug(cleaned.replace("/", " "))
    except UserError:
        return None


def _build_single_pass_glossary(
    metadata: LectureMetadata,
    user_terms: list[Term],
    llm_glossary: LLMClient | None,
    cfg: Config,
    *,
    glossaries_dir: Path,
    domain_cache_dir: Path | None,
) -> tuple[DetectedTopic | None, list[Term], list[Term], dict[str, int], list[str]]:
    """Xây glossary cho chế độ 1 lượt (bỏ qua Pass 1, nhận diện chủ đề và Nguồn 3)."""
    warnings: list[str] = []
    metadata_terms, meta_warnings = extract_metadata_terms(metadata, llm=llm_glossary)
    warnings.extend(meta_warnings)

    topic_label = (
        unicodedata.normalize("NFC", metadata.topic).strip()
        if isinstance(metadata.topic, str) and metadata.topic.strip()
        else ""
    )
    safe_slug = _resolve_safe_topic_slug(topic_label) if topic_label else None

    detected_topic: DetectedTopic | None = None
    memory_terms: list[Term] = []
    llm_domain_terms: list[Term] = []

    if safe_slug:
        detected_topic = DetectedTopic(
            domain_slug=safe_slug,
            domain_label=topic_label,
            topic_summary="",
            subtopics=[],
        )
        memory_terms, mem_warnings = load_accumulated_memory(
            safe_slug, safe_slug, glossaries_dir
        )
        warnings.extend(mem_warnings)
        if llm_glossary is not None:
            llm_domain_terms, domain_warnings = fetch_llm_domain_terms(
                detected_topic,
                llm_glossary,
                cache_dir=domain_cache_dir,
                max_terms=cfg.glossary.llm_domain_max_terms,
            )
            warnings.extend(domain_warnings)

    explicit_user_group = [
        Term(
            term=unicodedata.normalize("NFC", item.term).strip(),
            variants=[
                unicodedata.normalize("NFC", v).strip()
                for v in item.variants
                if isinstance(v, str) and v.strip()
            ],
            keep_english=bool(item.keep_english),
            vi_equivalent=(
                unicodedata.normalize("NFC", item.vi_equivalent).strip()
                if isinstance(item.vi_equivalent, str) and item.vi_equivalent.strip()
                else None
            ),
            source="user",
            source_title=item.source_title,
            source_page=item.source_page,
            retrieved_at=item.retrieved_at,
            score=item.score,
        )
        for item in user_terms
        if isinstance(item.term, str) and item.term.strip()
    ]
    memory_user_group = [item for item in memory_terms if item.source == "user"]
    user_group = explicit_user_group + memory_user_group
    user_corr_group = [item for item in memory_terms if item.source == "user_correction"]
    builtin_group = [
        item for item in memory_terms if item.source not in {"user", "user_correction", "wiki"}
    ]

    high_priority = merge_terms(user_group, metadata_terms, user_corr_group)
    low_priority = merge_terms(builtin_group, llm_domain_terms, [])
    all_terms = merge_terms(high_priority, low_priority, [])
    certain_terms = [item for item in all_terms if item.source != "llm_domain"]
    stats = {
        "user": len(user_group),
        "metadata": len(metadata_terms),
        "memory": len(memory_terms),
        "asr_raw": 0,
        "llm_domain": len(llm_domain_terms),
        "certain": len(certain_terms),
        "unresolved_signals": 0,
        "total": len(all_terms),
    }
    return detected_topic, all_terms, certain_terms, stats, warnings


def _run_postprocess_llm(
    rule_segments: list[Segment],
    all_terms: list[Term],
    cfg: Config,
    *,
    duration_s: float,
    topic_context: str | None,
    read_mode: str,
    effective_use_summary: bool,
    llm_flow1: LLMClient | None,
    llm_flow2: LLMClient | None,
    llm_summary: LLMClient | None,
) -> tuple[list[Segment], list[Paragraph], Summary, set[int], list[str]]:
    """Chạy Luồng 1, Luồng 2 và Tóm tắt với fallback êm khi thiếu LLM hoặc lỗi."""
    empty_summary = Summary(overall="", sections=[], keywords=[], questions=[], warnings=[])
    if llm_flow1 is None:
        return (
            list(rule_segments),
            build_verbatim_paragraphs(rule_segments),
            empty_summary,
            set(),
            [
                "Chưa cấu hình LLM (thiếu LLM_API_KEY); đã bỏ qua hiệu đính LLM và giữ nguyên kết quả sau khớp luật."
            ],
        )

    warnings: list[str] = []
    llm_terms = all_terms if cfg.glossary.use_llm else []
    try:
        processed, f1_warnings, fallback_ids = run_flow1_detailed(
            rule_segments,
            all_terms,
            llm_flow1,
            cfg,
            topic_context=topic_context,
        )
        warnings.extend(f1_warnings)

        if read_mode == "verbatim" or llm_flow2 is None:
            paragraphs = build_verbatim_paragraphs(processed)
            if effective_use_summary and llm_summary is not None:
                summary = summarize(paragraphs, duration_s, llm_terms, llm_summary)
                warnings.extend(summary.warnings)
            else:
                summary = empty_summary
        elif effective_use_summary and llm_summary is not None:
            verbatim_paragraphs = build_verbatim_paragraphs(processed)
            if cfg.llm.max_concurrency > 1 and llm_flow2 is not llm_summary:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    f2_future = pool.submit(
                        run_flow2,
                        processed,
                        llm_terms,
                        llm_flow2,
                        mode="smooth",
                        max_concurrency=cfg.llm.max_concurrency,
                    )
                    sum_future = pool.submit(
                        summarize,
                        verbatim_paragraphs,
                        duration_s,
                        llm_terms,
                        llm_summary,
                    )
                    paragraphs, f2_warnings = f2_future.result()
                    summary = sum_future.result()
            else:
                paragraphs, f2_warnings = run_flow2(
                    processed,
                    llm_terms,
                    llm_flow2,
                    mode="smooth",
                    max_concurrency=cfg.llm.max_concurrency,
                )
                summary = summarize(verbatim_paragraphs, duration_s, llm_terms, llm_summary)
            warnings.extend(f2_warnings)
            warnings.extend(summary.warnings)
        else:
            paragraphs, f2_warnings = run_flow2(
                processed,
                llm_terms,
                llm_flow2,
                mode="smooth",
                max_concurrency=cfg.llm.max_concurrency,
            )
            warnings.extend(f2_warnings)
            summary = empty_summary

        return processed, paragraphs, summary, fallback_ids, warnings
    except Exception as exc:
        # NFR-08: chỉ ghi tên loại ngoại lệ
        _LOGGER.warning("LLM pipeline fallback triggered (%s)", type(exc).__name__)
        fallback_segments = list(rule_segments)
        return (
            fallback_segments,
            build_verbatim_paragraphs(fallback_segments),
            empty_summary,
            {seg.id for seg in fallback_segments},
            ["Không thể chạy hậu xử lý LLM; hệ thống đã giữ nguyên kết quả trước LLM."],
        )


def run_two_pass_pipeline(
    input_path: Path,
    out_dir: Path,
    cfg: Config,
    *,
    metadata: LectureMetadata | None = None,
    user_terms: list[Term] | None = None,
    asr_backend: ASRBackend | None = None,
    llm_flow1: LLMClient | None = None,
    llm_flow2: LLMClient | None = None,
    llm_summary: LLMClient | None = None,
    llm_glossary: LLMClient | None = None,
    on_progress: Callable[[str, float], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    glossaries_dir: Path = DEFAULT_GLOSSARIES_DIR,
    domain_cache_dir: Path | None = None,
    cache_dir: Path | None = None,
    keep_original: bool = True,
    read_mode: str = "smooth",
    use_summary: bool | None = None,
    export_stem: str | None = None,
) -> RunResult:
    """Chạy lõi pipeline 2 lượt ASR + glossary động 4 nguồn dùng chung cho Web và CLI."""
    if read_mode not in {"smooth", "verbatim"}:
        raise UserError(
            message_vi=f"Chế độ đọc '{read_mode}' không hợp lệ.",
            hint_vi="Chỉ hỗ trợ chế độ 'smooth' hoặc 'verbatim'.",
        )

    src = Path(input_path)
    target_dir = Path(out_dir)
    effective_metadata = metadata if metadata is not None else LectureMetadata()
    effective_user_terms = list(user_terms) if user_terms else []
    effective_use_summary = cfg.llm.use_summary if use_summary is None else bool(use_summary)
    warnings: list[str] = []
    rtf: dict[str, float] = {}
    t_total_start = time.perf_counter()

    # 1. Tiền xử lý âm thanh 1 lần duy nhất
    _check_cancelled(cancel_check)
    _notify(on_progress, "tiền xử lý", 0.10)
    t0 = time.perf_counter()
    duration_s = validate_input(src, cfg)

    pass_cfg = copy.deepcopy(cfg)
    pass_cfg.asr.word_timestamps = True
    active_backend = asr_backend if asr_backend is not None else get_backend(pass_cfg)

    detected_topic: DetectedTopic | None = None
    all_terms: list[Term] = []
    certain_terms: list[Term] = []
    unresolved_signals: list[RawSignal] = []
    glossary_stats: dict[str, int] = {}
    bundle: DynamicGlossaryBundle | None = None
    pass1_segments: list[Segment] = []
    chunk_stats: dict[str, Any] = {"enabled": False}

    with tempfile.TemporaryDirectory(prefix="termwise_prep_") as prep_tmp:
        wav_path = prepare_audio(src, Path(prep_tmp), cfg)
        rtf["preprocess"] = _calc_rtf(time.perf_counter() - t0, duration_s)

        if cfg.glossary.use_two_pass:
            # 2. Lượt 1: ASR thô (không bias, word_timestamps=True)
            _check_cancelled(cancel_check)
            _notify(on_progress, "ASR lượt 1 (thô)", 0.25)
            t_asr1 = time.perf_counter()
            pass1_segments = run_asr(
                wav_path,
                pass_cfg,
                initial_prompt=None,
                hotwords=None,
                pipeline=pass_cfg.asr.raw_pipeline,
                backend=active_backend,
                cache_dir=cache_dir,
            )
            rtf["asr_pass1"] = _calc_rtf(time.perf_counter() - t_asr1, duration_s)

            # 3. Nhận diện chủ đề & glossary động 4 nguồn
            _check_cancelled(cancel_check)
            _notify(on_progress, "nhận diện chủ đề & glossary", 0.42)
            t_glossary = time.perf_counter()
            bundle = build_dynamic_glossary(
                pass1_segments,
                effective_metadata,
                effective_user_terms,
                llm_glossary,
                cfg,
                glossaries_dir=glossaries_dir,
                domain_cache_dir=domain_cache_dir,
            )
            detected_topic = bundle.topic
            all_terms = [_clone_term_keep_flag(t, keep_original) for t in bundle.all_terms]
            certain_terms = [_clone_term_keep_flag(t, keep_original) for t in bundle.certain_terms]
            unresolved_signals = list(bundle.unresolved_signals)
            glossary_stats = dict(bundle.stats)
            chunk_stats = (
                dict(bundle.chunk_stats)
                if bundle.chunk_stats
                else {"enabled": bool(cfg.glossary.enable_chunk_analysis)}
            )
            warnings.extend(bundle.warnings)
            rtf["glossary"] = _calc_rtf(time.perf_counter() - t_glossary, duration_s)
        else:
            # Chế độ 1 lượt: bỏ qua Pass 1, nhận diện chủ đề & Nguồn 3
            _check_cancelled(cancel_check)
            _notify(on_progress, "nhận diện chủ đề & glossary", 0.35)
            t_glossary = time.perf_counter()
            (
                detected_topic,
                single_all,
                single_certain,
                glossary_stats,
                single_warnings,
            ) = _build_single_pass_glossary(
                effective_metadata,
                effective_user_terms,
                llm_glossary,
                cfg,
                glossaries_dir=glossaries_dir,
                domain_cache_dir=domain_cache_dir,
            )
            all_terms = [_clone_term_keep_flag(t, keep_original) for t in single_all]
            certain_terms = [_clone_term_keep_flag(t, keep_original) for t in single_certain]
            warnings.extend(single_warnings)
            rtf["glossary"] = _calc_rtf(time.perf_counter() - t_glossary, duration_s)

        # 4. Lượt 2 (hoặc lượt chính duy nhất): ASR có bias từ glossary động (toàn cục hoặc theo chương)
        _check_cancelled(cancel_check)
        _notify(on_progress, "ASR lượt 2", 0.58)
        t_asr2 = time.perf_counter()
        evidenced_hotwords_only = bool(
            cfg.glossary.enable_chunk_analysis or cfg.asr.enable_chapter_bias
        )
        if (
            cfg.asr.enable_chapter_bias
            and not cfg.glossary.enable_chunk_analysis
            and cfg.glossary.use_two_pass
            and cfg.glossary.use_asr
        ):
            warnings.append(
                "Đã tắt phân tích chunk (glossary.enable_chunk_analysis=False) nên bỏ qua "
                "bias ASR theo chương và chuyển về chế độ Pass 2 toàn cục."
            )
            _LOGGER.warning("Chapter bias skipped because glossary.enable_chunk_analysis is disabled.")

        chunk_count = len(bundle.chunks) if bundle is not None else 0
        use_chapter_bias, chapter_skip_reason = should_use_chapter_bias(
            pass_cfg,
            duration_s=duration_s,
            certain_terms=certain_terms,
            chunk_count=chunk_count,
        )
        if use_chapter_bias and bundle is not None:
            raw, chapter_stats, cut_dedup_elapsed_s = run_chapter_pass2(
                wav_path,
                duration_s=duration_s,
                pass1_segments=pass1_segments,
                bundle=bundle,
                all_terms=all_terms,
                certain_terms=certain_terms,
                metadata=effective_metadata,
                cfg=pass_cfg,
                backend=active_backend,
                cache_dir=cache_dir,
                cancel_check=cancel_check,
            )
            rtf["asr_pass2_cut_dedup"] = _calc_rtf(cut_dedup_elapsed_s, duration_s)
            rtf["asr_pass2"] = _calc_rtf(time.perf_counter() - t_asr2, duration_s)
        else:
            topic_label = detected_topic.domain_label if detected_topic else None
            initial_prompt, hotwords = build_asr_bias_inputs(
                all_terms,
                pass_cfg,
                topic_label=topic_label,
                evidenced_hotwords_only=evidenced_hotwords_only,
            )
            raw = run_asr(
                wav_path,
                pass_cfg,
                initial_prompt=initial_prompt,
                hotwords=hotwords,
                pipeline=pass_cfg.asr.main_pipeline,
                backend=active_backend,
                cache_dir=cache_dir,
            )
            rtf["asr_pass2"] = _calc_rtf(time.perf_counter() - t_asr2, duration_s)
            chapter_stats = {
                "enabled": bool(cfg.asr.enable_chapter_bias),
                "triggered": False,
                "skip_reason": chapter_skip_reason,
                "chapters_count": 0,
                "silence_cuts": 0,
                "fallback_overlap_cuts": 0,
                "tail_context_used_count": 0,
                "rtf_cut_dedup": 0.0,
            }
        rtf["asr"] = round(rtf.get("asr_pass1", 0.0) + rtf["asr_pass2"], 6)

    # 5. Sửa tự động chắc chắn + LLM Luồng 1/2/Tóm tắt + Đánh dấu nghi ngờ
    _check_cancelled(cancel_check)
    _notify(on_progress, "sửa lỗi & đánh dấu nghi ngờ", 0.78)
    t_rule = time.perf_counter()
    if cfg.glossary.use_rule and certain_terms:
        rule_segments, replacements = apply_certain_rules(
            raw,
            certain_terms,
            threshold=cfg.glossary.auto_fix_threshold,
        )
    else:
        rule_segments = [
            Segment(
                id=s.id,
                start=s.start,
                end=s.end,
                text=unicodedata.normalize("NFC", s.text),
                words=s.words,
            )
            for s in raw
        ]
        replacements = []
    rtf["rule_matching"] = _calc_rtf(time.perf_counter() - t_rule, duration_s)

    _check_cancelled(cancel_check)
    t_llm = time.perf_counter()
    topic_context: str | None = None
    if detected_topic is not None:
        topic_context = (
            f"{detected_topic.domain_label}: {detected_topic.topic_summary}"
            if detected_topic.topic_summary
            else detected_topic.domain_label
        )
    elif effective_metadata.topic or effective_metadata.title:
        topic_context = effective_metadata.topic or effective_metadata.title

    processed, paragraphs, summary, fallback_ids, llm_warnings = _run_postprocess_llm(
        rule_segments,
        all_terms,
        cfg,
        duration_s=duration_s,
        topic_context=topic_context,
        read_mode=read_mode,
        effective_use_summary=effective_use_summary,
        llm_flow1=llm_flow1,
        llm_flow2=llm_flow2,
        llm_summary=llm_summary,
    )
    warnings.extend(llm_warnings)
    rtf["llm"] = _calc_rtf(time.perf_counter() - t_llm, duration_s)

    _check_cancelled(cancel_check)
    suspicious = detect_suspicious_items(
        raw,
        processed,
        low_prob_threshold=cfg.asr.low_prob_threshold,
        unresolved_signals=unresolved_signals,
        known_terms=all_terms,
        fallback_segment_ids=fallback_ids,
    )

    # 6. Xuất tệp (.srt, .vtt, .txt, .docx, replacements.json, suspicious.json, metadata.json)
    _check_cancelled(cancel_check)
    _notify(on_progress, "xuất tệp", 0.92)
    t_export = time.perf_counter()
    target_dir.mkdir(parents=True, exist_ok=True)
    raw_stem = (
        export_stem
        if isinstance(export_stem, str) and export_stem.strip()
        else (src.stem or "transcript")
    )
    stem = _sanitize_export_stem(raw_stem)
    doc_title = (
        unicodedata.normalize("NFC", effective_metadata.title.strip())
        if effective_metadata.title and effective_metadata.title.strip()
        else stem
    )

    cues = build_cues(processed, cfg)
    srt_path = target_dir / f"{stem}.srt"
    vtt_path = target_dir / f"{stem}.vtt"
    txt_path = target_dir / f"{stem}.txt"
    docx_path = target_dir / f"{stem}.docx"
    replacements_path = target_dir / "replacements.json"
    suspicious_path = target_dir / "suspicious.json"
    metadata_path = target_dir / "metadata.json"

    srt_path.write_text(to_srt(cues), encoding="utf-8")
    vtt_path.write_text(to_vtt(cues), encoding="utf-8")
    export_txt(paragraphs, txt_path)
    export_docx(paragraphs, title=doc_title, path=docx_path)
    save_replacements(replacements, replacements_path)
    suspicious_path.write_text(
        json.dumps([asdict(item) for item in suspicious], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    files: dict[str, Path] = {
        "srt": srt_path,
        "vtt": vtt_path,
        "txt": txt_path,
        "docx": docx_path,
        "replacements": replacements_path,
        "suspicious": suspicious_path,
        "metadata": metadata_path,
    }
    rtf["export"] = _calc_rtf(time.perf_counter() - t_export, duration_s)
    rtf["total"] = _calc_rtf(time.perf_counter() - t_total_start, duration_s)

    sources = sorted({t.source for t in all_terms if t.source})
    metadata_payload = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "input_file": src.name,
        "duration_s": round(duration_s, 3),
        "seed": cfg.seed,
        "mode": cfg.mode,
        "read_mode": read_mode,
        "config": asdict(cfg),
        "models": {
            "asr_backend": cfg.asr.backend,
            "asr_model": cfg.asr.model,
            "llm_model": cfg.llm.model,
            "flow1_model": cfg.llm.model_for("flow1"),
            "flow2_model": cfg.llm.model_for("flow2"),
            "summary_model": cfg.llm.model_for("summary"),
            "versions": {
                "faster_whisper": _pkg_version("faster-whisper"),
                "python_docx": _pkg_version("python-docx"),
                "pyyaml": _pkg_version("PyYAML"),
            },
        },
        "glossary": {
            "term_count": len(all_terms),
            "sources": sources,
            "stats": glossary_stats,
            "keep_original": keep_original,
            "use_two_pass": cfg.glossary.use_two_pass,
            "auto_fix_threshold": cfg.glossary.auto_fix_threshold,
            "use_asr": cfg.glossary.use_asr,
            "use_rule": cfg.glossary.use_rule,
            "use_llm": cfg.glossary.use_llm,
        },
        "detected_topic": (
            {
                "domain_slug": detected_topic.domain_slug,
                "subtopic_count": len(detected_topic.subtopics),
            }
            if detected_topic is not None
            else None
        ),
        "chunk_stats": chunk_stats,
        "chapter_stats": chapter_stats,
        "suspicious_count": len(suspicious),
        "rtf": rtf,
        "warnings_count": len(warnings),
        "files": {key: path.name for key, path in files.items()},
    }
    metadata_path.write_text(
        json.dumps(metadata_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if detected_topic is not None and detected_topic.domain_slug and all_terms:
        try:
            save_session_glossary(
                detected_topic.domain_slug,
                all_terms,
                glossaries_dir,
            )
        except Exception as exc:
            warnings.append(f"Không thể tự lưu gói glossary phiên: {exc}")

    _notify(on_progress, "hoàn tất", 1.0)
    return RunResult(
        raw=raw,
        processed=processed,
        paragraphs=paragraphs,
        replacements=replacements,
        warnings=warnings,
        files=files,
        rtf=rtf,
        summary=summary,
        detected_topic=detected_topic,
        suspicious=suspicious,
        glossary_stats=glossary_stats,
        chunk_stats=chunk_stats,
        chapter_stats=chapter_stats,
    )


def _sanitize_export_stem(raw: str | None) -> str:
    if not isinstance(raw, str):
        return "transcript"
    normalized = unicodedata.normalize("NFC", raw).strip()
    cleaned = re.sub(r'[\\/:*?"<>|\x00]+', "_", normalized).strip(" .")
    return cleaned or "transcript"


def _calc_rtf(elapsed_s: float, duration_s: float) -> float:
    if duration_s <= 0.0:
        return 0.0
    return round(elapsed_s / duration_s, 6)


def _build_raw_pass_cache_key(src: Path, cfg: Config) -> str:
    payload = {
        "audio_sha256": _hash_file_sha256(src),
        "backend": cfg.asr.backend,
        "model": cfg.asr.model,
        "pipeline": cfg.asr.raw_pipeline,
        "batch_size": cfg.asr.batch_size if cfg.asr.raw_pipeline == "batched" else None,
        "word_timestamps": True,
        "chunk_duration_s": cfg.asr.chunk_duration_s,
        "chunk_overlap_s": cfg.asr.chunk_overlap_s,
        "faster_whisper_version": _pkg_version("faster-whisper"),
        "seed": cfg.seed,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def run_raw_pass(
    input_path: Path,
    out_dir: Path,
    cfg: Config,
    *,
    asr_backend: ASRBackend | None = None,
    cache_dir: Path | None = None,
) -> list[Segment]:
    """Chạy tiền xử lý và ASR không prompt cho bước chuẩn bị lĩnh vực mới (cache theo mode)."""
    src = Path(input_path)
    target_dir = Path(out_dir)
    validate_input(src, cfg)

    raw_cfg = copy.deepcopy(cfg)
    raw_cfg.asr.word_timestamps = True
    expected_batch_size = (
        raw_cfg.asr.batch_size if raw_cfg.asr.raw_pipeline == "batched" else None
    )
    fw_version = _pkg_version("faster-whisper")

    session_cache_file: Path | None = None
    if raw_cfg.mode == "web":
        target_dir.mkdir(parents=True, exist_ok=True)
        cache_key = _build_raw_pass_cache_key(src, raw_cfg)
        session_cache_file = target_dir / f"raw_pass_{cache_key[:24]}.json"
        if session_cache_file.exists():
            try:
                cached_json = json.loads(session_cache_file.read_text(encoding="utf-8"))
                if (
                    isinstance(cached_json, dict)
                    and cached_json.get("backend") == raw_cfg.asr.backend
                    and cached_json.get("model") == raw_cfg.asr.model
                    and cached_json.get("pipeline") == raw_cfg.asr.raw_pipeline
                    and cached_json.get("batch_size") == expected_batch_size
                    and cached_json.get("word_timestamps") is True
                    and cached_json.get("faster_whisper_version") == fw_version
                ):
                    cached_segments = _deserialize_segments(cached_json.get("segments"))
                    if cached_segments is not None:
                        return cached_segments
            except (OSError, json.JSONDecodeError, AttributeError):
                pass

    with tempfile.TemporaryDirectory(prefix="termwise_raw_") as prep_tmp:
        wav_path = prepare_audio(src, Path(prep_tmp), raw_cfg)
        segments = run_asr(
            wav_path,
            raw_cfg,
            initial_prompt=None,
            hotwords=None,
            pipeline=raw_cfg.asr.raw_pipeline,
            backend=asr_backend,
            cache_dir=cache_dir,
        )

    if session_cache_file is not None:
        payload = {
            "backend": raw_cfg.asr.backend,
            "model": raw_cfg.asr.model,
            "pipeline": raw_cfg.asr.raw_pipeline,
            "batch_size": expected_batch_size,
            "word_timestamps": True,
            "faster_whisper_version": fw_version,
            "segments": _serialize_segments(segments),
        }
        tmp_cache = session_cache_file.with_suffix(".json.tmp")
        tmp_cache.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_cache.replace(session_cache_file)

    return segments


def run_pipeline(
    input_path: Path,
    out_dir: Path,
    cfg: Config,
    terms: list[Term] | None = None,
    on_progress: Callable[[str, float], None] | None = None,
    *,
    asr_backend: ASRBackend | None = None,
    title: str | None = None,
    glossary_sources: list[str] | None = None,
    cache_dir: Path | None = None,
    precomputed_raw: list[Segment] | None = None,
) -> RunResult:
    """Chạy trọn luồng xử lý theo lô từ tệp âm thanh/video tới .srt, .vtt, .txt, .docx và metadata.json."""
    src = Path(input_path)
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    active_terms = list(terms) if terms else []
    warnings: list[str] = []
    rtf: dict[str, float] = {}
    t_total_start = time.perf_counter()

    # 1. Tiền xử lý âm thanh
    _notify(on_progress, "tiền xử lý", 0.2)
    t0 = time.perf_counter()
    duration_s = validate_input(src, cfg)

    use_precomputed = precomputed_raw is not None and can_reuse_raw_pass(cfg, active_terms)

    if use_precomputed:
        assert precomputed_raw is not None
        rtf["preprocess"] = _calc_rtf(time.perf_counter() - t0, duration_s)
        _notify(on_progress, "ASR", 0.4)
        raw = list(precomputed_raw)
        rtf["asr"] = 0.0
    else:
        with tempfile.TemporaryDirectory(prefix="termwise_prep_") as prep_tmp:
            wav_path = prepare_audio(src, Path(prep_tmp), cfg)
            rtf["preprocess"] = _calc_rtf(time.perf_counter() - t0, duration_s)

            # 2. Nhận dạng giọng nói (ASR) – định tuyến hotwords/initial_prompt khi glossary.use_asr bật
            _notify(on_progress, "ASR", 0.4)
            t1 = time.perf_counter()
            initial_prompt, hotwords = build_asr_bias_inputs(active_terms, cfg)

            raw = run_asr(
                wav_path,
                cfg,
                initial_prompt=initial_prompt,
                hotwords=hotwords,
                pipeline=cfg.asr.main_pipeline,
                backend=asr_backend,
                cache_dir=cache_dir,
            )
            rtf["asr"] = _calc_rtf(time.perf_counter() - t1, duration_s)

    # 3. Khớp luật (Task 8)
    _notify(on_progress, "khớp luật", 0.6)
    t2 = time.perf_counter()
    if cfg.glossary.use_rule and active_terms:
        processed, replacements = apply_rules(
            raw,
            active_terms,
            threshold=cfg.glossary.fuzzy_threshold,
        )
    else:
        processed = list(raw)
        replacements = []
    rtf["rule_matching"] = _calc_rtf(time.perf_counter() - t2, duration_s)

    # 4. Hậu xử lý LLM (Task 10–11 sẽ gắn Luồng 1 & Luồng 2; chưa có LLM thì processed = raw)
    _notify(on_progress, "LLM", 0.8)
    t3 = time.perf_counter()
    paragraphs = [
        Paragraph(start=seg.start, end=seg.end, text=seg.text)
        for seg in processed
    ]
    rtf["llm"] = _calc_rtf(time.perf_counter() - t3, duration_s)

    # 5. Xuất tệp phụ đề (.srt, .vtt từ Luồng 1), bản đọc (.txt, .docx từ Luồng 2) và metadata.json
    _notify(on_progress, "xuất tệp", 1.0)
    t4 = time.perf_counter()
    stem = unicodedata.normalize("NFC", src.stem or "transcript")
    doc_title = unicodedata.normalize("NFC", title.strip()) if title and title.strip() else stem

    cues = build_cues(processed, cfg)
    srt_path = target_dir / f"{stem}.srt"
    vtt_path = target_dir / f"{stem}.vtt"
    txt_path = target_dir / f"{stem}.txt"
    docx_path = target_dir / f"{stem}.docx"
    replacements_path = target_dir / "replacements.json"
    metadata_path = target_dir / "metadata.json"

    srt_path.write_text(to_srt(cues), encoding="utf-8")
    vtt_path.write_text(to_vtt(cues), encoding="utf-8")
    export_txt(paragraphs, txt_path)
    export_docx(paragraphs, title=doc_title, path=docx_path)
    save_replacements(replacements, replacements_path)

    files: dict[str, Path] = {
        "srt": srt_path,
        "vtt": vtt_path,
        "txt": txt_path,
        "docx": docx_path,
        "replacements": replacements_path,
        "metadata": metadata_path,
    }
    total_elapsed_s = round(time.perf_counter() - t_total_start, 3)
    rtf["export"] = _calc_rtf(time.perf_counter() - t4, duration_s)
    rtf["total"] = _calc_rtf(total_elapsed_s, duration_s)

    inferred_sources = sorted({t.source for t in active_terms})
    sources = list(glossary_sources) if glossary_sources is not None else inferred_sources

    metadata = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "input_file": src.name,
        "duration_s": round(duration_s, 3),
        "elapsed_s": total_elapsed_s,
        "seed": cfg.seed,
        "mode": cfg.mode,
        "config": asdict(cfg),
        "models": {
            "asr_backend": cfg.asr.backend,
            "asr_model": cfg.asr.model,
            "llm_model": cfg.llm.model,
            "versions": {
                "faster_whisper": _pkg_version("faster-whisper"),
                "python_docx": _pkg_version("python-docx"),
                "pyyaml": _pkg_version("PyYAML"),
            },
        },
        "glossary": {
            "term_count": len(active_terms),
            "sources": sources,
            "use_asr": cfg.glossary.use_asr,
            "use_rule": cfg.glossary.use_rule,
            "use_llm": cfg.glossary.use_llm,
            "use_wiki": cfg.glossary.use_wiki,
            "use_transcript": cfg.glossary.use_transcript,
        },
        "rtf": rtf,
        "warnings_count": len(warnings),
        "files": {key: path.name for key, path in files.items()},
    }
    metadata_path.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    return RunResult(
        raw=raw,
        processed=processed,
        paragraphs=paragraphs,
        replacements=replacements,
        warnings=warnings,
        files=files,
        rtf=rtf,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Chạy pipeline chuyển bài giảng/bản ghi âm tiếng Việt sang văn bản và phụ đề.",
    )
    parser.add_argument("input", type=Path, help="Đường dẫn tệp âm thanh/video (.mp3, .wav, .m4a, .mp4)")
    parser.add_argument("--config", type=Path, default=None, help="Tệp cấu hình YAML (trộn đè lên config.yaml)")
    parser.add_argument("--out", type=Path, required=True, help="Thư mục lưu tệp kết quả")
    parser.add_argument("--domain", type=str, default=None, help="Tên lĩnh vực hoặc chủ đề gợi ý (vd: logistics)")
    parser.add_argument("--terms", type=Path, default=None, help="Tệp thuật ngữ riêng (.csv hoặc .txt)")
    parser.add_argument("--title", type=str, default=None, help="Tiêu đề bài giảng cho tệp .docx")
    parser.add_argument("--description", type=str, default=None, help="Mô tả ngắn nội dung bài giảng")
    parser.add_argument("--speaker", type=str, default=None, help="Tên diễn giả/giảng viên")
    parser.add_argument("--company", type=str, default=None, help="Tên công ty/tổ chức")
    parser.add_argument(
        "--slide",
        type=Path,
        default=None,
        help="Tệp slide/tài liệu tham khảo (.pdf, .pptx, .docx, .txt, .md)",
    )
    return parser


def _build_cli_llms(
    cfg: Config,
) -> tuple[LLMClient | None, LLMClient | None, LLMClient | None, LLMClient | None]:
    # run.sh nạp .env cho server; CLI chạy trực tiếp cũng cần nạp (không ghi đè biến đã có).
    env_file = Path(__file__).resolve().parent.parent / ".env"
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            key, sep, val = line.partition("=")
            key = key.strip()
            if sep and key and not key.startswith("#"):
                os.environ.setdefault(key, val.strip().strip("\"'"))
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    if not api_key:
        return None, None, None, None

    cooldowns = ModelCooldowns(min_interval_s=1.5)

    def _make(task: Literal["flow1", "flow2", "summary"] | None) -> tuple[OpenAICompatibleLLM, LLMClient]:
        model = cfg.llm.model_for(task) if task is not None else cfg.llm.model
        inner = OpenAICompatibleLLM(
            model=model,
            reasoning_effort=cfg.llm.reasoning_effort,
            fallback_models=list(cfg.llm.fallback_models),
            cooldowns=cooldowns,
        )
        return inner, CachedLLM(inner, model=model, mode=cfg.mode)

    _, f1 = _make("flow1")
    _, f2 = _make("flow2")
    _, summ = _make("summary")
    glossary_inner, gloss = _make(None)
    try:
        glossary_inner.preflight_auth()
    except UserError as exc:
        print(f"Cảnh báo: {exc.message_vi} {exc.hint_vi} Đã bỏ qua các bước LLM.", file=sys.stderr)
        return None, None, None, None
    return f1, f2, summ, gloss


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        cfg = load_config(args.config)
        user_terms: list[Term] = load_user_terms(args.terms) if args.terms else []

        slide_text: str | None = None
        slide_filename: str | None = None
        slides: list[SlideEntry] = []
        slide_source_kind: str | None = None
        if args.slide:
            slide_path = Path(args.slide)
            if not slide_path.exists() or not slide_path.is_file():
                raise UserError(
                    message_vi=f"Không tìm thấy tệp tài liệu '{slide_path.name}'.",
                    hint_vi="Kiểm tra lại đường dẫn tệp --slide và thử lại.",
                )
            max_doc_bytes = int(cfg.transcript.max_doc_mb * 1024 * 1024)
            if slide_path.stat().st_size > max_doc_bytes:
                raise UserError(
                    message_vi=(
                        f"Tệp tài liệu '{slide_path.name}' vượt quá giới hạn "
                        f"{cfg.transcript.max_doc_mb:g} MB."
                    ),
                    hint_vi="Hãy nén hoặc cắt bớt dung lượng tài liệu trước khi chạy.",
                )
            slide_text, slides = extract_context_doc_with_slides(
                slide_path, max_chars=cfg.transcript.max_doc_chars
            )
            slide_filename = slide_path.name
            slide_source_kind = slide_path.suffix.lower().lstrip(".") or None

        metadata = LectureMetadata(
            topic=unicodedata.normalize("NFC", args.domain).strip() if args.domain else None,
            title=unicodedata.normalize("NFC", args.title).strip() if args.title else None,
            description=(
                unicodedata.normalize("NFC", args.description).strip() if args.description else None
            ),
            speaker=unicodedata.normalize("NFC", args.speaker).strip() if args.speaker else None,
            company=unicodedata.normalize("NFC", args.company).strip() if args.company else None,
            slide_text=slide_text,
            slide_filename=slide_filename,
            slides=slides,
            slide_source_kind=slide_source_kind,
        )

        llm_flow1, llm_flow2, llm_summary, llm_glossary = _build_cli_llms(cfg)

        def _print_progress(stage: str, pct: float) -> None:
            print(f"[{int(pct * 100):3d}%] {stage}...", file=sys.stderr)

        result = run_two_pass_pipeline(
            input_path=args.input,
            out_dir=args.out,
            cfg=cfg,
            metadata=metadata,
            user_terms=user_terms or None,
            llm_flow1=llm_flow1,
            llm_flow2=llm_flow2,
            llm_summary=llm_summary,
            llm_glossary=llm_glossary,
            on_progress=_print_progress,
        )
        for warning in result.warnings:
            print(f"Cảnh báo: {warning}", file=sys.stderr)

        total_elapsed_s = round(result.rtf.get("total", 0.0) * 1.0, 3)
        metadata_file = result.files.get("metadata")
        if metadata_file and metadata_file.exists():
            meta = json.loads(metadata_file.read_text(encoding="utf-8"))
            elapsed = meta.get("elapsed_s", 0.0)
            print(
                f"Hoàn tất trong {elapsed:.2f}s (RTF={total_elapsed_s:.3f}). Kết quả được lưu tại: {Path(args.out).resolve()}"
            )
        else:
            print(f"Hoàn tất (RTF={total_elapsed_s:.3f}). Kết quả được lưu tại: {Path(args.out).resolve()}")
        return 0
    except UserError as exc:
        print(f"Lỗi: {exc.message_vi}", file=sys.stderr)
        if exc.hint_vi:
            print(f"Gợi ý: {exc.hint_vi}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
