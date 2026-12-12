"""Kiểm thử Task 8: Khớp luật fuzzy (FR-09, FR-12)."""

from __future__ import annotations

import json
import subprocess
import sys
import unicodedata
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import load_config
from glossary import apply_rules, build_asr_bias_inputs, save_replacements, strip_diacritics
from runner import run_pipeline
from schemas import Replacement, Segment, Term


def _sample_terms() -> list[Term]:
    return [
        Term(
            term="học máy",
            variants=["hoc may"],
            keep_english=False,
            vi_equivalent="học máy",
        ),
        Term(
            term="Python",
            variants=["pai thon", "py thon", "python"],
            keep_english=True,
        ),
        Term(
            term="API",
            variants=["ây pi ai", "a pi ai", "api"],
            keep_english=True,
            vi_equivalent="giao diện lập trình ứng dụng",
        ),
        Term(
            term="REST API",
            variants=["rét ây pi ai", "rest api"],
            keep_english=True,
        ),
        Term(
            term="overfitting",
            variants=["ô vơ phít tinh", "over fitting"],
            keep_english=True,
            vi_equivalent="quá khớp",
        ),
        Term(term="Cache", variants=["két sơ", "cache"], keep_english=True, vi_equivalent="bộ nhớ đệm"),
        Term(term="SQL", variants=["ét quy eo", "sql"], keep_english=True),
        Term(term="Git", variants=["gít", "git"], keep_english=True),
        Term(term="RAM", variants=["ram"], keep_english=True),
        Term(term="data", variants=["đa ta", "data"], keep_english=True, vi_equivalent="dữ liệu"),
        Term(term="Docker", variants=["đốc cơ", "docker"], keep_english=True),
        Term(term="Merge", variants=["mớt giơ", "merge"], keep_english=True),
    ]


def test_strip_diacritics_handles_d_and_nfd() -> None:
    assert strip_diacritics("Đệ quy và đường đi") == "De quy va duong di"
    assert strip_diacritics("học máy") == "hoc may"
    nfd = unicodedata.normalize("NFD", "Đệ quy và học máy")
    nfc = unicodedata.normalize("NFC", "Đệ quy và học máy")
    assert strip_diacritics(nfd) == strip_diacritics(nfc) == "De quy va hoc may"


def test_apply_rules_spec_examples_and_keep_english() -> None:
    terms = _sample_terms()
    segments = [
        Segment(id=0, start=0.0, end=4.0, text="Trong môn hoc may ta viết mã pai thon."),
        Segment(id=1, start=4.0, end=8.5, text="Hệ thống gọi ây pi ai để tránh ô vơ phít tinh."),
        Segment(id=2, start=8.5, end=12.0, text="Lỗi ô vơ phít tin xảy ra khi tập huấn luyện nhỏ."),
    ]

    updated, replacements = apply_rules(segments, terms, threshold=88.0)

    assert updated[0].text == "Trong môn học máy ta viết mã Python."
    assert updated[1].text == "Hệ thống gọi API để tránh overfitting."
    assert updated[2].text == "Lỗi overfitting xảy ra khi tập huấn luyện nhỏ."

    # Không thay bằng vi_equivalent khi keep_english=True
    assert "quá khớp" not in updated[1].text
    assert "giao diện lập trình ứng dụng" not in updated[1].text

    # Bảo toàn mốc thời gian và không mutate đầu vào
    assert [(s.id, s.start, s.end) for s in updated] == [(s.id, s.start, s.end) for s in segments]
    assert segments[0].text == "Trong môn hoc may ta viết mã pai thon."

    assert len(replacements) == 5
    assert all(isinstance(r, Replacement) for r in replacements)
    assert [(r.original, r.replaced) for r in replacements[:4]] == [
        ("hoc may", "học máy"),
        ("pai thon", "Python"),
        ("ây pi ai", "API"),
        ("ô vơ phít tinh", "overfitting"),
    ]


def test_apply_rules_nfd_equals_nfc() -> None:
    """Đầu vào dạng NFD cho cùng kết quả với NFC."""
    terms = _sample_terms()
    text_nfc = unicodedata.normalize("NFC", "Gọi ây pi ai bằng pai thon để tránh ô vơ phít tinh.")
    text_nfd = unicodedata.normalize("NFD", text_nfc)

    out_nfc, rep_nfc = apply_rules([Segment(id=0, start=0.0, end=5.0, text=text_nfc)], terms, 88.0)
    out_nfd, rep_nfd = apply_rules([Segment(id=0, start=0.0, end=5.0, text=text_nfd)], terms, 88.0)

    assert out_nfd == out_nfc
    assert rep_nfd == rep_nfc
    assert out_nfd[0].text == "Gọi API bằng Python để tránh overfitting."


def test_apply_rules_preserves_punctuation_and_longest_match_first() -> None:
    """Giữ nguyên dấu câu ('pai thon,' -> 'Python,') và ưu tiên cụm dài hơn."""
    terms = _sample_terms()
    segments = [
        Segment(id=0, start=0.0, end=3.0, text="Ta dùng pai thon, gọi rét ây pi ai!"),
        Segment(id=1, start=3.0, end=6.0, text="Tránh (ô vơ phít tinh) khi chạy ây pi ai."),
    ]

    updated, _ = apply_rules(segments, terms, threshold=88.0)

    assert updated[0].text == "Ta dùng Python, gọi REST API!"
    assert updated[1].text == "Tránh (overfitting) khi chạy API."


def test_apply_rules_short_variants_exact_only() -> None:
    """Biến thể dưới 5 ký tự ('sql', 'api', 'git', 'ram') chỉ khớp tuyệt đối."""
    terms = _sample_terms()
    segments = [
        Segment(id=0, start=0.0, end=3.0, text="Dùng sql và api cùng git."),
        Segment(id=1, start=3.0, end=6.0, text="Từ gần giống như sqx, apx, gix, rax không đổi."),
    ]

    updated, replacements = apply_rules(segments, terms, threshold=80.0)

    assert updated[0].text == "Dùng SQL và API cùng Git."
    assert updated[1].text == "Từ gần giống như sqx, apx, gix, rax không đổi."
    assert len(replacements) == 3


def test_apply_rules_twenty_ordinary_vietnamese_sentences_unchanged() -> None:
    """Ít nhất 20 câu tiếng Việt thông thường không bị sửa nhầm."""
    terms = _sample_terms()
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
    ]
    assert len(ordinary_sentences) >= 20

    segments = [
        Segment(id=i, start=float(i * 3), end=float(i * 3 + 2.5), text=text)
        for i, text in enumerate(ordinary_sentences)
    ]

    updated, replacements = apply_rules(segments, terms, threshold=88.0)

    assert replacements == []
    assert [s.text for s in updated] == ordinary_sentences


def test_save_replacements_json_and_runner_wiring(tmp_path: Path) -> None:
    """Ghi log thay thế ra JSON UTF-8 và nối apply_rules vào runner khi glossary.use_rule bật."""
    log_path = tmp_path / "replacements.json"
    reps = [Replacement(segment_id=0, original="pai thon", replaced="Python", score=100.0)]
    save_replacements(reps, log_path)
    loaded = json.loads(log_path.read_text(encoding="utf-8"))
    assert loaded == [{"segment_id": 0, "original": "pai thon", "replaced": "Python", "score": 100.0}]

    # Kiểm tra nối vào runner.py
    wav_path = tmp_path / "lecture.wav"
    proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=44100:duration=2",
            "-filter:a",
            "volume=-14dB",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(wav_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0

    class _FakeASR:
        def transcribe(self, wav: Path, initial_prompt: str | None) -> list[Segment]:
            return [Segment(id=0, start=0.0, end=1.8, text="Học pai thon và ây pi ai.")]

    cfg = load_config()
    cfg.mode = "web"
    cfg.glossary.use_rule = True

    res = run_pipeline(
        wav_path,
        tmp_path / "out_rule_on",
        cfg,
        terms=_sample_terms(),
        asr_backend=_FakeASR(),
    )
    assert res.processed[0].text == "Học Python và API."
    assert len(res.replacements) == 2
    assert "replacements" in res.files and res.files["replacements"].exists()
    rep_json = json.loads(res.files["replacements"].read_text(encoding="utf-8"))
    assert len(rep_json) == 2

    # Khi tắt glossary.use_rule -> giữ nguyên raw
    cfg.glossary.use_rule = False
    res_off = run_pipeline(
        wav_path,
        tmp_path / "out_rule_off",
        cfg,
        terms=_sample_terms(),
        asr_backend=_FakeASR(),
    )
    assert res_off.processed[0].text == "Học pai thon và ây pi ai."
    assert res_off.replacements == []


def test_build_asr_bias_inputs_both_mode() -> None:
    """asr.bias == 'both' trả về đồng thời cả initial_prompt và hotwords."""
    cfg = load_config()
    cfg.glossary.use_asr = True
    cfg.asr.bias = "both"
    terms = [
        Term(term="Python", variants=[], source="builtin"),
        Term(term="API", variants=[], source="user"),
    ]

    initial_prompt, hotwords = build_asr_bias_inputs(terms, cfg)
    assert initial_prompt == "Python, API"
    assert hotwords == "API, Python"
    assert build_asr_bias_inputs([], cfg) == (None, None)


def test_apply_rules_preserves_segment_confidence_with_and_without_terms() -> None:
    """apply_rules bảo toàn avg_logprob và no_speech_prob cả khi có và không có terms."""
    segments = [
        Segment(
            id=0,
            start=0.0,
            end=2.0,
            text="Học pai thon.",
            avg_logprob=-0.35,
            no_speech_prob=0.15,
        ),
        Segment(
            id=1,
            start=2.0,
            end=4.0,
            text="Câu bình thường.",
            avg_logprob=-0.95,
            no_speech_prob=0.8,
        ),
    ]

    updated_with_terms, _ = apply_rules(segments, _sample_terms(), threshold=88.0)
    assert updated_with_terms[0].text == "Học Python."
    assert updated_with_terms[0].avg_logprob == -0.35
    assert updated_with_terms[0].no_speech_prob == 0.15
    assert updated_with_terms[1].avg_logprob == -0.95
    assert updated_with_terms[1].no_speech_prob == 0.8

    updated_no_terms, reps_empty = apply_rules(segments, [], threshold=88.0)
    assert reps_empty == []
    assert updated_no_terms[0].avg_logprob == -0.35
    assert updated_no_terms[0].no_speech_prob == 0.15
    assert updated_no_terms[1].avg_logprob == -0.95
    assert updated_no_terms[1].no_speech_prob == 0.8
