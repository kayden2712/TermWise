"""Tính sai số lệch mốc thời gian trung bình (giây) giữa các đoạn ref và hyp."""

from __future__ import annotations

import unicodedata
from difflib import SequenceMatcher
from typing import Any

from schemas import Segment


def _normalize_segment_text(text: str) -> str:
    """Chuẩn hóa NFC, chữ thường và khoảng trắng để so khớp nội dung đoạn."""
    return " ".join(unicodedata.normalize("NFC", text).lower().split())


def _drift_status(drift_s: float) -> str:
    if drift_s < 0.2:
        return "good"
    if drift_s < 0.5:
        return "pass"
    return "fail"


def timing_details(ref: list[Segment], hyp: list[Segment]) -> dict[str, Any]:
    """Tính chi tiết độ lệch mốc thời gian từng đoạn và tỉ lệ đạt ngưỡng."""
    if not ref and not hyp:
        return {
            "avg_error_s": 0.0,
            "max_error_s": 0.0,
            "within_0_2s_ratio": 1.0,
            "within_0_5s_ratio": 1.0,
            "num_segments": 0,
            "status": "good",
            "segments": [],
        }
    if not ref or not hyp:
        return {
            "avg_error_s": float("inf"),
            "max_error_s": float("inf"),
            "within_0_2s_ratio": 0.0,
            "within_0_5s_ratio": 0.0,
            "num_segments": len(ref),
            "status": "fail",
            "segments": [],
        }

    norm_hyp = [_normalize_segment_text(seg.text) for seg in hyp]
    segments: list[dict[str, Any]] = []
    total_drift = 0.0
    max_drift = 0.0
    within_0_2 = 0
    within_0_5 = 0

    for index, ref_seg in enumerate(ref):
        ref_text = _normalize_segment_text(ref_seg.text)
        ref_mid = (ref_seg.start + ref_seg.end) / 2.0

        best_score: tuple[float, float, float] | None = None
        best_drift = 0.0
        best_hyp = hyp[0]

        for hyp_seg, hyp_text in zip(hyp, norm_hyp):
            sim = SequenceMatcher(None, ref_text, hyp_text).ratio()
            hyp_mid = (hyp_seg.start + hyp_seg.end) / 2.0
            mid_diff = abs(ref_mid - hyp_mid)
            drift = (abs(ref_seg.start - hyp_seg.start) + abs(ref_seg.end - hyp_seg.end)) / 2.0

            candidate_score = (sim - 0.01 * mid_diff, -mid_diff, -drift)
            if best_score is None or candidate_score > best_score:
                best_score = candidate_score
                best_drift = drift
                best_hyp = hyp_seg

        total_drift += best_drift
        if best_drift > max_drift:
            max_drift = best_drift
        if best_drift < 0.2:
            within_0_2 += 1
        if best_drift < 0.5:
            within_0_5 += 1

        segments.append(
            {
                "index": index,
                "ref_start": ref_seg.start,
                "ref_end": ref_seg.end,
                "hyp_start": best_hyp.start,
                "hyp_end": best_hyp.end,
                "drift_s": best_drift,
                "status": _drift_status(best_drift),
                "ref_text": ref_seg.text,
                "hyp_text": best_hyp.text,
            }
        )

    num_segments = len(ref)
    avg_error_s = total_drift / num_segments
    return {
        "avg_error_s": avg_error_s,
        "max_error_s": max_drift,
        "within_0_2s_ratio": within_0_2 / num_segments,
        "within_0_5s_ratio": within_0_5 / num_segments,
        "num_segments": num_segments,
        "status": _drift_status(avg_error_s),
        "segments": segments,
    }


def timing_error(ref: list[Segment], hyp: list[Segment]) -> float:
    """Tính trung bình (|ref.start - hyp.start| + |ref.end - hyp.end|) / 2 theo giây."""
    return float(timing_details(ref, hyp)["avg_error_s"])
