"""Tính ROUGE-1 và ROUGE-L cho tiếng Việt bằng bộ tách từ underthesea."""

from __future__ import annotations

import unicodedata
from collections import Counter

from underthesea import word_tokenize


def _tokenize_vi(text: str) -> list[str]:
    """Chuẩn hóa NFC, chữ thường, bỏ dấu câu rồi tách từ tiếng Việt bằng underthesea."""
    nfc_lower = unicodedata.normalize("NFC", text).lower()
    cleaned = "".join(
        " " if unicodedata.category(ch)[0] in ("P", "S", "C") else ch
        for ch in nfc_lower
    )
    normalized = " ".join(cleaned.split())
    if not normalized:
        return []
    tokens = word_tokenize(normalized)
    return [tok.strip() for tok in tokens if tok and tok.strip()]


def _lcs_length(a: list[str], b: list[str]) -> int:
    """Tính độ dài dãy con chung dài nhất (LCS) giữa hai danh sách token."""
    if len(a) < len(b):
        a, b = b, a
    prev = [0] * (len(b) + 1)
    for tok_a in a:
        curr = [0] * (len(b) + 1)
        for j, tok_b in enumerate(b, start=1):
            if tok_a == tok_b:
                curr[j] = prev[j - 1] + 1
            else:
                curr[j] = prev[j] if prev[j] >= curr[j - 1] else curr[j - 1]
        prev = curr
    return prev[-1]


def _f1_from_overlap(overlap: int, ref_len: int, hyp_len: int) -> float:
    """Tính F1 từ số token trùng khớp và độ dài tham chiếu/dự đoán."""
    precision = overlap / hyp_len
    recall = overlap / ref_len
    if precision + recall == 0.0:
        return 0.0
    return 2.0 * precision * recall / (precision + recall)


def rouge_vi(ref: str, hyp: str) -> dict[str, float]:
    """Tính ROUGE-1 và ROUGE-L (F1) trên danh sách từ tiếng Việt từ underthesea."""
    ref_tokens = _tokenize_vi(ref)
    hyp_tokens = _tokenize_vi(hyp)

    if not ref_tokens and not hyp_tokens:
        return {"rouge1": 1.0, "rougeL": 1.0}
    if not ref_tokens or not hyp_tokens:
        return {"rouge1": 0.0, "rougeL": 0.0}

    ref_counts = Counter(ref_tokens)
    hyp_counts = Counter(hyp_tokens)
    unigram_overlap = sum(min(ref_counts[tok], hyp_counts[tok]) for tok in ref_counts)
    lcs_len = _lcs_length(ref_tokens, hyp_tokens)

    return {
        "rouge1": _f1_from_overlap(unigram_overlap, len(ref_tokens), len(hyp_tokens)),
        "rougeL": _f1_from_overlap(lcs_len, len(ref_tokens), len(hyp_tokens)),
    }
