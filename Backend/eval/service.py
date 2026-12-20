"""Dịch vụ chấm điểm đánh giá L2–L5 và nạp kết quả thực nghiệm C0–C5 an toàn."""

from __future__ import annotations

import csv
import io
import json
import math
import re
import unicodedata
from pathlib import Path
from typing import Any

from errors import UserError
from eval.rouge_vi import rouge_vi
from eval.term_accuracy import term_scores_detailed
from eval.timing import timing_details
from eval.wer import compute_wer
from schemas import Segment

_TAG_RE = re.compile(r"<[^>]+>")
_TS_RE = re.compile(r"^(?:(\d+):)?([0-5]?\d):([0-5]?\d)(?:[.,](\d{1,3}))?$")
_SAFE_RUN_ID_RE = re.compile(r"\A[A-Za-z0-9._-]+\Z")

_TERM_HEADERS = frozenset({"term", "đúng", "thuật ngữ", "correct"})
_VARIANT_HEADERS = frozenset({"variants", "biến thể sai", "biến thể", "wrong_variants"})
_DOMAIN_HEADERS = frozenset({"domain", "lĩnh vực"})
_SPLIT_HEADERS = frozenset({"split", "nhóm"})

_SPLIT_ALIASES = {
    "system": "system",
    "hệ thống": "system",
    "he thong": "system",
    "hidden": "hidden",
    "ẩn": "hidden",
    "an": "hidden",
}


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _strip_bom_and_normalize(raw: str) -> str:
    return _nfc(raw.lstrip("\ufeff")).replace("\r\n", "\n").replace("\r", "\n")


def _clean_cue_text(text: str) -> str:
    return " ".join(_TAG_RE.sub("", _nfc(text)).split())


def _parse_timestamp(raw_ts: str) -> float:
    match = _TS_RE.match(raw_ts.strip())
    if not match:
        raise UserError(
            message_vi="Mốc thời gian phụ đề không đúng định dạng.",
            hint_vi="Hãy dùng định dạng HH:MM:SS,mmm (.srt) hoặc MM:SS.mmm / HH:MM:SS.mmm (.vtt).",
        )
    hours_str, mins_str, secs_str, ms_str = match.groups()
    hours = int(hours_str) if hours_str is not None else 0
    minutes = int(mins_str)
    seconds = int(secs_str)
    ms = int(ms_str.ljust(3, "0")) if ms_str is not None else 0
    return hours * 3600.0 + minutes * 60.0 + seconds + ms / 1000.0


def _parse_json_segments(raw_json: str) -> list[Segment]:
    try:
        data = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise UserError(
            message_vi="Dữ liệu phụ đề JSON không hợp lệ.",
            hint_vi="Hãy cung cấp mảng JSON các đoạn dạng [{start, end, text}].",
        ) from exc

    if not isinstance(data, list) or not data:
        raise UserError(
            message_vi="Phụ đề JSON phải là mảng không rỗng.",
            hint_vi="Mỗi phần tử cần có start, end (giây) và text.",
        )

    segments: list[Segment] = []
    for idx, item in enumerate(data):
        if not isinstance(item, dict):
            raise UserError(
                message_vi="Phần tử phụ đề JSON không đúng cấu trúc đối tượng.",
                hint_vi="Mỗi phần tử cần có dạng {start, end, text}.",
            )
        raw_start = item.get("start")
        raw_end = item.get("end")
        if (
            isinstance(raw_start, bool)
            or isinstance(raw_end, bool)
            or not isinstance(raw_start, (int, float))
            or not isinstance(raw_end, (int, float))
        ):
            raise UserError(
                message_vi="Mốc thời gian start/end trong JSON phải là số.",
                hint_vi="Hãy kiểm tra lại các trường start và end.",
            )
        start = float(raw_start)
        end = float(raw_end)
        if not (math.isfinite(start) and math.isfinite(end)) or start < 0 or end < start:
            raise UserError(
                message_vi="Mốc thời gian trong phụ đề JSON không hợp lệ.",
                hint_vi="Yêu cầu 0 <= start <= end.",
            )
        raw_id = item.get("id")
        seg_id = raw_id if isinstance(raw_id, int) and not isinstance(raw_id, bool) else idx + 1
        raw_text = item.get("text")
        segments.append(
            Segment(
                id=seg_id,
                start=start,
                end=end,
                text=_clean_cue_text("" if raw_text is None else str(raw_text)),
            )
        )
    return segments


def parse_subtitle_text(raw: str) -> list[Segment]:
    """Phân tích phụ đề từ chuỗi .srt, .vtt hoặc mảng JSON thành danh sách Segment."""
    normalized = _strip_bom_and_normalize(raw)
    stripped = normalized.strip()
    if not stripped:
        raise UserError(
            message_vi="Nội dung phụ đề đang trống.",
            hint_vi="Hãy dán hoặc tải lên tệp .srt, .vtt hoặc JSON mảng đoạn.",
        )

    if stripped.startswith("[") or stripped.startswith("{"):
        return _parse_json_segments(stripped)

    blocks = re.split(r"\n\s*\n", stripped)
    segments: list[Segment] = []

    for block in blocks:
        lines = [line.strip() for line in block.split("\n") if line.strip()]
        if not lines:
            continue

        header_upper = lines[0].upper()
        if (
            header_upper == "WEBVTT"
            or header_upper.startswith("WEBVTT ")
            or header_upper.startswith("WEBVTT\t")
            or header_upper == "NOTE"
            or header_upper.startswith("NOTE ")
            or header_upper.startswith("STYLE")
            or header_upper.startswith("REGION")
        ):
            continue

        if "-->" in lines[0]:
            ts_idx = 0
        elif len(lines) >= 2 and "-->" in lines[1]:
            ts_idx = 1
        else:
            raise UserError(
                message_vi="Không nhận dạng được khối phụ đề .srt/.vtt.",
                hint_vi="Mỗi khối phụ đề cần có dòng mốc thời gian chứa '-->' (hoặc dùng mảng JSON).",
            )

        start_part, end_and_settings = lines[ts_idx].split("-->", 1)
        end_tokens = end_and_settings.strip().split()
        if not end_tokens:
            raise UserError(
                message_vi="Thiếu mốc kết thúc trong dòng thời gian phụ đề.",
                hint_vi="Hãy kiểm tra định dạng 'start --> end'.",
            )

        start = _parse_timestamp(start_part)
        end = _parse_timestamp(end_tokens[0])
        if end < start:
            raise UserError(
                message_vi="Mốc kết thúc phụ đề nhỏ hơn mốc bắt đầu.",
                hint_vi="Hãy đảm bảo end >= start ở mọi khối phụ đề.",
            )

        cue_text = _clean_cue_text(" ".join(lines[ts_idx + 1 :]))
        segments.append(
            Segment(
                id=len(segments) + 1,
                start=start,
                end=end,
                text=cue_text,
            )
        )

    if not segments:
        raise UserError(
            message_vi="Không tìm thấy đoạn phụ đề nào trong nội dung đã nhập.",
            hint_vi="Hãy kiểm tra lại định dạng .srt, .vtt hoặc JSON.",
        )

    return segments


def parse_terms_csv(raw: str) -> list[dict[str, Any]]:
    """Phân tích danh sách thuật ngữ L4 từ CSV hỗ trợ tiêu đề tiếng Anh và tiếng Việt."""
    normalized = _strip_bom_and_normalize(raw)
    if not normalized.strip():
        raise UserError(
            message_vi="Nội dung CSV thuật ngữ đang trống.",
            hint_vi="Hãy nhập CSV có cột term/Đúng, variants/Biến thể sai, domain/Lĩnh vực, split/Nhóm.",
        )

    reader = csv.DictReader(io.StringIO(normalized, newline=""))
    if not reader.fieldnames:
        raise UserError(
            message_vi="CSV thuật ngữ thiếu dòng tiêu đề.",
            hint_vi="Hãy thêm dòng tiêu đề (ví dụ: term,variants,domain,split).",
        )

    col_map: dict[str, str] = {}
    clean_headers: list[str] = []
    for raw_col in reader.fieldnames:
        cleaned = _nfc(raw_col).strip()
        clean_headers.append(cleaned)
        lowered = cleaned.lower()
        if lowered in _TERM_HEADERS and "term" not in col_map:
            col_map["term"] = cleaned
        elif lowered in _VARIANT_HEADERS and "variants" not in col_map:
            col_map["variants"] = cleaned
        elif lowered in _DOMAIN_HEADERS and "domain" not in col_map:
            col_map["domain"] = cleaned
        elif lowered in _SPLIT_HEADERS and "split" not in col_map:
            col_map["split"] = cleaned

    reader.fieldnames = clean_headers
    if "term" not in col_map:
        raise UserError(
            message_vi="CSV thuật ngữ thiếu cột 'term' (hoặc 'Đúng').",
            hint_vi="Hãy dùng tiêu đề tiếng Anh (term,variants,domain,split) hoặc tiếng Việt (Đúng,Biến thể sai,Lĩnh vực,Nhóm).",
        )

    entries: list[dict[str, Any]] = []
    for row_idx, row in enumerate(reader, start=2):
        raw_values = [
            _nfc(str(row.get(col) or "")).strip()
            for col in col_map.values()
        ]
        if all(not val for val in raw_values):
            continue

        term = _nfc(str(row.get(col_map["term"]) or "")).strip()
        if not term:
            raise UserError(
                message_vi=f"Dòng {row_idx} trong CSV bị thiếu giá trị thuật ngữ.",
                hint_vi="Hãy điền cột term/Đúng hoặc xóa dòng trống.",
            )

        raw_variants = _nfc(str(row.get(col_map["variants"]) or "")).strip() if "variants" in col_map else ""
        variants = list(
            dict.fromkeys(
                part.strip()
                for part in re.split(r"[;|]", raw_variants)
                if part.strip()
            )
        )

        domain = _nfc(str(row.get(col_map["domain"]) or "")).strip() if "domain" in col_map else ""

        raw_split = _nfc(str(row.get(col_map["split"]) or "")).strip().lower() if "split" in col_map else ""
        split = _SPLIT_ALIASES.get(raw_split, raw_split or None)

        entries.append(
            {
                "term": term,
                "variants": variants,
                "domain": domain,
                "split": split,
            }
        )

    if not entries:
        raise UserError(
            message_vi="CSV thuật ngữ không có dòng dữ liệu nào.",
            hint_vi="Hãy thêm ít nhất một thuật ngữ vào tệp CSV.",
        )

    return entries


def _parse_toc_start(raw_start: Any) -> float:
    if raw_start is None:
        return 0.0
    if isinstance(raw_start, bool) or not isinstance(raw_start, (int, float)):
        raise UserError(
            message_vi="Mốc thời gian mục lục L5 phải là số hợp lệ.",
            hint_vi="Hãy kiểm tra trường 'start' (giây, >= 0) trong từng mục lục.",
        )
    start = float(raw_start)
    if not math.isfinite(start) or start < 0.0:
        raise UserError(
            message_vi="Mốc thời gian mục lục L5 không hợp lệ.",
            hint_vi="Trường 'start' phải là số hữu hạn >= 0.",
        )
    return start


def score_toc(
    ref_toc: list[dict[str, Any]],
    hyp_toc: list[dict[str, Any]],
) -> dict[str, Any]:
    """Chấm điểm mục lục L5 bằng khớp tham lam theo (ROUGE-L - 0.002 * lệch thời gian)."""
    norm_ref = [
        (
            _parse_toc_start(item.get("start")),
            _nfc(str(item.get("title") or "")).strip(),
        )
        for item in ref_toc
    ]
    norm_hyp = [
        (
            _parse_toc_start(item.get("start")),
            _nfc(str(item.get("title") or "")).strip(),
        )
        for item in hyp_toc
    ]

    if not norm_ref and not norm_hyp:
        return {
            "ref_count": 0,
            "hyp_count": 0,
            "avg_time_error_s": 0.0,
            "title_rouge1": 1.0,
            "title_rougeL": 1.0,
            "matches": [],
        }
    if not norm_ref or not norm_hyp:
        return {
            "ref_count": len(norm_ref),
            "hyp_count": len(norm_hyp),
            "avg_time_error_s": None,
            "title_rouge1": 0.0,
            "title_rougeL": 0.0,
            "matches": [],
        }

    matches: list[dict[str, Any]] = []
    total_time_error = 0.0
    total_rouge1 = 0.0
    total_rougeL = 0.0

    for ref_idx, (ref_start, ref_title) in enumerate(norm_ref):

        best_key: tuple[float, float, float] | None = None
        best_match: dict[str, Any] | None = None

        for hyp_idx, (hyp_start, hyp_title) in enumerate(norm_hyp):
            title_scores = rouge_vi(ref_title, hyp_title)
            time_err = abs(ref_start - hyp_start)
            combined = title_scores["rougeL"] - 0.002 * time_err
            candidate_key = (combined, -time_err, title_scores["rouge1"])

            if best_key is None or candidate_key > best_key:
                best_key = candidate_key
                best_match = {
                    "ref_index": ref_idx,
                    "hyp_index": hyp_idx,
                    "ref_start": ref_start,
                    "hyp_start": hyp_start,
                    "time_error_s": time_err,
                    "ref_title": ref_title,
                    "hyp_title": hyp_title,
                    "title_rouge1": title_scores["rouge1"],
                    "title_rougeL": title_scores["rougeL"],
                }

        assert best_match is not None
        matches.append(best_match)
        total_time_error += best_match["time_error_s"]
        total_rouge1 += best_match["title_rouge1"]
        total_rougeL += best_match["title_rougeL"]

    count = len(ref_toc)
    return {
        "ref_count": count,
        "hyp_count": len(hyp_toc),
        "avg_time_error_s": total_time_error / count,
        "title_rouge1": total_rouge1 / count,
        "title_rougeL": total_rougeL / count,
        "matches": matches,
    }


def _join_segments_text(segments: list[Segment] | None) -> str:
    if not segments:
        return ""
    return " ".join(_nfc(seg.text).strip() for seg in segments if seg.text and seg.text.strip())


def score_single_evaluation(
    *,
    hyp_text: str | None = None,
    hyp_segments: list[Segment] | None = None,
    hyp_summary: str | None = None,
    hyp_toc: list[dict[str, Any]] | None = None,
    ref_text: str | None = None,
    ref_segments: list[Segment] | None = None,
    ref_terms: list[dict[str, Any]] | None = None,
    ref_summary: str | None = None,
    ref_toc: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Chấm điểm một phiên/bài giảng trên các tầng L2–L5 và sinh cảnh báo chuẩn nhãn."""
    effective_hyp_text = _nfc(hyp_text).strip() if hyp_text and _nfc(hyp_text).strip() else _join_segments_text(hyp_segments)
    effective_ref_text = _nfc(ref_text).strip() if ref_text and _nfc(ref_text).strip() else _join_segments_text(ref_segments)
    norm_hyp_summary = _nfc(hyp_summary).strip() if hyp_summary else ""
    norm_ref_summary = _nfc(ref_summary).strip() if ref_summary else ""

    has_any_hyp = bool(effective_hyp_text or hyp_segments or norm_hyp_summary or hyp_toc)
    if not has_any_hyp:
        raise UserError(
            message_vi="Thiếu dữ liệu đầu ra của hệ thống để chấm điểm.",
            hint_vi="Hãy chọn một phiên đã xử lý hoặc nhập văn bản/phụ đề/tóm tắt đầu ra.",
        )

    has_any_ref = bool(effective_ref_text or ref_segments or ref_terms or norm_ref_summary or ref_toc)
    if not has_any_ref:
        raise UserError(
            message_vi="Chưa có nhãn chuẩn nào để chấm điểm.",
            hint_vi="Hãy nhập ít nhất một loại nhãn chuẩn (L2 văn bản, L3 phụ đề, L4 thuật ngữ, hoặc L5 tóm tắt/mục lục).",
        )

    label_warnings: list[str] = []

    # L2: WER
    wer: float | None = None
    if effective_ref_text and effective_hyp_text:
        wer = compute_wer(effective_ref_text, effective_hyp_text)

    # L4: Thuật ngữ
    terms: dict[str, Any] | None = None
    if ref_terms:
        if len(ref_terms) < 20 or len(ref_terms) > 40:
            label_warnings.append(
                f"Danh sách thuật ngữ L4 có {len(ref_terms)} mục (chuẩn khuyến nghị 20–40 thuật ngữ)."
            )
        system_count = sum(1 for item in ref_terms if item.get("split") == "system")
        hidden_count = sum(1 for item in ref_terms if item.get("split") == "hidden")
        split_total = system_count + hidden_count
        if split_total > 0 and min(system_count, hidden_count) / split_total < 0.4:
            label_warnings.append(
                f"Tỉ lệ phân hoạch L4 bị lệch ({system_count} system / {hidden_count} hidden; khuyến nghị mỗi nhóm tối thiểu 40%)."
            )
        if effective_hyp_text:
            if not effective_ref_text:
                label_warnings.append(
                    "Không có văn bản chuẩn L2 nên L4 chấm theo chế độ có mặt (presence-only), không tính tần suất lặp."
                )
            terms = term_scores_detailed(effective_ref_text or None, effective_hyp_text, ref_terms)

    # L3: Độ lệch mốc thời gian phụ đề
    timing: dict[str, Any] | None = None
    if ref_segments:
        if len(ref_segments) < 30:
            label_warnings.append(
                f"Nhãn phụ đề L3 có {len(ref_segments)} đoạn (khuyến nghị tối thiểu 30 đoạn để đánh giá độ lệch ổn định)."
            )
        if hyp_segments:
            timing = timing_details(ref_segments, hyp_segments)
        else:
            label_warnings.append(
                "Không có mốc thời gian phụ đề đầu ra để chấm L3 (cần session hoặc tệp .srt/.vtt)."
            )

    # L5: Tóm tắt & Mục lục
    summary: dict[str, Any] | None = None
    if norm_ref_summary or ref_toc:
        overall_rouge: dict[str, float] | None = None
        if norm_ref_summary:
            ref_word_count = len(norm_ref_summary.split())
            if ref_word_count < 100 or ref_word_count > 1500:
                label_warnings.append(
                    f"Tóm tắt chuẩn L5 có {ref_word_count} từ (chuẩn khuyến nghị 100–1500 từ)."
                )
            if norm_hyp_summary:
                overall_rouge = rouge_vi(norm_ref_summary, norm_hyp_summary)
            else:
                label_warnings.append(
                    "Phiên chưa có tóm tắt đầu ra (use_summary=false) hoặc chưa nhập tóm tắt hệ thống."
                )

        toc_result: dict[str, Any] | None = None
        if ref_toc:
            if len(ref_toc) < 5 or len(ref_toc) > 10:
                label_warnings.append(
                    f"Mục lục chuẩn L5 có {len(ref_toc)} mục (chuẩn khuyến nghị 5–10 mục)."
                )
            if hyp_toc:
                toc_result = score_toc(ref_toc, hyp_toc)
            else:
                label_warnings.append(
                    "Phiên chưa có mục lục đầu ra (use_summary=false) hoặc chưa nhập mục lục hệ thống."
                )

        summary = {
            "overall_rouge": overall_rouge,
            "toc": toc_result,
        }

    return {
        "wer": wer,
        "terms": terms,
        "timing": timing,
        "summary": summary,
        "label_warnings": label_warnings,
    }


def _validate_run_id(run_id: str) -> None:
    if (
        not run_id
        or run_id in {".", ".."}
        or ".." in run_id
        or not _SAFE_RUN_ID_RE.match(run_id)
    ):
        raise UserError(
            message_vi="Mã lần chạy thực nghiệm không hợp lệ.",
            hint_vi="Mã chỉ được chứa chữ cái, chữ số, '.', '_' hoặc '-' và không được chứa '..'.",
        )


def _resolve_results_file(results_dir: Path, run_id: str) -> Path:
    _validate_run_id(run_id)
    resolved_root = results_dir.resolve()
    candidate = (results_dir / "results.json") if run_id == "root" else (results_dir / run_id / "results.json")
    resolved_candidate = candidate.resolve()
    if not resolved_candidate.is_relative_to(resolved_root):
        raise UserError(
            message_vi="Đường dẫn kết quả thực nghiệm không hợp lệ.",
            hint_vi="Không cho phép truy cập tệp nằm ngoài thư mục kết quả.",
        )
    return resolved_candidate


def _extract_run_summary(run_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    configs = metadata.get("configs")
    if not isinstance(configs, list):
        summary_rows = payload.get("summary_rows")
        configs = (
            [str(row["config"]) for row in summary_rows if isinstance(row, dict) and row.get("config")]
            if isinstance(summary_rows, list)
            else []
        )
    return {
        "run_id": run_id,
        "created_at": metadata.get("created_at"),
        "split": metadata.get("split"),
        "num_items": metadata.get("num_items"),
        "configs": [str(c) for c in configs],
    }


def list_experiment_runs(results_dir: Path) -> list[dict[str, Any]]:
    """Liệt kê các lần chạy thực nghiệm hợp lệ có tệp results.json trong thư mục kết quả."""
    if not results_dir.is_dir():
        return []

    resolved_root = results_dir.resolve()
    candidates: list[tuple[str, Path]] = []

    root_file = results_dir / "results.json"
    if root_file.is_file() and root_file.resolve().is_relative_to(resolved_root):
        candidates.append(("root", root_file.resolve()))

    for child in sorted(results_dir.iterdir(), key=lambda p: p.name):
        if not child.is_dir() or child.name == "root":
            continue
        try:
            resolved_file = _resolve_results_file(results_dir, child.name)
        except UserError:
            continue
        if resolved_file.is_file():
            candidates.append((child.name, resolved_file))

    runs: list[dict[str, Any]] = []
    for run_id, json_path in candidates:
        try:
            payload = json.loads(json_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        runs.append(_extract_run_summary(run_id, payload))

    runs.sort(key=lambda r: (str(r.get("created_at") or ""), r["run_id"]), reverse=True)
    return runs


def load_experiment_run(results_dir: Path, run_id: str) -> dict[str, Any]:
    """Nạp nội dung results.json của một lần chạy thực nghiệm sau khi kiểm tra an toàn đường dẫn."""
    resolved_file = _resolve_results_file(results_dir, run_id)
    if not resolved_file.is_file():
        raise UserError(
            message_vi=f"Không tìm thấy kết quả thực nghiệm cho '{run_id}'.",
            hint_vi="Hãy kiểm tra lại mã lần chạy hoặc chạy thực nghiệm C0–C5 trước.",
        )

    try:
        payload = json.loads(resolved_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise UserError(
            message_vi=f"Không thể đọc tệp kết quả thực nghiệm '{run_id}'.",
            hint_vi="Hãy kiểm tra định dạng JSON hợp lệ của tệp results.json.",
        ) from exc

    if not isinstance(payload, dict):
        raise UserError(
            message_vi=f"Tệp kết quả thực nghiệm '{run_id}' không đúng cấu trúc JSON đối tượng.",
            hint_vi="Hãy tạo lại tệp results.json từ pipeline thực nghiệm.",
        )
    return payload
