
"""Quản lý gói thuật ngữ, danh sách người dùng, trộn ưu tiên và tạo prompt ASR (FR-06..FR-08, FR-11)."""

from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz

from config import Config
from errors import UserError
from schemas import Replacement, Segment, Term

_REQUIRED_CSV_COLUMNS = ("term", "variants", "keep_english", "vi_equivalent")
_TRUE_VALUES = {"true", "1", "yes"}
_FALSE_VALUES = {"false", "0", "no"}
_SHORT_VARIANT_EXACT_LEN = 5
_TOKEN_RE = re.compile(r"[\w]+(?:[./+&'-][\w]+)*", re.UNICODE)
_VIETNAMESE_DIACRITICS_RE = re.compile(
    r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]",
    re.IGNORECASE,
)


def _nfc(text: str) -> str:
    """Chuẩn hóa chuỗi về Unicode NFC."""
    return unicodedata.normalize("NFC", text)


def _normalize_nfc(value: Any) -> Any:
    """Chuẩn hóa đệ quy mọi chuỗi trong cấu trúc JSON về Unicode NFC."""
    if isinstance(value, str):
        return _nfc(value)
    if isinstance(value, list):
        return [_normalize_nfc(item) for item in value]
    if isinstance(value, dict):
        return {_nfc(k) if isinstance(k, str) else k: _normalize_nfc(v) for k, v in value.items()}
    return value


def _optional_str(value: Any) -> str | None:
    """Chuyển giá trị tùy chọn thành chuỗi NFC đã cắt khoảng trắng, hoặc None nếu rỗng."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise UserError(
            "Dữ liệu thuật ngữ có trường chuỗi không hợp lệ.",
            "Hãy kiểm tra các trường văn bản trong tệp glossary JSON.",
        )
    cleaned = _nfc(value).strip()
    return cleaned if cleaned else None


def _dedupe_variants(items: list[str]) -> list[str]:
    """Chuẩn hóa NFC, cắt khoảng trắng và loại bỏ biến thể trùng lặp theo thứ tự."""
    variants: list[str] = []
    seen: set[str] = set()
    for item in items:
        cleaned = _nfc(item).strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            variants.append(cleaned)
    return variants


def _parse_variants(raw_variants: Any, term_name: str) -> list[str]:
    """Chuẩn hóa danh sách biến thể phát âm từ JSON glossary."""
    if raw_variants is None:
        return []
    if not isinstance(raw_variants, list):
        raise UserError(
            f"Trường 'variants' của thuật ngữ '{term_name}' phải là danh sách.",
            "Hãy sửa 'variants' thành mảng chuỗi JSON, ví dụ: [\"pai thon\"].",
        )
    for item in raw_variants:
        if not isinstance(item, str):
            raise UserError(
                f"Biến thể trong 'variants' của thuật ngữ '{term_name}' phải là chuỗi.",
                "Hãy đảm bảo mọi phần tử trong 'variants' đều là văn bản.",
            )
    return _dedupe_variants(raw_variants)


def load_glossary(path: Path) -> list[Term]:
    """Đọc tệp glossary JSON (UTF-8, chuẩn NFC) và trả về danh sách Term."""
    target = Path(path)
    if not target.exists() or not target.is_file():
        raise UserError(
            f"Không tìm thấy tệp glossary: '{target.name}'.",
            "Hãy kiểm tra lại đường dẫn tệp JSON của gói thuật ngữ.",
        )

    try:
        raw_text = target.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise UserError(
            f"Không thể đọc tệp glossary '{target.name}' với mã hóa UTF-8.",
            "Hãy lưu lại tệp theo định dạng JSON UTF-8 hợp lệ.",
        ) from exc

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise UserError(
            f"Tệp glossary '{target.name}' không đúng định dạng JSON ({exc.msg}).",
            "Hãy kiểm tra cú pháp JSON của tệp thuật ngữ.",
        ) from exc

    data = _normalize_nfc(parsed)
    if not isinstance(data, dict) or not isinstance(data.get("terms"), list):
        raise UserError(
            f"Tệp glossary '{target.name}' thiếu danh sách 'terms' hợp lệ.",
            "Cấu trúc JSON cần có đối tượng gốc chứa khóa 'terms' dạng mảng.",
        )

    terms: list[Term] = []
    for index, item in enumerate(data["terms"], start=1):
        if not isinstance(item, dict):
            raise UserError(
                f"Mục thuật ngữ thứ {index} trong '{target.name}' không phải đối tượng JSON.",
                "Mỗi phần tử trong 'terms' phải là một đối tượng có khóa 'term'.",
            )

        raw_term = item.get("term")
        if not isinstance(raw_term, str) or not raw_term.strip():
            raise UserError(
                f"Mục thuật ngữ thứ {index} trong '{target.name}' thiếu trường 'term' hợp lệ.",
                "Mỗi mục trong 'terms' bắt buộc phải có chuỗi 'term' khác rỗng.",
            )
        term_name = _nfc(raw_term).strip()

        raw_keep = item.get("keep_english", True)
        if raw_keep is None:
            keep_english = True
        elif isinstance(raw_keep, bool):
            keep_english = raw_keep
        else:
            raise UserError(
                f"Trường 'keep_english' của thuật ngữ '{term_name}' phải là true hoặc false.",
                "Hãy đặt giá trị boolean true/false cho 'keep_english'.",
            )

        raw_source = item.get("source")
        source = _optional_str(raw_source) or "builtin"

        raw_score = item.get("score")
        score: float | None
        if raw_score is None:
            score = None
        elif isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool):
            score = float(raw_score)
        else:
            raise UserError(
                f"Trường 'score' của thuật ngữ '{term_name}' phải là số.",
                "Hãy đặt giá trị số hoặc null cho 'score'.",
            )

        terms.append(
            Term(
                term=term_name,
                variants=_parse_variants(item.get("variants"), term_name),
                keep_english=keep_english,
                vi_equivalent=_optional_str(item.get("vi_equivalent")),
                source=source,
                source_title=_optional_str(item.get("source_title")),
                source_page=_optional_str(item.get("source_page")),
                retrieved_at=_optional_str(item.get("retrieved_at")),
                score=score,
            )
        )

    return terms


def load_domain_terms(domain: str, glossaries_dir: Path) -> tuple[list[Term], list[str]]:
    """Nạp gói thuật ngữ theo lĩnh vực; trả về cảnh báo tiếng Việt nếu chưa có tệp."""
    normalized_domain = _nfc(domain).strip()
    file_path = Path(glossaries_dir) / f"{normalized_domain}.json"
    if not file_path.exists():
        warning = (
            f"Chưa có gói thuật ngữ dựng sẵn cho lĩnh vực '{normalized_domain}'. "
            "Hệ thống tiếp tục xử lý không dùng glossary."
        )
        return [], [warning]
    return load_glossary(file_path), []


def _parse_csv_bool(raw_value: str, row_number: int) -> bool:
    """Phân tích giá trị boolean trong cột keep_english của tệp CSV."""
    cleaned = raw_value.strip().lower()
    if cleaned == "" or cleaned in _TRUE_VALUES:
        return True
    if cleaned in _FALSE_VALUES:
        return False
    raise UserError(
        f"Giá trị cột 'keep_english' không hợp lệ ở dòng {row_number}: '{raw_value.strip()}'.",
        "Chỉ chấp nhận true/false, 1/0, yes/no hoặc để trống (mặc định true).",
    )


def _load_user_csv(content: str, filename: str) -> list[Term]:
    """Đọc danh sách thuật ngữ người dùng từ nội dung CSV đã chuẩn hóa NFC."""
    reader = csv.DictReader(io.StringIO(content, newline=""))
    if not reader.fieldnames:
        raise UserError(
            f"Tệp CSV '{filename}' trống hoặc thiếu dòng tiêu đề.",
            "Hãy thêm dòng tiêu đề gồm: term, variants, keep_english, vi_equivalent.",
        )

    normalized_headers = [col.strip() for col in reader.fieldnames]
    missing = [col for col in _REQUIRED_CSV_COLUMNS if col not in normalized_headers]
    if missing:
        raise UserError(
            f"Tệp CSV '{filename}' thiếu các cột bắt buộc: {', '.join(missing)}.",
            "Hãy đảm bảo tệp CSV có đủ 4 cột: term, variants, keep_english, vi_equivalent.",
        )
    reader.fieldnames = normalized_headers

    terms: list[Term] = []
    for row_number, row in enumerate(reader, start=2):
        if all(not (row.get(col) or "").strip() for col in _REQUIRED_CSV_COLUMNS):
            continue

        term_name = (row.get("term") or "").strip()
        if not term_name:
            raise UserError(
                f"Dòng {row_number} trong tệp CSV '{filename}' bị thiếu giá trị cột 'term'.",
                "Hãy điền thuật ngữ vào cột 'term' hoặc xóa dòng trống.",
            )

        variants_raw = (row.get("variants") or "").strip()
        variants = _dedupe_variants(variants_raw.split("|")) if variants_raw else []
        keep_english = _parse_csv_bool(row.get("keep_english") or "", row_number)
        vi_raw = (row.get("vi_equivalent") or "").strip()

        terms.append(
            Term(
                term=term_name,
                variants=variants,
                keep_english=keep_english,
                vi_equivalent=vi_raw or None,
                source="user",
            )
        )

    return terms


def _load_user_txt(content: str) -> list[Term]:
    """Đọc danh sách thuật ngữ người dùng từ tệp văn bản .txt (mỗi dòng một thuật ngữ)."""
    terms: list[Term] = []
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        keep_english = not bool(_VIETNAMESE_DIACRITICS_RE.search(line))
        terms.append(
            Term(
                term=line,
                variants=[],
                keep_english=keep_english,
                source="user",
            )
        )
    return terms


def load_user_terms(path: Path) -> list[Term]:
    """Nạp danh sách thuật ngữ của người dùng từ tệp .csv (UTF-8 BOM) hoặc .txt."""
    target = Path(path)
    if not target.exists() or not target.is_file():
        raise UserError(
            f"Không tìm thấy tệp thuật ngữ người dùng: '{target.name}'.",
            "Hãy kiểm tra lại đường dẫn tệp .csv hoặc .txt.",
        )

    suffix = target.suffix.lower()
    if suffix not in {".csv", ".txt"}:
        raise UserError(
            f"Định dạng tệp '{target.name}' không được hỗ trợ.",
            "Hệ thống chỉ hỗ trợ danh sách thuật ngữ dạng .csv hoặc .txt.",
        )

    try:
        content = _nfc(target.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError) as exc:
        raise UserError(
            f"Không thể đọc tệp '{target.name}' với mã hóa UTF-8.",
            "Hãy lưu lại tệp dưới dạng UTF-8 hoặc UTF-8 BOM.",
        ) from exc

    if suffix == ".csv":
        return _load_user_csv(content, target.name)
    return _load_user_txt(content)


def _copy_term(item: Term) -> Term:
    """Tạo bản sao độc lập của Term với chuỗi đã chuẩn hóa NFC."""
    return Term(
        term=_nfc(item.term).strip(),
        variants=_dedupe_variants(item.variants),
        keep_english=item.keep_english,
        vi_equivalent=_optional_str(item.vi_equivalent),
        source=_optional_str(item.source) or "builtin",
        source_title=_optional_str(item.source_title),
        source_page=_optional_str(item.source_page),
        retrieved_at=_optional_str(item.retrieved_at),
        score=item.score,
    )


def merge_terms(user: list[Term], builtin: list[Term], wiki: list[Term]) -> list[Term]:
    """Trộn thuật ngữ theo thứ tự ưu tiên user > builtin > wiki, không làm biến đổi đầu vào."""
    merged: list[Term] = []
    by_key: dict[str, Term] = {}

    for group in (user, builtin, wiki):
        for item in group:
            canonical = _nfc(item.term).strip()
            if not canonical:
                continue
            key = canonical.lower()
            if key not in by_key:
                copied = _copy_term(item)
                by_key[key] = copied
                merged.append(copied)
                continue

            existing = by_key[key]
            existing_variants = set(existing.variants)
            for variant in item.variants:
                cleaned = _nfc(variant).strip()
                if cleaned and cleaned not in existing_variants:
                    existing_variants.add(cleaned)
                    existing.variants.append(cleaned)

    return merged


_SOURCE_PRIORITY: dict[str, int] = {
    "user": 0,
    "metadata": 1,
    "asr_raw": 1,
    "doc": 1,
    "user_correction": 2,
    "builtin": 3,
    "asr_raw_high": 4,
    "llm_domain": 5,
    "related_terms": 6,
}
_NON_HOTWORD_ALWAYS = frozenset({"related_terms"})
_NON_EVIDENCED_SOURCES = frozenset({"llm_domain", "related_terms"})


def _source_priority(source: str) -> int:
    """Trả về thứ tự ưu tiên nguồn thuật ngữ cho bias ASR (nhỏ hơn = ưu tiên cao hơn)."""
    return _SOURCE_PRIORITY.get((source or "").strip().lower(), 7)


def _prioritize_terms(terms: list[Term]) -> list[Term]:
    """Sắp xếp thuật ngữ ổn định theo thứ tự ưu tiên nguồn."""
    return sorted(terms, key=lambda item: _source_priority(item.source))


def _filter_hotword_candidates(terms: list[Term], *, evidenced_only: bool) -> list[Term]:
    blocked = _NON_EVIDENCED_SOURCES if evidenced_only else _NON_HOTWORD_ALWAYS
    return [item for item in terms if (item.source or "").strip().lower() not in blocked]


def _join_terms_within_limits(
    terms: list[Term],
    max_chars: int,
    max_terms: int | None = None,
) -> str:
    """Nối các thuật ngữ NFC duy nhất theo giới hạn ký tự và số lượng, không cắt ngang thuật ngữ."""
    if max_chars <= 0 or not terms or (max_terms is not None and max_terms <= 0):
        return ""

    selected: list[str] = []
    seen_lower: set[str] = set()
    current_len = 0

    for item in terms:
        if max_terms is not None and len(selected) >= max_terms:
            break
        canonical = _nfc(item.term).strip()
        if not canonical:
            continue
        key = canonical.lower()
        if key in seen_lower:
            continue
        seen_lower.add(key)

        sep_len = 2 if selected else 0
        if current_len + sep_len + len(canonical) <= max_chars:
            selected.append(canonical)
            current_len += sep_len + len(canonical)

    return ", ".join(selected)


def build_asr_prompt(
    terms: list[Term],
    max_chars: int = 400,
    *,
    topic_label: str | None = None,
) -> str:
    """Tạo initial_prompt cho ASR từ danh sách thuật ngữ, không cắt ngang thuật ngữ."""
    clean_topic = _nfc(topic_label).strip() if topic_label else ""
    if clean_topic and max_chars > 0:
        prefix = f"Chủ đề: {clean_topic}. "
        if len(prefix) < max_chars:
            joined = _join_terms_within_limits(terms, max_chars=max_chars - len(prefix))
            return f"{prefix}{joined}" if joined else prefix.rstrip()
    return _join_terms_within_limits(terms, max_chars=max_chars)


def build_hotwords(
    terms: list[Term],
    cfg: Config,
    *,
    evidenced_only: bool = False,
) -> str:
    """Tạo chuỗi hotwords ưu tiên nguồn (loại bỏ related_terms và tùy chọn loại llm_domain), theo giới hạn."""
    candidates = _filter_hotword_candidates(terms, evidenced_only=evidenced_only)
    return _join_terms_within_limits(
        _prioritize_terms(candidates),
        max_chars=cfg.asr.hotwords_max_chars,
        max_terms=cfg.asr.hotwords_max_terms,
    )


def build_asr_bias_inputs(
    terms: list[Term],
    cfg: Config,
    *,
    topic_label: str | None = None,
    evidenced_hotwords_only: bool = False,
) -> tuple[str | None, str | None]:
    """Định tuyến thuật ngữ thành (initial_prompt, hotwords) theo cấu hình asr.bias."""
    if not cfg.glossary.use_asr or not terms:
        return None, None
    if cfg.asr.bias not in {"hotwords", "initial_prompt", "both"}:
        raise ValueError(f"Unsupported asr.bias mode: {cfg.asr.bias!r}")
    prioritized = _prioritize_terms(terms)
    prompt = (
        build_asr_prompt(
            prioritized,
            max_chars=cfg.asr.prompt_max_chars,
            topic_label=topic_label,
        )
        or None
        if cfg.asr.bias in {"initial_prompt", "both"}
        else None
    )
    hotwords = (
        build_hotwords(prioritized, cfg, evidenced_only=evidenced_hotwords_only) or None
        if cfg.asr.bias in {"hotwords", "both"}
        else None
    )
    return prompt, hotwords


def can_reuse_raw_pass(cfg: Config, active_terms: list[Term]) -> bool:
    """Chỉ cho phép dùng lại kết quả raw-pass khi cùng pipeline ASR và không có bias thuật ngữ hoạt động."""
    if cfg.asr.raw_pipeline != cfg.asr.main_pipeline:
        return False
    return (not cfg.glossary.use_asr) or (not active_terms)


def strip_diacritics(text: str) -> str:
    """Loại bỏ dấu tiếng Việt (xử lý riêng đ/Đ -> d/D) và nhất quán cho cả NFC/NFD."""
    nfc_text = _nfc(text).replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFD", nfc_text)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def _normalize_match_text(text: str) -> str:
    return " ".join(strip_diacritics(text).lower().split())


@dataclass(frozen=True)
class _RuleCandidate:
    term: Term
    variant_norm: str
    word_count: int
    exact_only: bool
    is_ascii_variant: bool


def _build_rule_candidates(terms: list[Term]) -> dict[int, list[_RuleCandidate]]:
    by_word_count: dict[int, list[_RuleCandidate]] = {}
    seen: set[tuple[str, str]] = set()

    for item in terms:
        canonical = _nfc(item.term).strip()
        if not canonical:
            continue
        raw_patterns = [*item.variants, canonical]
        for raw_pattern in raw_patterns:
            cleaned = _nfc(raw_pattern).strip()
            norm = _normalize_match_text(cleaned)
            if not norm:
                continue
            dedup_key = (canonical.lower(), norm)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)

            word_count = len(norm.split())
            by_word_count.setdefault(word_count, []).append(
                _RuleCandidate(
                    term=item,
                    variant_norm=norm,
                    word_count=word_count,
                    exact_only=len(norm) < _SHORT_VARIANT_EXACT_LEN,
                    is_ascii_variant=not bool(_VIETNAMESE_DIACRITICS_RE.search(cleaned)),
                )
            )
    return by_word_count


def _apply_rules_to_text(
    text: str,
    segment_id: int,
    by_word_count: dict[int, list[_RuleCandidate]],
    word_counts_desc: list[int],
    threshold: float,
) -> tuple[str, list[Replacement]]:
    nfc_text = _nfc(text)
    tokens = [
        (m.group(0), _normalize_match_text(m.group(0)), m.start(), m.end())
        for m in _TOKEN_RE.finditer(nfc_text)
    ]
    if not tokens:
        return nfc_text, []

    used = [False] * len(tokens)
    planned: list[tuple[int, int, str, Replacement]] = []

    for wc in word_counts_desc:
        if wc > len(tokens):
            continue
        candidates = by_word_count[wc]
        for idx in range(0, len(tokens) - wc + 1):
            if any(used[idx : idx + wc]):
                continue

            span_start = tokens[idx][2]
            span_end = tokens[idx + wc - 1][3]
            original_slice = nfc_text[span_start:span_end]
            has_viet_diacritics = bool(_VIETNAMESE_DIACRITICS_RE.search(original_slice))
            window_norm = " ".join(tokens[k][1] for k in range(idx, idx + wc))

            best_cand: _RuleCandidate | None = None
            best_score = -1.0

            for cand in candidates:
                # Tránh sửa nhầm từ tiếng Việt có dấu (vd: "cách") vào mẫu thuần ASCII (vd: "cache")
                if cand.is_ascii_variant and has_viet_diacritics and cand.term.keep_english:
                    continue

                if window_norm == cand.variant_norm:
                    best_cand = cand
                    best_score = 100.0
                    break

                if cand.exact_only or len(window_norm) < _SHORT_VARIANT_EXACT_LEN:
                    continue

                max_len_diff = max(2, len(cand.variant_norm) // 4)
                if abs(len(window_norm) - len(cand.variant_norm)) > max_len_diff:
                    continue

                score = float(fuzz.ratio(window_norm, cand.variant_norm))
                if score >= threshold and score > best_score:
                    best_cand = cand
                    best_score = score

            if best_cand is None:
                continue

            for k in range(idx, idx + wc):
                used[k] = True

            replacement_text = _nfc(best_cand.term.term).strip()
            if original_slice == replacement_text:
                continue

            planned.append(
                (
                    span_start,
                    span_end,
                    replacement_text,
                    Replacement(
                        segment_id=segment_id,
                        original=original_slice,
                        replaced=replacement_text,
                        score=round(best_score, 2),
                    ),
                )
            )

    if not planned:
        return nfc_text, []

    planned.sort(key=lambda item: item[0])
    pieces: list[str] = []
    cursor = 0
    replacements: list[Replacement] = []
    for start_c, end_c, replacement_text, rep in planned:
        pieces.append(nfc_text[cursor:start_c])
        pieces.append(replacement_text)
        cursor = end_c
        replacements.append(rep)
    pieces.append(nfc_text[cursor:])

    return "".join(pieces), replacements


def apply_rules(
    segments: list[Segment],
    terms: list[Term],
    threshold: float,
) -> tuple[list[Segment], list[Replacement]]:
    """Khớp luật fuzzy chuẩn hóa thuật ngữ theo ranh giới từ, bảo toàn dấu câu, mốc thời gian và thuật ngữ gốc."""
    if not segments:
        return [], []
    if not terms:
        return [
            Segment(id=s.id, start=s.start, end=s.end, text=_nfc(s.text), words=s.words)
            for s in segments
        ], []

    by_word_count = _build_rule_candidates(terms)
    word_counts_desc = sorted(by_word_count.keys(), reverse=True)

    updated: list[Segment] = []
    all_replacements: list[Replacement] = []

    for seg in segments:
        new_text, seg_reps = _apply_rules_to_text(
            text=seg.text,
            segment_id=seg.id,
            by_word_count=by_word_count,
            word_counts_desc=word_counts_desc,
            threshold=threshold,
        )
        updated.append(
            Segment(
                id=seg.id,
                start=seg.start,
                end=seg.end,
                text=new_text,
                words=seg.words,
            )
        )
        all_replacements.extend(seg_reps)

    return updated, all_replacements


def save_replacements(replacements: list[Replacement], path: Path) -> None:
    """Lưu nhật ký các vị trí đã thay thế ra tệp JSON UTF-8 (FR-12)."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = [asdict(item) for item in replacements]
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
