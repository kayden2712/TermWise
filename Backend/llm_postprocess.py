"""Hậu xử lý Luồng 1 bằng LLM (phụ đề) và kiểm tra ràng buộc (FR-10, FR-22, FR-23, FR-25, FR-27, NFR-07, NFR-13)."""

from __future__ import annotations

import json
import math
import re
import unicodedata
from typing import Any

from rapidfuzz import fuzz

from config import Config
from glossary import strip_diacritics
from llm_client import LLMClient
from schemas import Segment, Term

_BATCH_MAX_SEGMENTS = 20
_BATCH_MAX_CHARS = 3500
_MIN_FUZZY_TERM_LEN = 5
_SELECT_TERM_THRESHOLD = 72.0

_EDGE_PUNCT = ".,!?;:\"'()[]{}«»…“”‘’"
_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)

_VI_UNITS: dict[str, int] = {
    "không": 0,
    "một": 1,
    "mốt": 1,
    "hai": 2,
    "ba": 3,
    "bốn": 4,
    "tư": 4,
    "năm": 5,
    "lăm": 5,
    "nhăm": 5,
    "sáu": 6,
    "bảy": 7,
    "bẩy": 7,
    "tám": 8,
    "chín": 9,
}
_VI_SCALES: dict[str, int] = {
    "nghìn": 1_000,
    "ngàn": 1_000,
    "triệu": 1_000_000,
    "tỷ": 1_000_000_000,
    "tỉ": 1_000_000_000,
}
_VI_STRUCTURAL_KEYWORDS = (
    set(_VI_SCALES)
    | {"mười", "mươi", "trăm", "linh", "lẻ", "lăm", "nhăm", "mốt", "phẩy", "rưỡi"}
)


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _tokenize_words(text: str) -> list[str]:
    tokens: list[str] = []
    for raw in _nfc(text).split():
        cleaned = raw.strip(_EDGE_PUNCT)
        if cleaned and any(ch.isalnum() for ch in cleaned):
            tokens.append(cleaned)
    return tokens


def _tokenize_norm_words(text: str) -> list[str]:
    norm = strip_diacritics(text).lower()
    tokens: list[str] = []
    for raw in norm.split():
        cleaned = raw.strip(_EDGE_PUNCT)
        if cleaned and any(ch.isalnum() for ch in cleaned):
            tokens.append(cleaned)
    return tokens


def _count_subsequence(haystack: list[str], needle: list[str]) -> int:
    if not needle or len(needle) > len(haystack):
        return 0
    count = 0
    i = 0
    n = len(needle)
    while i <= len(haystack) - n:
        if haystack[i : i + n] == needle:
            count += 1
            i += n
        else:
            i += 1
    return count


def _contains_subsequence(haystack: list[str], needle: list[str]) -> bool:
    return _count_subsequence(haystack, needle) > 0


def select_terms(text: str, terms: list[Term], limit: int = 60) -> list[Term]:
    """Chọn tối đa `limit` thuật ngữ liên quan nhất tới `text` bằng khớp không dấu và rapidfuzz."""
    if limit <= 0 or not terms:
        return []

    text_words = _tokenize_norm_words(text)
    if not text_words:
        return []

    scored: list[tuple[float, int, Term]] = []
    for idx, term in enumerate(terms):
        patterns: list[str] = [term.term, *term.variants]
        if term.vi_equivalent:
            patterns.append(term.vi_equivalent)

        best_score = 0.0
        for raw_pat in patterns:
            pat_words = _tokenize_norm_words(raw_pat)
            if not pat_words:
                continue
            pat_joined = " ".join(pat_words)

            if _contains_subsequence(text_words, pat_words):
                score = 100.0 + min(len(pat_joined), 40) * 0.01
                if score > best_score:
                    best_score = score
                continue

            if len(pat_joined) < _MIN_FUZZY_TERM_LEN:
                continue

            w_len = len(pat_words)
            window_sizes = {w_len}
            if w_len > 1:
                window_sizes.add(w_len - 1)
                window_sizes.add(w_len + 1)

            for size in window_sizes:
                if size > len(text_words):
                    continue
                for start in range(len(text_words) - size + 1):
                    candidate = " ".join(text_words[start : start + size])
                    ratio = float(fuzz.ratio(pat_joined, candidate))
                    if ratio > best_score:
                        best_score = ratio

        if best_score >= _SELECT_TERM_THRESHOLD:
            scored.append((best_score, idx, term))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [item[2] for item in scored[:limit]]


def _parse_vi_under_1000(
    tokens: list[str], idx: int, allow_linh: bool = False
) -> tuple[int, int, bool] | None:
    """Đọc một nhóm số < 1000. Trả về (giá trị, vị trí kế tiếp, có dùng từ cấu trúc)."""
    n = len(tokens)
    if idx >= n:
        return None

    pos = idx
    total = 0
    has_struct = False
    has_hundreds = False

    # Hàng trăm: <0..9> trăm
    if pos + 1 < n and tokens[pos] in _VI_UNITS and tokens[pos + 1] == "trăm":
        total += _VI_UNITS[tokens[pos]] * 100
        pos += 2
        has_struct = True
        has_hundreds = True

    if pos < n:
        tok = tokens[pos]
        # Dạng "linh/lẻ <1..9>" sau trăm hoặc scale
        if (has_hundreds or allow_linh) and tok in ("linh", "lẻ"):
            if pos + 1 < n and tokens[pos + 1] in _VI_UNITS and _VI_UNITS[tokens[pos + 1]] > 0:
                total += _VI_UNITS[tokens[pos + 1]]
                pos += 2
                has_struct = True
                return (total, pos, has_struct)
            return None

        # Dạng "mười [1..9]"
        if tok == "mười":
            total += 10
            pos += 1
            has_struct = True
            if pos < n and tokens[pos] in _VI_UNITS and _VI_UNITS[tokens[pos]] > 0:
                total += _VI_UNITS[tokens[pos]]
                pos += 1
            return (total, pos, has_struct)

        # Dạng "<2..9> mươi [1..9]"
        if (
            pos + 1 < n
            and tokens[pos] in _VI_UNITS
            and 2 <= _VI_UNITS[tokens[pos]] <= 9
            and tokens[pos + 1] == "mươi"
        ):
            total += _VI_UNITS[tokens[pos]] * 10
            pos += 2
            has_struct = True
            if pos < n and tokens[pos] in _VI_UNITS and _VI_UNITS[tokens[pos]] > 0:
                total += _VI_UNITS[tokens[pos]]
                pos += 1
            return (total, pos, has_struct)

        # Dạng rút gọn "<2..9> (mốt|lăm|nhăm)"
        if (
            pos + 1 < n
            and tokens[pos] in _VI_UNITS
            and 2 <= _VI_UNITS[tokens[pos]] <= 9
            and tokens[pos + 1] in ("mốt", "lăm", "nhăm")
        ):
            total += _VI_UNITS[tokens[pos]] * 10 + _VI_UNITS[tokens[pos + 1]]
            pos += 2
            has_struct = True
            return (total, pos, has_struct)

        # Một chữ số <0..9>
        if tok in _VI_UNITS:
            if has_hundreds and _VI_UNITS[tok] == 0:
                # Không đọc "một trăm không" là 100
                return (total, pos, has_struct)
            total += _VI_UNITS[tok]
            pos += 1
            return (total, pos, has_struct)

    if has_hundreds:
        return (total, pos, has_struct)
    return None


def _parse_vi_number_at(tokens: list[str], start: int) -> tuple[int, set[str]] | None:
    """Phân tích cụm chữ số tiếng Việt (>= 2 từ) tại `start`, trả về (end_idx, các dạng chữ số khớp)."""
    n = len(tokens)
    pos = start
    total: float = 0
    any_struct = False
    used_scale = False

    first = _parse_vi_under_1000(tokens, pos, allow_linh=False)
    if first is None:
        return None

    group_val, pos, g_struct = first
    any_struct = any_struct or g_struct

    if pos < n and tokens[pos] in _VI_SCALES:
        scale = _VI_SCALES[tokens[pos]]
        total += group_val * scale
        pos += 1
        any_struct = True
        used_scale = True

        # Đọc thêm các nhóm thấp hơn (vd: "một triệu năm trăm nghìn hai mươi lăm")
        while pos < n:
            if tokens[pos] == "rưỡi":
                total += 0.5 * scale
                pos += 1
                break
            nxt = _parse_vi_under_1000(tokens, pos, allow_linh=True)
            if nxt is None:
                break
            sub_val, nxt_pos, s_struct = nxt
            any_struct = any_struct or s_struct
            pos = nxt_pos
            if pos < n and tokens[pos] in _VI_SCALES and _VI_SCALES[tokens[pos]] < scale:
                scale = _VI_SCALES[tokens[pos]]
                total += sub_val * scale
                pos += 1
            else:
                total += sub_val
                break
    else:
        total = group_val

    candidates: set[str] = set()
    is_decimal = False
    if pos + 1 < n and tokens[pos] == "phẩy":
        frac = _parse_vi_under_1000(tokens, pos + 1, allow_linh=False)
        if frac is not None and not used_scale:
            frac_val, frac_pos, _ = frac
            int_str = str(int(total))
            frac_str = str(frac_val)
            pos = frac_pos
            any_struct = True
            is_decimal = True
            candidates.add(f"{int_str}.{frac_str}")
            candidates.add(f"{int_str},{frac_str}")

    if not is_decimal:
        if total == int(total):
            int_val = int(total)
            candidates.add(str(int_val))
            if int_val >= 1000:
                candidates.add(f"{int_val:,}")
                candidates.add(f"{int_val:,}".replace(",", "."))
        else:
            s_dot = f"{total:g}"
            candidates.add(s_dot)
            candidates.add(s_dot.replace(".", ","))

    # Phần trăm: "... phần trăm"
    if pos + 1 < n and tokens[pos] == "phần" and tokens[pos + 1] == "trăm":
        pos += 2
        any_struct = True
        candidates = {f"{c}%" for c in candidates}

    span_len = pos - start
    if span_len < 2 or not any_struct:
        return None
    if not any(tok in _VI_STRUCTURAL_KEYWORDS for tok in tokens[start:pos]):
        return None

    return (pos, candidates)


def _collapse_vi_numbers_with_output(
    src_tokens: list[str], out_tokens: list[str]
) -> list[str]:
    """Thay cụm số viết bằng chữ trong `src_tokens` bằng 1 token nếu dạng chữ số xuất hiện ở `out_tokens`."""
    out_lower = [t.lower() for t in out_tokens]
    available_counts: dict[str, int] = {}
    for tok in out_lower:
        available_counts[tok] = available_counts.get(tok, 0) + 1

    src_lower = [t.lower() for t in src_tokens]
    collapsed: list[str] = []
    i = 0
    while i < len(src_tokens):
        parsed = _parse_vi_number_at(src_lower, i)
        if parsed is not None:
            end_pos, candidates = parsed
            matched_form = next((c for c in candidates if available_counts.get(c.lower(), 0) > 0), None)
            if matched_form is not None:
                available_counts[matched_form.lower()] -= 1
                collapsed.append(f"__NUM_{matched_form}__")
                i = end_pos
                continue
        collapsed.append(src_tokens[i])
        i += 1
    return collapsed


def _collapse_phonetic_terms(
    src_tokens: list[str], out_tokens: list[str], terms: list[Term]
) -> tuple[list[str], list[str]]:
    """Thay cặp (biến thể phiên âm ở nguồn, thuật ngữ chuẩn ở đích) thành 1 token đại diện để không tính lệch từ."""
    src_norm = [" ".join(strip_diacritics(t).lower().split()) for t in src_tokens]
    out_norm = [" ".join(strip_diacritics(t).lower().split()) for t in out_tokens]

    ordered_terms = sorted(
        enumerate(terms),
        key=lambda item: -len(_tokenize_norm_words(item[1].term)),
    )
    for idx, term in ordered_terms:
        canon_words = _tokenize_norm_words(term.term)
        if not canon_words:
            continue

        # Tìm các cụm ở src thuộc term (biến thể hoặc chuẩn), ưu tiên dài trước
        patterns = sorted(
            {tuple(_tokenize_norm_words(p)) for p in [term.term, *term.variants] if _tokenize_norm_words(p)},
            key=lambda p: -len(p),
        )
        if not patterns:
            continue

        # Đếm số lần term chuẩn xuất hiện ở đầu ra
        canon_positions: list[int] = []
        j = 0
        c_len = len(canon_words)
        while j <= len(out_norm) - c_len:
            if out_norm[j : j + c_len] == canon_words:
                canon_positions.append(j)
                j += c_len
            else:
                j += 1

        if not canon_positions:
            continue

        # Tìm các vị trí biến thể/chuẩn khớp ở đầu vào
        src_matches: list[tuple[int, int]] = []
        i = 0
        while i < len(src_norm):
            matched_len = 0
            for pat in patterns:
                p_len = len(pat)
                if i + p_len <= len(src_norm) and tuple(src_norm[i : i + p_len]) == pat:
                    matched_len = p_len
                    break
            if matched_len > 0:
                src_matches.append((i, i + matched_len))
                i += matched_len
            else:
                i += 1

        pair_count = min(len(src_matches), len(canon_positions))
        if pair_count == 0:
            continue

        placeholder = f"__TERM_{idx}__"
        for k in range(pair_count):
            s_start, s_end = src_matches[k]
            o_start = canon_positions[k]
            if all(not tok.startswith("__TERM_") for tok in out_norm[o_start : o_start + c_len]):
                out_norm[o_start : o_start + c_len] = [placeholder] + [""] * (c_len - 1)
            if all(not tok.startswith("__TERM_") for tok in src_norm[s_start:s_end]):
                src_norm[s_start:s_end] = [placeholder] + [""] * (s_end - s_start - 1)

    new_src = [tok for tok in src_norm if tok != ""]
    new_out = [tok for tok in out_norm if tok != ""]
    return (new_src, new_out)


def _check_keep_english_translated(
    src_text: str, out_text: str, terms: list[Term]
) -> str | None:
    src_norm_words = _tokenize_norm_words(src_text)
    out_norm_words = _tokenize_norm_words(out_text)

    for term in terms:
        if not term.keep_english or not term.vi_equivalent:
            continue
        canon_words = _tokenize_norm_words(term.term)
        vi_words = _tokenize_norm_words(term.vi_equivalent)
        if not canon_words or not vi_words or canon_words == vi_words:
            continue

        # Tổng số lần xuất hiện ở đầu vào (chuẩn + biến thể)
        patterns = sorted(
            {tuple(_tokenize_norm_words(p)) for p in [term.term, *term.variants] if _tokenize_norm_words(p)},
            key=lambda p: -len(p),
        )
        src_term_count = 0
        i = 0
        while i < len(src_norm_words):
            step = 1
            for pat in patterns:
                p_len = len(pat)
                if i + p_len <= len(src_norm_words) and tuple(src_norm_words[i : i + p_len]) == pat:
                    src_term_count += 1
                    step = p_len
                    break
            i += step

        if src_term_count == 0:
            continue

        out_canon_count = _count_subsequence(out_norm_words, canon_words)
        src_vi_count = _count_subsequence(src_norm_words, vi_words)
        out_vi_count = _count_subsequence(out_norm_words, vi_words)

        if out_canon_count < src_term_count and out_vi_count > src_vi_count:
            return (
                f"Thuật ngữ '{term.term}' (keep_english=true) bị dịch sang '{term.vi_equivalent}'."
            )
    return None


def validate_batch(
    source: list[Segment], output: list[dict], terms: list[Term]
) -> dict[int, str]:
    """Kiểm tra đầu ra LLM cho một batch. Trả về {segment_id: lý_do_tiếng_Việt}."""
    errors: dict[int, str] = {}
    source_by_id = {seg.id: seg for seg in source}

    if not isinstance(output, list):
        for seg in source:
            errors[seg.id] = "Kết quả LLM không phải danh sách JSON hợp lệ."
        return errors

    out_by_id: dict[int, dict[str, Any]] = {}
    for item in output:
        if not isinstance(item, dict):
            errors[-1] = "Phần tử trong kết quả JSON không phải đối tượng."
            continue
        raw_id = item.get("id")
        if isinstance(raw_id, bool) or not isinstance(raw_id, int):
            errors[-1] = "Thiếu hoặc sai kiểu trường 'id' (phải là số nguyên)."
            continue
        if raw_id not in source_by_id:
            errors[raw_id] = f"ID đoạn {raw_id} không tồn tại trong đầu vào."
            continue
        if raw_id in out_by_id:
            errors[raw_id] = f"ID đoạn {raw_id} bị lặp lại trong đầu ra."
            continue
        out_by_id[raw_id] = item

    for seg in source:
        if seg.id not in out_by_id:
            if seg.id not in errors:
                errors[seg.id] = f"Thiếu đoạn id={seg.id} trong phản hồi LLM."
            continue

        out_text = out_by_id[seg.id].get("text")
        if not isinstance(out_text, str) or not _nfc(out_text).strip():
            errors[seg.id] = f"Đoạn id={seg.id} có văn bản rỗng hoặc không phải chuỗi."
            continue

        src_nfc = _nfc(seg.text)
        out_nfc = _nfc(out_text)

        # Kiểm tra không dịch thuật ngữ keep_english=true
        translated_reason = _check_keep_english_translated(src_nfc, out_nfc, terms)
        if translated_reason:
            errors[seg.id] = translated_reason
            continue

        # Kiểm tra độ lệch số từ (rule.md #2): max(2, ceil(10% số từ))
        src_words = _tokenize_words(src_nfc)
        out_words = _tokenize_words(out_nfc)

        src_num_adj = _collapse_vi_numbers_with_output(src_words, out_words)
        src_adj, out_adj = _collapse_phonetic_terms(src_num_adj, out_words, terms)

        src_count = len(src_adj)
        out_count = len(out_adj)
        allowed_diff = max(2, math.ceil(0.10 * src_count))
        diff = abs(out_count - src_count)
        if diff > allowed_diff:
            errors[seg.id] = (
                f"Đoạn id={seg.id} lệch quá giới hạn số từ "
                f"(gốc={src_count}, mới={out_count}, tối đa={allowed_diff})."
            )

    return errors


def _split_batches(segments: list[Segment]) -> list[list[Segment]]:
    batches: list[list[Segment]] = []
    current: list[Segment] = []
    current_chars = 0

    for seg in segments:
        seg_len = len(seg.text)
        if current and (
            len(current) >= _BATCH_MAX_SEGMENTS or current_chars + seg_len > _BATCH_MAX_CHARS
        ):
            batches.append(current)
            current = []
            current_chars = 0
        current.append(seg)
        current_chars += seg_len

    if current:
        batches.append(current)
    return batches


def _parse_json_list(raw_response: str) -> list[dict]:
    cleaned = raw_response.strip()
    fence_match = _FENCE_RE.search(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    parsed = json.loads(cleaned)
    if not isinstance(parsed, list):
        raise ValueError("Phản hồi JSON phải là một mảng danh sách.")
    return parsed


def _build_system_prompt() -> str:
    return (
        "Bạn là chuyên gia hiệu đính bản chép lời bài giảng tiếng Việt cho phụ đề (Luồng 1).\n"
        "Nhiệm vụ: sửa lỗi chính tả, thêm dấu câu hợp lý, sửa lỗi nhận dạng giọng nói theo ngữ cảnh "
        "và có thể chuẩn hóa chữ số viết bằng chữ sang chữ số.\n"
        "Quy tắc bắt buộc:\n"
        "1. CHỈ trả về một mảng JSON hợp lệ dạng [{\"id\": <int>, \"text\": \"<str>\"}], "
        "giữ đúng đủ từng id đầu vào, không thêm bớt đoạn và không thêm giải thích.\n"
        "2. KHÔNG bịa hoặc thêm thông tin mới; độ dài mỗi đoạn phải sát bản gốc "
        "(lệch tối đa max(2, ceil(10% số từ))).\n"
        "3. KHÔNG dịch các thuật ngữ có keep_english=true sang tiếng Việt.\n"
    )


def _build_user_prompt(
    batch: list[Segment],
    selected_terms: list[Term],
    include_glossary: bool,
    prev_summary: str,
    prev_tail: list[Segment],
    retry_feedback: str | None = None,
) -> str:
    parts: list[str] = []

    if prev_summary or prev_tail:
        context_lines: list[str] = []
        if prev_summary:
            context_lines.append(f"Tóm tắt khối trước: {prev_summary}")
        if prev_tail:
            tail_txt = " | ".join(_nfc(s.text) for s in prev_tail)
            context_lines.append(f"Các câu liền trước: {tail_txt}")
        parts.append(
            "Ngữ cảnh khối trước (chỉ để giữ mạch nhất quán, KHÔNG đưa vào JSON kết quả):\n"
            + "\n".join(context_lines)
        )

    if include_glossary and selected_terms:
        term_lines: list[str] = []
        for t in selected_terms:
            rule_note = "giữ nguyên tiếng Anh (KHÔNG dịch)" if t.keep_english else "tiếng Việt chuẩn"
            variants_note = f"; biến thể lỗi có thể gặp: {', '.join(t.variants)}" if t.variants else ""
            term_lines.append(f"- {t.term} [{rule_note}]{variants_note}")
        parts.append("Danh sách thuật ngữ tham khảo:\n" + "\n".join(term_lines))

    if retry_feedback:
        parts.append(f"Lưu ý sửa lỗi từ lần thử trước: {retry_feedback}")

    input_items = [{"id": seg.id, "text": _nfc(seg.text)} for seg in batch]
    parts.append(
        "Các đoạn cần hiệu đính (trả về đúng mảng JSON [{\"id\": int, \"text\": str}]):\n"
        + json.dumps(input_items, ensure_ascii=False)
    )
    return "\n\n".join(parts)


def _summarize_batch(segments: list[Segment], max_chars: int = 280) -> str:
    joined = " ".join(_nfc(seg.text).strip() for seg in segments if seg.text.strip())
    if len(joined) <= max_chars:
        return joined
    return joined[:max_chars].rstrip() + "…"


def _clone_segment(seg: Segment, new_text: str) -> Segment:
    return Segment(
        id=seg.id,
        start=seg.start,
        end=seg.end,
        text=_nfc(new_text),
        words=seg.words,
    )


def run_flow1(
    segments: list[Segment],
    terms: list[Term],
    llm: LLMClient,
    cfg: Config,
) -> tuple[list[Segment], list[str]]:
    """Chạy hậu xử lý Luồng 1 theo batch, kiểm tra ràng buộc và fallback an toàn khi lỗi."""
    if not segments:
        return ([], [])

    system_prompt = _build_system_prompt()
    batches = _split_batches(segments)
    max_retries = max(0, cfg.llm.max_retries)
    include_glossary = bool(cfg.glossary.use_llm)

    result_segments: list[Segment] = []
    warnings: list[str] = []
    prev_summary = ""
    prev_tail: list[Segment] = []

    for batch_idx, batch in enumerate(batches):
        batch_text = " ".join(_nfc(s.text) for s in batch)
        selected_terms = (
            select_terms(batch_text, terms, limit=cfg.llm.max_terms)
            if include_glossary
            else []
        )

        retry_feedback: str | None = None
        last_parsed: list[dict] | None = None
        last_errors: dict[int, str] = {}
        call_failed_exc: Exception | None = None

        for attempt in range(1 + max_retries):
            user_prompt = _build_user_prompt(
                batch=batch,
                selected_terms=selected_terms,
                include_glossary=include_glossary,
                prev_summary=prev_summary,
                prev_tail=prev_tail,
                retry_feedback=retry_feedback if attempt > 0 else None,
            )

            try:
                raw_reply = llm.complete(system_prompt, user_prompt)
            except Exception as exc:
                call_failed_exc = exc
                break

            try:
                parsed = _parse_json_list(raw_reply)
            except (ValueError, TypeError):
                last_parsed = None
                last_errors = {seg.id: "Phản hồi LLM không phải JSON hợp lệ." for seg in batch}
                retry_feedback = (
                    "Phản hồi trước không đúng định dạng mảng JSON [{\"id\": int, \"text\": str}]."
                )
                continue

            validation_errors = validate_batch(batch, parsed, terms)
            last_parsed = parsed
            last_errors = validation_errors
            if not validation_errors:
                break

            reasons = "; ".join(f"id={k}: {v}" for k, v in sorted(validation_errors.items())[:5])
            retry_feedback = f"Kết quả trước vi phạm ràng buộc ({reasons}). Hãy trả lại đúng JSON hợp lệ."

        batch_output: list[Segment] = []
        if call_failed_exc is not None:
            warn_msg = (
                f"Không thể gọi dịch vụ LLM ở khối {batch_idx + 1} ({call_failed_exc}); "
                "đã giữ nguyên văn bản ASR trước LLM."
            )
            if warn_msg not in warnings:
                warnings.append(warn_msg)
            batch_output = [_clone_segment(seg, seg.text) for seg in batch]
        elif last_parsed is None:
            warnings.append(
                f"Khối {batch_idx + 1} trả về JSON hỏng sau {1 + max_retries} lần thử; "
                "đã giữ nguyên văn bản trước LLM."
            )
            batch_output = [_clone_segment(seg, seg.text) for seg in batch]
        else:
            parsed_by_id: dict[int, str] = {}
            for item in last_parsed:
                if (
                    isinstance(item, dict)
                    and not isinstance(item.get("id"), bool)
                    and isinstance(item.get("id"), int)
                    and isinstance(item.get("text"), str)
                ):
                    parsed_by_id[item["id"]] = _nfc(item["text"]).strip()

            extra_ids = sorted(k for k in last_errors if k not in {s.id for s in batch})
            if extra_ids:
                warnings.append(
                    f"Khối {batch_idx + 1} có ID không khớp trong đầu ra LLM ({extra_ids}); đã bỏ qua."
                )

            for seg in batch:
                if seg.id in last_errors or seg.id not in parsed_by_id:
                    reason = last_errors.get(seg.id, f"Thiếu đoạn id={seg.id} trong phản hồi LLM.")
                    warnings.append(f"Đoạn id={seg.id} quay về bản trước LLM: {reason}")
                    batch_output.append(_clone_segment(seg, seg.text))
                else:
                    batch_output.append(_clone_segment(seg, parsed_by_id[seg.id]))

        result_segments.extend(batch_output)
        prev_summary = _summarize_batch(batch_output)
        prev_tail = batch_output[-2:]

    return (result_segments, warnings)
