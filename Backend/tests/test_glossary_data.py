"""Kiểm thử Task 9: Dựng gói thuật ngữ CNTT (DR-08)."""

from __future__ import annotations

import json
import sys
import unicodedata
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import load_config
from glossary import apply_rules, load_domain_terms, load_glossary, strip_diacritics
from schemas import Segment

GLOSSARY_PATH = BACKEND_DIR / "glossaries" / "cntt.json"


def _norm(text: str) -> str:
    return " ".join(strip_diacritics(text).lower().split())


def test_cntt_glossary_schema_count_and_nfc() -> None:
    """Gói cntt.json đúng schema, đủ 150-300 thuật ngữ và chuẩn Unicode NFC."""
    raw = json.loads(GLOSSARY_PATH.read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    assert raw.get("domain") == "cntt"
    assert isinstance(raw.get("terms"), list)

    terms = load_glossary(GLOSSARY_PATH)
    assert 150 <= len(terms) <= 300

    domain_terms, warnings = load_domain_terms("cntt", BACKEND_DIR / "glossaries")
    assert warnings == []
    assert len(domain_terms) == len(terms)

    for entry in raw["terms"]:
        assert entry.get("source") == "builtin"
        assert isinstance(entry.get("keep_english"), bool)
        assert entry["term"] == unicodedata.normalize("NFC", entry["term"])
        for variant in entry.get("variants", []):
            assert variant == unicodedata.normalize("NFC", variant)
        if entry.get("vi_equivalent") is not None:
            assert entry["vi_equivalent"] == unicodedata.normalize("NFC", entry["vi_equivalent"])


def test_cntt_glossary_no_duplicate_terms_or_ambiguous_variants() -> None:
    """Không trùng term (case-insensitive NFC) và không có biến thể trỏ về 2 term khác nhau."""
    terms = load_glossary(GLOSSARY_PATH)

    seen_terms: dict[str, str] = {}
    variant_owner: dict[str, str] = {}

    for item in terms:
        term_nfc = unicodedata.normalize("NFC", item.term).strip()
        term_key = term_nfc.lower()
        assert term_key not in seen_terms, f"Trùng term: {term_nfc!r} và {seen_terms[term_key]!r}"
        seen_terms[term_key] = term_nfc

        all_patterns = [term_nfc, *item.variants]
        for pattern in all_patterns:
            norm_pat = _norm(pattern)
            assert norm_pat, f"Biến thể rỗng ở thuật ngữ {term_nfc!r}"
            owner = variant_owner.get(norm_pat)
            assert owner is None or owner.lower() == term_key, (
                f"Biến thể chuẩn hóa {norm_pat!r} (từ {pattern!r}) trỏ về hai thuật ngữ: "
                f"{owner!r} và {term_nfc!r}"
            )
            variant_owner[norm_pat] = term_nfc


def test_cntt_glossary_core_terms_and_keep_english_flags() -> None:
    """Kiểm tra các thuật ngữ cốt lõi SRS/AT-03/FR-09 và cờ keep_english."""
    terms = load_glossary(GLOSSARY_PATH)
    by_lower = {t.term.lower(): t for t in terms}

    required_english = [
        "API",
        "Python",
        "overfitting",
        "data",
        "HTTP",
        "SQL",
        "Docker",
        "Kubernetes",
        "JSON",
    ]
    for name in required_english:
        assert name.lower() in by_lower, f"Thiếu thuật ngữ tiếng Anh cốt lõi: {name}"
        assert by_lower[name.lower()].keep_english is True

    required_vietnamese = [
        "học máy",
        "học sâu",
        "mạng nơ-ron",
        "trí tuệ nhân tạo",
        "cơ sở dữ liệu",
    ]
    for name in required_vietnamese:
        assert name.lower() in by_lower, f"Thiếu thuật ngữ tiếng Việt cốt lõi: {name}"
        assert by_lower[name.lower()].keep_english is False

    assert "ây pi ai" in [_norm(v) for v in by_lower["api"].variants] or "ây pi ai" in by_lower["api"].variants
    assert "pai thon" in by_lower["python"].variants
    assert "ô vơ phít tinh" in by_lower["overfitting"].variants
    assert "đa ta" in by_lower["data"].variants
    assert "hoc may" in by_lower["học máy"].variants


def test_cntt_glossary_apply_rules_srs_examples_and_zero_false_positives() -> None:
    """Áp dụng cntt.json sửa đúng ví dụ SRS và không làm hỏng ít nhất 20 câu tiếng Việt thường."""
    terms = load_glossary(GLOSSARY_PATH)
    threshold = float(load_config().glossary.fuzzy_threshold)

    srs_segments = [
        Segment(id=0, start=0.0, end=4.0, text="Trong môn hoc may ta viết mã pai thon."),
        Segment(id=1, start=4.0, end=8.0, text="Hệ thống gọi ây pi ai để tránh ô vơ phít tinh."),
        Segment(id=2, start=8.0, end=12.0, text="Tập đa ta này được lưu dưới dạng giây sơn."),
    ]
    updated_srs, reps_srs = apply_rules(srs_segments, terms, threshold=threshold)
    assert updated_srs[0].text == "Trong môn học máy ta viết mã Python."
    assert updated_srs[1].text == "Hệ thống gọi API để tránh overfitting."
    assert updated_srs[2].text == "Tập data này được lưu dưới dạng JSON."
    assert len(reps_srs) >= 5

    ordinary_sentences = [
        "Hôm nay lớp chúng ta bắt đầu buổi học mới đúng giờ.",
        "Một số sinh viên chưa nộp bài tập tuần trước.",
        "Các em hãy tìm hiểu cách giải quyết vấn đề hiệu quả.",
        "Kiểm soát chất lượng là bước rất quan trọng trong mọi dự án.",
        "Tất cả mọi người đều cần rà soát kỹ lưỡng trước khi nộp bài.",
        "Bản báo cáo có ba phần chính gồm mở đầu, nội dung và kết luận.",
        "Chúng ta sẽ thảo luận thêm về bài toán tối ưu chi phí.",
        "Thầy sẽ gửi tài liệu tham khảo cho cả lớp vào cuối buổi.",
        "Nếu có thắc mắc nào các bạn cứ giơ tay phát biểu ngay nhé.",
        "Đây là ví dụ minh họa đơn giản để mọi người dễ hình dung.",
        "Bước tiếp theo là kiểm tra lại kết quả đo đạc thực tế.",
        "Phần trình bày cần ngắn gọn, mạch lạc và có dẫn chứng cụ thể.",
        "Trong thực tế nhiều nhóm gặp phải khó khăn khi thu thập mẫu.",
        "Bảng tổng hợp giúp so sánh ưu điểm và nhược điểm của từng phương án.",
        "Mỗi cột trong bảng biểu diễn một tiêu chí đánh giá độc lập.",
        "Các bạn lưu ý giữ nguyên định dạng tài liệu khi xuất bản.",
        "Thời lượng trình bày của mỗi nhóm tối đa mười lăm phút.",
        "Nội dung ôn tập tập trung vào ba chương trọng tâm của môn học.",
        "Sau giờ giải lao chúng ta sẽ chuyển sang phần thực hành trên lớp.",
        "Cảm ơn các bạn đã lắng nghe và đóng góp nhiều ý kiến thiết thực.",
        "Bà con nông dân đang chuẩn bị gieo sạ vụ mùa mới sau đợt mưa lớn.",
        "Buổi họp giao ban sáng thứ hai diễn ra ngắn gọn và đúng kế hoạch.",
        "Tuyến đường ven sông đã được trồng thêm nhiều hàng cây xanh mát.",
        "Hội đồng chấm thi làm việc nghiêm túc để đảm bảo tính công bằng.",
    ]
    assert len(ordinary_sentences) >= 20

    ordinary_segments = [
        Segment(id=i, start=float(i * 3), end=float(i * 3 + 2.5), text=text)
        for i, text in enumerate(ordinary_sentences)
    ]
    updated_ord, reps_ord = apply_rules(ordinary_segments, terms, threshold=threshold)
    assert reps_ord == [], f"Phát hiện sửa nhầm câu tiếng Việt thường: {reps_ord}"
    assert [s.text for s in updated_ord] == ordinary_sentences
