"""Điều phối pipeline chạy thông đầu cuối và CLI (Task 6: FR-20, FR-42, FR-47, NFR-01)."""

from __future__ import annotations

import argparse
import copy
import hashlib
import importlib.metadata
import json
import sys
import tempfile
import time
import unicodedata
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from asr import (
    ASRBackend,
    _deserialize_segments,
    _hash_file_sha256,
    _serialize_segments,
    run_asr,
)
from config import Config, load_config
from errors import UserError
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
from preprocess import prepare_audio, validate_input
from schemas import Paragraph, Replacement, Segment, Term
from subtitle import build_cues, to_srt, to_vtt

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
        "warnings": warnings,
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
    parser.add_argument("--domain", type=str, default=None, help="Tên lĩnh vực gói thuật ngữ (vd: cntt)")
    parser.add_argument("--terms", type=Path, default=None, help="Tệp thuật ngữ riêng (.csv hoặc .txt)")
    parser.add_argument("--title", type=str, default=None, help="Tiêu đề bài giảng cho tệp .docx")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        cfg = load_config(args.config)
        builtin_terms: list[Term] = []
        user_terms: list[Term] = []
        cli_warnings: list[str] = []
        sources: list[str] = []

        if args.domain:
            builtin_terms, domain_warnings = load_domain_terms(args.domain, DEFAULT_GLOSSARIES_DIR)
            cli_warnings.extend(domain_warnings)
            if builtin_terms:
                sources.append(f"glossaries/{args.domain}.json")

        if args.terms:
            user_terms = load_user_terms(args.terms)
            sources.append(str(args.terms.name))

        merged_terms = merge_terms(user=user_terms, builtin=builtin_terms, wiki=[])

        def _print_progress(stage: str, pct: float) -> None:
            print(f"[{int(pct * 100):3d}%] {stage}...", file=sys.stderr)

        result = run_pipeline(
            input_path=args.input,
            out_dir=args.out,
            cfg=cfg,
            terms=merged_terms or None,
            on_progress=_print_progress,
            title=args.title,
            glossary_sources=sources,
        )
        result.warnings.extend(cli_warnings)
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
