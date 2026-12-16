"""Chạy thực nghiệm so sánh cấu hình C0–C5 và xuất báo cáo CSV/JSON (Task 18)."""

from __future__ import annotations

import argparse
import copy
import csv
import importlib.metadata
import json
import logging
import math
import re
import sys
import tempfile
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from asr import ASRBackend, get_backend, run_asr
from config import Config, load_config
from errors import UserError
from eval.rouge_vi import rouge_vi
from eval.term_accuracy import term_scores
from eval.timing import timing_error
from eval.wer import compute_wer
from glossary import (
    apply_rules,
    build_asr_bias_inputs,
    load_domain_terms,
    load_glossary,
    merge_terms,
    strip_diacritics,
)
from llm_client import CachedLLM, LLMClient, OpenAICompatibleLLM
from llm_postprocess import run_flow1, run_flow2
from preprocess import prepare_audio, validate_input
from schemas import Candidate, Segment, Term
from summarize import summarize
from transcript_terms import extract_candidates

_LOGGER = logging.getLogger(__name__)


def _pkg_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "not-installed"

DEFAULT_CONFIG_NAMES: tuple[str, ...] = ("c0", "c1", "c2", "c3", "c4", "c5")
DEFAULT_SPLITS_FILE = BACKEND_DIR / "data" / "splits.json"
DEFAULT_CONFIGS_DIR = BACKEND_DIR / "configs"
DEFAULT_GLOSSARIES_DIR = BACKEND_DIR / "glossaries"
DEFAULT_RESULTS_DIR = BACKEND_DIR / "results"

C5_AUTO_APPROVE_NOTE = "C5 sử dụng tự duyệt (ước lượng) trên ứng viên đã kiểm bằng chứng"

SUMMARY_CSV_COLUMNS: tuple[str, ...] = (
    "config",
    "num_items",
    "wer",
    "term_wrong",
    "term_precision",
    "term_recall",
    "term_f1",
    "timing_error_s",
    "rouge1",
    "rougeL",
    "rtf_total",
    "rtf_asr_raw",
    "estimated_cost_usd",
)

# Đơn giá ước lượng theo USD / 1 triệu token (input, output)
_MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "openai/gpt-oss-120b": (0.15, 0.60),
}
_DEFAULT_PRICING_PER_1M: tuple[float, float] = (0.15, 0.60)
_CHARS_PER_TOKEN_EST = 4.0
_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


@dataclass
class ExperimentItem:
    id: str
    audio: Path
    domain: str
    topic: str | None
    ref_segments: list[Segment]
    ref_text: str
    gold_terms: list[str]
    vocabulary: list[str] | None
    ref_summary: str


class _CostTrackingLLM(CachedLLM):
    """Lớp bọc CachedLLM đếm độ dài ký tự prompt/completion để ước lượng chi phí mà không ghi nội dung."""

    def __init__(
        self,
        inner: LLMClient,
        model: str,
        cache_dir: Path | None = None,
        mode: str = "experiment",
    ) -> None:
        unwrapped = inner.inner if isinstance(inner, CachedLLM) else inner
        super().__init__(inner=unwrapped, model=model, cache_dir=cache_dir, mode=mode)
        self.call_count: int = 0
        self.prompt_chars: int = 0
        self.completion_chars: int = 0
        self._lock = threading.Lock()

    def complete(self, system: str, prompt: str) -> str:
        response = super().complete(system, prompt)
        with self._lock:
            self.call_count += 1
            self.prompt_chars += len(system) + len(prompt)
            self.completion_chars += len(response)
        return response

    @property
    def prompt_tokens_est(self) -> int:
        if self.prompt_chars <= 0:
            return 0
        return math.ceil(self.prompt_chars / _CHARS_PER_TOKEN_EST)

    @property
    def completion_tokens_est(self) -> int:
        if self.completion_chars <= 0:
            return 0
        return math.ceil(self.completion_chars / _CHARS_PER_TOKEN_EST)

    def estimate_cost_usd(self) -> float:
        in_rate, out_rate = _MODEL_PRICING_PER_1M.get(
            self.model.strip().lower(),
            _DEFAULT_PRICING_PER_1M,
        )
        cost = (
            (self.prompt_tokens_est / 1_000_000.0) * in_rate
            + (self.completion_tokens_est / 1_000_000.0) * out_rate
        )
        return round(cost, 8)


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _calc_rtf(elapsed_s: float, duration_s: float) -> float:
    if duration_s <= 0.0:
        return 0.0
    return round(max(0.0, elapsed_s) / duration_s, 6)


def _dedupe_str_list(items: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for raw in items:
        cleaned = _nfc(raw).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def _topic_slug(topic: str) -> str:
    normalized = _nfc(topic).strip()
    if not normalized or "/" in normalized or "\\" in normalized or ".." in normalized or "\x00" in normalized:
        raise UserError(
            message_vi=f"Tên đề tài '{topic}' không hợp lệ để nạp gói Wikipedia cục bộ.",
            hint_vi="Không dùng ký tự đường dẫn ('/', '\\\\', '..') trong trường topic của splits.json.",
        )
    ascii_lower = strip_diacritics(normalized).lower()
    slug = _SLUG_NON_ALNUM_RE.sub("_", ascii_lower).strip("_")
    if not slug:
        raise UserError(
            message_vi=f"Tên đề tài '{topic}' không tạo được slug hợp lệ.",
            hint_vi="Đặt tên đề tài chứa ít nhất một chữ cái hoặc chữ số.",
        )
    return slug


def _load_offline_wiki_terms(
    topic: str | None,
    glossaries_dir: Path,
) -> tuple[list[Term], list[str]]:
    """Đọc gói wiki_<slug>.json đã duyệt từ đĩa; tuyệt đối không gọi mạng."""
    if not topic or not _nfc(topic).strip():
        return [], []

    slug = _topic_slug(topic)
    target = Path(glossaries_dir) / f"wiki_{slug}.json"
    resolved_dir = Path(glossaries_dir).resolve()
    if target.resolve().parent != resolved_dir:
        raise UserError(
            message_vi="Đường dẫn gói Wikipedia vượt ra ngoài thư mục glossaries cho phép.",
            hint_vi="Kiểm tra lại trường topic trong splits.json.",
        )
    if not target.exists() or not target.is_file():
        return [], [f"Không tìm thấy gói Wikipedia đã lưu cục bộ 'wiki_{slug}.json'; tiếp tục dùng gói hiện có."]
    return load_glossary(target), []


def _auto_approve_candidates(candidates: list[Candidate], cfg: Config) -> list[Term]:
    """Tự duyệt ứng viên C5 đã qua kiểm bằng chứng (chỉ bật ở chế độ experiment)."""
    if cfg.mode != "experiment" or not cfg.wiki.auto_approve:
        return []

    approved: list[Term] = []
    for cand in candidates:
        if cand.term.source != "asr_raw":
            continue

        if cand.evidence:
            verified_variants = {
                _nfc(ev.variant).strip().lower()
                for ev in cand.evidence
                if isinstance(ev.variant, str) and _nfc(ev.variant).strip()
            }
            kept_variants = [
                _nfc(v).strip()
                for v in cand.term.variants
                if _nfc(v).strip().lower() in verified_variants
            ]
            if not kept_variants:
                continue
            approved.append(
                Term(
                    term=_nfc(cand.term.term).strip(),
                    variants=kept_variants,
                    keep_english=cand.term.keep_english,
                    vi_equivalent=cand.term.vi_equivalent,
                    source="asr_raw",
                )
            )
        elif not cand.term.variants:
            # Thuật ngữ chuẩn xuất hiện trực tiếp trong bản ASR thô (đã kiểm bởi extract_candidates)
            canonical = _nfc(cand.term.term).strip()
            if canonical:
                approved.append(
                    Term(
                        term=canonical,
                        variants=[],
                        keep_english=cand.term.keep_english,
                        vi_equivalent=cand.term.vi_equivalent,
                        source="asr_raw",
                    )
                )

    return approved


def load_split_items(splits_file: Path, split: str) -> list[ExperimentItem]:
    """Đọc danh sách mục thực nghiệm cho `split` (dev/test) từ tệp splits.json."""
    target = Path(splits_file)
    if not target.exists() or not target.is_file():
        raise UserError(
            message_vi=f"Không tìm thấy tệp phân tập dữ liệu '{target}'.",
            hint_vi="Kiểm tra đường dẫn --splits-file (mặc định data/splits.json).",
        )

    try:
        raw_data = json.loads(target.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        raise UserError(
            message_vi=f"Không thể đọc tệp phân tập JSON '{target.name}'.",
            hint_vi="Kiểm tra mã hóa UTF-8 và cú pháp JSON của tệp splits.json.",
        ) from None

    if not isinstance(raw_data, dict) or split not in raw_data:
        raise UserError(
            message_vi=f"Không tìm thấy tập '{split}' trong '{target.name}'.",
            hint_vi="Kiểm tra tên tập (ví dụ 'dev' hoặc 'test') trong tệp splits.json.",
        )

    raw_items = raw_data[split]
    if not isinstance(raw_items, list) or not raw_items:
        raise UserError(
            message_vi=f"Tập '{split}' trong '{target.name}' rỗng hoặc không phải danh sách.",
            hint_vi="Bổ sung ít nhất một bản ghi đánh giá vào tập tương ứng trong splits.json.",
        )

    base_dir = target.parent
    items: list[ExperimentItem] = []
    for idx, entry in enumerate(raw_items):
        if not isinstance(entry, dict):
            raise UserError(
                message_vi=f"Mục thứ {idx + 1} trong tập '{split}' không phải đối tượng JSON.",
                hint_vi="Mỗi phần tử trong splits.json phải có các trường id, audio, domain, ref_segments...",
            )

        item_id = _nfc(str(entry.get("id", ""))).strip()
        if not item_id:
            raise UserError(
                message_vi=f"Mục thứ {idx + 1} trong tập '{split}' thiếu trường 'id'.",
                hint_vi="Mỗi bản ghi cần một mã định danh 'id' duy nhất.",
            )

        raw_audio = entry.get("audio")
        if not isinstance(raw_audio, str) or not raw_audio.strip():
            raise UserError(
                message_vi=f"Mục '{item_id}' thiếu đường dẫn tệp âm thanh 'audio'.",
                hint_vi="Điền đường dẫn tệp âm thanh tương đối hoặc tuyệt đối vào trường 'audio'.",
            )
        audio_candidate = Path(_nfc(raw_audio).strip())
        audio_path = audio_candidate if audio_candidate.is_absolute() else (base_dir / audio_candidate)

        raw_domain = entry.get("domain")
        domain = _nfc(raw_domain).strip() if isinstance(raw_domain, str) else ""

        raw_topic = entry.get("topic")
        topic = _nfc(raw_topic).strip() if isinstance(raw_topic, str) and raw_topic.strip() else None

        raw_ref_segments = entry.get("ref_segments") or []
        if not isinstance(raw_ref_segments, list):
            raise UserError(
                message_vi=f"Trường 'ref_segments' của mục '{item_id}' phải là danh sách.",
                hint_vi="Mỗi đoạn chuẩn có dạng {id, start, end, text}.",
            )
        ref_segments: list[Segment] = []
        for seg_idx, raw_seg in enumerate(raw_ref_segments):
            if not isinstance(raw_seg, dict):
                continue
            ref_segments.append(
                Segment(
                    id=int(raw_seg.get("id", seg_idx)),
                    start=float(raw_seg["start"]),
                    end=float(raw_seg["end"]),
                    text=_nfc(str(raw_seg.get("text", ""))).strip(),
                )
            )

        raw_ref_text = entry.get("ref_text")
        if isinstance(raw_ref_text, str) and raw_ref_text.strip():
            ref_text = _nfc(raw_ref_text).strip()
        else:
            ref_text = " ".join(seg.text for seg in ref_segments if seg.text)

        raw_gold = entry.get("gold_terms") or []
        gold_terms = [
            _nfc(g).strip()
            for g in raw_gold
            if isinstance(g, str) and _nfc(g).strip()
        ]

        raw_vocab = entry.get("vocabulary")
        vocabulary: list[str] | None = None
        if isinstance(raw_vocab, list):
            vocabulary = _dedupe_str_list([str(v) for v in raw_vocab if isinstance(v, str)])

        raw_summary = entry.get("ref_summary")
        ref_summary = _nfc(raw_summary).strip() if isinstance(raw_summary, str) else ""

        items.append(
            ExperimentItem(
                id=item_id,
                audio=audio_path,
                domain=domain,
                topic=topic,
                ref_segments=ref_segments,
                ref_text=ref_text,
                gold_terms=gold_terms,
                vocabulary=vocabulary,
                ref_summary=ref_summary,
            )
        )

    return items


def _build_fixed_vocabulary(
    item: ExperimentItem,
    builtin_terms: list[Term],
    wiki_terms: list[Term],
) -> list[str]:
    """Tạo một từ vựng cố định duy nhất cho mọi cấu hình C0–C5 trên cùng một bài."""
    if item.vocabulary is not None:
        return list(item.vocabulary)
    combined = [
        *item.gold_terms,
        *(t.term for t in builtin_terms),
        *(t.term for t in wiki_terms),
    ]
    return _dedupe_str_list(combined)


def _aggregate_config_row(config_label: str, item_results: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(item_results)
    if n == 0:
        return {
            "config": config_label,
            "num_items": 0,
            "wer": 0.0,
            "term_wrong": 0,
            "term_precision": 1.0,
            "term_recall": 1.0,
            "term_f1": 0.0,
            "timing_error_s": 0.0,
            "rouge1": 0.0,
            "rougeL": 0.0,
            "rtf_total": 0.0,
            "rtf_asr_raw": 0.0,
            "estimated_cost_usd": 0.0,
        }

    total_tp = sum(int(r["_term_tp"]) for r in item_results)
    total_fp = sum(int(r["_term_fp"]) for r in item_results)
    total_fn = sum(int(r["_term_fn"]) for r in item_results)
    total_wrong = total_fp + total_fn

    precision = total_tp / (total_tp + total_fp) if (total_tp + total_fp) > 0 else (1.0 if total_fn == 0 else 0.0)
    recall = total_tp / (total_tp + total_fn) if (total_tp + total_fn) > 0 else (1.0 if total_fp == 0 else 0.0)
    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

    return {
        "config": config_label,
        "num_items": n,
        "wer": round(sum(float(r["wer"]) for r in item_results) / n, 6),
        "term_wrong": total_wrong,
        "term_precision": round(precision, 6),
        "term_recall": round(recall, 6),
        "term_f1": round(f1, 6),
        "timing_error_s": round(sum(float(r["timing_error_s"]) for r in item_results) / n, 6),
        "rouge1": round(sum(float(r["rouge1"]) for r in item_results) / n, 6),
        "rougeL": round(sum(float(r["rougeL"]) for r in item_results) / n, 6),
        "rtf_total": round(sum(float(r["rtf_total"]) for r in item_results) / n, 6),
        "rtf_asr_raw": round(sum(float(r["rtf_asr_raw"]) for r in item_results) / n, 6),
        "estimated_cost_usd": round(sum(float(r["estimated_cost_usd"]) for r in item_results), 8),
    }


def _strip_internal_fields(item_res: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item_res.items() if not k.startswith("_")}


def run_experiments(
    split: str,
    *,
    splits_file: Path,
    configs_dir: Path,
    glossaries_dir: Path,
    out_dir: Path,
    cache_dir: Path | None = None,
    asr_backend: ASRBackend | None = None,
    llm: LLMClient | None = None,
    config_names: list[str] | None = None,
) -> dict[str, Any]:
    """Chạy thực nghiệm cho các cấu hình (mặc định C0–C5), xuất summary.csv và results.json."""
    items = load_split_items(splits_file, split)
    selected_names = [name.strip().lower() for name in (config_names or list(DEFAULT_CONFIG_NAMES)) if name.strip()]
    if not selected_names:
        raise UserError(
            message_vi="Danh sách cấu hình thực nghiệm trống.",
            hint_vi="Chọn ít nhất một cấu hình trong c0..c5.",
        )

    loaded_configs: list[tuple[str, Config]] = []
    for name in selected_names:
        cfg_path = Path(configs_dir) / f"{name}.yaml"
        cfg = load_config(cfg_path)
        loaded_configs.append((name.upper(), cfg))

    resolved_out_dir = Path(out_dir)
    resolved_out_dir.mkdir(parents=True, exist_ok=True)

    resolved_cache_root = Path(cache_dir) if cache_dir is not None else (resolved_out_dir / "cache")
    asr_cache_dir = resolved_cache_root / "asr"
    llm_cache_dir = resolved_cache_root / "llm"

    # Nạp trước gói thuật ngữ cục bộ và chốt một vocabulary cố định duy nhất cho từng bài
    builtin_by_item: dict[str, tuple[list[Term], list[str]]] = {}
    wiki_by_item: dict[str, tuple[list[Term], list[str]]] = {}
    vocab_by_item: dict[str, list[str]] = {}
    for item in items:
        b_terms, b_warns = load_domain_terms(item.domain, glossaries_dir) if item.domain else ([], [])
        w_terms, w_warns = _load_offline_wiki_terms(item.topic, glossaries_dir)
        builtin_by_item[item.id] = (b_terms, b_warns)
        wiki_by_item[item.id] = (w_terms, w_warns)
        vocab_by_item[item.id] = _build_fixed_vocabulary(item, b_terms, w_terms)

    # Bộ nhớ đệm dùng chung trong phiên chạy: tiền xử lý WAV, backend ASR và kết quả ASR theo prompt
    prepared_audio_cache: dict[tuple[str, float], tuple[Path, float, float]] = {}
    in_run_asr_cache: dict[tuple[Any, ...], tuple[list[Segment], float]] = {}
    shared_backends: dict[tuple[str, str, int], ASRBackend] = {}

    summary_rows: list[dict[str, Any]] = []
    items_by_config: dict[str, list[dict[str, Any]]] = {}
    total_llm_calls = 0
    total_prompt_tokens_est = 0
    total_completion_tokens_est = 0

    with tempfile.TemporaryDirectory(prefix="termwise_exp_audio_") as prep_root_str:
        prep_root = Path(prep_root_str)

        def _get_prepared_audio(item: ExperimentItem, cfg: Config) -> tuple[Path, float, float]:
            key = (item.id, float(cfg.loudness_lufs))
            if key in prepared_audio_cache:
                return prepared_audio_cache[key]
            t0 = time.perf_counter()
            duration_s = validate_input(item.audio, cfg)
            item_prep_dir = prep_root / f"{item.id}_{len(prepared_audio_cache)}"
            wav_path = prepare_audio(item.audio, item_prep_dir, cfg)
            elapsed_s = time.perf_counter() - t0
            entry = (wav_path, duration_s, elapsed_s)
            prepared_audio_cache[key] = entry
            return entry

        def _get_cached_asr(
            item: ExperimentItem,
            wav_path: Path,
            cfg: Config,
            initial_prompt: str | None,
            hotwords: str | None = None,
            pipeline: str | None = None,
        ) -> tuple[list[Segment], float]:
            active_pipeline = pipeline if pipeline is not None else cfg.asr.main_pipeline
            norm_prompt = _nfc(initial_prompt) if initial_prompt else ""
            norm_hotwords = _nfc(hotwords) if hotwords else ""
            cache_key = (
                item.id,
                cfg.asr.backend,
                cfg.asr.model,
                active_pipeline,
                cfg.asr.batch_size if active_pipeline == "batched" else None,
                cfg.asr.word_timestamps,
                cfg.asr.chunk_duration_s,
                cfg.asr.chunk_overlap_s,
                _pkg_version("faster-whisper"),
                cfg.seed,
                norm_prompt,
                norm_hotwords,
            )
            if cache_key in in_run_asr_cache:
                cached_segs, cached_elapsed = in_run_asr_cache[cache_key]
                return list(cached_segs), cached_elapsed

            active_backend = asr_backend
            if active_backend is None:
                backend_key = (cfg.asr.backend, cfg.asr.model, cfg.asr.batch_size)
                active_backend = shared_backends.get(backend_key)
                if active_backend is None:
                    active_backend = get_backend(cfg)
                    shared_backends[backend_key] = active_backend

            t0 = time.perf_counter()
            segments = run_asr(
                wav_path,
                cfg,
                initial_prompt=norm_prompt or None,
                hotwords=norm_hotwords or None,
                pipeline=active_pipeline,
                backend=active_backend,
                cache_dir=asr_cache_dir,
            )
            elapsed_s = time.perf_counter() - t0
            in_run_asr_cache[cache_key] = (list(segments), elapsed_s)
            return list(segments), elapsed_s

        for config_label, cfg in loaded_configs:
            _LOGGER.info("Starting experiment config %s on split=%s (%d items)", config_label, split, len(items))
            raw_item_results: list[dict[str, Any]] = []

            for item in items:
                warnings: list[str] = []
                wav_path, duration_s, prep_elapsed_s = _get_prepared_audio(item, cfg)

                base_llm: LLMClient = (
                    llm
                    if llm is not None
                    else OpenAICompatibleLLM(model=cfg.llm.model)
                )
                tracked_llm = _CostTrackingLLM(
                    inner=base_llm,
                    model=cfg.llm.model,
                    cache_dir=llm_cache_dir,
                    mode=cfg.mode,
                )

                builtin_terms, builtin_warns = builtin_by_item[item.id]
                active_terms: list[Term] = []
                glossary_sources: list[str] = []

                uses_any_glossary = (
                    cfg.glossary.use_asr
                    or cfg.glossary.use_rule
                    or cfg.glossary.use_llm
                    or cfg.glossary.use_wiki
                    or cfg.glossary.use_transcript
                )
                if uses_any_glossary:
                    warnings.extend(builtin_warns)
                    active_terms = merge_terms([], builtin_terms, [])
                    if builtin_terms:
                        glossary_sources.append("builtin")

                # C4: nạp gói Wikipedia đã duyệt trên đĩa (không gọi mạng)
                if cfg.glossary.use_wiki:
                    wiki_terms, wiki_warns = wiki_by_item[item.id]
                    warnings.extend(wiki_warns)
                    if wiki_terms:
                        active_terms = merge_terms([], active_terms, wiki_terms)
                        glossary_sources.append("wiki")

                # C5: chạy lượt ASR thô không prompt trên raw_pipeline với word_timestamps=True
                raw_pass_elapsed_s = 0.0
                extract_elapsed_s = 0.0
                if cfg.glossary.use_transcript:
                    raw_cfg = copy.deepcopy(cfg)
                    raw_cfg.asr.word_timestamps = True
                    raw_pass_segments, raw_pass_elapsed_s = _get_cached_asr(
                        item=item,
                        wav_path=wav_path,
                        cfg=raw_cfg,
                        initial_prompt=None,
                        hotwords=None,
                        pipeline=raw_cfg.asr.raw_pipeline,
                    )
                    t_ext = time.perf_counter()
                    # KHÔNG rò rỉ dữ liệu: tuyệt đối chỉ truyền raw_pass_segments (ASR thô) và builtin_terms
                    candidates, ext_warns = extract_candidates(
                        raw=raw_pass_segments,
                        topic=None,
                        doc_text=None,
                        existing=builtin_terms,
                        llm=tracked_llm,
                        cfg=cfg,
                        cache_dir=llm_cache_dir,
                    )
                    extract_elapsed_s = time.perf_counter() - t_ext
                    warnings.extend(ext_warns)

                    approved_terms = _auto_approve_candidates(candidates, cfg)
                    if approved_terms:
                        active_terms = merge_terms([], active_terms, approved_terms)
                        glossary_sources.append("asr_raw")

                # Bước ASR chính
                asr_prompt, asr_hotwords = build_asr_bias_inputs(active_terms, cfg)

                asr_segments, asr_elapsed_s = _get_cached_asr(
                    item=item,
                    wav_path=wav_path,
                    cfg=cfg,
                    initial_prompt=asr_prompt,
                    hotwords=asr_hotwords,
                    pipeline=cfg.asr.main_pipeline,
                )

                # Bước khớp luật
                t_rule = time.perf_counter()
                if cfg.glossary.use_rule and active_terms:
                    rule_segments, _ = apply_rules(
                        asr_segments,
                        active_terms,
                        threshold=cfg.glossary.fuzzy_threshold,
                    )
                else:
                    rule_segments = list(asr_segments)
                rule_elapsed_s = time.perf_counter() - t_rule

                # Các bước LLM (C0/C1/C2 vẫn chạy LLM nhưng với terms=[])
                llm_terms = active_terms if cfg.glossary.use_llm else []

                t_f1 = time.perf_counter()
                flow1_segments, f1_warns = run_flow1(rule_segments, llm_terms, tracked_llm, cfg)
                f1_elapsed_s = time.perf_counter() - t_f1
                warnings.extend(f1_warns)

                t_f2 = time.perf_counter()
                flow2_paragraphs, f2_warns = run_flow2(flow1_segments, llm_terms, tracked_llm, mode="smooth")
                f2_elapsed_s = time.perf_counter() - t_f2
                warnings.extend(f2_warns)

                t_sum = time.perf_counter()
                summary_obj = summarize(flow2_paragraphs, duration_s, llm_terms, tracked_llm)
                sum_elapsed_s = time.perf_counter() - t_sum
                warnings.extend(summary_obj.warnings)

                # Tính chỉ số đánh giá
                hyp_text = " ".join(seg.text for seg in flow1_segments if seg.text.strip())
                wer_val = round(compute_wer(item.ref_text, hyp_text), 6)
                item_vocab = vocab_by_item[item.id]
                ts = term_scores(item.ref_text, hyp_text, item.gold_terms, item_vocab)
                timing_err = (
                    round(timing_error(item.ref_segments, flow1_segments), 6)
                    if item.ref_segments
                    else 0.0
                )
                rouge = rouge_vi(item.ref_summary, summary_obj.overall)

                rtf_asr_raw = _calc_rtf(raw_pass_elapsed_s, duration_s) if cfg.glossary.use_transcript else 0.0
                total_elapsed_s = (
                    prep_elapsed_s
                    + (raw_pass_elapsed_s if cfg.glossary.use_transcript else 0.0)
                    + extract_elapsed_s
                    + asr_elapsed_s
                    + rule_elapsed_s
                    + f1_elapsed_s
                    + f2_elapsed_s
                    + sum_elapsed_s
                )
                rtf_stages: dict[str, float] = {
                    "preprocess": _calc_rtf(prep_elapsed_s, duration_s),
                    "ASR thô": rtf_asr_raw,
                    "extract_candidates": _calc_rtf(extract_elapsed_s, duration_s),
                    "asr": _calc_rtf(asr_elapsed_s, duration_s),
                    "rule_matching": _calc_rtf(rule_elapsed_s, duration_s),
                    "llm_flow1": _calc_rtf(f1_elapsed_s, duration_s),
                    "llm_flow2": _calc_rtf(f2_elapsed_s, duration_s),
                    "summarize": _calc_rtf(sum_elapsed_s, duration_s),
                    "total": _calc_rtf(total_elapsed_s, duration_s),
                }

                item_cost = tracked_llm.estimate_cost_usd()
                total_llm_calls += tracked_llm.call_count
                total_prompt_tokens_est += tracked_llm.prompt_tokens_est
                total_completion_tokens_est += tracked_llm.completion_tokens_est

                raw_item_results.append(
                    {
                        "id": item.id,
                        "domain": item.domain,
                        "topic": item.topic,
                        "duration_s": round(duration_s, 3),
                        "glossary_term_count": len(active_terms),
                        "glossary_sources": glossary_sources,
                        "wer": wer_val,
                        "term_wrong": int(ts["wrong"]),
                        "term_precision": round(float(ts["precision"]), 6),
                        "term_recall": round(float(ts["recall"]), 6),
                        "term_f1": round(float(ts["f1"]), 6),
                        "timing_error_s": timing_err,
                        "rouge1": round(float(rouge["rouge1"]), 6),
                        "rougeL": round(float(rouge["rougeL"]), 6),
                        "rtf": rtf_stages,
                        "rtf_total": rtf_stages["total"],
                        "rtf_asr_raw": rtf_asr_raw,
                        "estimated_cost_usd": item_cost,
                        "warnings": warnings,
                        "_term_tp": int(ts["tp"]),
                        "_term_fp": int(ts["fp"]),
                        "_term_fn": int(ts["fn"]),
                    }
                )

            summary_rows.append(_aggregate_config_row(config_label, raw_item_results))
            items_by_config[config_label] = [_strip_internal_fields(r) for r in raw_item_results]

    first_cfg = loaded_configs[0][1]
    total_cost_usd = round(sum(float(row["estimated_cost_usd"]) for row in summary_rows), 8)

    results: dict[str, Any] = {
        "metadata": {
            "split": split,
            "num_items": len(items),
            "configs": [label for label, _ in loaded_configs],
            "seed": first_cfg.seed,
            "models": {
                "asr_backend": first_cfg.asr.backend,
                "asr_model": first_cfg.asr.model,
                "llm_model": first_cfg.llm.model,
            },
            "created_at": datetime.now(timezone.utc).isoformat(),
            "c5_note": C5_AUTO_APPROVE_NOTE,
            "total_estimated_cost_usd": total_cost_usd,
            "total_llm_calls": total_llm_calls,
            "total_prompt_tokens_est": total_prompt_tokens_est,
            "total_completion_tokens_est": total_completion_tokens_est,
        },
        "summary_rows": summary_rows,
        "items": items_by_config,
    }

    csv_path = resolved_out_dir / "summary.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(SUMMARY_CSV_COLUMNS))
        writer.writeheader()
        for row in summary_rows:
            writer.writerow({col: row[col] for col in SUMMARY_CSV_COLUMNS})

    json_path = resolved_out_dir / "results.json"
    json_path.write_text(
        json.dumps(results, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    return results


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Chạy thực nghiệm so sánh cấu hình C0–C5 và xuất bảng chỉ số CSV/JSON.",
    )
    parser.add_argument(
        "--split",
        type=str,
        default="test",
        help="Tên tập dữ liệu trong splits.json (vd: dev, test).",
    )
    parser.add_argument(
        "--splits-file",
        type=Path,
        default=DEFAULT_SPLITS_FILE,
        help="Đường dẫn tới tệp splits.json.",
    )
    parser.add_argument(
        "--configs-dir",
        type=Path,
        default=DEFAULT_CONFIGS_DIR,
        help="Thư mục chứa các tệp c0.yaml..c5.yaml.",
    )
    parser.add_argument(
        "--glossaries-dir",
        type=Path,
        default=DEFAULT_GLOSSARIES_DIR,
        help="Thư mục chứa gói thuật ngữ dựng sẵn và gói wiki_<đề tài>.json.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="Thư mục lưu summary.csv và results.json.",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=None,
        help="Thư mục lưu cache ASR và LLM dùng chung giữa các cấu hình.",
    )
    parser.add_argument(
        "--configs",
        nargs="+",
        default=None,
        help="Danh sách cấu hình cần chạy (mặc định: c0 c1 c2 c3 c4 c5).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    out_dir = args.out_dir if args.out_dir is not None else (DEFAULT_RESULTS_DIR / f"experiments_{args.split}")
    cache_dir = args.cache_dir if args.cache_dir is not None else (DEFAULT_RESULTS_DIR / "experiment_cache")

    config_names: list[str] | None = None
    if args.configs:
        config_names = []
        for token in args.configs:
            for part in token.split(","):
                cleaned = part.strip()
                if cleaned:
                    config_names.append(cleaned)

    try:
        results = run_experiments(
            split=args.split,
            splits_file=args.splits_file,
            configs_dir=args.configs_dir,
            glossaries_dir=args.glossaries_dir,
            out_dir=out_dir,
            cache_dir=cache_dir,
            config_names=config_names,
        )
        print(
            f"Hoàn tất thực nghiệm tập '{args.split}' ({len(results['summary_rows'])} cấu hình). "
            f"Kết quả lưu tại: {Path(out_dir).resolve()}"
        )
        return 0
    except UserError as exc:
        print(f"Lỗi: {exc.message_vi}", file=sys.stderr)
        if exc.hint_vi:
            print(f"Gợi ý: {exc.hint_vi}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
