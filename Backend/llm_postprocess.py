"""Hậu xử lý Luồng 1 bằng LLM (phụ đề) và kiểm tra ràng buộc (FR-10, FR-22, FR-23, FR-25, FR-27, NFR-07, NFR-13)."""

from __future__ import annotations

import json
import logging
import math
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Literal

from rapidfuzz import fuzz

from config import Config
from errors import UserError
from glossary import strip_diacritics
from llm_client import LLMClient
from schemas import Paragraph, Segment, Term

_BATCH_MAX_SEGMENTS = 20
_BATCH_MAX_CHARS = 3500
_MAX_BRIDGE_GAP = 2
_MIN_FUZZY_TERM_LEN = 5
_SELECT_TERM_THRESHOLD = 72.0
_LOGGER = logging.getLogger(__name__)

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


@dataclass(frozen=True)
class _Flow1Batch:
    target_indices: list[int]
    bridge_indices: list[int]


def _is_noisy_segment(seg: Segment, cfg: Config) -> bool:
    """Xác định segment thuộc nhánh nhiễu/hallucination theo no_speech_prob và avg_logprob."""
    return (
        seg.no_speech_prob is not None
        and seg.no_speech_prob > cfg.asr.high_no_speech_threshold
        and seg.avg_logprob is not None
        and seg.avg_logprob < cfg.asr.low_logprob_threshold
    )


def _is_suspect_segment(seg: Segment, cfg: Config) -> bool:
    """Xác định segment nghi ngờ cần LLM sửa (tỷ lệ từ xác suất thấp hoặc avg_logprob thấp)."""
    if seg.avg_logprob is not None and seg.avg_logprob < cfg.asr.low_logprob_threshold:
        return True
    if not seg.words:
        return False
    scored_words = [w for w in seg.words if w.probability is not None]
    if not scored_words:
        return False
    bad_count = sum(1 for w in scored_words if w.probability is not None and w.probability < cfg.asr.low_prob_threshold)
    if bad_count == 0:
        return False
    min_ratio = float(cfg.asr.low_prob_min_ratio)
    if min_ratio <= 0.0:
        return True
    return (bad_count / len(scored_words)) >= min_ratio


def _split_oversized_cluster(
    segments: list[Segment],
    target_indices: list[int],
) -> list[_Flow1Batch]:
    """Tách cụm vượt ngưỡng batch thành các đơn vị nhỏ hơn, giữ cầu nối nằm gọn bên trong."""
    sub_batches: list[_Flow1Batch] = []
    cur_targets: list[int] = []
    cur_bridges: list[int] = []
    cur_chars = 0

    for pos in target_indices:
        new_bridges = list(range(cur_targets[-1] + 1, pos)) if cur_targets else []
        added_chars = len(segments[pos].text) + sum(len(segments[b].text) for b in new_bridges)
        if cur_targets and (
            len(cur_targets) + 1 > _BATCH_MAX_SEGMENTS
            or cur_chars + added_chars > _BATCH_MAX_CHARS
        ):
            sub_batches.append(_Flow1Batch(target_indices=cur_targets, bridge_indices=cur_bridges))
            cur_targets = [pos]
            cur_bridges = []
            cur_chars = len(segments[pos].text)
        else:
            cur_targets.append(pos)
            cur_bridges.extend(new_bridges)
            cur_chars += added_chars

    if cur_targets:
        sub_batches.append(_Flow1Batch(target_indices=cur_targets, bridge_indices=cur_bridges))
    return sub_batches


def _build_flow1_batches(
    segments: list[Segment],
    is_noisy: list[bool],
    is_target: list[bool],
) -> list[_Flow1Batch]:
    """Gom cụm các segment nghi ngờ cách nhau 1–2 segment tin cậy cao rồi đóng gói theo batch."""
    target_positions = [i for i, flag in enumerate(is_target) if flag]
    if not target_positions:
        return []

    clusters: list[list[int]] = []
    cur_cluster = [target_positions[0]]
    for pos in target_positions[1:]:
        prev_pos = cur_cluster[-1]
        between = range(prev_pos + 1, pos)
        if (pos - prev_pos - 1) <= _MAX_BRIDGE_GAP and all(not is_noisy[k] for k in between):
            cur_cluster.append(pos)
        else:
            clusters.append(cur_cluster)
            cur_cluster = [pos]
    clusters.append(cur_cluster)

    units: list[_Flow1Batch] = []
    for cluster in clusters:
        units.extend(_split_oversized_cluster(segments, cluster))

    batches: list[_Flow1Batch] = []
    cur_targets: list[int] = []
    cur_bridges: list[int] = []
    cur_chars = 0

    for unit in units:
        unit_chars = sum(len(segments[i].text) for i in unit.target_indices) + sum(
            len(segments[i].text) for i in unit.bridge_indices
        )
        if cur_targets and (
            len(cur_targets) + len(unit.target_indices) > _BATCH_MAX_SEGMENTS
            or cur_chars + unit_chars > _BATCH_MAX_CHARS
        ):
            batches.append(_Flow1Batch(target_indices=cur_targets, bridge_indices=cur_bridges))
            cur_targets = []
            cur_bridges = []
            cur_chars = 0

        cur_targets.extend(unit.target_indices)
        cur_bridges.extend(unit.bridge_indices)
        cur_chars += unit_chars

    if cur_targets:
        batches.append(_Flow1Batch(target_indices=cur_targets, bridge_indices=cur_bridges))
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
        "Nhiệm vụ: CHỈ sửa lỗi chính tả, dấu câu và thuật ngữ sai (hoặc lỗi nhận dạng giọng nói) theo ngữ cảnh "
        "và danh sách thuật ngữ tham khảo; có thể chuẩn hóa chữ số viết bằng chữ sang chữ số.\n"
        "Quy tắc bắt buộc:\n"
        "1. CHỈ trả về một mảng JSON hợp lệ dạng [{\"id\": <int>, \"text\": \"<str>\"}], "
        "giữ đúng đủ từng id trong danh sách cần hiệu đính, không thêm bớt đoạn và không thêm giải thích.\n"
        "2. KHÔNG được xóa từ đệm/từ nối khẩu ngữ (như: ờ, à, ừm, thì, là, mà, kiểu như...) "
        "và KHÔNG viết lại câu hoặc thay đổi cấu trúc câu; giữ nguyên các từ gốc không sai.\n"
        "3. KHÔNG bịa hoặc thêm thông tin mới; độ dài mỗi đoạn phải sát bản gốc "
        "(lệch tối đa max(2, ceil(10% số từ))).\n"
        "4. KHÔNG dịch các thuật ngữ có keep_english=true sang tiếng Việt.\n"
        "5. Các đoạn trong phần ngữ cảnh chỉ đọc (kể cả đoạn cầu nối) KHÔNG thuộc đầu ra; "
        "tuyệt đối KHÔNG đưa id của chúng vào mảng JSON.\n"
    )


def _build_user_prompt(
    batch: list[Segment],
    selected_terms: list[Term],
    include_glossary: bool,
    prev_summary: str,
    prev_tail: list[Segment],
    bridge_segments: list[Segment] | None = None,
    retry_feedback: str | None = None,
) -> str:
    parts: list[str] = []

    if prev_summary or prev_tail or bridge_segments:
        context_lines: list[str] = []
        if prev_summary:
            context_lines.append(f"Tóm tắt khối trước: {prev_summary}")
        if prev_tail:
            tail_txt = "\n".join(f"- id={s.id}: {_nfc(s.text)}" for s in prev_tail)
            context_lines.append(f"Các đoạn liền trước (chỉ đọc):\n{tail_txt}")
        if bridge_segments:
            bridge_txt = "\n".join(f"- id={s.id}: {_nfc(s.text)}" for s in bridge_segments)
            context_lines.append(
                f"Các đoạn cầu nối giữa các đoạn cần hiệu đính (chỉ đọc, giữ đúng thứ tự theo id):\n{bridge_txt}"
            )
        parts.append(
            "Ngữ cảnh chỉ đọc (chỉ để giữ mạch nhất quán theo thứ tự id, TUYỆT ĐỐI KHÔNG đưa vào JSON kết quả):\n"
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
        "Các đoạn cần hiệu đính (trả về đúng mảng JSON theo các id dưới đây):\n"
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
        avg_logprob=seg.avg_logprob,
        no_speech_prob=seg.no_speech_prob,
    )


def _classify_flow1_segments(
    segments: list[Segment],
    cfg: Config,
) -> tuple[list[bool], list[bool], list[str]]:
    """Phân loại segment thành (is_noisy, is_target, warnings) và ghi log an toàn cho đoạn nhiễu."""
    is_noisy: list[bool] = []
    is_target: list[bool] = []
    warnings: list[str] = []
    filter_low_conf = bool(cfg.llm.filter_low_confidence)

    for seg in segments:
        noisy = _is_noisy_segment(seg, cfg)
        is_noisy.append(noisy)
        if noisy:
            warnings.append(
                f"Đoạn id={seg.id} ({seg.start:.2f}s–{seg.end:.2f}s) nghi nhiễu/hallucination "
                "(no_speech_prob cao, avg_logprob thấp); đã giữ nguyên văn bản ASR."
            )
            _LOGGER.warning(
                "Flow1 skipped noisy segment id=%d (start=%.2f, end=%.2f, no_speech_prob=%.3f, avg_logprob=%.3f)",
                seg.id,
                seg.start,
                seg.end,
                seg.no_speech_prob,
                seg.avg_logprob,
            )
            is_target.append(False)
        elif not filter_low_conf:
            is_target.append(True)
        else:
            is_target.append(_is_suspect_segment(seg, cfg))

    return (is_noisy, is_target, warnings)


def _next_prev_tail(
    batch_idx: int,
    batches: list[_Flow1Batch],
    batch_output: list[Segment],
    result_segments: list[Segment],
    is_noisy: list[bool],
) -> list[Segment]:
    if batch_idx + 1 >= len(batches):
        return batch_output[-2:]
    last_pos = batches[batch_idx].target_indices[-1]
    next_first_pos = batches[batch_idx + 1].target_indices[0]
    gap_range = range(last_pos + 1, next_first_pos)
    if (next_first_pos - last_pos - 1) <= _MAX_BRIDGE_GAP and all(
        not is_noisy[k] for k in gap_range
    ):
        between_tail = [result_segments[k] for k in gap_range]
        return (batch_output[-1:] + between_tail)[-2:]
    return batch_output[-2:]


def run_flow1(
    segments: list[Segment],
    terms: list[Term],
    llm: LLMClient,
    cfg: Config,
) -> tuple[list[Segment], list[str]]:
    """Chạy hậu xử lý Luồng 1 theo batch, kiểm tra ràng buộc và fallback an toàn khi lỗi."""
    if not segments:
        return ([], [])

    result_segments = [_clone_segment(seg, seg.text) for seg in segments]
    is_noisy, is_target, warnings = _classify_flow1_segments(segments, cfg)

    if not cfg.llm.enable_flow1:
        return (result_segments, warnings)

    batches = _build_flow1_batches(segments, is_noisy, is_target)
    if not batches:
        return (result_segments, warnings)

    system_prompt = _build_system_prompt()
    max_retries = max(0, cfg.llm.max_retries)
    include_glossary = bool(cfg.glossary.use_llm)

    prev_summary = ""
    prev_tail: list[Segment] = []

    for batch_idx, batch_plan in enumerate(batches):
        batch = [segments[idx] for idx in batch_plan.target_indices]
        bridge_segments = [segments[idx] for idx in batch_plan.bridge_indices]
        target_ids = {s.id for s in batch}
        read_only_context_ids = {s.id for s in bridge_segments} | {s.id for s in prev_tail}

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
                bridge_segments=bridge_segments,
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
                if last_parsed is None:
                    last_errors = {seg.id: "Phản hồi LLM không phải JSON hợp lệ." for seg in batch}
                retry_feedback = (
                    "Phản hồi trước không đúng định dạng mảng JSON [{\"id\": int, \"text\": str}]."
                )
                continue

            validation_errors = validate_batch(batch, parsed, terms)
            last_parsed = parsed
            last_errors = validation_errors
            target_errors = {k: v for k, v in validation_errors.items() if k in target_ids}
            if not target_errors:
                break

            reasons = "; ".join(f"id={k}: {v}" for k, v in sorted(target_errors.items())[:5])
            retry_feedback = (
                f"Kết quả trước vi phạm ràng buộc ({reasons}). "
                "Hãy trả lại đúng JSON hợp lệ cho các id cần hiệu đính."
            )

        batch_output: list[Segment] = []
        if call_failed_exc is not None and last_parsed is None:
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
            if call_failed_exc is not None:
                warn_msg = (
                    f"Không thể gọi dịch vụ LLM khi thử lại ở khối {batch_idx + 1} ({call_failed_exc}); "
                    "chỉ áp dụng các đoạn hợp lệ trước đó."
                )
                if warn_msg not in warnings:
                    warnings.append(warn_msg)

            parsed_by_id: dict[int, str] = {}
            for item in last_parsed:
                if (
                    isinstance(item, dict)
                    and not isinstance(item.get("id"), bool)
                    and isinstance(item.get("id"), int)
                    and isinstance(item.get("text"), str)
                ):
                    item_id = item["id"]
                    if item_id in target_ids:
                        parsed_by_id[item_id] = _nfc(item["text"]).strip()

            unexpected_extra_ids = sorted(
                k
                for k in last_errors
                if k not in target_ids and k not in read_only_context_ids and k != -1
            )
            if unexpected_extra_ids:
                warnings.append(
                    f"Khối {batch_idx + 1} có ID không khớp trong đầu ra LLM ({unexpected_extra_ids}); đã bỏ qua."
                )

            for seg_pos, seg in zip(batch_plan.target_indices, batch):
                if seg.id in last_errors or seg.id not in parsed_by_id:
                    reason = last_errors.get(seg.id, f"Thiếu đoạn id={seg.id} trong phản hồi LLM.")
                    warnings.append(f"Đoạn id={seg.id} quay về bản trước LLM: {reason}")
                    cloned = _clone_segment(seg, seg.text)
                else:
                    cloned = _clone_segment(seg, parsed_by_id[seg.id])
                result_segments[seg_pos] = cloned
                batch_output.append(cloned)

        prev_summary = _summarize_batch(batch_output)
        prev_tail = _next_prev_tail(batch_idx, batches, batch_output, result_segments, is_noisy)

    return (result_segments, warnings)


_FLOW2_DEFAULT_MAX_CHARS = 3000
_FLOW2_DEFAULT_OVERLAP = 2
_FLOW2_MAX_TERMS = 60
_PARAGRAPH_FALLBACK_GAP_S = 2.0
_PARAGRAPH_FALLBACK_MAX_CHARS = 800
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")


def _split_flow2_chunks(
    segments: list[Segment],
    max_chunk_chars: int,
    overlap_segments: int,
) -> list[tuple[list[Segment], list[Segment]]]:
    """Chia danh sách đoạn thành các khối kèm phần gối đầu ở đầu khối tiếp theo."""
    n = len(segments)
    max_chars = max(1, max_chunk_chars)
    overlap_n = max(0, overlap_segments)
    chunks: list[tuple[list[Segment], list[Segment]]] = []
    cursor = 0

    while cursor < n:
        overlap_prefix = (
            segments[max(0, cursor - overlap_n) : cursor]
            if cursor > 0 and overlap_n > 0
            else []
        )
        core_end = cursor
        core_chars = 0
        while core_end < n:
            seg_len = len(_nfc(segments[core_end].text))
            if core_end > cursor and core_chars + seg_len > max_chars:
                break
            core_chars += seg_len
            core_end += 1

        core = segments[cursor:core_end]
        chunks.append(([*overlap_prefix, *core], core))
        cursor = core_end

    return chunks


def _build_flow2_system_prompt(mode: Literal["verbatim", "smooth"]) -> str:
    if mode == "smooth":
        return (
            "Bạn là chuyên gia biên tập bản chép lời bài giảng tiếng Việt thành bản đọc hoàn chỉnh (Luồng 2 - chế độ mượt mà).\n"
            "Nhiệm vụ:\n"
            "- Biên tập câu chữ trôi chảy, mạch lạc, sửa chính tả, thêm dấu câu, viết hoa chuẩn và gộp các ý liên quan thành các đoạn văn hoàn chỉnh.\n"
            "- Loại bỏ các từ đệm vô nghĩa (như: ờ, à, ừm, ờm, kiểu như) và các từ lặp, nói vấp.\n"
            "- KHÔNG xóa máy móc các từ \"là\", \"thì\", \"mà\" khi chúng mang nghĩa ngữ pháp hoặc liên kết câu tự nhiên.\n"
            "- KHÔNG bịa đặt hoặc thêm thông tin mới không có trong bản gốc.\n"
            "- KHÔNG dịch các thuật ngữ tiếng Anh có keep_english=true sang tiếng Việt.\n"
            "- CHỈ trả về một mảng JSON hợp lệ theo định dạng "
            "[{\"start_id\": <int>, \"end_id\": <int>, \"text\": \"<str>\"}], "
            "với start_id và end_id là id đoạn đầu và đoạn cuối thuộc đoạn văn đó, không thêm giải thích ngoài JSON."
        )

    return (
        "Bạn là chuyên gia hiệu đính bản chép lời bài giảng tiếng Việt thành bản đọc nguyên văn (Luồng 2 - chế độ nguyên văn).\n"
        "Nhiệm vụ:\n"
        "- CHỈ sửa dấu câu, viết hoa, lỗi chính tả và chuẩn hóa thuật ngữ theo danh sách tham khảo.\n"
        "- Giữ nguyên toàn bộ từ ngữ gốc, giữ nguyên các từ đệm tự nhiên (như: ờ, à, ừm) và giữ nguyên cấu trúc câu nói như bản gốc.\n"
        "- KHÔNG diễn đạt lại, KHÔNG bịa đặt hoặc thêm thông tin mới không có trong bản gốc.\n"
        "- KHÔNG dịch các thuật ngữ tiếng Anh có keep_english=true sang tiếng Việt.\n"
        "- CHỈ trả về một mảng JSON hợp lệ theo định dạng "
        "[{\"start_id\": <int>, \"end_id\": <int>, \"text\": \"<str>\"}], "
        "với start_id và end_id là id đoạn đầu và đoạn cuối thuộc đoạn văn đó, không thêm giải thích ngoài JSON."
    )


def _build_flow2_user_prompt(
    chunk: list[Segment],
    overlap_count: int,
    selected_terms: list[Term],
    prev_summary: str,
) -> str:
    parts: list[str] = []

    if prev_summary:
        parts.append(
            "Tóm tắt nội dung khối trước (chỉ để giữ mạch liên kết, KHÔNG lặp lại vào đầu ra): "
            + prev_summary
        )

    if overlap_count > 0:
        overlap_ids = [seg.id for seg in chunk[:overlap_count]]
        parts.append(
            f"Lưu ý gối đầu: Các đoạn id={overlap_ids} là phần đuôi của khối trước để giữ ngữ cảnh; "
            "chỉ dùng làm cầu nối và tránh lặp lại các câu đã hoàn chỉnh ở khối trước."
        )

    if selected_terms:
        term_lines: list[str] = []
        for t in selected_terms:
            rule_note = "giữ nguyên tiếng Anh (KHÔNG dịch)" if t.keep_english else "tiếng Việt chuẩn"
            variants_note = f"; biến thể lỗi có thể gặp: {', '.join(t.variants)}" if t.variants else ""
            term_lines.append(f"- {t.term} [{rule_note}]{variants_note}")
        parts.append("Danh sách thuật ngữ tham khảo:\n" + "\n".join(term_lines))

    input_items = [{"id": seg.id, "text": _nfc(seg.text)} for seg in chunk]
    parts.append(
        "Các đoạn cần biên tập (trả về đúng mảng JSON [{\"start_id\": int, \"end_id\": int, \"text\": str}]):\n"
        + json.dumps(input_items, ensure_ascii=False)
    )
    return "\n\n".join(parts)


def _parse_flow2_paragraphs(raw_reply: str, chunk: list[Segment]) -> list[Paragraph]:
    parsed = _parse_json_list(raw_reply)
    if not parsed:
        raise ValueError("Danh sách đoạn văn JSON rỗng.")

    seg_by_id = {seg.id: seg for seg in chunk}
    id_order = {seg.id: idx for idx, seg in enumerate(chunk)}
    chunk_min_start = chunk[0].start
    chunk_max_end = chunk[-1].end

    paragraphs: list[Paragraph] = []
    for item in parsed:
        if not isinstance(item, dict):
            raise ValueError("Phần tử trong JSON Luồng 2 không phải đối tượng.")

        raw_text = item.get("text")
        if not isinstance(raw_text, str):
            raise ValueError("Thiếu trường 'text' hợp lệ trong đoạn văn JSON.")
        clean_text = _nfc(raw_text).strip()
        if not clean_text:
            raise ValueError("Đoạn văn JSON có 'text' rỗng.")

        start_id = item.get("start_id")
        end_id = item.get("end_id")
        raw_start = item.get("start")
        raw_end = item.get("end")
        seg_ids = item.get("segment_ids")

        if (
            isinstance(start_id, int)
            and not isinstance(start_id, bool)
            and isinstance(end_id, int)
            and not isinstance(end_id, bool)
        ):
            if start_id not in seg_by_id and end_id not in seg_by_id:
                raise ValueError("start_id và end_id không thuộc khối hiện tại.")
            s_seg = seg_by_id.get(start_id, chunk[0])
            e_seg = seg_by_id.get(end_id, chunk[-1])
            if s_seg.id in id_order and e_seg.id in id_order and id_order[s_seg.id] > id_order[e_seg.id]:
                s_seg, e_seg = e_seg, s_seg
            p_start = min(s_seg.start, e_seg.start)
            p_end = max(s_seg.end, e_seg.end)
        elif (
            isinstance(raw_start, (int, float))
            and not isinstance(raw_start, bool)
            and isinstance(raw_end, (int, float))
            and not isinstance(raw_end, bool)
            and math.isfinite(float(raw_start))
            and math.isfinite(float(raw_end))
        ):
            s_val = float(raw_start)
            e_val = float(raw_end)
            if e_val < s_val:
                s_val, e_val = e_val, s_val
            p_start = max(chunk_min_start, min(s_val, chunk_max_end))
            p_end = max(chunk_min_start, min(e_val, chunk_max_end))
            if p_end <= p_start:
                p_end = min(chunk_max_end, p_start + 0.1)
                if p_end <= p_start:
                    p_start = max(chunk_min_start, p_end - 0.1)
        elif isinstance(seg_ids, list) and seg_ids:
            matched = [
                seg_by_id[sid]
                for sid in seg_ids
                if isinstance(sid, int) and not isinstance(sid, bool) and sid in seg_by_id
            ]
            if not matched:
                raise ValueError("segment_ids không khớp đoạn nào trong khối.")
            p_start = min(s.start for s in matched)
            p_end = max(s.end for s in matched)
        else:
            raise ValueError("Thiếu mốc start_id/end_id hoặc start/end hợp lệ.")

        paragraphs.append(Paragraph(start=p_start, end=p_end, text=clean_text))

    return paragraphs


def _split_sentences(text: str) -> list[str]:
    stripped = _nfc(text).strip()
    if not stripped:
        return []
    return [s.strip() for s in _SENTENCE_SPLIT_RE.split(stripped) if s.strip()]


def _sentences_match(sent_a: str, sent_b: str) -> bool:
    words_a = _tokenize_norm_words(sent_a)
    words_b = _tokenize_norm_words(sent_b)
    if not words_a or not words_b:
        return _nfc(sent_a).strip().lower() == _nfc(sent_b).strip().lower()
    if words_a == words_b:
        return True
    joined_a = " ".join(words_a)
    joined_b = " ".join(words_b)
    if len(joined_a) >= 12 and len(joined_b) >= 12:
        return float(fuzz.ratio(joined_a, joined_b)) >= 90.0
    return False


def _merge_flow2_chunk_paragraphs(
    result_paragraphs: list[Paragraph],
    chunk_paragraphs: list[Paragraph],
    core_start: float,
    overlap_count: int,
) -> None:
    """Ghép các đoạn của khối mới vào danh sách kết quả và khử trùng lặp câu ở ranh giới."""
    candidates = (
        [p for p in chunk_paragraphs if p.end > core_start]
        if overlap_count > 0
        else list(chunk_paragraphs)
    )
    if not candidates:
        return

    if result_paragraphs:
        prev_sents: list[str] = []
        for prev_p in result_paragraphs[-3:]:
            prev_sents.extend(_split_sentences(prev_p.text))

        flat_new: list[tuple[int, str]] = []
        for idx, para in enumerate(candidates):
            for sent in _split_sentences(para.text):
                flat_new.append((idx, sent))

        max_overlap = min(len(prev_sents), len(flat_new))
        matched_k = 0
        for k in range(max_overlap, 0, -1):
            if all(_sentences_match(prev_sents[-k + j], flat_new[j][1]) for j in range(k)):
                matched_k = k
                break

        if matched_k > 0:
            flat_new = flat_new[matched_k:]
        elif overlap_count > 0 and candidates[0].start < core_start:
            window = prev_sents[-max(4, overlap_count * 3) :]
            drop_count = 0
            while drop_count < len(flat_new):
                para_idx = flat_new[drop_count][0]
                if candidates[para_idx].start >= core_start and drop_count == 0:
                    break
                if any(_sentences_match(w, flat_new[drop_count][1]) for w in window):
                    drop_count += 1
                else:
                    break
            if drop_count > 0:
                flat_new = flat_new[drop_count:]

        grouped: dict[int, list[str]] = {}
        for para_idx, sent in flat_new:
            grouped.setdefault(para_idx, []).append(sent)

        rebuilt: list[Paragraph] = []
        for para_idx, sents in grouped.items():
            orig = candidates[para_idx]
            merged_text = _nfc(" ".join(sents)).strip()
            if not merged_text:
                continue
            p_start = max(orig.start, core_start) if overlap_count > 0 and orig.start < core_start else orig.start
            rebuilt.append(Paragraph(start=p_start, end=orig.end, text=merged_text))
        candidates = rebuilt

    for para in candidates:
        prev_start = result_paragraphs[-1].start if result_paragraphs else 0.0
        p_start = max(para.start, prev_start)
        p_end = para.end if para.end > p_start else p_start + 0.01
        result_paragraphs.append(Paragraph(start=p_start, end=p_end, text=_nfc(para.text).strip()))


def _fallback_paragraph(core_segments: list[Segment], min_start: float) -> Paragraph:
    joined = " ".join(_nfc(seg.text).strip() for seg in core_segments if _nfc(seg.text).strip())
    if not joined:
        joined = " ".join(_nfc(seg.text) for seg in core_segments).strip()
    p_start = max(core_segments[0].start, min_start)
    p_end = max(seg.end for seg in core_segments)
    if p_end <= p_start:
        p_end = p_start + 0.01
    return Paragraph(start=p_start, end=p_end, text=_nfc(joined))


def _group_segments_to_paragraphs(
    segments: list[Segment],
    min_start: float = 0.0,
) -> list[Paragraph]:
    paragraphs: list[Paragraph] = []
    cur_group: list[Segment] = []
    cur_chars = 0
    prev_start = max(0.0, min_start)

    for seg in segments:
        seg_text = _nfc(seg.text).strip()
        if not seg_text:
            continue

        if cur_group:
            gap = seg.start - cur_group[-1].end
            projected_chars = cur_chars + 1 + len(seg_text)
            if gap >= _PARAGRAPH_FALLBACK_GAP_S or projected_chars > _PARAGRAPH_FALLBACK_MAX_CHARS:
                para = _fallback_paragraph(cur_group, min_start=prev_start)
                paragraphs.append(para)
                prev_start = para.start
                cur_group = [seg]
                cur_chars = len(seg_text)
                continue
            cur_group.append(seg)
            cur_chars = projected_chars
        else:
            cur_group = [seg]
            cur_chars = len(seg_text)

    if cur_group:
        paragraphs.append(_fallback_paragraph(cur_group, min_start=prev_start))

    return paragraphs


def segments_to_paragraphs(segments: list[Segment]) -> list[Paragraph]:
    """Gom các segment không rỗng thành Paragraph theo ngưỡng khoảng lặng và độ dài tối đa."""
    return _group_segments_to_paragraphs(segments, min_start=0.0)


def _summarize_paragraphs(paragraphs: list[Paragraph], max_chars: int = 300) -> str:
    joined = " ".join(_nfc(p.text).strip() for p in paragraphs if p.text.strip())
    if len(joined) <= max_chars:
        return joined
    return joined[:max_chars].rstrip() + "…"


def run_flow2(
    segments: list[Segment],
    terms: list[Term],
    llm: LLMClient,
    mode: Literal["verbatim", "smooth"],
    *,
    max_chunk_chars: int = _FLOW2_DEFAULT_MAX_CHARS,
    overlap_segments: int = _FLOW2_DEFAULT_OVERLAP,
) -> tuple[list[Paragraph], list[str]]:
    """Chạy hậu xử lý Luồng 2 (bản đọc hoàn chỉnh) theo chế độ verbatim hoặc smooth."""
    if mode not in ("verbatim", "smooth"):
        raise UserError(
            message_vi=f"Chế độ Luồng 2 không hợp lệ: {mode!r}.",
            hint_vi="Chỉ hỗ trợ hai chế độ 'verbatim' hoặc 'smooth'.",
        )

    if not segments:
        return ([], [])

    system_prompt = _build_flow2_system_prompt(mode)
    chunks = _split_flow2_chunks(
        segments,
        max_chunk_chars=max_chunk_chars,
        overlap_segments=overlap_segments,
    )

    result_paragraphs: list[Paragraph] = []
    warnings: list[str] = []
    prev_summary = ""

    for chunk_idx, (full_chunk, core_segments) in enumerate(chunks):
        overlap_count = len(full_chunk) - len(core_segments)
        chunk_text = " ".join(_nfc(seg.text) for seg in full_chunk)
        selected_terms = select_terms(chunk_text, terms, limit=_FLOW2_MAX_TERMS)
        user_prompt = _build_flow2_user_prompt(
            chunk=full_chunk,
            overlap_count=overlap_count,
            selected_terms=selected_terms,
            prev_summary=prev_summary,
        )

        chunk_paragraphs: list[Paragraph] | None = None
        try:
            raw_reply = llm.complete(system_prompt, user_prompt)
        except Exception as exc:
            warnings.append(
                f"Không thể gọi dịch vụ LLM cho Luồng 2 ở khối {chunk_idx + 1} ({exc}); "
                "đã dùng văn bản Luồng 1 làm bản đọc dự phòng."
            )
        else:
            try:
                chunk_paragraphs = _parse_flow2_paragraphs(raw_reply, full_chunk)
            except (ValueError, TypeError):
                warnings.append(
                    f"Khối {chunk_idx + 1} của Luồng 2 trả về JSON không hợp lệ; "
                    "đã dùng văn bản Luồng 1 làm bản đọc dự phòng."
                )

        if chunk_paragraphs is None:
            min_start = result_paragraphs[-1].start if result_paragraphs else 0.0
            fb_paragraphs = _group_segments_to_paragraphs(core_segments, min_start=min_start)
            if not fb_paragraphs:
                fb_paragraphs = [_fallback_paragraph(core_segments, min_start=min_start)]
            result_paragraphs.extend(fb_paragraphs)
            prev_summary = _summarize_paragraphs(fb_paragraphs)
        else:
            before_len = len(result_paragraphs)
            _merge_flow2_chunk_paragraphs(
                result_paragraphs=result_paragraphs,
                chunk_paragraphs=chunk_paragraphs,
                core_start=core_segments[0].start,
                overlap_count=overlap_count,
            )
            emitted = result_paragraphs[before_len:]
            if emitted:
                prev_summary = _summarize_paragraphs(emitted)
            else:
                prev_summary = _summarize_paragraphs(chunk_paragraphs)

    return (result_paragraphs, warnings)
