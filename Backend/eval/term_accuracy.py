"""Tính chỉ số chính xác thuật ngữ trên một từ vựng cố định (NFR-03)."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from typing import Any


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


def _summarize_counts(tp: int, fp: int, fn: int) -> dict[str, int | float]:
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

    return _summarize_counts(tp, fp, fn)


def term_scores_detailed(
    ref: str | None,
    hyp: str,
    entries: list[dict[str, Any]],
) -> dict[str, Any]:
    """Đánh giá chi tiết thuật ngữ theo phân hoạch system/hidden và phát hiện biến thể."""
    merged: dict[str, dict[str, Any]] = {}
    for entry in entries:
        cleaned = unicodedata.normalize("NFC", str(entry["term"])).strip()
        if not cleaned:
            continue
        key = _term_key(cleaned)
        variants = [
            v for v in (unicodedata.normalize("NFC", str(raw)).strip() for raw in entry.get("variants", [])) if v
        ]
        split = entry.get("split")
        domain = str(entry.get("domain", ""))

        if key not in merged:
            merged[key] = {
                "term": cleaned,
                "variants": list(dict.fromkeys(variants)),
                "domain": domain,
                "split": split,
            }
        else:
            rec = merged[key]
            rec["variants"] = list(dict.fromkeys([*rec["variants"], *variants]))
            if not rec["domain"] and domain:
                rec["domain"] = domain
            if rec["split"] is None and split is not None:
                rec["split"] = split

    all_terms = [rec["term"] for rec in merged.values()]
    compiled_terms = _compile_terms(all_terms, [])

    has_ref = ref is not None and ref.strip() != ""
    mode = "count" if has_ref else "presence"

    norm_ref = unicodedata.normalize("NFC", ref) if has_ref and ref is not None else ""
    norm_hyp = unicodedata.normalize("NFC", hyp)

    ref_counts = _count_terms(norm_ref, compiled_terms) if has_ref else Counter()
    hyp_counts = _count_terms(norm_hyp, compiled_terms)

    totals: dict[str, list[int]] = {
        "overall": [0, 0, 0],
        "system": [0, 0, 0],
        "hidden": [0, 0, 0],
    }
    missing_terms: list[dict[str, Any]] = []
    extra_terms: list[dict[str, Any]] = []

    for key, rec in merged.items():
        expected = ref_counts[key] if has_ref else 1
        actual = hyp_counts[key] if has_ref else min(1, hyp_counts[key])

        tp = min(expected, actual)
        fn = max(0, expected - actual)
        fp = max(0, actual - expected)

        totals["overall"][0] += tp
        totals["overall"][1] += fp
        totals["overall"][2] += fn

        split = rec["split"]
        if split in ("system", "hidden"):
            totals[split][0] += tp
            totals[split][1] += fp
            totals[split][2] += fn

        if fn > 0:
            found_variants = [
                var
                for var in rec["variants"]
                if re.search(rf"(?<!\w){re.escape(var)}(?!\w)", norm_hyp, flags=re.IGNORECASE)
            ]
            missing_terms.append(
                {
                    "term": rec["term"],
                    "expected": expected,
                    "actual": actual,
                    "split": split,
                    "found_variants": found_variants,
                }
            )
        if fp > 0:
            extra_terms.append(
                {
                    "term": rec["term"],
                    "expected": expected,
                    "actual": actual,
                    "split": split,
                }
            )

    has_splits = any(rec["split"] in ("system", "hidden") for rec in merged.values())
    return {
        "mode": mode,
        "overall": _summarize_counts(*totals["overall"]),
        "system": _summarize_counts(*totals["system"]) if has_splits else None,
        "hidden": _summarize_counts(*totals["hidden"]) if has_splits else None,
        "missing_terms": missing_terms,
        "extra_terms": extra_terms,
    }
