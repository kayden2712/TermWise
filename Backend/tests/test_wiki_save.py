"""Kiểm thử Task 14: Duyệt, lưu gói Wikipedia/lĩnh vực mới, gộp ứng viên và gợi ý biến thể."""

from __future__ import annotations

import json
import sys
import unicodedata
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from errors import UserError
from glossary import load_glossary
from schemas import Candidate, Term, VariantEvidence
from wiki_terms import (
    build_variant_prompt,
    merge_candidates,
    save_domain_glossary,
    save_wiki_glossary,
    suggest_variants,
)


class FakeLLM:
    def __init__(self, reply: str | Exception) -> None:
        self.reply = reply
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, prompt: str) -> str:
        self.calls.append((system, prompt))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def test_save_wiki_glossary_roundtrip_and_metadata(tmp_path: Path) -> None:
    """File lưu ra bằng save_wiki_glossary nạp lại được bằng load_glossary và giữ đủ metadata."""
    approved = [
        Term(
            term="Python",
            variants=["pai thon"],
            keep_english=True,
            vi_equivalent=None,
            source="wiki",
            source_title="Học máy",
            source_page="https://vi.wikipedia.org/wiki/H%E1%BB%8Dc_m%C3%A1y (CC BY-SA 4.0)",
            retrieved_at="2026-12-10T10:00:00Z",
            score=12.0,
        ),
        Term(
            term="Học máy",
            variants=["hoc may"],
            keep_english=False,
            source="wiki",
            source_title="Học máy",
            source_page="https://vi.wikipedia.org/wiki/H%E1%BB%8Dc_m%C3%A1y (CC BY-SA 4.0)",
            retrieved_at="2026-12-10T10:00:00Z",
            score=10.0,
        ),
    ]

    saved_path = save_wiki_glossary("Học máy", approved, tmp_path)
    assert saved_path.exists()
    assert saved_path.parent.resolve() == tmp_path.resolve()
    assert saved_path.name.startswith("wiki_")
    assert saved_path.suffix == ".json"

    loaded = load_glossary(saved_path)
    assert len(loaded) == 2
    assert loaded[0].term == "Python"
    assert loaded[0].variants == ["pai thon"]
    assert loaded[0].source == "wiki"
    assert loaded[0].source_page and "CC BY-SA" in loaded[0].source_page
    assert loaded[1].term == "Học máy"


@pytest.mark.parametrize("malicious_name", ["../outside", "../../etc/passwd", "sub/dir/name", "..\\win", "/abs/path"])
def test_save_glossary_blocks_path_traversal(tmp_path: Path, malicious_name: str) -> None:
    """Tên đề tài/lĩnh vực chứa '/' hoặc '..' không bao giờ ghi ra ngoài thư mục đích."""
    target_dir = tmp_path / "glossaries"
    target_dir.mkdir()
    terms = [Term(term="API", variants=["ây pi ai"], keep_english=True)]

    for saver in (save_wiki_glossary, save_domain_glossary):
        try:
            saved = saver(malicious_name, terms, target_dir)
        except UserError:
            continue
        assert saved.resolve().parent == target_dir.resolve()
        assert saved.exists()

    # Kiểm tra chắc chắn không có file nào bị tạo ở thư mục cha tmp_path
    outside_files = [p for p in tmp_path.iterdir() if p.is_file()]
    assert outside_files == []


def test_empty_topic_or_domain_raises_user_error(tmp_path: Path) -> None:
    """Tên rỗng hoặc chỉ toàn ký tự đặc biệt phải báo UserError rõ ràng."""
    with pytest.raises(UserError):
        save_wiki_glossary("   ", [], tmp_path)
    with pytest.raises(UserError):
        save_domain_glossary("///...", [], tmp_path)


def test_merge_candidates_combines_three_sources_and_keeps_wiki_metadata() -> None:
    """Gộp 3 nguồn (wiki, asr_raw, doc) giữ siêu dữ liệu Wikipedia kèm biến thể/bằng chứng từ bản thô."""
    wiki_terms = [
        Term(
            term="Overfitting",
            variants=[],
            keep_english=True,
            vi_equivalent="quá khớp",
            source="wiki",
            source_title="Học máy",
            source_page="https://vi.wikipedia.org/wiki/H%E1%BB%8Dc_m%C3%A1y (CC BY-SA 4.0)",
            retrieved_at="2026-12-10T10:00:00Z",
            score=8.0,
        ),
        Term(
            term="Gradient Descent",
            variants=[],
            keep_english=True,
            source="wiki",
            source_title="Học máy",
            source_page="https://vi.wikipedia.org/wiki/H%E1%BB%8Dc_m%C3%A1y (CC BY-SA 4.0)",
            retrieved_at="2026-12-10T10:00:00Z",
            score=6.0,
        ),
    ]
    ev = VariantEvidence(
        variant="ô vơ phít tinh",
        segment_id=2,
        sentence="Mô hình bị ô vơ phít tinh trên tập huấn luyện.",
        replaced="Mô hình bị Overfitting trên tập huấn luyện.",
        match_count=1,
    )
    doc_and_raw = [
        Candidate(
            term=Term(term="overfitting", variants=["ô vơ phít tinh"], keep_english=True, source="asr_raw"),
            evidence=[ev],
            status="unverified",
            flags=["khớp nhiều đoạn"],
        ),
        Candidate(
            term=Term(term="Kubernetes", variants=["cu bơ nét"], keep_english=True, source="asr_raw"),
            evidence=[
                VariantEvidence(
                    variant="cu bơ nét",
                    segment_id=4,
                    sentence="Ta triển khai trên cu bơ nét.",
                    replaced="Ta triển khai trên Kubernetes.",
                    match_count=1,
                )
            ],
            status="unverified",
            flags=[],
        ),
        Candidate(
            term=Term(term="EBITDA", variants=[], keep_english=True, source="doc"),
            evidence=[],
            status="unverified",
            flags=[],
        ),
    ]

    merged = merge_candidates(wiki_terms, doc_and_raw)

    assert len(merged) == 4
    assert all(c.status == "unverified" for c in merged)

    by_key = {c.term.term.lower(): c for c in merged}
    ov = by_key["overfitting"]
    assert ov.term.source == "wiki"
    assert ov.term.source_page and "CC BY-SA" in ov.term.source_page
    assert ov.term.vi_equivalent == "quá khớp"
    assert "ô vơ phít tinh" in ov.term.variants
    assert len(ov.evidence) == 1
    assert ov.evidence[0].sentence == ev.sentence
    assert "khớp nhiều đoạn" in ov.flags

    assert by_key["kubernetes"].term.source == "asr_raw"
    assert by_key["ebitda"].term.source == "doc"
    assert by_key["gradient descent"].term.source == "wiki"

    # Đầu vào không bị sửa đổi tại chỗ
    assert wiki_terms[0].variants == []


def test_save_domain_glossary_merges_existing_and_never_writes_lecture_text(tmp_path: Path) -> None:
    """Gói trùng tên được gộp không mất mục cũ; file lưu tuyệt đối không chứa câu bằng chứng."""
    initial = [
        Term(term="EBITDA", variants=["ê bít đa"], keep_english=True, source="asr_raw"),
        Term(term="lạm phát", variants=["lam phat"], keep_english=False, source="user"),
    ]
    path1 = save_domain_glossary("kinh_te", initial, tmp_path)

    new_approved = [
        Term(term="EBITDA", variants=["i bít đa"], keep_english=True, source="user"),
        Term(term="GDP", variants=["gi đi pi"], keep_english=True, source="asr_raw"),
    ]
    path2 = save_domain_glossary("kinh_te", new_approved, tmp_path)
    assert path1 == path2

    loaded = load_glossary(path2)
    by_key = {t.term.lower(): t for t in loaded}
    assert set(by_key.keys()) == {"ebitda", "lạm phát", "gdp"}
    assert "i bít đa" in by_key["ebitda"].variants
    assert "ê bít đa" in by_key["ebitda"].variants

    raw_json_text = path2.read_text(encoding="utf-8")
    assert "sentence" not in raw_json_text
    assert "replaced" not in raw_json_text
    assert "evidence" not in raw_json_text


def test_build_variant_prompt_and_suggest_variants_do_not_mutate_terms() -> None:
    """Prompt biến thể chỉ gửi thuật ngữ tiếng Anh còn thiếu biến thể; đề xuất không đổi Term gốc."""
    terms = [
        Term(term="Python", variants=["pai thon"], keep_english=True),
        Term(term="Kubernetes", variants=[], keep_english=True),
        Term(term="học máy", variants=[], keep_english=False),
        Term(term="Docker", variants=[], keep_english=True),
    ]

    prompt = build_variant_prompt(terms)
    assert "Kubernetes" in prompt
    assert "Docker" in prompt
    assert "Python" not in prompt
    assert "học máy" not in prompt

    llm = FakeLLM(
        json.dumps(
            {"Kubernetes": ["cu bơ nét", "ku be net"], "Docker": ["đóc cơ"]},
            ensure_ascii=False,
        )
    )
    suggestions = suggest_variants(terms, llm)

    assert suggestions == {
        "Kubernetes": ["cu bơ nét", "ku be net"],
        "Docker": ["đóc cơ"],
    }
    # Đề xuất chưa duyệt tuyệt đối không được thay đổi Term gốc
    assert terms[1].variants == []
    assert terms[3].variants == []

    # Nếu LLM trả JSON hỏng hoặc lỗi, trả {} không crash
    bad_llm = FakeLLM("not json")
    assert suggest_variants(terms, bad_llm) == {}

    # Nếu không có thuật ngữ tiếng Anh nào thiếu biến thể, không gọi LLM
    complete_terms = [Term(term="Python", variants=["pai thon"], keep_english=True)]
    no_call_llm = FakeLLM("{}")
    assert build_variant_prompt(complete_terms) == ""
    assert suggest_variants(complete_terms, no_call_llm) == {}
    assert no_call_llm.calls == []


@pytest.mark.parametrize("bad_name", ["../outside", "sub/dir", "..\\win", "bad\x00name", "---!!!"])
def test_save_glossary_rejects_unsafe_names_with_vietnamese_user_error(
    tmp_path: Path,
    bad_name: str,
) -> None:
    """Tên chứa ký tự path traversal, null byte hoặc không có ký tự hợp lệ phải raise UserError tiếng Việt."""
    terms = [Term(term="API", variants=["ây pi ai"], keep_english=True)]
    for saver in (save_wiki_glossary, save_domain_glossary):
        with pytest.raises(UserError) as exc_info:
            saver(bad_name, terms, tmp_path)
        assert exc_info.value.message_vi.strip()
        assert exc_info.value.hint_vi.strip()


def test_save_glossary_normalizes_nfd_to_nfc(tmp_path: Path) -> None:
    """Chuỗi NFD trong tên chủ đề/lĩnh vực và Term được chuẩn hóa NFC khi lưu JSON."""
    nfd_topic = unicodedata.normalize("NFD", "Học máy")
    nfd_term = unicodedata.normalize("NFD", "Học máy")
    nfd_variant = unicodedata.normalize("NFD", "học máy")
    nfd_vi = unicodedata.normalize("NFD", "máy học")

    approved = [
        Term(
            term=nfd_term,
            variants=[nfd_variant, unicodedata.normalize("NFC", "học máy")],
            keep_english=False,
            vi_equivalent=nfd_vi,
            source="wiki",
            source_title=nfd_topic,
            source_page="https://vi.wikipedia.org/wiki/H%E1%BB%8Dc_m%C3%A1y (CC BY-SA 4.0)",
            retrieved_at="2026-12-10T10:00:00Z",
            score=5.0,
        )
    ]

    wiki_path = save_wiki_glossary(nfd_topic, approved, tmp_path)
    domain_path = save_domain_glossary(nfd_topic, approved, tmp_path)

    assert wiki_path.name == "wiki_hoc_may.json"
    assert domain_path.name == "hoc_may.json"

    for saved in (wiki_path, domain_path):
        raw = saved.read_text(encoding="utf-8")
        assert raw == unicodedata.normalize("NFC", raw)
        loaded = load_glossary(saved)
        assert len(loaded) == 1
        assert loaded[0].term == unicodedata.normalize("NFC", "Học máy")
        assert loaded[0].variants == [unicodedata.normalize("NFC", "học máy")]
        assert loaded[0].vi_equivalent == unicodedata.normalize("NFC", "máy học")


def test_merge_candidates_deduplicates_within_sources_and_normalizes_nfc() -> None:
    """Khử trùng lặp trong cùng nguồn wiki và doc_and_raw, chuẩn hóa NFC và không sửa đầu vào."""
    nfd_vi = unicodedata.normalize("NFD", "Mạng nơ-ron")
    wiki_terms = [
        Term(
            term="Mạng nơ-ron",
            variants=["mang no ron"],
            keep_english=False,
            source="wiki",
            source_title="Học sâu",
            source_page="https://vi.wikipedia.org/wiki/H%E1%BB%8Dc_s%C3%A2u (CC BY-SA 4.0)",
            retrieved_at="2026-12-10T10:00:00Z",
            score=7.0,
        ),
        Term(
            term=nfd_vi.lower(),
            variants=["mang no-ron", "mang no ron"],
            keep_english=False,
            source="wiki",
        ),
    ]

    ev1 = VariantEvidence(
        variant="cu bơ nét",
        segment_id=1,
        sentence="Triển khai trên cu bơ nét.",
        replaced="Triển khai trên Kubernetes.",
        match_count=2,
    )
    ev1_dup = VariantEvidence(
        variant=unicodedata.normalize("NFD", "cu bơ nét"),
        segment_id=1,
        sentence=unicodedata.normalize("NFD", "Triển khai trên cu bơ nét."),
        replaced=unicodedata.normalize("NFD", "Triển khai trên Kubernetes."),
        match_count=2,
    )
    ev2 = VariantEvidence(
        variant="ku be net",
        segment_id=3,
        sentence="Dùng ku be net quản lý pod.",
        replaced="Dùng Kubernetes quản lý pod.",
        match_count=1,
    )

    doc_and_raw = [
        Candidate(
            term=Term(term="Kubernetes", variants=["cu bơ nét"], keep_english=True, source="asr_raw"),
            evidence=[ev1],
            status="approved",
            flags=["khớp nhiều đoạn"],
        ),
        Candidate(
            term=Term(
                term="kubernetes",
                variants=[unicodedata.normalize("NFD", "cu bơ nét"), "ku be net"],
                keep_english=True,
                source="asr_raw",
            ),
            evidence=[ev1_dup, ev2],
            status="unverified",
            flags=["khớp nhiều đoạn", "cần kiểm tra"],
        ),
    ]

    merged = merge_candidates(wiki_terms, doc_and_raw)
    assert len(merged) == 2
    assert all(c.status == "unverified" for c in merged)

    by_key = {c.term.term.lower(): c for c in merged}
    nn = by_key["mạng nơ-ron"]
    assert nn.term.term == unicodedata.normalize("NFC", "Mạng nơ-ron")
    assert nn.term.variants == ["mang no ron", "mang no-ron"]
    assert nn.term.source_page and "CC BY-SA" in nn.term.source_page

    k8s = by_key["kubernetes"]
    assert k8s.term.variants == ["cu bơ nét", "ku be net"]
    assert len(k8s.evidence) == 2
    assert k8s.flags == ["khớp nhiều đoạn", "cần kiểm tra"]

    # Không làm biến đổi danh sách đầu vào
    assert wiki_terms[0].variants == ["mang no ron"]
    assert len(doc_and_raw[0].evidence) == 1
    assert doc_and_raw[0].flags == ["khớp nhiều đoạn"]


def test_suggest_variants_markdown_fenced_json_nfc_dedupe_and_exception() -> None:
    """Hỗ trợ JSON bọc markdown fence, lọc/chuẩn hóa NFC, bỏ mục ngoài yêu cầu và chịu lỗi exception."""
    terms = [
        Term(term="Kubernetes", variants=[], keep_english=True),
        Term(term="Docker", variants=[], keep_english=True),
        Term(term="Python", variants=["pai thon"], keep_english=True),
    ]

    nfd_variant = unicodedata.normalize("NFD", "đóc cơ")
    fenced_reply = (
        "Dưới đây là gợi ý:\n```json\n"
        + json.dumps(
            {
                "kubernetes": ["cu bơ nét", "  ", "cu bơ nét", 123],
                "Docker": [nfd_variant, "đóc cơ", "đốc cơ"],
                "Python": ["pai thon"],
                "UnrequestedTerm": ["linh tinh"],
            },
            ensure_ascii=False,
        )
        + "\n```"
    )

    llm = FakeLLM(fenced_reply)
    suggestions = suggest_variants(terms, llm)

    assert suggestions == {
        "Kubernetes": ["cu bơ nét"],
        "Docker": [unicodedata.normalize("NFC", "đóc cơ"), unicodedata.normalize("NFC", "đốc cơ")],
    }
    assert terms[0].variants == []
    assert terms[1].variants == []

    # JSON không phải dict -> {}
    assert suggest_variants(terms, FakeLLM('["cu bơ nét"]')) == {}

    # Client ném exception -> {} không crash
    assert suggest_variants(terms, FakeLLM(RuntimeError("network down"))) == {}
    assert terms[0].variants == []
    assert terms[1].variants == []
