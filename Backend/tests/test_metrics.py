"""Kiểm thử Task 17: Bộ chỉ số đánh giá WER, thuật ngữ, lệch mốc thời gian và ROUGE tiếng Việt."""

from __future__ import annotations

import math
import sys
import unicodedata
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from eval.rouge_vi import rouge_vi
from eval.term_accuracy import term_scores
from eval.timing import timing_error
from eval.wer import compute_wer
from schemas import Segment


class TestComputeWer:
    def test_identical_strings_return_zero(self) -> None:
        text = "Xin chào các bạn, hôm nay chúng ta học API và Docker!"
        assert compute_wer(text, text) == pytest.approx(0.0)

    def test_nfd_vs_nfc_and_punctuation_normalization(self) -> None:
        ref_nfd = unicodedata.normalize("NFD", "Tiếng Việt, học máy!")
        hyp_nfc = unicodedata.normalize("NFC", "tiếng việt học máy")
        assert compute_wer(ref_nfd, hyp_nfc) == pytest.approx(0.0)

    def test_hand_calculated_wer(self) -> None:
        # Chuẩn hóa thành 6 từ: ["hôm", "nay", "chúng", "ta", "học", "api"]
        ref = "Hôm nay, chúng ta học API!"
        # Chuẩn hóa thành 5 từ: ["hôm", "nay", "chúng", "ta", "đọc"] -> 1 thay thế + 1 xóa = 2/6
        hyp = "hôm nay chúng ta đọc"
        assert compute_wer(ref, hyp) == pytest.approx(2.0 / 6.0)

    def test_empty_edge_cases(self) -> None:
        assert compute_wer("", "") == pytest.approx(0.0)
        assert compute_wer("   ", ",,,") == pytest.approx(0.0)
        assert compute_wer("", "xin chào") == pytest.approx(1.0)
        assert compute_wer("xin chào", "") == pytest.approx(1.0)


class TestTermScores:
    def test_hand_calculated_tp_fp_fn_and_wrong(self) -> None:
        vocabulary = ["API", "Docker", "Kubernetes", "học máy", "AI"]
        ref = "Hôm nay dùng API và Docker để triển khai học máy."
        gold = ["API", "Docker", "học máy"]
        # "API" đúng (tp=1), "Docker" thiếu (fn=1), "học máy" đúng (tp=1),
        # "Kubernetes" thừa (fp=1), "Ai" là đại từ tiếng Việt không khớp "AI".
        hyp = "Hôm nay dùng API và Kubernetes. Ai cũng biết học máy."

        scores = term_scores(ref, hyp, gold, vocabulary)
        assert scores["wrong"] == 2  # fn=1 + fp=1
        assert scores["precision"] == pytest.approx(2.0 / 3.0)
        assert scores["recall"] == pytest.approx(2.0 / 3.0)
        assert scores["f1"] == pytest.approx(2.0 / 3.0)

    def test_translating_foreign_term_to_vietnamese_counts_as_missed(self) -> None:
        vocabulary = ["API", "Docker"]
        ref = "Hệ thống gọi API."
        gold = ["API"]
        hyp = "Hệ thống gọi giao diện lập trình ứng dụng."

        scores = term_scores(ref, hyp, gold, vocabulary)
        assert scores["wrong"] == 1
        assert scores["precision"] == pytest.approx(0.0)
        assert scores["recall"] == pytest.approx(0.0)
        assert scores["f1"] == pytest.approx(0.0)

    def test_word_boundary_and_nfd_nfc_equivalence(self) -> None:
        vocabulary = ["API", "học máy"]
        ref = "FastAPI và học máy."
        gold = ["API", "học máy"]
        hyp = "FastAPI và " + unicodedata.normalize("NFD", "Học máy")

        scores = term_scores(ref, hyp, gold, vocabulary)
        # "FastAPI" không được tính là khớp "API"; "Học máy" NFD khớp "học máy" NFC
        assert scores["wrong"] == 1
        assert scores["precision"] == pytest.approx(1.0)
        assert scores["recall"] == pytest.approx(0.5)
        assert scores["f1"] == pytest.approx(2.0 / 3.0)

    def test_overlapping_terms_longest_match_first(self) -> None:
        vocabulary = ["REST API", "API"]
        ref = "Chúng ta dùng REST API."
        gold = ["REST API"]
        hyp = "Chúng ta dùng REST API."

        scores = term_scores(ref, hyp, gold, vocabulary)
        assert scores["wrong"] == 0
        assert scores["precision"] == pytest.approx(1.0)
        assert scores["recall"] == pytest.approx(1.0)
        assert scores["f1"] == pytest.approx(1.0)

    def test_multi_occurrence_in_ref_with_deduped_gold(self) -> None:
        vocabulary = ["API"]
        ref = "API gọi API khác."
        gold = ["API"]
        hyp = "API gọi API khác."

        scores = term_scores(ref, hyp, gold, vocabulary)
        assert scores["wrong"] == 0
        assert scores["precision"] == pytest.approx(1.0)
        assert scores["recall"] == pytest.approx(1.0)
        assert scores["f1"] == pytest.approx(1.0)

    def test_empty_gold_cases(self) -> None:
        vocabulary = ["API", "Docker"]
        clean = term_scores("Xin chào", "Xin chào", [], vocabulary)
        assert clean["wrong"] == 0
        assert clean["precision"] == pytest.approx(1.0)
        assert clean["recall"] == pytest.approx(1.0)
        assert clean["f1"] == pytest.approx(1.0)

        spurious = term_scores("Xin chào", "Xin chào Docker", [], vocabulary)
        assert spurious["wrong"] == 1
        assert spurious["precision"] == pytest.approx(0.0)
        assert spurious["recall"] == pytest.approx(0.0)
        assert spurious["f1"] == pytest.approx(0.0)


class TestTimingError:
    def test_identical_segments_return_zero(self) -> None:
        segs = [
            Segment(id=0, start=0.0, end=2.0, text="Xin chào"),
            Segment(id=1, start=2.5, end=5.0, text="Học API"),
        ]
        assert timing_error(segs, segs) == pytest.approx(0.0)

    def test_hand_calculated_average_drift(self) -> None:
        ref = [
            Segment(id=0, start=0.0, end=2.0, text="Xin chào"),
            Segment(id=1, start=2.5, end=5.0, text="Học API"),
        ]
        # Đoạn 0 lệch: (|0.0-0.2| + |2.0-2.4|) / 2 = 0.3
        # Đoạn 1 lệch: (|2.5-2.8| + |5.0-5.3|) / 2 = 0.3
        hyp = [
            Segment(id=0, start=0.2, end=2.4, text="Xin chào"),
            Segment(id=1, start=2.8, end=5.3, text="Học API"),
        ]
        assert timing_error(ref, hyp) == pytest.approx(0.3)

    def test_uniform_shift_0_4s(self) -> None:
        ref = [
            Segment(id=0, start=1.0, end=3.0, text="Một"),
            Segment(id=1, start=4.0, end=7.0, text="Hai"),
        ]
        hyp = [
            Segment(id=0, start=1.4, end=3.4, text="Một"),
            Segment(id=1, start=4.4, end=7.4, text="Hai"),
        ]
        assert timing_error(ref, hyp) == pytest.approx(0.4)

    def test_empty_edge_cases(self) -> None:
        seg = [Segment(id=0, start=0.0, end=1.0, text="A")]
        assert timing_error([], []) == pytest.approx(0.0)
        assert math.isinf(timing_error(seg, []))
        assert math.isinf(timing_error([], seg))


class TestRougeVi:
    def test_identical_strings_return_one(self) -> None:
        text = "Hôm nay, chúng ta học về Tiếng Việt và microservices!"
        scores = rouge_vi(text, text)
        assert scores["rouge1"] == pytest.approx(1.0)
        assert scores["rougeL"] == pytest.approx(1.0)

    def test_nfd_vs_nfc_equivalence(self) -> None:
        ref = unicodedata.normalize("NFD", "Hôm nay trời đẹp quá!")
        hyp = unicodedata.normalize("NFC", "hôm nay trời đẹp quá")
        scores = rouge_vi(ref, hyp)
        assert scores["rouge1"] == pytest.approx(1.0)
        assert scores["rougeL"] == pytest.approx(1.0)

    def test_hand_calculated_rouge1_and_rougeL(self) -> None:
        # underthesea tách thành ['tôi', 'đọc', 'sách', 'hay'] và ['sách', 'hay', 'tôi', 'đọc']
        # ROUGE-1 = 1.0 (cùng 4 token), LCS = 2 -> ROUGE-L = 0.5
        scores = rouge_vi("tôi đọc sách hay", "sách hay tôi đọc")
        assert scores["rouge1"] == pytest.approx(1.0)
        assert scores["rougeL"] == pytest.approx(0.5)

    def test_vietnamese_compound_word_and_diacritics_preserved(self) -> None:
        # ['hôm nay', 'trời', 'đẹp', 'quá'] vs ['hôm nay', 'bạn', 'đi', 'đâu']
        # Trùng 1 token ('hôm nay') trên 4 -> ROUGE-1 = 0.25, ROUGE-L = 0.25
        scores = rouge_vi("hôm nay trời đẹp quá", "hôm nay bạn đi đâu")
        assert scores["rouge1"] == pytest.approx(0.25)
        assert scores["rougeL"] == pytest.approx(0.25)

        # Dấu tiếng Việt phải được giữ nguyên: "quá" khác "qua"
        diacritic_scores = rouge_vi("quá", "qua")
        assert diacritic_scores["rouge1"] == pytest.approx(0.0)
        assert diacritic_scores["rougeL"] == pytest.approx(0.0)

    def test_empty_edge_cases(self) -> None:
        assert rouge_vi("", "") == {"rouge1": pytest.approx(1.0), "rougeL": pytest.approx(1.0)}
        assert rouge_vi("", "xin chào") == {"rouge1": pytest.approx(0.0), "rougeL": pytest.approx(0.0)}
        assert rouge_vi("xin chào", "") == {"rouge1": pytest.approx(0.0), "rougeL": pytest.approx(0.0)}
