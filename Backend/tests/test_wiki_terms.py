from __future__ import annotations

import json
import sys
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
import requests

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import Config
from wiki_terms import fetch_candidates


class _FakeResponse:
    def __init__(
        self,
        payload: Any = None,
        *,
        status_code: int = 200,
        json_error: Exception | None = None,
    ) -> None:
        self._payload = payload
        self.status_code = status_code
        self._json_error = json_error

    def json(self) -> Any:
        if self._json_error is not None:
            raise self._json_error
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


class _FakeSession:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def get(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> _FakeResponse:
        call = {
            "url": url,
            "params": dict(params or {}),
            "headers": dict(headers or {}),
            "timeout": timeout,
        }
        self.calls.append(call)
        return self._handler(url, dict(params or {}), dict(headers or {}), timeout)


def _standard_wiki_handler(
    url: str,
    params: dict[str, Any],
    headers: dict[str, str],
    timeout: float | None,
) -> _FakeResponse:
    if params.get("list") == "search":
        return _FakeResponse(
            {
                "query": {
                    "search": [
                        {"ns": 0, "title": "Trí tuệ nhân tạo", "pageid": 101},
                        {"ns": 0, "title": "Khoa học dữ liệu", "pageid": 102},
                        {"ns": 0, "title": "Trang thứ ba bị bỏ qua", "pageid": 103},
                    ]
                }
            }
        )

    prop = params.get("prop", "")
    titles_param = params.get("titles", "")

    if "links" in prop:
        if titles_param == "Trí tuệ nhân tạo":
            return _FakeResponse(
                {
                    "query": {
                        "pages": {
                            "101": {
                                "pageid": 101,
                                "title": "Trí tuệ nhân tạo",
                                "links": [
                                    {"ns": 0, "title": "Học máy"},
                                    {"ns": 0, "title": "Python (ngôn ngữ lập trình)"},
                                    {"ns": 0, "title": "Mạng nơ-ron"},
                                    {"ns": 0, "title": "Danh sách các thuật toán học máy"},
                                    {"ns": 0, "title": "List of AI frameworks"},
                                    {"ns": 0, "title": "Thể loại:Trí tuệ nhân tạo"},
                                    {"ns": 0, "title": "Tập tin:Neural_net.png"},
                                    {"ns": 0, "title": "Wikipedia:Bài viết chọn lọc"},
                                    {"ns": 0, "title": "Bản mẫu:Trí tuệ nhân tạo"},
                                    {"ns": 0, "title": "2024"},
                                    {"ns": 0, "title": "1990"},
                                    {"ns": 0, "title": "100"},
                                    {"ns": 0, "title": "Thế kỷ 21"},
                                    {"ns": 0, "title": "Năm 2020"},
                                    {"ns": 0, "title": "Xử lý ngôn ngữ tự nhiên rất sâu"},
                                ],
                                "extract": (
                                    "Trí tuệ nhân tạo dùng Học máy. Học máy rất phổ biến. "
                                    "Học máy dựa trên dữ liệu và Học máy cần Python. "
                                    "Python là ngôn ngữ chính, Python dễ đọc. "
                                    "Mạng nơ-ron cũng được nhắc một lần."
                                ),
                            }
                        }
                    }
                }
            )
        if titles_param == "Khoa học dữ liệu":
            return _FakeResponse(
                {
                    "query": {
                        "pages": {
                            "102": {
                                "pageid": 102,
                                "title": "Khoa học dữ liệu",
                                "links": [
                                    {"ns": 0, "title": "Python (ngôn ngữ lập trình)"},
                                    {"ns": 0, "title": "Học sâu"},
                                ],
                                "extract": (
                                    "Khoa học dữ liệu sử dụng Python rất nhiều. "
                                    "Python giúp phân tích và Học sâu hỗ trợ mô hình."
                                ),
                            }
                        }
                    }
                }
            )

    if "langlinks" in prop:
        pages: dict[str, Any] = {}
        requested = titles_param.split("|") if titles_param else []
        for idx, raw_title in enumerate(requested, start=1):
            if raw_title == "Học máy":
                pages[str(idx)] = {
                    "pageid": idx,
                    "title": "Học máy",
                    "langlinks": [{"lang": "en", "*": "Machine learning"}],
                }
            elif raw_title == "Python (ngôn ngữ lập trình)":
                pages[str(idx)] = {
                    "pageid": idx,
                    "title": "Python (ngôn ngữ lập trình)",
                    "langlinks": [{"lang": "en", "*": "Python (programming language)"}],
                }
            elif raw_title == "Học sâu":
                pages[str(idx)] = {
                    "pageid": idx,
                    "title": "Học sâu",
                    "langlinks": [{"lang": "en", "*": "Deep learning"}],
                }
            elif raw_title == "Mạng nơ-ron":
                pages[str(idx)] = {
                    "pageid": idx,
                    "title": "Mạng nơ-ron",
                    "langlinks": [{"lang": "en", "*": "List of neural network architectures"}],
                }
            else:
                pages[str(idx)] = {"pageid": idx, "title": raw_title}
        return _FakeResponse({"query": {"pages": pages}})

    raise AssertionError(f"Unexpected MediaWiki call: url={url}, params={params}")


def test_empty_topic_returns_empty_with_zero_http_calls(tmp_path: Path) -> None:
    cfg = Config()
    session = _FakeSession(_standard_wiki_handler)

    terms, warnings = fetch_candidates("   \t\n ", cfg, session=session, cache_dir=tmp_path)

    assert terms == []
    assert warnings == []
    assert session.calls == []


def test_filtering_cleaning_ranking_langlinks_and_metadata(tmp_path: Path) -> None:
    cfg = Config()
    cfg.wiki.max_pages = 2
    cfg.wiki.max_candidates = 150
    cfg.wiki.timeout_s = 15
    cfg.wiki.user_agent = "TermwiseTest/1.0 (mailto:qa@termwise.local)"
    session = _FakeSession(_standard_wiki_handler)

    terms, warnings = fetch_candidates("trí tuệ nhân tạo", cfg, session=session, cache_dir=tmp_path)

    assert warnings == []
    names = [t.term for t in terms]

    # Filtered out items must not appear
    for unwanted in [
        "Danh sách các thuật toán học máy",
        "List of AI frameworks",
        "List of neural network architectures",
        "Thể loại:Trí tuệ nhân tạo",
        "Tập tin:Neural_net.png",
        "Wikipedia:Bài viết chọn lọc",
        "Bản mẫu:Trí tuệ nhân tạo",
        "2024",
        "1990",
        "100",
        "Thế kỷ 21",
        "Năm 2020",
        "Xử lý ngôn ngữ tự nhiên rất sâu",
    ]:
        assert unwanted not in names

    # Valid cleaned candidates + English langlinks
    assert "Học máy" in names
    assert "Machine learning" in names
    assert "Python" in names
    assert "Mạng nơ-ron" in names
    assert "Học sâu" in names
    assert "Deep learning" in names
    assert names.count("Python") == 1  # deduped across pages and langlinks

    by_name = {t.term: t for t in terms}

    # Python (ngôn ngữ lập trình) -> Python, keep_english=True
    python_term = by_name["Python"]
    assert python_term.keep_english is True
    assert python_term.variants == []

    # Học máy -> accent-stripped variant "hoc may", keep_english=False
    hoc_may = by_name["Học máy"]
    assert hoc_may.keep_english is False
    assert "hoc may" in hoc_may.variants

    # English langlink candidate -> keep_english=True, vi_equivalent="Học máy"
    ml_term = by_name["Machine learning"]
    assert ml_term.keep_english is True
    assert ml_term.vi_equivalent == "Học máy"
    assert ml_term.source == "wiki"

    # Frequency ranking descending:
    # Học máy (4), Python (2+2=4 or >=3), Mạng nơ-ron (1), Học sâu (1)
    assert hoc_may.score is not None and by_name["Mạng nơ-ron"].score is not None
    assert hoc_may.score > by_name["Mạng nơ-ron"].score
    scores = [t.score for t in terms]
    assert all(s is not None for s in scores)
    assert scores == sorted(scores, reverse=True)

    # Attribution metadata & NFC normalization
    for t in terms:
        assert t.term == unicodedata.normalize("NFC", t.term)
        assert t.source == "wiki"
        assert t.source_title in {"Trí tuệ nhân tạo", "Khoa học dữ liệu"}
        assert t.source_page is not None
        assert t.source_page.startswith("https://vi.wikipedia.org/wiki/")
        assert "CC BY-SA" in t.source_page
        assert t.retrieved_at is not None
        parsed_dt = datetime.fromisoformat(t.retrieved_at.replace("Z", "+00:00"))
        assert parsed_dt.tzinfo is not None

    # Verify User-Agent, timeout, and max_pages limit on fake session calls
    assert len(session.calls) >= 3
    for call in session.calls:
        assert call["url"] == "https://vi.wikipedia.org/w/api.php"
        assert call["headers"].get("User-Agent") == cfg.wiki.user_agent
        assert call["timeout"] == 15

    search_calls = [c for c in session.calls if c["params"].get("list") == "search"]
    assert len(search_calls) == 1
    assert search_calls[0]["params"].get("srlimit") == 2

    link_calls = [
        c for c in session.calls if "links" in str(c["params"].get("prop", "")).split("|")
    ]
    assert [c["params"]["titles"] for c in link_calls] == ["Trí tuệ nhân tạo", "Khoa học dữ liệu"]

    langlink_calls = [
        c for c in session.calls if "langlinks" in str(c["params"].get("prop", "")).split("|")
    ]
    assert len(langlink_calls) == 1
    assert langlink_calls[0]["params"].get("lllang") == "en"


def test_nfd_normalization_and_langlinks_batching(tmp_path: Path) -> None:
    # Build >50 linked titles including NFD-encoded Vietnamese term
    many_links = [{"ns": 0, "title": f"Thuật toán {i}"} for i in range(1, 56)]
    nfd_term = unicodedata.normalize("NFD", "Học máy")
    many_links[0] = {"ns": 0, "title": nfd_term}

    def _batch_handler(url, params, headers, timeout):
        if params.get("list") == "search":
            return _FakeResponse({"query": {"search": [{"ns": 0, "title": "Chủ đề", "pageid": 1}]}})
        prop_parts = str(params.get("prop", "")).split("|")
        if "links" in prop_parts:
            return _FakeResponse(
                {
                    "query": {
                        "pages": [
                            {
                                "pageid": 1,
                                "title": "Chủ đề",
                                "links": many_links,
                                "extract": f"{nfd_term} xuất hiện hai lần. {nfd_term}.",
                            }
                        ]
                    }
                }
            )
        if "langlinks" in prop_parts:
            requested = params.get("titles", "").split("|")
            pages = []
            for idx, title in enumerate(requested, start=1):
                entry: dict[str, Any] = {"pageid": idx, "title": title}
                if title == unicodedata.normalize("NFC", "Học máy"):
                    entry["langlinks"] = [{"lang": "en", "title": "Machine learning"}]
                pages.append(entry)
            return _FakeResponse({"query": {"pages": pages}})
        raise AssertionError(params)

    cfg = Config()
    cfg.wiki.max_pages = 1
    session = _FakeSession(_batch_handler)

    terms, warnings = fetch_candidates(
        unicodedata.normalize("NFD", "học máy"),
        cfg,
        session=session,
        cache_dir=tmp_path,
    )

    assert warnings == []
    by_name = {t.term: t for t in terms}
    assert unicodedata.normalize("NFC", "Học máy") in by_name
    assert by_name["Học máy"].variants == ["hoc may"]
    assert "Machine learning" in by_name
    assert by_name["Machine learning"].vi_equivalent == "Học máy"

    langlink_calls = [
        c for c in session.calls if "langlinks" in str(c["params"].get("prop", "")).split("|")
    ]
    assert len(langlink_calls) == 2
    assert len(langlink_calls[0]["params"]["titles"].split("|")) == 50
    assert len(langlink_calls[1]["params"]["titles"].split("|")) == 5


def test_max_candidates_cap(tmp_path: Path) -> None:
    cfg = Config()
    cfg.wiki.max_candidates = 2
    session = _FakeSession(_standard_wiki_handler)

    terms, warnings = fetch_candidates("trí tuệ nhân tạo", cfg, session=session, cache_dir=tmp_path)

    assert warnings == []
    assert len(terms) == 2


def test_disk_cache_hit_and_bypass(tmp_path: Path) -> None:
    cfg = Config()
    cfg.wiki.use_cache = True
    session1 = _FakeSession(_standard_wiki_handler)

    terms1, warnings1 = fetch_candidates("trí tuệ nhân tạo", cfg, session=session1, cache_dir=tmp_path)
    assert warnings1 == []
    assert len(terms1) > 0
    assert len(session1.calls) > 0

    # Second call with same topic & use_cache=True -> ZERO HTTP requests
    session2 = _FakeSession(_standard_wiki_handler)
    terms2, warnings2 = fetch_candidates("trí tuệ nhân tạo", cfg, session=session2, cache_dir=tmp_path)
    assert warnings2 == []
    assert [t.term for t in terms2] == [t.term for t in terms1]
    assert session2.calls == []

    # Bypass cache when use_cache=False -> fresh HTTP requests
    cfg.wiki.use_cache = False
    session3 = _FakeSession(_standard_wiki_handler)
    terms3, warnings3 = fetch_candidates("trí tuệ nhân tạo", cfg, session=session3, cache_dir=tmp_path)
    assert warnings3 == []
    assert [t.term for t in terms3] == [t.term for t in terms1]
    assert len(session3.calls) == len(session1.calls)


@pytest.mark.parametrize(
    "failure_mode",
    ["timeout", "connection_error", "http_500", "invalid_json", "empty_search"],
)
def test_soft_error_handling_returns_empty_and_warning(
    tmp_path: Path,
    failure_mode: str,
) -> None:
    def _failing_handler(url, params, headers, timeout):
        if failure_mode == "timeout":
            raise requests.Timeout("Read timed out")
        if failure_mode == "connection_error":
            raise requests.ConnectionError("Network unreachable")
        if failure_mode == "http_500":
            return _FakeResponse({"error": "server"}, status_code=500)
        if failure_mode == "invalid_json":
            return _FakeResponse(json_error=json.JSONDecodeError("Expecting value", "", 0))
        if failure_mode == "empty_search":
            return _FakeResponse({"query": {"search": []}})
        raise AssertionError(failure_mode)

    cfg = Config()
    session = _FakeSession(_failing_handler)

    terms, warnings = fetch_candidates("chủ đề lỗi", cfg, session=session, cache_dir=tmp_path)

    assert terms == []
    assert len(warnings) == 1
    assert "chưa dùng được thuật ngữ từ Wikipedia" in warnings[0]
