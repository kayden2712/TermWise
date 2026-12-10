"""Tính chỉ số chính xác thuật ngữ trên một từ vựng cố định (NFR-03)."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter


def _is_case_sensitive_acronym(term: str) -> bool:
    """Giữ phân biệt hoa/thường cho từ viết tắt ASCII toàn chữ hoa (ví dụ AI vs Ai)."""
    return term.isascii() and term.isupper() and any(ch.isalpha() for ch in term)


def _term_key(term: str) -> str:
    """Tạo khóa chuẩn hóa cho thuật ngữ: giữ nguyên từ viết tắt toàn hoa, hạ chữ phần còn lại."""
    return term if _is_case_sensitive_acronym(term) else term.lower()


def _compile_terms(
    vocabulary: list[str],
    gold: list[str],
) -> list[tuple[str, re.Pattern[str]]]:
    """Biên dịch danh sách thuật ngữ theo thứ tự độ dài giảm dần để khớp cụm dài trước."""
    rep_by_key: dict[str, str] = {}
    for raw in [*vocabulary, *gold]:
        cleaned = unicodedata.normalize("NFC", raw).strip()
        if not cleaned:
            continue
        key = _term_key(cleaned)
        if key not in rep_by_key:
            rep_by_key[key] = cleaned

    ordered = sorted(rep_by_key.items(), key=lambda item: (-len(item[1]), item[1]))
    compiled: list[tuple[str, re.Pattern[str]]] = []
    for key, rep in ordered:
        flags = 0 if _is_case_sensitive_acronym(rep) else re.IGNORECASE
        pattern = re.compile(rf"(?<!\w){re.escape(rep)}(?!\w)", flags=flags)
        compiled.append((key, pattern))
    return compiled


def _count_terms(
    text: str,
    compiled_terms: list[tuple[str, re.Pattern[str]]],
) -> Counter[str]:
    """Đếm số lần xuất hiện không chồng lấn của từng thuật ngữ trong văn bản."""
    counts: Counter[str] = Counter()
    if not text:
        return counts

    occupied = [False] * len(text)
    for key, pattern in compiled_terms:
        for match in pattern.finditer(text):
            start, end = match.span()
            if any(occupied[start:end]):
                continue
            for idx in range(start, end):
                occupied[idx] = True
            counts[key] += 1
    return counts


def term_scores(
    ref: str,
    hyp: str,
    gold: list[str],
    vocabulary: list[str],
) -> dict[str, int | float]:
    """Đánh giá thuật ngữ đúng/thiếu/thừa giữa `hyp` và `gold` trên cùng `vocabulary`."""
    norm_ref = unicodedata.normalize("NFC", ref)
    norm_hyp = unicodedata.normalize("NFC", hyp)

    compiled_terms = _compile_terms(vocabulary, gold)
    gold_counts: Counter[str] = Counter()
    for raw in gold:
        cleaned = unicodedata.normalize("NFC", raw).strip()
        if cleaned:
            gold_counts[_term_key(cleaned)] += 1

    ref_counts = _count_terms(norm_ref, compiled_terms)
    hyp_counts = _count_terms(norm_hyp, compiled_terms)

    all_keys = {key for key, _ in compiled_terms} | set(gold_counts.keys())
    tp = 0
    fp = 0
    fn = 0

    for key in all_keys:
        expected = max(gold_counts[key], ref_counts[key]) if gold_counts[key] > 0 else 0
        actual = hyp_counts[key]
        tp += min(expected, actual)
        fn += max(0, expected - actual)
        fp += max(0, actual - expected)

    wrong = fn + fp
    precision = tp / (tp + fp) if (tp + fp) > 0 else (1.0 if fn == 0 else 0.0)
    recall = tp / (tp + fn) if (tp + fn) > 0 else (1.0 if fp == 0 else 0.0)
    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

    return {
        "wrong": wrong,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "tp": tp,
        "fp": fp,
        "fn": fn,
    }
