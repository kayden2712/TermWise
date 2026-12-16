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
from eval.term_accuracy import term_scores, term_scores_detailed
from eval.timing import timing_details, timing_error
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


class TestTimingDetails:
    def test_timing_details_thresholds_and_segments(self) -> None:
        ref = [
            Segment(id=0, start=0.0, end=2.0, text="Câu một"),
            Segment(id=1, start=2.0, end=4.0, text="Câu hai"),
            Segment(id=2, start=4.0, end=6.0, text="Câu ba"),
        ]
        hyp = [
            Segment(id=0, start=0.1, end=2.1, text="Câu một"),   # drift 0.1 (< 0.2 good)
            Segment(id=1, start=2.3, end=4.3, text="Câu hai"),   # drift 0.3 (< 0.5 pass)
            Segment(id=2, start=4.8, end=6.8, text="Câu ba"),    # drift 0.8 (>= 0.5 fail)
        ]
        res = timing_details(ref, hyp)
        assert res["avg_error_s"] == pytest.approx(0.4)
        assert res["max_error_s"] == pytest.approx(0.8)
        assert res["within_0_2s_ratio"] == pytest.approx(1 / 3)
        assert res["within_0_5s_ratio"] == pytest.approx(2 / 3)
        assert res["num_segments"] == 3
        assert res["status"] == "pass"
        assert [s["status"] for s in res["segments"]] == ["good", "pass", "fail"]
        assert res["segments"][0]["index"] == 0
        assert res["segments"][0]["ref_start"] == pytest.approx(0.0)
        assert res["segments"][0]["hyp_start"] == pytest.approx(0.1)
        assert res["segments"][0]["ref_text"] == "Câu một"
        assert res["segments"][0]["hyp_text"] == "Câu một"

    def test_timing_details_empty_cases(self) -> None:
        seg = [Segment(id=0, start=0.0, end=1.0, text="A")]
        both_empty = timing_details([], [])
        assert both_empty == {
            "avg_error_s": 0.0,
            "max_error_s": 0.0,
            "within_0_2s_ratio": 1.0,
            "within_0_5s_ratio": 1.0,
            "num_segments": 0,
            "status": "good",
            "segments": [],
        }

        missing_hyp = timing_details(seg, [])
        assert math.isinf(missing_hyp["avg_error_s"])
        assert math.isinf(missing_hyp["max_error_s"])
        assert missing_hyp["within_0_2s_ratio"] == 0.0
        assert missing_hyp["within_0_5s_ratio"] == 0.0
        assert missing_hyp["num_segments"] == 1
        assert missing_hyp["status"] == "fail"
        assert missing_hyp["segments"] == []


class TestTermScoresDetailed:
    def test_term_scores_detailed_splits_without_cross_fp(self) -> None:
        entries = [
            {"term": "Python", "variants": ["pai thon"], "domain": "CNTT", "split": "system"},
            {"term": "Docker", "variants": ["đóc cơ"], "domain": "CNTT", "split": "hidden"},
        ]
        res = term_scores_detailed("Học Python và Docker.", "Học Python và đóc cơ.", entries)
        assert res["mode"] == "count"
        assert res["system"]["tp"] == 1 and res["system"]["fp"] == 0 and res["system"]["fn"] == 0
        assert res["hidden"]["tp"] == 0 and res["hidden"]["fp"] == 0 and res["hidden"]["fn"] == 1
        assert res["missing_terms"][0]["term"] == "Docker"
        assert res["missing_terms"][0]["found_variants"] == ["đóc cơ"]
        assert res["extra_terms"] == []

    def test_term_scores_detailed_presence_mode_without_ref(self) -> None:
        entries = [{"term": "API", "variants": [], "domain": "CNTT", "split": None}]
        res = term_scores_detailed(None, "Gọi API rồi gọi API thêm lần nữa.", entries)
        assert res["mode"] == "presence"
        assert res["overall"]["tp"] == 1 and res["overall"]["fp"] == 0
        assert res["system"] is None and res["hidden"] is None

    def test_term_scores_detailed_extra_terms_and_dedup(self) -> None:
        entries = [
            {"term": "Python", "variants": ["pai thon"], "domain": "CNTT", "split": "system"},
            {"term": "python", "variants": ["pái thon"], "domain": "CNTT", "split": "system"},
            {"term": "Docker", "variants": [], "domain": "CNTT", "split": "hidden"},
        ]
        res = term_scores_detailed("Học Python.", "Học Python và Docker.", entries)
        assert res["mode"] == "count"
        assert res["overall"]["tp"] == 1 and res["overall"]["fp"] == 1 and res["overall"]["fn"] == 0
        assert res["extra_terms"] == [{"term": "Docker", "expected": 0, "actual": 1, "split": "hidden"}]
