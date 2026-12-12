"""Hiệu chỉnh ngưỡng low_prob_threshold và đo nhiễu hotwords trên Google FLEURS vi_vn."""

from __future__ import annotations

import argparse
import copy
import importlib.metadata
import json
import logging
import re
import shutil
import sys
import tarfile
import time
import unicodedata
import wave
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Literal

import jiwer
from huggingface_hub import hf_hub_download

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from asr import ASRBackend, _invoke_backend_transcribe, get_backend
from config import Config, load_config
from errors import UserError
from eval.term_accuracy import _compile_terms, _count_terms
from eval.wer import _normalize_text
from schemas import Segment

_LOGGER = logging.getLogger(__name__)

FLEURS_REPO_ID = "google/fleurs"
DEFAULT_CACHE_DIR = BACKEND_DIR / "cache" / "fleurs"
DEFAULT_OUT_DIR = BACKEND_DIR / "results" / "fleurs_calibration"
DEFAULT_THRESHOLDS: tuple[float, ...] = (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8)
DEFAULT_DISTRACTOR_COUNTS: tuple[int, ...] = (0, 10, 30, 60)
MAX_ACCEPTABLE_FLAGGED_RATIO = 0.25
_VALID_PIPELINES = {"standard", "batched"}

_SPLIT_FILES: dict[str, tuple[str, str, str]] = {
    "validation": ("dev", "dev.tsv", "audio/dev.tar.gz"),
    "test": ("test", "test.tsv", "audio/test.tar.gz"),
}

# 80 thuật ngữ chuyên ngành (CNTT, tài chính, y học, marketing) dùng để đo chèn nhầm hotwords.
DEFAULT_DISTRACTORS: tuple[str, ...] = (
    # CNTT (20)
    "Kubernetes",
    "Terraform",
    "GraphQL",
    "PostgreSQL",
    "WebAssembly",
    "Microservices",
    "Docker Compose",
    "Prometheus",
    "Grafana",
    "Elasticsearch",
    "Kafka",
    "Redis",
    "OAuth",
    "gRPC",
    "WebSocket",
    "PyTorch",
    "TensorFlow",
    "LangChain",
    "Transformer",
    "Backpropagation",
    # Tài chính (20)
    "EBITDA",
    "Sharpe ratio",
    "Amortization",
    "Derivative",
    "Hedging",
    "Arbitrage",
    "Liquidity",
    "Volatility",
    "Yield curve",
    "Black-Scholes",
    "CAPM",
    "Basel III",
    "Underwriting",
    "Leverage ratio",
    "Discounted cash flow",
    "Securitization",
    "Swap spread",
    "Credit default swap",
    "Monte Carlo simulation",
    "Alpha generation",
    # Y học (20)
    "Anaphylaxis",
    "Glioblastoma",
    "Tachycardia",
    "Bradycardia",
    "Pharmacokinetics",
    "Immunotherapy",
    "Metastasis",
    "Histopathology",
    "Electrocardiogram",
    "Echocardiography",
    "Thrombocytopenia",
    "Hyperlipidemia",
    "Bronchodilator",
    "Corticosteroid",
    "Hemoglobin",
    "Prophylaxis",
    "Biopsy",
    "Epidemiology",
    "Contraindication",
    "Pathogenesis",
    # Marketing (20)
    "Retargeting",
    "Omnichannel",
    "Click-through rate",
    "Conversion funnel",
    "Customer lifetime value",
    "Churn rate",
    "Cohort analysis",
    "Attribution modeling",
    "Programmatic advertising",
    "Lookalike audience",
    "Bounce rate",
    "Upselling",
    "Cross-selling",
    "Lead nurturing",
    "Brand equity",
    "Freemium",
    "Growth hacking",
    "Remarketing",
    "Impression share",
    "Cost per acquisition",
)


@dataclass
class FleursSample:
    id: str
    audio_path: Path
    ref_text: str


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _pkg_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "not-installed"


def _segments_to_text(segments: list[Segment]) -> str:
    parts: list[str] = []
    for seg in segments:
        txt = _nfc(seg.text or "").strip()
        if not txt and seg.words:
            txt = _nfc(" ".join(w.text for w in seg.words if w.text)).strip()
        if txt:
            parts.append(txt)
    return " ".join(parts)


def _read_wav_duration_s(wav_path: Path, fallback_segments: list[Segment] | None = None) -> float:
    try:
        with wave.open(str(wav_path), "rb") as wf:
            rate = wf.getframerate()
            frames = wf.getnframes()
            if rate > 0 and frames > 0:
                return float(frames) / float(rate)
    except (OSError, wave.Error, EOFError):
        pass
    if fallback_segments:
        return max(0.0, max(seg.end for seg in fallback_segments))
    return 0.0


def _compute_corpus_wer(refs: list[str], hyps: list[str]) -> float:
    norm_refs = [_normalize_text(r) for r in refs]
    norm_hyps = [_normalize_text(h) for h in hyps]
    if not norm_refs and not norm_hyps:
        return 0.0
    if not any(norm_refs):
        return 1.0 if any(norm_hyps) else 0.0
    if not any(norm_hyps):
        return 1.0
    return float(jiwer.wer(norm_refs, norm_hyps))


def safe_extract_tar_gz(archive_path: Path, dest_dir: Path) -> None:
    """Giải nén an toàn tệp .tar.gz, chặn path traversal, đường dẫn tuyệt đối và symlink/hardlink."""
    archive = Path(archive_path)
    if not archive.exists() or not archive.is_file():
        raise UserError(
            message_vi=f"Không tìm thấy tệp nén '{archive.name}'.",
            hint_vi="Kiểm tra lại đường dẫn tệp .tar.gz hoặc tải lại bộ dữ liệu FLEURS.",
        )

    dest_resolved = Path(dest_dir).resolve()

    try:
        with tarfile.open(archive, "r:gz") as tf:
            members = tf.getmembers()
            for member in members:
                if member.issym() or member.islnk():
                    raise UserError(
                        message_vi=f"Phát hiện liên kết không an toàn trong tệp nén: '{member.name}'.",
                        hint_vi="Từ chối giải nén tệp .tar.gz chứa symlink hoặc hardlink.",
                    )
                if not (member.isfile() or member.isdir()):
                    raise UserError(
                        message_vi=f"Phát hiện mục đặc biệt không hợp lệ trong tệp nén: '{member.name}'.",
                        hint_vi="Chỉ cho phép tệp thường và thư mục trong tệp nén FLEURS.",
                    )

                raw_name = member.name.replace("\\", "/")
                posix_path = PurePosixPath(raw_name)
                if (
                    not raw_name
                    or raw_name.startswith("/")
                    or posix_path.is_absolute()
                    or ".." in posix_path.parts
                    or ":" in raw_name
                ):
                    raise UserError(
                        message_vi=f"Đường dẫn trong tệp nén không hợp lệ: '{member.name}'.",
                        hint_vi="Từ chối giải nén để tránh ghi tệp ra ngoài thư mục đích.",
                    )

                target = (dest_resolved / raw_name).resolve()
                if target != dest_resolved and not target.is_relative_to(dest_resolved):
                    raise UserError(
                        message_vi=f"Đường dẫn thoát khỏi thư mục đích: '{member.name}'.",
                        hint_vi="Kiểm tra lại tính toàn vẹn của tệp nén FLEURS.",
                    )

            dest_resolved.mkdir(parents=True, exist_ok=True)
            for member in members:
                raw_name = member.name.replace("\\", "/")
                target = (dest_resolved / raw_name).resolve()
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                extracted = tf.extractfile(member)
                if extracted is None:
                    raise UserError(
                        message_vi=f"Không thể đọc nội dung mục '{member.name}' từ tệp nén.",
                        hint_vi="Tệp nén có thể bị hỏng; hãy xóa cache và tải lại.",
                    )
                with extracted, target.open("wb") as out_f:
                    shutil.copyfileobj(extracted, out_f)
    except UserError:
        raise
    except (OSError, tarfile.TarError, EOFError) as exc:
        raise UserError(
            message_vi=f"Không thể giải nén tệp '{archive.name}'.",
            hint_vi="Tệp nén FLEURS bị lỗi hoặc không đúng định dạng tar.gz.",
        ) from exc


def load_fleurs_split(
    split: Literal["validation", "test"],
    cache_dir: Path,
    *,
    max_samples: int | None = None,
    downloader: Callable[..., str | Path] | None = None,
) -> list[FleursSample]:
    """Tải và phân tích phân vùng validation/test của FLEURS vi_vn thành danh sách FleursSample."""
    if split not in _SPLIT_FILES:
        raise UserError(
            message_vi=f"Phân vùng FLEURS không hợp lệ: '{split}'.",
            hint_vi="Chỉ hỗ trợ 'validation' hoặc 'test'.",
        )
    if max_samples is not None and max_samples <= 0:
        raise UserError(
            message_vi=f"Giá trị max_samples phải lớn hơn 0 (nhận {max_samples}).",
            hint_vi="Truyền số nguyên dương cho --max-samples hoặc bỏ trống.",
        )

    split_key, tsv_name, tar_name = _SPLIT_FILES[split]
    cache_root = Path(cache_dir)
    cache_root.mkdir(parents=True, exist_ok=True)

    dl_fn = downloader if downloader is not None else hf_hub_download
    try:
        tsv_path = Path(
            dl_fn(
                repo_id=FLEURS_REPO_ID,
                filename=f"data/vi_vn/{tsv_name}",
                repo_type="dataset",
                cache_dir=str(cache_root),
            )
        )
        tar_path = Path(
            dl_fn(
                repo_id=FLEURS_REPO_ID,
                filename=f"data/vi_vn/{tar_name}",
                repo_type="dataset",
                cache_dir=str(cache_root),
            )
        )
    except UserError:
        raise
    except Exception as exc:
        raise UserError(
            message_vi=f"Không thể tải dữ liệu FLEURS vi_vn ({split}).",
            hint_vi="Kiểm tra kết nối mạng tới Hugging Face hoặc quyền ghi thư mục cache.",
        ) from exc

    extract_dir = cache_root / "vi_vn" / "audio" / split_key
    marker = extract_dir / ".extracted_ok"
    if not marker.exists():
        safe_extract_tar_gz(tar_path, extract_dir)
        marker.write_text("ok\n", encoding="utf-8")

    wav_by_name = {p.name: p for p in extract_dir.rglob("*.wav") if p.is_file()}

    try:
        tsv_text = _nfc(tsv_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise UserError(
            message_vi=f"Không thể đọc tệp TSV '{tsv_path.name}'.",
            hint_vi="Kiểm tra mã hóa UTF-8 và quyền đọc của tệp TSV.",
        ) from exc

    samples: list[FleursSample] = []
    for line_no, raw_line in enumerate(tsv_text.splitlines(), start=1):
        if not raw_line.strip():
            continue
        cols = raw_line.split("\t")
        if len(cols) < 3:
            raise UserError(
                message_vi=f"Dòng {line_no} trong '{tsv_path.name}' thiếu cột bắt buộc.",
                hint_vi="Mỗi dòng TSV FLEURS cần tối thiểu: id, file_name, raw_transcription, transcription.",
            )

        sample_id = cols[0].strip()
        file_name = PurePosixPath(cols[1].strip().replace("\\", "/")).name
        raw_trans = cols[2].strip()
        norm_trans = cols[3].strip() if len(cols) >= 4 else ""
        ref_text = _nfc(raw_trans or norm_trans)

        audio_path = wav_by_name.get(file_name)
        if audio_path is None or not audio_path.exists():
            raise UserError(
                message_vi=f"Thiếu tệp âm thanh '{file_name}' trong phân vùng '{split}'.",
                hint_vi="Xóa thư mục cache giải nén và tải lại tệp nén âm thanh.",
            )

        samples.append(FleursSample(id=sample_id, audio_path=audio_path, ref_text=ref_text))
        if max_samples is not None and len(samples) >= max_samples:
            break

    if not samples:
        raise UserError(
            message_vi=f"Không tìm thấy mẫu hợp lệ nào trong phân vùng '{split}'.",
            hint_vi="Kiểm tra nội dung tệp TSV của FLEURS vi_vn.",
        )

    _LOGGER.info("Loaded FLEURS split=%s num_samples=%d", split, len(samples))
    return samples


def align_hyp_words(
    ref_text: str,
    segments: list[Segment],
) -> list[tuple[str, float | None, bool]]:
    """Căn chỉnh từ mức Word trong segments với bản chuẩn để gán nhãn sai (substitute/insert)."""
    hyp_items: list[tuple[str, float | None]] = []
    for seg in segments:
        for word in seg.words or []:
            norm = _normalize_text(word.text)
            if not norm:
                continue
            for tok in norm.split():
                hyp_items.append((tok, word.probability))

    if not hyp_items:
        return []

    norm_ref = _normalize_text(ref_text)
    hyp_str = " ".join(tok for tok, _ in hyp_items)
    output = jiwer.process_words(norm_ref, hyp_str)

    is_wrong = [False] * len(hyp_items)
    for chunk in output.alignments[0]:
        if chunk.type in ("substitute", "insert"):
            for idx in range(chunk.hyp_start_idx, chunk.hyp_end_idx):
                is_wrong[idx] = True

    return [(tok, prob, is_wrong[idx]) for idx, (tok, prob) in enumerate(hyp_items)]


def evaluate_low_prob_thresholds(
    samples: list[FleursSample],
    predictions: list[list[Segment]],
    thresholds: list[float],
) -> dict[str, Any]:
    """Đánh giá ngưỡng low_prob_threshold qua precision/recall/F1 bắt lỗi và tỷ lệ gắn cờ."""
    if len(samples) != len(predictions):
        raise UserError(
            message_vi="Số lượng mẫu FLEURS và số kết quả ASR không khớp.",
            hint_vi="Đảm bảo predictions có cùng độ dài với danh sách samples.",
        )
    if not thresholds:
        raise UserError(
            message_vi="Danh sách ngưỡng low_prob_threshold đang trống.",
            hint_vi="Cung cấp ít nhất một ngưỡng xác suất trong [0, 1].",
        )

    refs = [s.ref_text for s in samples]
    hyps = [_segments_to_text(segs) for segs in predictions]
    corpus_wer = _compute_corpus_wer(refs, hyps)

    aligned_all: list[tuple[str, float | None, bool]] = []
    for sample, segs in zip(samples, predictions):
        aligned_all.extend(align_hyp_words(sample.ref_text, segs))

    total_words = len(aligned_all)
    rows: list[dict[str, Any]] = []
    for raw_t in thresholds:
        t = float(raw_t)
        tp = fp = fn = tn = 0
        for _, prob, wrong in aligned_all:
            flagged = prob is not None and prob < t
            if flagged and wrong:
                tp += 1
            elif flagged and not wrong:
                fp += 1
            elif not flagged and wrong:
                fn += 1
            else:
                tn += 1

        flagged_words = tp + fp
        wrong_words = tp + fn
        flagged_ratio = (flagged_words / total_words) if total_words > 0 else 0.0
        precision = (tp / flagged_words) if flagged_words > 0 else 0.0
        recall = (tp / wrong_words) if wrong_words > 0 else 0.0
        f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

        rows.append(
            {
                "threshold": t,
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "tn": tn,
                "flagged_words": flagged_words,
                "wrong_words": wrong_words,
                "total_words": total_words,
                "flagged_ratio": round(flagged_ratio, 6),
                "error_precision": round(precision, 6),
                "error_recall": round(recall, 6),
                "error_f1": round(f1, 6),
            }
        )

    eligible = [r for r in rows if float(r["flagged_ratio"]) <= MAX_ACCEPTABLE_FLAGGED_RATIO]
    pool = eligible if eligible else rows
    best = max(
        pool,
        key=lambda r: (float(r["error_f1"]), -float(r["flagged_ratio"]), -float(r["threshold"])),
    )

    return {
        "wer": round(corpus_wer, 6),
        "total_words": total_words,
        "rows": rows,
        "recommended_threshold": float(best["threshold"]),
    }


def filter_absent_distractors(distractors: list[str], refs: list[str]) -> list[str]:
    """Giữ lại các thuật ngữ nhiễu hoàn toàn không xuất hiện (whole-word, không phân biệt hoa/thường) trong refs."""
    norm_refs = [_nfc(r) for r in refs if r]
    kept: list[str] = []
    seen_lower: set[str] = set()

    for raw in distractors:
        cleaned = _nfc(raw).strip()
        if not cleaned:
            continue
        lowered = cleaned.lower()
        if lowered in seen_lower:
            continue
        seen_lower.add(lowered)

        pattern = re.compile(rf"(?<!\w){re.escape(cleaned)}(?!\w)", flags=re.IGNORECASE)
        if any(pattern.search(ref) for ref in norm_refs):
            continue
        kept.append(cleaned)

    return kept


def count_distractor_insertions(hyp_text: str, distractors: list[str]) -> int:
    """Đếm số lần thuật ngữ nhiễu xuất hiện trong hyp_text (khớp cụm dài trước, không chồng lấn)."""
    norm_hyp = _nfc(hyp_text)
    if not norm_hyp or not distractors:
        return 0
    compiled = _compile_terms(distractors, [])
    return sum(_count_terms(norm_hyp, compiled).values())


def _count_hotwords_tokens(backend: ASRBackend, hotwords: str | None) -> int | None:
    """Đếm số token hotwords nếu backend/model cung cấp hf_tokenizer; không ghi nội dung hotwords."""
    tokenizer = (
        getattr(backend, "hf_tokenizer", None)
        or getattr(getattr(backend, "_model", None), "hf_tokenizer", None)
        or getattr(getattr(backend, "model", None), "hf_tokenizer", None)
    )
    if tokenizer is None:
        return None
    if not hotwords or not hotwords.strip():
        return 0
    try:
        encoded = tokenizer.encode(" " + hotwords.strip())
        ids = getattr(encoded, "ids", encoded)
        return len(ids)
    except Exception:
        return None


def evaluate_distractor_hotwords(
    samples: list[FleursSample],
    backend: ASRBackend,
    cfg: Config,
    distractors: list[str],
    counts: tuple[int, ...] = DEFAULT_DISTRACTOR_COUNTS,
    *,
    pipeline: str | None = None,
) -> list[dict[str, Any]]:
    """Chạy quét số lượng hotwords nhiễu (bỏ qua giới hạn cfg) để đo tỷ lệ chèn nhầm và suy giảm WER."""
    active_pipeline = pipeline if pipeline is not None else cfg.asr.main_pipeline
    if active_pipeline not in _VALID_PIPELINES:
        raise UserError(
            message_vi=f"Pipeline ASR '{active_pipeline}' không hợp lệ.",
            hint_vi="Chỉ chấp nhận 'standard' hoặc 'batched'.",
        )
    if not counts:
        raise UserError(
            message_vi="Danh sách mức số lượng hotwords nhiễu đang trống.",
            hint_vi="Cung cấp các mức như 0,10,30,60.",
        )

    refs = [s.ref_text for s in samples]
    absent = filter_absent_distractors(distractors, refs)
    compiled_absent = _compile_terms(absent, [])
    raw_rows: list[dict[str, Any]] = []

    for count in counts:
        if count < 0:
            raise UserError(
                message_vi=f"Số lượng hotwords nhiễu không được âm ({count}).",
                hint_vi="Dùng các số nguyên >= 0.",
            )
        selected = absent[:count] if count > 0 else []
        hw_str = ", ".join(selected) if selected else None
        hw_chars = len(hw_str) if hw_str else 0

        hyps: list[str] = []
        total_audio_s = 0.0
        false_insertions = 0
        affected_utterances = 0

        t0 = time.perf_counter()
        for sample in samples:
            segs = backend.transcribe(
                sample.audio_path,
                initial_prompt=None,
                hotwords=hw_str,
                pipeline=active_pipeline,
            )
            total_audio_s += _read_wav_duration_s(sample.audio_path, segs)
            hyp_text = _segments_to_text(segs)
            hyps.append(hyp_text)

            ins = sum(_count_terms(_nfc(hyp_text), compiled_absent).values())
            false_insertions += ins
            if ins > 0:
                affected_utterances += 1
        elapsed_s = time.perf_counter() - t0

        hw_tokens = _count_hotwords_tokens(backend, hw_str)
        wer_val = _compute_corpus_wer(refs, hyps)
        rtf = (elapsed_s / total_audio_s) if total_audio_s > 0 else 0.0

        _LOGGER.info(
            "Distractor sweep pipeline=%s count=%d actual_terms=%d hotwords_chars=%d hotwords_tokens=%s false_insertions=%d wer=%.6f rtf=%.6f",
            active_pipeline,
            count,
            len(selected),
            hw_chars,
            hw_tokens,
            false_insertions,
            wer_val,
            rtf,
        )

        raw_rows.append(
            {
                "count": int(count),
                "actual_terms": len(selected),
                "hotwords_chars": hw_chars,
                "hotwords_tokens": hw_tokens,
                "false_insertions": false_insertions,
                "affected_utterances": affected_utterances,
                "num_utterances": len(samples),
                "wer": round(wer_val, 6),
                "rtf": round(rtf, 6),
            }
        )

    baseline_row = next((r for r in raw_rows if r["count"] == 0), raw_rows[0])
    base_ins = int(baseline_row["false_insertions"])
    base_wer = float(baseline_row["wer"])

    for row in raw_rows:
        row["delta_insertions"] = int(row["false_insertions"]) - base_ins
        row["delta_wer"] = round(float(row["wer"]) - base_wer, 6)

    return raw_rows


def _transcribe_split_baseline(
    samples: list[FleursSample],
    backend: ASRBackend,
    pipeline: str,
) -> tuple[list[list[Segment]], float]:
    predictions: list[list[Segment]] = []
    total_audio_s = 0.0
    t0 = time.perf_counter()
    for sample in samples:
        segs = _invoke_backend_transcribe(
            backend,
            sample.audio_path,
            initial_prompt=None,
            hotwords=None,
            pipeline=pipeline,
            word_timestamps=True,
        )
        total_audio_s += _read_wav_duration_s(sample.audio_path, segs)
        predictions.append(segs)
    elapsed_s = time.perf_counter() - t0
    rtf = (elapsed_s / total_audio_s) if total_audio_s > 0 else 0.0
    return predictions, round(rtf, 6)


def _render_distractors_table(heading: str, rows: list[dict[str, Any]]) -> list[str]:
    lines: list[str] = [
        "",
        heading,
        "",
        "| Count | Actual Terms | Hotwords Chars | Hotwords Tokens | False Insertions | Δ Insertions | Affected Utterances | WER | Δ WER | RTF |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        tok = r.get("hotwords_tokens")
        tok_cell = str(tok) if tok is not None else "N/A"
        lines.append(
            f"| {r['count']} | {r['actual_terms']} | {r['hotwords_chars']} | {tok_cell} | "
            f"{r['false_insertions']} | {r['delta_insertions']:+d} | "
            f"{r['affected_utterances']}/{r['num_utterances']} | "
            f"{r['wer']:.6f} | {r['delta_wer']:+.6f} | {r['rtf']:.4f} |"
        )
    return lines


def _render_markdown_report(report: dict[str, Any]) -> str:
    meta = report["metadata"]
    val_lp = report["validation"]["low_prob"]
    val_dist = report["validation"]["distractors"]
    test_section = report.get("test")

    lines: list[str] = [
        "# FLEURS `vi_vn` Calibration Report",
        "",
        f"- **Generated (UTC):** {meta['generated_at_utc']}",
        f"- **Model / Backend:** `{meta['backend']}` / `{meta['model']}` (`pipeline={meta['pipeline']}`)",
        f"- **faster-whisper:** `{meta['faster_whisper_version']}`",
        f"- **Validation samples:** {meta['validation_samples']}",
    ]
    if test_section is not None:
        lines.append(f"- **Test samples:** {meta['test_samples']}")

    lines.extend(
        [
            "",
            "## Experiment (a): `low_prob_threshold` Calibration",
            "",
            f"- **Recommended `low_prob_threshold` (validation):** `{val_lp['recommended_threshold']}` "
            f"(maximizes `error_f1` with `flagged_ratio <= {MAX_ACCEPTABLE_FLAGGED_RATIO:.2f}`)",
            f"- **Validation baseline WER:** `{val_lp['wer']:.6f}` (`total_words={val_lp['total_words']}`)",
            "",
            "| Threshold | Flagged Ratio | Error Precision | Error Recall | Error F1 | TP | FP | FN |",
            "|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for r in val_lp["rows"]:
        lines.append(
            f"| {r['threshold']:.2f} | {r['flagged_ratio']:.4f} | {r['error_precision']:.4f} | "
            f"{r['error_recall']:.4f} | {r['error_f1']:.4f} | {r['tp']} | {r['fp']} | {r['fn']} |"
        )

    if test_section is not None:
        test_lp = test_section["low_prob"]
        t_row = test_lp["rows"][0]
        lines.extend(
            [
                "",
                "### Fixed Threshold Evaluation on `test`",
                "",
                f"- **Evaluated threshold:** `{t_row['threshold']:.2f}`",
                f"- **Test baseline WER:** `{test_lp['wer']:.6f}` (`total_words={test_lp['total_words']}`)",
                f"- **Flagged ratio:** `{t_row['flagged_ratio']:.4f}`, "
                f"**Error Precision:** `{t_row['error_precision']:.4f}`, "
                f"**Error Recall:** `{t_row['error_recall']:.4f}`, "
                f"**Error F1:** `{t_row['error_f1']:.4f}`",
            ]
        )

    lines.extend(
        _render_distractors_table(
            "## Experiment (b): Distractor `hotwords` False Insertion Sweep (Validation)",
            val_dist,
        )
    )

    if test_section is not None and test_section.get("distractors") is not None:
        lines.extend(
            _render_distractors_table(
                "### Distractor `hotwords` False Insertion Sweep (`test`)",
                test_section["distractors"],
            )
        )

    lines.extend(
        [
            "",
            "## Methodological Note: Short Sentences vs. Long Lectures",
            "",
            "- FLEURS `vi_vn` utterances are short standalone sentences (`< 30s`), so Whisper decodes each "
            "utterance in a single window without `previous_tokens` conditioning across 30s boundaries.",
            "- Long lecture recordings (`> 30s`) carry `previous_tokens` context across windows and may exhibit "
            "different distractor `hotwords` insertion behavior; re-run Experiment (b) on a long `dev` lecture "
            "before finalizing production `hotwords_max_terms` / `hotwords_max_chars`.",
            "",
        ]
    )
    return "\n".join(lines)


def run_calibration(
    *,
    out_dir: Path,
    cfg: Config | None = None,
    cache_dir: Path | None = None,
    max_samples: int | None = None,
    pipeline: str | None = None,
    thresholds: list[float] | None = None,
    distractor_counts: tuple[int, ...] = DEFAULT_DISTRACTOR_COUNTS,
    distractors: list[str] | None = None,
    skip_test: bool = False,
    run_test_distractors: bool = False,
    backend: ASRBackend | None = None,
    downloader: Callable[..., str | Path] | None = None,
) -> dict[str, Any]:
    """Chạy hiệu chỉnh ngưỡng low_prob (a) và thử nghiệm nhiễu hotwords (b), xuất report.json và report.md."""
    base_cfg = cfg if cfg is not None else load_config()
    active_cfg = copy.deepcopy(base_cfg)
    active_cfg.asr.word_timestamps = True
    active_pipeline = pipeline if pipeline is not None else active_cfg.asr.main_pipeline
    if active_pipeline not in _VALID_PIPELINES:
        raise UserError(
            message_vi=f"Pipeline ASR '{active_pipeline}' không hợp lệ.",
            hint_vi="Chỉ chấp nhận 'standard' hoặc 'batched'.",
        )

    resolved_out_dir = Path(out_dir)
    resolved_out_dir.mkdir(parents=True, exist_ok=True)
    resolved_cache_dir = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR

    active_thresholds = list(thresholds) if thresholds is not None else list(DEFAULT_THRESHOLDS)
    active_distractors = list(distractors) if distractors is not None else list(DEFAULT_DISTRACTORS)
    asr_backend = backend if backend is not None else get_backend(active_cfg)

    val_samples = load_fleurs_split(
        "validation",
        resolved_cache_dir,
        max_samples=max_samples,
        downloader=downloader,
    )
    val_preds, val_rtf = _transcribe_split_baseline(val_samples, asr_backend, active_pipeline)
    val_low_prob = evaluate_low_prob_thresholds(val_samples, val_preds, active_thresholds)
    recommended_threshold = float(val_low_prob["recommended_threshold"])

    val_absent = filter_absent_distractors(active_distractors, [s.ref_text for s in val_samples])
    val_distractor_rows = evaluate_distractor_hotwords(
        val_samples,
        asr_backend,
        active_cfg,
        val_absent,
        counts=distractor_counts,
        pipeline=active_pipeline,
    )

    test_payload: dict[str, Any] | None = None
    test_samples_count = 0
    if not skip_test:
        test_samples = load_fleurs_split(
            "test",
            resolved_cache_dir,
            max_samples=max_samples,
            downloader=downloader,
        )
        test_samples_count = len(test_samples)
        test_preds, test_rtf = _transcribe_split_baseline(test_samples, asr_backend, active_pipeline)
        test_low_prob = evaluate_low_prob_thresholds(test_samples, test_preds, [recommended_threshold])
        test_payload = {
            "baseline_rtf": test_rtf,
            "low_prob": test_low_prob,
        }
        if run_test_distractors:
            test_absent = filter_absent_distractors(active_distractors, [s.ref_text for s in test_samples])
            test_payload["distractors"] = evaluate_distractor_hotwords(
                test_samples,
                asr_backend,
                active_cfg,
                test_absent,
                counts=distractor_counts,
                pipeline=active_pipeline,
            )

    report: dict[str, Any] = {
        "metadata": {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(),
            "dataset": FLEURS_REPO_ID,
            "language": "vi_vn",
            "backend": active_cfg.asr.backend,
            "model": active_cfg.asr.model,
            "pipeline": active_pipeline,
            "faster_whisper_version": _pkg_version("faster-whisper"),
            "validation_samples": len(val_samples),
            "test_samples": test_samples_count,
            "max_acceptable_flagged_ratio": MAX_ACCEPTABLE_FLAGGED_RATIO,
            "short_utterance_note": (
                "FLEURS sentences are short (< 30s) without previous_tokens conditioning; "
                "confirm Experiment (b) distractor behavior on a long dev lecture."
            ),
        },
        "validation": {
            "baseline_rtf": val_rtf,
            "low_prob": val_low_prob,
            "distractors": val_distractor_rows,
        },
        "test": test_payload,
    }

    report_json_path = resolved_out_dir / "report.json"
    report_md_path = resolved_out_dir / "report.md"
    report_json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    report_md_path.write_text(_render_markdown_report(report), encoding="utf-8")

    _LOGGER.info(
        "Calibration complete pipeline=%s recommended_threshold=%.4f validation_wer=%.6f",
        active_pipeline,
        recommended_threshold,
        val_low_prob["wer"],
    )
    return report


def _load_distractors_file(path: Path) -> list[str]:
    target = Path(path)
    if not target.exists() or not target.is_file():
        raise UserError(
            message_vi=f"Không tìm thấy tệp danh sách nhiễu '{target}'.",
            hint_vi="Kiểm tra lại đường dẫn tệp văn bản truyền qua --distractors.",
        )
    try:
        content = _nfc(target.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError) as exc:
        raise UserError(
            message_vi=f"Không thể đọc tệp danh sách nhiễu '{target.name}'.",
            hint_vi="Lưu tệp dưới dạng UTF-8 với mỗi thuật ngữ một dòng.",
        ) from exc

    terms: list[str] = []
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        terms.append(line)
    if not terms:
        raise UserError(
            message_vi=f"Tệp danh sách nhiễu '{target.name}' không có thuật ngữ nào.",
            hint_vi="Thêm ít nhất một thuật ngữ vào tệp hoặc bỏ cờ --distractors để dùng danh sách mặc định.",
        )
    return terms


def _parse_float_list(raw: str) -> list[float]:
    values: list[float] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        try:
            values.append(float(cleaned))
        except ValueError as exc:
            raise UserError(
                message_vi=f"Giá trị ngưỡng không hợp lệ: '{cleaned}'.",
                hint_vi="Truyền các số thực phân tách bằng dấu phẩy, ví dụ: 0.2,0.3,0.5,0.7",
            ) from exc
    if not values:
        raise UserError(
            message_vi="Danh sách ngưỡng trống.",
            hint_vi="Truyền ít nhất một giá trị ngưỡng qua --thresholds.",
        )
    return values


def _parse_int_tuple(raw: str) -> tuple[int, ...]:
    values: list[int] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        try:
            values.append(int(cleaned))
        except ValueError as exc:
            raise UserError(
                message_vi=f"Giá trị số lượng hotwords không hợp lệ: '{cleaned}'.",
                hint_vi="Truyền các số nguyên phân tách bằng dấu phẩy, ví dụ: 0,10,30,60",
            ) from exc
    if not values:
        raise UserError(
            message_vi="Danh sách mức số lượng hotwords nhiễu trống.",
            hint_vi="Truyền ít nhất một số nguyên qua --distractor-counts.",
        )
    return tuple(values)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Hiệu chỉnh ngưỡng low_prob_threshold và đo nhiễu hotwords trên FLEURS vi_vn.",
    )
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR, help="Thư mục lưu report.json và report.md.")
    parser.add_argument("--config", type=Path, default=None, help="Đường dẫn tệp cấu hình YAML.")
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR, help="Thư mục cache dữ liệu FLEURS.")
    parser.add_argument("--max-samples", type=int, default=None, help="Giới hạn số mẫu tối đa mỗi split.")
    parser.add_argument("--pipeline", type=str, default=None, help="Pipeline ASR ('standard' hoặc 'batched').")
    parser.add_argument("--thresholds", type=str, default=None, help="Danh sách ngưỡng cách nhau bởi dấu phẩy.")
    parser.add_argument(
        "--distractor-counts",
        type=str,
        default=None,
        help="Các mức số lượng hotwords nhiễu cách nhau bởi dấu phẩy (mặc định: 0,10,30,60).",
    )
    parser.add_argument("--distractors", type=Path, default=None, help="Tệp .txt chứa danh sách thuật ngữ nhiễu.")
    parser.add_argument("--skip-test", action="store_true", help="Bỏ qua đánh giá trên phân vùng test.")
    parser.add_argument(
        "--run-test-distractors",
        action="store_true",
        help="Chạy thêm thử nghiệm chèn nhầm hotwords nhiễu trên phân vùng test.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        cfg = load_config(args.config)
        thresholds = _parse_float_list(args.thresholds) if args.thresholds is not None else None
        counts = (
            _parse_int_tuple(args.distractor_counts)
            if args.distractor_counts is not None
            else DEFAULT_DISTRACTOR_COUNTS
        )
        distractors = _load_distractors_file(args.distractors) if args.distractors is not None else None

        report = run_calibration(
            out_dir=args.out,
            cfg=cfg,
            cache_dir=args.cache_dir,
            max_samples=args.max_samples,
            pipeline=args.pipeline,
            thresholds=thresholds,
            distractor_counts=counts,
            distractors=distractors,
            skip_test=args.skip_test,
            run_test_distractors=args.run_test_distractors,
        )
        rec_t = report["validation"]["low_prob"]["recommended_threshold"]
        print(
            f"Hoàn tất hiệu chỉnh FLEURS vi_vn (recommended_threshold={rec_t}). "
            f"Báo cáo lưu tại: {Path(args.out).resolve()}"
        )
        return 0
    except UserError as exc:
        print(f"Lỗi: {exc.message_vi}", file=sys.stderr)
        if exc.hint_vi:
            print(f"Gợi ý: {exc.hint_vi}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
