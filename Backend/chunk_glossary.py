"""Phân tích thuật ngữ mức chunk và nén dàn ý slide 4 tầng cho Nguồn 3 (Stage 1)."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import Any

from schemas import SlideEntry

_SLIDE_REF_RE = re.compile(r"\s*s?\s*(\d+)\s*(?:[-–]\s*s?\s*(\d+))?\s*", re.IGNORECASE)
_COMMON_SLIDE_TERM_RATIO_PCT = 60
_OUTLINE_TIERS: tuple[tuple[int, int, int], ...] = (
    (0, 10, 5),
    (1, 10, 3),
    (2, 5, 3),
)


@dataclass
class SlideOutlineResult:
    outline_text: str
    group_map: dict[int, list[int]]
    tier_used: int
    total_slides: int
    outline_hash: str


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_slide_terms_map(slides: list[SlideEntry]) -> dict[int, list[str]]:
    """Giữ nguyên toàn bộ ánh xạ slide_index -> ranked_terms cho Stage 2 (không lọc hay cắt)."""
    return {entry.index: list(entry.ranked_terms) for entry in slides}


def _format_outline_line(header: str, title_words: list[str], terms: list[str]) -> str:
    title = " ".join(_nfc(w).strip() for w in title_words if isinstance(w, str) and w.strip())
    terms_str = ", ".join(terms)
    if title and terms_str:
        return f"{header} {title} | {terms_str}"
    if title:
        return f"{header} {title}"
    if terms_str:
        return f"{header} {terms_str}"
    return header


def _build_tier3_outline(
    ordered_slides: list[SlideEntry],
    filtered_by_idx: dict[int, list[str]],
    max_chars: int,
    total_slides: int,
) -> SlideOutlineResult:
    n_slides = len(ordered_slides)
    for group_size in range(2, max(2, n_slides) + 1):
        lines: list[str] = []
        group_map: dict[int, list[int]] = {}
        for pos in range(0, n_slides, group_size):
            chunk = ordered_slides[pos : pos + group_size]
            a, b = chunk[0].index, chunk[-1].index
            header = f"[S{a}]" if a == b else f"[S{a}-{b}]"

            seen_terms: set[str] = set()
            unique_terms: list[str] = []
            for entry in chunk:
                for term in filtered_by_idx.get(entry.index, ()):
                    key = term.casefold()
                    if key not in seen_terms:
                        seen_terms.add(key)
                        unique_terms.append(term)
                        if len(unique_terms) >= 4:
                            break
                if len(unique_terms) >= 4:
                    break

            lines.append(_format_outline_line(header, chunk[0].title_words[:5], unique_terms))
            indices = list(range(a, b + 1))
            for k in indices:
                group_map[k] = indices

        outline_text = "\n".join(lines)
        if len(outline_text) <= max_chars:
            return SlideOutlineResult(
                outline_text=outline_text,
                group_map=group_map,
                tier_used=3,
                total_slides=total_slides,
                outline_hash=_sha256_text(outline_text),
            )

    # Dự phòng khi max_chars quá nhỏ: giữ đầy đủ dải [S1-N] thay vì cắt mất slide cuối
    a, b = ordered_slides[0].index, ordered_slides[-1].index
    minimal = f"[S{a}]" if a == b else f"[S{a}-{b}]"
    if max_chars <= 0:
        minimal = ""
    elif len(minimal) > max_chars:
        minimal = minimal[:max_chars]
    indices = list(range(a, b + 1))
    return SlideOutlineResult(
        outline_text=minimal,
        group_map={k: indices for k in indices},
        tier_used=3,
        total_slides=total_slides,
        outline_hash=_sha256_text(minimal),
    )


def build_slide_outline(slides: list[SlideEntry], max_chars: int = 3500) -> SlideOutlineResult:
    """Nén dàn ý slide theo 4 tầng sao cho <= max_chars và không bao giờ cắt bỏ các slide cuối."""
    if not slides:
        return SlideOutlineResult(
            outline_text="",
            group_map={},
            tier_used=0,
            total_slides=0,
            outline_hash=_sha256_text(""),
        )

    ordered_slides = sorted(slides, key=lambda s: s.index)
    total_slides = max(s.index for s in ordered_slides)

    common_keys: set[str] = set()
    n_slides = len(ordered_slides)
    if n_slides >= 3:
        doc_freq: Counter[str] = Counter()
        for slide in ordered_slides:
            slide_keys = {
                _nfc(t).strip().casefold()
                for t in slide.ranked_terms
                if isinstance(t, str) and t.strip()
            }
            doc_freq.update(slide_keys)
        common_keys = {
            key
            for key, count in doc_freq.items()
            if count * 100 >= _COMMON_SLIDE_TERM_RATIO_PCT * n_slides
        }

    filtered_by_idx: dict[int, list[str]] = {
        slide.index: [
            _nfc(t).strip()
            for t in slide.ranked_terms
            if isinstance(t, str)
            and t.strip()
            and _nfc(t).strip().casefold() not in common_keys
        ]
        for slide in ordered_slides
    }

    for tier, max_title_words, max_terms in _OUTLINE_TIERS:
        lines = [
            _format_outline_line(
                f"[S{slide.index}]",
                slide.title_words[:max_title_words],
                filtered_by_idx[slide.index][:max_terms],
            )
            for slide in ordered_slides
        ]
        outline_text = "\n".join(lines)
        if len(outline_text) <= max_chars:
            return SlideOutlineResult(
                outline_text=outline_text,
                group_map={},
                tier_used=tier,
                total_slides=total_slides,
                outline_hash=_sha256_text(outline_text),
            )

    return _build_tier3_outline(ordered_slides, filtered_by_idx, max_chars, total_slides)


def verify_slide_refs(
    raw_refs: Any,
    total_slides: int,
    group_map: dict[int, list[int]],
) -> list[int]:
    """Chuẩn hóa, kiểm tra biên [1..total_slides] và bung nhóm nén cho slide_refs từ LLM."""
    if total_slides <= 0 or not raw_refs or isinstance(raw_refs, (str, bytes, dict)):
        return []
    try:
        items = list(raw_refs)
    except TypeError:
        return []

    verified: set[int] = set()
    for item in items:
        if isinstance(item, bool):
            continue
        if isinstance(item, int):
            candidates: tuple[int, ...] | range = (item,) if 1 <= item <= total_slides else ()
        elif isinstance(item, str):
            match = _SLIDE_REF_RE.fullmatch(item)
            if not match:
                continue
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) is not None else start
            if start > end:
                continue
            lo = max(1, start)
            hi = min(total_slides, end)
            candidates = range(lo, hi + 1) if lo <= hi else ()
        else:
            continue

        for idx in candidates:
            mapped = group_map.get(idx)
            if mapped:
                for g in mapped:
                    if isinstance(g, int) and not isinstance(g, bool) and 1 <= g <= total_slides:
                        verified.add(g)
            else:
                verified.add(idx)

    return sorted(verified)
