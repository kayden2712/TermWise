"""Tra cứu thuật ngữ ứng viên từ Wikipedia tiếng Việt, duyệt/lưu gói và gợi ý biến thể (Task 13, 14)."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

from config import Config
from errors import UserError
from glossary import load_glossary, merge_terms, strip_diacritics
from llm_client import LLMClient
from schemas import Candidate, Term, VariantEvidence

WIKI_API_URL = "https://vi.wikipedia.org/w/api.php"
DEFAULT_CACHE_DIR = Path(__file__).resolve().parent / "cache" / "wiki"

_LANGLINKS_BATCH_SIZE = 50
_MAX_CONTINUATIONS = 5
_MAX_WORDS = 4
_UNLINKED_TEXT_BASE_SCORE = 0.5
_SOFT_WARNING = "Tạm thời chưa dùng được thuật ngữ từ Wikipedia; tiếp tục dùng từ điển hiện có."

_VIETNAMESE_DIACRITICS_RE = re.compile(
    r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]",
    re.IGNORECASE,
)
_TRAILING_PAREN_RE = re.compile(r"\s*\([^()]*\)\s*$")
_PURE_NUMERIC_RE = re.compile(r"[\d\s.,:/-]+")
_DATE_OR_CENTURY_RE = re.compile(
    r"^(?:(?:năm|tháng|ngày|thế\s*k[ỷỉ]|thập\s*niên|year|century|decade)\s+[ivxlcdm\d.,/-]+|\d+(?:st|nd|rd|th)?\s+century)$",
    re.IGNORECASE,
)


class _WikiFetchError(Exception):
    """Lỗi mềm khi gọi hoặc giải mã phản hồi MediaWiki API."""


@dataclass
class _CandidateRecord:
    raw_title: str
    cleaned_title: str
    score: float
    best_page_score: float
    source_title: str
    source_page: str
    vi_equivalent: str | None = None
    is_langlink: bool = False


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _is_list_or_namespace(title: str) -> bool:
    if ":" in title:
        return True
    lower = title.lower()
    return (
        lower.startswith("danh sách")
        or lower.startswith("list of")
        or lower.startswith("lists of")
    )


def _is_number_or_year(title: str) -> bool:
    if _PURE_NUMERIC_RE.fullmatch(title):
        return True
    return _DATE_OR_CENTURY_RE.fullmatch(title) is not None


def _clean_candidate_title(raw_title: str) -> str | None:
    """Làm sạch và lọc tiêu đề Wikipedia theo FR-56, FR-58."""
    title = _nfc(raw_title).strip()
    if not title or _is_list_or_namespace(title) or _is_number_or_year(title):
        return None

    cleaned = _TRAILING_PAREN_RE.sub("", title).strip()
    if not cleaned or _is_list_or_namespace(cleaned) or _is_number_or_year(cleaned):
        return None

    if len(cleaned.split()) > _MAX_WORDS:
        return None
    return cleaned


def _build_source_page_url(source_title: str) -> str:
    encoded = quote(_nfc(source_title).replace(" ", "_"), safe="/:()_")
    return f"https://vi.wikipedia.org/wiki/{encoded} (CC BY-SA 4.0)"


def _count_occurrences(term_text: str, page_text: str) -> int:
    if not term_text or not page_text:
        return 0
    pattern = re.compile(rf"(?<!\w){re.escape(term_text)}(?!\w)", re.IGNORECASE)
    return len(pattern.findall(page_text))


def _iter_pages(query_data: dict[str, Any]) -> list[dict[str, Any]]:
    pages = query_data.get("pages")
    if isinstance(pages, dict):
        return [p for p in pages.values() if isinstance(p, dict)]
    if isinstance(pages, list):
        return [p for p in pages if isinstance(p, dict)]
    return []


def _extract_page_text(page: dict[str, Any]) -> str:
    extract = page.get("extract")
    if isinstance(extract, str) and extract:
        return _nfc(extract)
    revisions = page.get("revisions")
    if isinstance(revisions, list) and revisions:
        first = revisions[0]
        if isinstance(first, dict):
            slots = first.get("slots")
            if isinstance(slots, dict):
                main_slot = slots.get("main")
                if isinstance(main_slot, dict):
                    content = main_slot.get("*") or main_slot.get("content")
                    if isinstance(content, str):
                        return _nfc(content)
            content = first.get("*") or first.get("content")
            if isinstance(content, str):
                return _nfc(content)
    return ""


def _make_cache_path(cache_dir: Path, url: str, params: dict[str, Any]) -> Path:
    sorted_params = sorted((str(k), str(v)) for k, v in params.items())
    payload = json.dumps(
        {"url": url, "params": sorted_params},
        ensure_ascii=False,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return cache_dir / f"{digest}.json"


def _fetch_json(
    session: Any,
    url: str,
    params: dict[str, Any],
    headers: dict[str, str],
    timeout_s: float,
    cache_dir: Path,
    use_cache: bool,
) -> dict[str, Any]:
    cache_path = _make_cache_path(cache_dir, url, params)
    if use_cache and cache_path.is_file():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and "error" not in cached:
                return cached
        except (OSError, ValueError):
            pass

    try:
        resp = session.get(url, params=params, headers=headers, timeout=timeout_s)
    except (requests.RequestException, TimeoutError, OSError) as exc:
        raise _WikiFetchError(str(exc)) from exc

    status_code = getattr(resp, "status_code", 200)
    if isinstance(status_code, int) and status_code >= 400:
        raise _WikiFetchError(f"HTTP {status_code}")

    try:
        data = resp.json()
    except (ValueError, TypeError) as exc:
        raise _WikiFetchError(f"Invalid JSON: {exc}") from exc

    if not isinstance(data, dict) or "error" in data:
        raise _WikiFetchError("Unexpected MediaWiki response payload")

    if use_cache:
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(
                json.dumps(data, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass

    return data


def _search_pages(
    session: Any,
    topic: str,
    cfg: Config,
    headers: dict[str, str],
    cache_dir: Path,
) -> list[str]:
    params = {
        "action": "query",
        "list": "search",
        "srsearch": topic,
        "srlimit": cfg.wiki.max_pages,
        "format": "json",
    }
    data = _fetch_json(
        session,
        WIKI_API_URL,
        params,
        headers,
        cfg.wiki.timeout_s,
        cache_dir,
        cfg.wiki.use_cache,
    )
    query = data.get("query")
    if not isinstance(query, dict):
        raise _WikiFetchError("Missing query in search response")
    search_items = query.get("search")
    if not isinstance(search_items, list) or not search_items:
        raise _WikiFetchError("Empty search result")

    titles: list[str] = []
    for item in search_items[: cfg.wiki.max_pages]:
        if isinstance(item, dict) and isinstance(item.get("title"), str):
            title = _nfc(item["title"]).strip()
            if title:
                titles.append(title)
    if not titles:
        raise _WikiFetchError("No valid titles in search result")
    return titles


def _fetch_page_links_and_text(
    session: Any,
    page_title: str,
    cfg: Config,
    headers: dict[str, str],
    cache_dir: Path,
) -> tuple[list[str], str]:
    link_titles: list[str] = []
    page_text = ""
    plcontinue: str | None = None

    for _ in range(_MAX_CONTINUATIONS):
        params: dict[str, Any] = {
            "action": "query",
            "titles": page_title,
            "prop": "links|extracts",
            "plnamespace": 0,
            "pllimit": "max",
            "explaintext": 1,
            "format": "json",
        }
        if plcontinue is not None:
            params["plcontinue"] = plcontinue

        data = _fetch_json(
            session,
            WIKI_API_URL,
            params,
            headers,
            cfg.wiki.timeout_s,
            cache_dir,
            cfg.wiki.use_cache,
        )
        query = data.get("query")
        if not isinstance(query, dict):
            break

        for page in _iter_pages(query):
            if not page_text:
                page_text = _extract_page_text(page)
            links = page.get("links")
            if isinstance(links, list):
                for link in links:
                    if not isinstance(link, dict):
                        continue
                    if link.get("ns", 0) != 0:
                        continue
                    raw = link.get("title")
                    if isinstance(raw, str):
                        normalized = _nfc(raw).strip()
                        if normalized:
                            link_titles.append(normalized)

        cont = data.get("continue")
        if isinstance(cont, dict) and isinstance(cont.get("plcontinue"), str):
            plcontinue = cont["plcontinue"]
        else:
            break

    return link_titles, page_text


def _fetch_english_langlinks(
    session: Any,
    raw_titles: list[str],
    cfg: Config,
    headers: dict[str, str],
    cache_dir: Path,
) -> dict[str, list[str]]:
    """Trả về ánh xạ từ tiêu đề trang tiếng Việt gốc -> danh sách tiêu đề tiếng Anh."""
    results: dict[str, list[str]] = {}
    for start in range(0, len(raw_titles), _LANGLINKS_BATCH_SIZE):
        batch = raw_titles[start : start + _LANGLINKS_BATCH_SIZE]
        if not batch:
            continue
        params = {
            "action": "query",
            "titles": "|".join(batch),
            "prop": "langlinks",
            "lllang": "en",
            "lllimit": "max",
            "format": "json",
        }
        data = _fetch_json(
            session,
            WIKI_API_URL,
            params,
            headers,
            cfg.wiki.timeout_s,
            cache_dir,
            cfg.wiki.use_cache,
        )
        query = data.get("query")
        if not isinstance(query, dict):
            continue

        norm_reverse: dict[str, str] = {}
        normalized_list = query.get("normalized")
        if isinstance(normalized_list, list):
            for entry in normalized_list:
                if isinstance(entry, dict):
                    frm = entry.get("from")
                    to = entry.get("to")
                    if isinstance(frm, str) and isinstance(to, str):
                        norm_reverse[_nfc(to)] = _nfc(frm)

        for page in _iter_pages(query):
            returned_title = page.get("title")
            if not isinstance(returned_title, str):
                continue
            returned_nfc = _nfc(returned_title)
            source_raw = norm_reverse.get(returned_nfc, returned_nfc)
            langlinks = page.get("langlinks")
            if not isinstance(langlinks, list):
                continue
            en_titles: list[str] = []
            for ll in langlinks:
                if not isinstance(ll, dict):
                    continue
                if ll.get("lang") != "en":
                    continue
                en_raw = ll.get("*") or ll.get("title")
                if isinstance(en_raw, str):
                    en_nfc = _nfc(en_raw).strip()
                    if en_nfc:
                        en_titles.append(en_nfc)
            if en_titles:
                results.setdefault(source_raw, []).extend(en_titles)

    return results


def _build_term(record: _CandidateRecord, retrieved_at: str) -> Term:
    term_text = record.cleaned_title
    is_vi = not record.is_langlink and _VIETNAMESE_DIACRITICS_RE.search(term_text) is not None
    if is_vi:
        keep_english = False
        no_diacritics = " ".join(strip_diacritics(term_text).lower().split())
        variants = [no_diacritics] if no_diacritics and no_diacritics != term_text.lower() else []
    else:
        keep_english = True
        variants = []

    return Term(
        term=term_text,
        variants=variants,
        keep_english=keep_english,
        vi_equivalent=record.vi_equivalent,
        source="wiki",
        source_title=record.source_title,
        source_page=record.source_page,
        retrieved_at=retrieved_at,
        score=record.score,
    )


def fetch_candidates(
    topic: str,
    cfg: Config,
    session=None,
    *,
    cache_dir: Path | None = None,
) -> tuple[list[Term], list[str]]:
    """Tra cứu thuật ngữ ứng viên từ Wikipedia tiếng Việt theo chủ đề."""
    normalized_topic = _nfc(topic).strip()
    if not normalized_topic:
        return [], []

    resolved_cache_dir = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR
    headers = {"User-Agent": cfg.wiki.user_agent}
    owns_session = session is None
    active_session = requests.Session() if owns_session else session

    try:
        source_titles = _search_pages(active_session, normalized_topic, cfg, headers, resolved_cache_dir)

        candidates_by_key: dict[str, _CandidateRecord] = {}
        for source_title in source_titles:
            link_titles, page_text = _fetch_page_links_and_text(
                active_session,
                source_title,
                cfg,
                headers,
                resolved_cache_dir,
            )
            source_page_url = _build_source_page_url(source_title)
            seen_in_page: set[str] = set()

            for raw_link in link_titles:
                cleaned = _clean_candidate_title(raw_link)
                if cleaned is None:
                    continue
                key = cleaned.lower()
                if key in seen_in_page:
                    continue
                seen_in_page.add(key)

                occurrences = _count_occurrences(cleaned, page_text)
                page_score = float(occurrences) if occurrences > 0 else _UNLINKED_TEXT_BASE_SCORE

                existing = candidates_by_key.get(key)
                if existing is None:
                    candidates_by_key[key] = _CandidateRecord(
                        raw_title=raw_link,
                        cleaned_title=cleaned,
                        score=page_score,
                        best_page_score=page_score,
                        source_title=source_title,
                        source_page=source_page_url,
                    )
                else:
                    existing.score += page_score
                    if page_score > existing.best_page_score:
                        existing.best_page_score = page_score
                        existing.raw_title = raw_link
                        existing.cleaned_title = cleaned
                        existing.source_title = source_title
                        existing.source_page = source_page_url

        if candidates_by_key:
            vi_records = sorted(
                candidates_by_key.values(),
                key=lambda r: (-r.score, r.cleaned_title.lower()),
            )
            raw_titles_for_langlinks = [r.raw_title for r in vi_records]
            langlinks_map = _fetch_english_langlinks(
                active_session,
                raw_titles_for_langlinks,
                cfg,
                headers,
                resolved_cache_dir,
            )

            for record in vi_records:
                en_titles = langlinks_map.get(record.raw_title, [])
                for en_raw in en_titles:
                    en_cleaned = _clean_candidate_title(en_raw)
                    if en_cleaned is None:
                        continue
                    en_key = en_cleaned.lower()
                    vi_equiv = (
                        record.cleaned_title
                        if en_key != record.cleaned_title.lower()
                        else None
                    )
                    existing = candidates_by_key.get(en_key)
                    if existing is None:
                        candidates_by_key[en_key] = _CandidateRecord(
                            raw_title=en_raw,
                            cleaned_title=en_cleaned,
                            score=record.score,
                            best_page_score=record.best_page_score,
                            source_title=record.source_title,
                            source_page=record.source_page,
                            vi_equivalent=vi_equiv,
                            is_langlink=True,
                        )
                    elif existing.vi_equivalent is None and vi_equiv is not None:
                        existing.vi_equivalent = vi_equiv

        retrieved_at = (
            datetime.now(timezone.utc)
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z")
        )
        ordered = sorted(
            candidates_by_key.values(),
            key=lambda r: (-r.score, 1 if r.is_langlink else 0, r.cleaned_title.lower()),
        )[: cfg.wiki.max_candidates]

        return [_build_term(rec, retrieved_at) for rec in ordered], []
    except _WikiFetchError:
        return [], [_SOFT_WARNING]
    finally:
        if owns_session:
            active_session.close()


# ---------------------------------------------------------------------------
# Task 14: Duyệt, lưu gói Wikipedia/lĩnh vực mới, gộp ứng viên và gợi ý biến thể
# ---------------------------------------------------------------------------

_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)
_VARIANT_SYSTEM_PROMPT = (
    "Bạn là chuyên gia ngữ âm tiếng Việt hỗ trợ gợi ý các biến thể lỗi nhận dạng giọng nói (ASR) "
    "cho thuật ngữ tiếng Anh trong bài giảng tiếng Việt. "
    "Chỉ trả về duy nhất một đối tượng JSON hợp lệ ánh xạ từng thuật ngữ gốc sang danh sách chuỗi "
    "biến thể phiên âm tiếng Việt. Không dịch thuật ngữ sang tiếng Việt, không thêm giải thích."
)


def _clean_optional_str(value: str | None) -> str | None:
    if value is None or not isinstance(value, str):
        return None
    cleaned = _nfc(value).strip()
    return cleaned if cleaned else None


def _dedupe_strings(items: list[Any], *, case_insensitive: bool = False) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, str):
            continue
        cleaned = _nfc(item).strip()
        if not cleaned:
            continue
        key = cleaned.lower() if case_insensitive else cleaned
        if key not in seen:
            seen.add(key)
            result.append(cleaned)
    return result


def _clone_term(item: Term, *, default_source: str = "builtin") -> Term:
    return Term(
        term=_nfc(item.term).strip(),
        variants=_dedupe_strings(item.variants, case_insensitive=True),
        keep_english=bool(item.keep_english),
        vi_equivalent=_clean_optional_str(item.vi_equivalent),
        source=_clean_optional_str(item.source) or default_source,
        source_title=_clean_optional_str(item.source_title),
        source_page=_clean_optional_str(item.source_page),
        retrieved_at=_clean_optional_str(item.retrieved_at),
        score=float(item.score) if item.score is not None else None,
    )


def _clone_evidence(ev: VariantEvidence) -> VariantEvidence:
    return VariantEvidence(
        variant=_nfc(ev.variant).strip(),
        segment_id=int(ev.segment_id),
        sentence=_nfc(ev.sentence),
        replaced=_nfc(ev.replaced),
        match_count=int(ev.match_count),
    )


def _sanitize_slug(raw_name: str, label: str) -> str:
    """Kiểm tra an toàn đường dẫn và chuẩn hóa tên đề tài/lĩnh vực thành slug tệp hợp lệ."""
    if not isinstance(raw_name, str):
        raise UserError(
            message_vi=f"Tên {label} không hợp lệ.",
            hint_vi=f"Hãy nhập tên {label} dạng văn bản không rỗng.",
        )

    normalized = _nfc(raw_name).strip()
    if not normalized:
        raise UserError(
            message_vi=f"Tên {label} không được để trống.",
            hint_vi=f"Hãy nhập tên {label} hợp lệ bằng chữ hoặc số.",
        )

    if "/" in normalized or "\\" in normalized or ".." in normalized or "\x00" in normalized:
        raise UserError(
            message_vi=f"Tên {label} chứa ký tự đường dẫn không được phép.",
            hint_vi=f"Không dùng '/', '\\\\', '..' hoặc ký tự điều khiển trong tên {label}.",
        )

    ascii_lower = strip_diacritics(normalized).lower()
    slug = _SLUG_NON_ALNUM_RE.sub("_", ascii_lower).strip("_")
    if not slug:
        raise UserError(
            message_vi=f"Tên {label} không chứa ký tự chữ hoặc số hợp lệ.",
            hint_vi=f"Hãy đặt tên {label} có ít nhất một chữ cái hoặc chữ số.",
        )
    return slug


def _resolve_safe_glossary_path(base_dir: Path, filename: str, label: str) -> Path:
    target_dir = Path(base_dir)
    resolved_dir = target_dir.resolve()
    target = target_dir / filename
    if target.resolve().parent != resolved_dir:
        raise UserError(
            message_vi=f"Đường dẫn lưu gói {label} vượt ra ngoài thư mục cho phép.",
            hint_vi=f"Hãy chọn tên {label} hợp lệ không chứa thành phần đường dẫn.",
        )
    return target


def _serialize_term(item: Term) -> dict[str, Any]:
    """Chuyển Term sang dict sạch theo schema, tuyệt đối không ghi văn bản bài giảng (NFR-08)."""
    return {
        "term": _nfc(item.term).strip(),
        "variants": _dedupe_strings(item.variants, case_insensitive=True),
        "keep_english": bool(item.keep_english),
        "vi_equivalent": _clean_optional_str(item.vi_equivalent),
        "source": _clean_optional_str(item.source) or "builtin",
        "source_title": _clean_optional_str(item.source_title),
        "source_page": _clean_optional_str(item.source_page),
        "retrieved_at": _clean_optional_str(item.retrieved_at),
        "score": float(item.score) if item.score is not None else None,
    }


def _write_glossary_file(target: Path, domain_name: str, terms: list[Term]) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.resolve().parent != target.parent.resolve():
        raise UserError(
            message_vi="Đường dẫn lưu gói thuật ngữ không nằm trong thư mục đích.",
            hint_vi="Hãy kiểm tra lại thư mục lưu trữ gói thuật ngữ.",
        )

    payload = {
        "domain": _nfc(domain_name),
        "terms": [
            _serialize_term(item)
            for item in terms
            if isinstance(item.term, str) and _nfc(item.term).strip()
        ],
    }
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return target


def save_wiki_glossary(topic: str, approved: list[Term], dir: Path) -> Path:
    """Lưu gói thuật ngữ Wikipedia đã duyệt vào tệp `wiki_<slug>.json` an toàn (FR-59, NFR-08)."""
    slug = _sanitize_slug(topic, "đề tài")
    target = _resolve_safe_glossary_path(dir, f"wiki_{slug}.json", "đề tài")
    deduped = merge_terms(approved, [], [])
    return _write_glossary_file(target, f"wiki_{slug}", deduped)


def save_domain_glossary(domain: str, approved: list[Term], dir: Path) -> Path:
    """Lưu gói lĩnh vực `<slug>.json`; nếu đã tồn tại thì gộp theo luật ưu tiên `merge_terms`."""
    slug = _sanitize_slug(domain, "lĩnh vực")
    target = _resolve_safe_glossary_path(dir, f"{slug}.json", "lĩnh vực")
    existing = load_glossary(target) if target.exists() else []
    merged = merge_terms(approved, existing, [])
    return _write_glossary_file(target, slug, merged)


def merge_candidates(wiki: list[Term], doc_and_raw: list[Candidate]) -> list[Candidate]:
    """Gộp ứng viên từ Wikipedia, tài liệu và bản ASR thô thành danh sách Candidate thống nhất."""
    merged: list[Candidate] = []
    by_key: dict[str, Candidate] = {}
    variant_keys: dict[str, set[str]] = {}
    evidence_keys: dict[str, set[tuple[str, int, str, str]]] = {}
    flag_keys: dict[str, set[str]] = {}

    def _append_variants(key: str, target_term: Term, variants: list[str]) -> None:
        seen = variant_keys[key]
        for raw_variant in variants:
            if not isinstance(raw_variant, str):
                continue
            cleaned = _nfc(raw_variant).strip()
            if cleaned and cleaned.lower() not in seen:
                seen.add(cleaned.lower())
                target_term.variants.append(cleaned)

    def _append_evidence(key: str, target_cand: Candidate, items: list[VariantEvidence]) -> None:
        seen = evidence_keys[key]
        for ev in items:
            cloned = _clone_evidence(ev)
            ev_key = (cloned.variant.lower(), cloned.segment_id, cloned.sentence, cloned.replaced)
            if ev_key not in seen:
                seen.add(ev_key)
                target_cand.evidence.append(cloned)

    def _append_flags(key: str, target_cand: Candidate, flags: list[str]) -> None:
        seen = flag_keys[key]
        for raw_flag in flags:
            if not isinstance(raw_flag, str):
                continue
            cleaned = _nfc(raw_flag).strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                target_cand.flags.append(cleaned)

    for term in wiki:
        canonical = _nfc(term.term).strip() if isinstance(term.term, str) else ""
        if not canonical:
            continue
        key = canonical.lower()
        if key not in by_key:
            cloned_term = _clone_term(term, default_source="wiki")
            cand = Candidate(term=cloned_term, evidence=[], status="unverified", flags=[])
            by_key[key] = cand
            merged.append(cand)
            variant_keys[key] = {v.lower() for v in cloned_term.variants}
            evidence_keys[key] = set()
            flag_keys[key] = set()
        else:
            existing = by_key[key]
            _append_variants(key, existing.term, term.variants)
            if existing.term.vi_equivalent is None:
                existing.term.vi_equivalent = _clean_optional_str(term.vi_equivalent)
            if existing.term.source_title is None:
                existing.term.source_title = _clean_optional_str(term.source_title)
            if existing.term.source_page is None:
                existing.term.source_page = _clean_optional_str(term.source_page)
            if existing.term.retrieved_at is None:
                existing.term.retrieved_at = _clean_optional_str(term.retrieved_at)
            if existing.term.score is None and term.score is not None:
                existing.term.score = float(term.score)

    for candidate in doc_and_raw:
        canonical = (
            _nfc(candidate.term.term).strip() if isinstance(candidate.term.term, str) else ""
        )
        if not canonical:
            continue
        key = canonical.lower()
        if key not in by_key:
            cloned_term = _clone_term(candidate.term, default_source="asr_raw")
            cand = Candidate(term=cloned_term, evidence=[], status="unverified", flags=[])
            by_key[key] = cand
            merged.append(cand)
            variant_keys[key] = {v.lower() for v in cloned_term.variants}
            evidence_keys[key] = set()
            flag_keys[key] = set()
            _append_evidence(key, cand, candidate.evidence)
            _append_flags(key, cand, candidate.flags)
        else:
            existing = by_key[key]
            _append_variants(key, existing.term, candidate.term.variants)
            _append_evidence(key, existing, candidate.evidence)
            _append_flags(key, existing, candidate.flags)
            if existing.term.vi_equivalent is None:
                existing.term.vi_equivalent = _clean_optional_str(candidate.term.vi_equivalent)

    return merged


def _missing_english_terms(terms: list[Term]) -> list[str]:
    missing: list[str] = []
    seen: set[str] = set()
    for item in terms:
        if not item.keep_english:
            continue
        has_variants = any(isinstance(v, str) and _nfc(v).strip() for v in item.variants)
        if has_variants:
            continue
        canonical = _nfc(item.term).strip() if isinstance(item.term, str) else ""
        if not canonical:
            continue
        key = canonical.lower()
        if key not in seen:
            seen.add(key)
            missing.append(canonical)
    return missing


def build_variant_prompt(terms: list[Term]) -> str:
    """Tạo prompt gợi ý biến thể phiên âm chỉ cho thuật ngữ tiếng Anh chưa có biến thể."""
    missing = _missing_english_terms(terms)
    if not missing:
        return ""

    term_lines = "\n".join(f"- {name}" for name in missing)
    return (
        "Hãy gợi ý các biến thể phiên âm tiếng Việt hoặc lỗi nhận dạng giọng nói (ASR) thường gặp "
        "cho các thuật ngữ tiếng Anh sau (không dịch nghĩa tiếng Việt).\n"
        "Trả về duy nhất một JSON object ánh xạ đúng tên thuật ngữ sang mảng chuỗi biến thể:\n"
        f"{term_lines}"
    )


def _parse_json_object(raw_text: str) -> dict[str, Any] | None:
    stripped = _nfc(raw_text).strip()
    if not stripped:
        return None

    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except ValueError:
        pass

    for match in _JSON_FENCE_RE.finditer(stripped):
        inner = match.group(1).strip()
        if not inner:
            continue
        try:
            parsed = json.loads(inner)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            continue

    first_brace = stripped.find("{")
    last_brace = stripped.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        try:
            parsed = json.loads(stripped[first_brace : last_brace + 1])
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass

    return None


def suggest_variants(terms: list[Term], llm: LLMClient) -> dict[str, list[str]]:
    """Gợi ý biến thể phiên âm bằng LLM cho thuật ngữ tiếng Anh còn thiếu (không tự sửa Term)."""
    missing = _missing_english_terms(terms)
    prompt = build_variant_prompt(terms)
    if not missing or not prompt:
        return {}

    try:
        raw_reply = llm.complete(_VARIANT_SYSTEM_PROMPT, prompt)
    except Exception:
        return {}

    if not isinstance(raw_reply, str):
        return {}

    parsed = _parse_json_object(raw_reply)
    if parsed is None:
        return {}

    requested_by_lower = {name.lower(): name for name in missing}
    suggestions: dict[str, list[str]] = {}

    for raw_key, raw_variants in parsed.items():
        if not isinstance(raw_key, str) or not isinstance(raw_variants, list):
            continue
        canonical = requested_by_lower.get(_nfc(raw_key).strip().lower())
        if canonical is None:
            continue

        cleaned_variants = _dedupe_strings(raw_variants, case_insensitive=True)
        if not cleaned_variants:
            continue

        if canonical in suggestions:
            suggestions[canonical] = _dedupe_strings(
                suggestions[canonical] + cleaned_variants,
                case_insensitive=True,
            )
        else:
            suggestions[canonical] = cleaned_variants

    return suggestions
