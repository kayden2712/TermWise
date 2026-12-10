"""Tính sai số lệch mốc thời gian trung bình (giây) giữa các đoạn ref và hyp."""

from __future__ import annotations

import unicodedata
from difflib import SequenceMatcher

from schemas import Segment


def _normalize_segment_text(text: str) -> str:
    """Chuẩn hóa NFC, chữ thường và khoảng trắng để so khớp nội dung đoạn."""
    return " ".join(unicodedata.normalize("NFC", text).lower().split())


def timing_error(ref: list[Segment], hyp: list[Segment]) -> float:
    """Tính trung bình (|ref.start - hyp.start| + |ref.end - hyp.end|) / 2 theo giây."""
    if not ref and not hyp:
        return 0.0
    if not ref or not hyp:
        return float("inf")

    norm_hyp = [_normalize_segment_text(seg.text) for seg in hyp]
    total_drift = 0.0

    for ref_seg in ref:
        ref_text = _normalize_segment_text(ref_seg.text)
        ref_mid = (ref_seg.start + ref_seg.end) / 2.0

        best_score: tuple[float, float, float] | None = None
        best_drift = 0.0

        for hyp_seg, hyp_text in zip(hyp, norm_hyp):
            sim = SequenceMatcher(None, ref_text, hyp_text).ratio()
            hyp_mid = (hyp_seg.start + hyp_seg.end) / 2.0
            mid_diff = abs(ref_mid - hyp_mid)
            drift = (abs(ref_seg.start - hyp_seg.start) + abs(ref_seg.end - hyp_seg.end)) / 2.0

            candidate_score = (sim - 0.01 * mid_diff, -mid_diff, -drift)
            if best_score is None or candidate_score > best_score:
                best_score = candidate_score
                best_drift = drift

        total_drift += best_drift

    return total_drift / len(ref)
