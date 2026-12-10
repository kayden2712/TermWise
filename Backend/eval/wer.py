"""Tính chỉ số Word Error Rate (WER) cho văn bản tiếng Việt đã chuẩn hóa."""

from __future__ import annotations

import unicodedata

import jiwer


def _normalize_text(text: str) -> str:
    """Chuẩn hóa Unicode NFC, chữ thường, bỏ dấu câu/ký hiệu và gộp khoảng trắng."""
    nfc_lower = unicodedata.normalize("NFC", text).lower()
    cleaned = "".join(
        " " if unicodedata.category(ch)[0] in ("P", "S", "C") else ch
        for ch in nfc_lower
    )
    return " ".join(cleaned.split())


def compute_wer(ref: str, hyp: str) -> float:
    """Tính WER giữa bản chuẩn `ref` và bản dự đoán `hyp`."""
    norm_ref = _normalize_text(ref)
    norm_hyp = _normalize_text(hyp)

    if not norm_ref and not norm_hyp:
        return 0.0
    if not norm_ref or not norm_hyp:
        return 1.0

    return float(jiwer.wer(norm_ref, norm_hyp))
