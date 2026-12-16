"""Kiểm thử dịch vụ đánh giá Backend/eval/service.py (Task 2)."""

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
from eval.service import (
    list_experiment_runs,
    load_experiment_run,
    parse_subtitle_text,
    parse_terms_csv,
    score_single_evaluation,
    score_toc,
)
from schemas import Segment


def test_parse_subtitle_srt_vtt_and_json() -> None:
    srt_raw = (
        "\ufeff1\r\n"
        "00:00:01,000 --> 00:00:03,500\r\n"
        "<i>Xin chào</i> các bạn\r\n\r\n"
        "2\r\n"
        "00:00:04,000 --> 00:00:06,250\r\n"
        "Hôm nay học <b>API</b>\r\n"
    )
    srt_segs = parse_subtitle_text(srt_raw)
    assert len(srt_segs) == 2
    assert isinstance(srt_segs[0], Segment)
    assert srt_segs[0].start == pytest.approx(1.0)
    assert srt_segs[0].end == pytest.approx(3.5)
    assert srt_segs[0].text == "Xin chào các bạn"
    assert srt_segs[1].text == "Hôm nay học API"

    vtt_raw = (
        "\ufeffWEBVTT\n\n"
        "00:12.500 --> 00:15.000 align:start\n"
        "Đoạn một\n\n"
        "01:02:03.250 --> 01:02:05.750\n"
        + unicodedata.normalize("NFD", "Đoạn hai tiếng Việt")
        + "\n"
    )
    vtt_segs = parse_subtitle_text(vtt_raw)
    assert len(vtt_segs) == 2
    assert vtt_segs[0].start == pytest.approx(12.5)
    assert vtt_segs[0].end == pytest.approx(15.0)
    assert vtt_segs[0].text == "Đoạn một"
    assert vtt_segs[1].start == pytest.approx(3723.25)
    assert vtt_segs[1].end == pytest.approx(3725.75)
    assert vtt_segs[1].text == unicodedata.normalize("NFC", "Đoạn hai tiếng Việt")

    json_raw = json.dumps(
        [
            {"start": 0.0, "end": 2.0, "text": "<i>Mở đầu</i>"},
            {"id": 9, "start": 2.5, "end": 5.0, "text": "Nội dung"},
        ],
        ensure_ascii=False,
    )
    json_segs = parse_subtitle_text(json_raw)
    assert len(json_segs) == 2
    assert json_segs[0].text == "Mở đầu"
    assert json_segs[1].id == 9
    assert json_segs[1].end == pytest.approx(5.0)

    with pytest.raises(UserError):
        parse_subtitle_text("đây không phải phụ đề hợp lệ")

    with pytest.raises(UserError):
        parse_subtitle_text("   ")

    with pytest.raises(UserError):
        parse_subtitle_text("{not-json")


def test_parse_terms_csv_en_and_vi_headers() -> None:
    en_csv = (
        "\ufeffterm,variants,domain,split\n"
        "Docker,đóc cơ | doc co,devops,system\n"
        "Kubernetes,k8s; ku be nét,devops,hidden\n"
    )
    en_entries = parse_terms_csv(en_csv)
    assert len(en_entries) == 2
    assert en_entries[0] == {
        "term": "Docker",
        "variants": ["đóc cơ", "doc co"],
        "domain": "devops",
        "split": "system",
    }
    assert en_entries[1] == {
        "term": "Kubernetes",
        "variants": ["k8s", "ku be nét"],
        "domain": "devops",
        "split": "hidden",
    }

    vi_csv = (
        "\ufeffĐúng,Biến thể sai,Lĩnh vực,Nhóm\n"
        + unicodedata.normalize("NFD", "Microservice,mai crô sơ vít; micro service,Kiến trúc,Hệ thống\n")
        + "GraphQL,gờ ráp quy eo|graph ql,API,Ẩn\n"
    )
    vi_entries = parse_terms_csv(vi_csv)
    assert len(vi_entries) == 2
    assert vi_entries[0]["term"] == "Microservice"
    assert vi_entries[0]["variants"] == [
        unicodedata.normalize("NFC", "mai crô sơ vít"),
        "micro service",
    ]
    assert vi_entries[0]["domain"] == unicodedata.normalize("NFC", "Kiến trúc")
    assert vi_entries[0]["split"] == "system"
    assert vi_entries[1]["split"] == "hidden"


def test_score_single_evaluation_partial_labels_and_empty_summary() -> None:
    result = score_single_evaluation(
        hyp_text="Hôm nay chúng ta học API",
        hyp_summary="",
        ref_text="Hôm nay chúng ta học API",
        ref_summary="Bài giảng giới thiệu khái niệm API cơ bản.",
    )
    assert isinstance(result["wer"], float)
    assert result["wer"] == pytest.approx(0.0)
    assert result["terms"] is None
    assert result["timing"] is None
    assert result["summary"] is not None
    assert result["summary"]["overall_rouge"] is None
    assert result["summary"]["toc"] is None
    assert any("use_summary=false" in w or "tóm tắt" in w.lower() for w in result["label_warnings"])

    # Missing hyp_segments with ref_segments must return timing=None (not inf) + warning,
    # and missing ref_text with ref_terms uses presence-only mode + warning.
    presence_only = score_single_evaluation(
        hyp_text="Hôm nay chúng ta học Docker",
        ref_segments=[Segment(id=1, start=0.0, end=2.0, text="Hôm nay học Docker")],
        ref_terms=[{"term": "Docker", "variants": ["đóc cơ"], "domain": "devops", "split": "system"}],
    )
    # Note: ref_segments provides effective_ref_text for L2/L4, whereas omitting both ref_text and ref_segments triggers presence-only
    assert presence_only["timing"] is None
    assert any("mốc thời gian phụ đề đầu ra" in w.lower() for w in presence_only["label_warnings"])

    pure_presence = score_single_evaluation(
        hyp_text="Hôm nay chúng ta học Docker",
        ref_terms=[{"term": "Docker", "variants": ["đóc cơ"], "domain": "devops", "split": "system"}],
    )
    assert pure_presence["wer"] is None
    assert pure_presence["terms"] is not None
    assert pure_presence["terms"]["mode"] == "presence"
    assert any("presence-only" in w.lower() for w in pure_presence["label_warnings"])


def test_score_single_evaluation_label_standard_warnings() -> None:
    # L3 < 30 segments, L4 < 20 terms and skewed 80/20 split (8 system / 2 hidden),
    # L5 ref_summary < 100 words, L5 ref_toc < 5 items.
    ref_segments = [
        Segment(id=i, start=float(i), end=float(i + 1), text=f"Đoạn {i}")
        for i in range(5)
    ]
    hyp_segments = [
        Segment(id=i, start=float(i), end=float(i + 1), text=f"Đoạn {i}")
        for i in range(5)
    ]
    ref_terms = [
        {"term": f"TermSys{i}", "variants": [], "domain": "ai", "split": "system"}
        for i in range(8)
    ] + [
        {"term": f"TermHid{i}", "variants": [], "domain": "ai", "split": "hidden"}
        for i in range(2)
    ]
    ref_summary = "Tóm tắt ngắn chỉ có mười lăm từ để kiểm tra cảnh báo chuẩn."
    hyp_summary = "Tóm tắt đầu ra ngắn."
    ref_toc = [
        {"start": 0.0, "title": "Mở đầu"},
        {"start": 60.0, "title": "Nội dung chính"},
    ]
    hyp_toc = [
        {"start": 1.0, "title": "Mở đầu"},
        {"start": 62.0, "title": "Nội dung chính"},
    ]

    result = score_single_evaluation(
        hyp_segments=hyp_segments,
        hyp_summary=hyp_summary,
        hyp_toc=hyp_toc,
        ref_segments=ref_segments,
        ref_terms=ref_terms,
        ref_summary=ref_summary,
        ref_toc=ref_toc,
    )

    warnings_joined = " | ".join(result["label_warnings"]).lower()
    assert "30" in warnings_joined
    assert "20" in warnings_joined or "40" in warnings_joined
    assert "40%" in warnings_joined or "lệch" in warnings_joined or "tỉ lệ" in warnings_joined
    assert "100" in warnings_joined
    assert "5" in warnings_joined
    assert result["timing"] is not None
    assert result["terms"] is not None
    assert result["summary"] is not None
    assert result["summary"]["overall_rouge"] is not None
    assert result["summary"]["toc"] is not None


def test_score_toc_matches_nearest_and_computes_rouge() -> None:
    ref_toc = [
        {"start": 0.0, "title": "Giới thiệu môn học"},
        {"start": 120.0, "title": "Kiến trúc hệ thống"},
        {"start": 300.0, "title": "Tổng kết bài giảng"},
    ]
    # Note: hyp_toc is shuffled to verify greedy nearest+ROUGE matching
    hyp_toc = [
        {"start": 305.0, "title": "Tổng kết bài giảng"},
        {"start": 2.0, "title": "Giới thiệu môn học"},
        {"start": 116.0, "title": "Kiến trúc hệ thống"},
    ]
    scored = score_toc(ref_toc, hyp_toc)
    assert scored["ref_count"] == 3
    assert scored["hyp_count"] == 3
    # Time errors: |0-2|=2, |120-116|=4, |300-305|=5 -> avg = 11/3
    assert scored["avg_time_error_s"] == pytest.approx(11.0 / 3.0)
    assert scored["title_rouge1"] == pytest.approx(1.0)
    assert scored["title_rougeL"] == pytest.approx(1.0)
    assert len(scored["matches"]) == 3
    assert scored["matches"][0]["hyp_index"] == 1
    assert scored["matches"][1]["hyp_index"] == 2
    assert scored["matches"][2]["hyp_index"] == 0


def test_load_experiment_run_blocks_path_traversal(tmp_path: Path) -> None:
    results_dir = tmp_path / "results"
    exp1_dir = results_dir / "exp1"
    exp1_dir.mkdir(parents=True)
    payload = {
        "metadata": {
            "split": "test",
            "num_items": 2,
            "configs": ["C0", "C5"],
            "created_at": "2026-12-16T10:00:00+00:00",
        },
        "summary_rows": [{"config": "C0", "wer": 0.25}, {"config": "C5", "wer": 0.12}],
        "items": {},
    }
    (exp1_dir / "results.json").write_text(json.dumps(payload), encoding="utf-8")

    # Root results.json support
    root_payload = {
        "metadata": {"split": "dev", "num_items": 1, "configs": ["C0"]},
        "summary_rows": [{"config": "C0", "wer": 0.3}],
        "items": {},
    }
    (results_dir / "results.json").write_text(json.dumps(root_payload), encoding="utf-8")

    runs = list_experiment_runs(results_dir)
    run_ids = {r["run_id"] for r in runs}
    assert run_ids == {"exp1", "root"}

    loaded = load_experiment_run(results_dir, "exp1")
    assert loaded["metadata"]["split"] == "test"
    assert len(loaded["summary_rows"]) == 2

    loaded_root = load_experiment_run(results_dir, "root")
    assert loaded_root["metadata"]["split"] == "dev"

    for bad_id in ("../secret", "a/b", "..", ".", "bad..id", "exp1/../secret", "exp1\n", "exp1\r\n"):
        with pytest.raises(UserError):
            load_experiment_run(results_dir, bad_id)

    # Also block symlink escaping results_dir
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    (outside_dir / "results.json").write_text("{}", encoding="utf-8")
    escape_link = results_dir / "escape_run"
    escape_link.symlink_to(outside_dir, target_is_directory=True)
    with pytest.raises(UserError):
        load_experiment_run(results_dir, "escape_run")


@pytest.mark.parametrize(
    "bad_start",
    [True, False, "10.0", -0.5, float("nan"), float("inf"), float("-inf")],
)
def test_score_toc_rejects_invalid_start_values(bad_start: object) -> None:
    valid = [{"start": 0.0, "title": "Mở đầu"}]
    invalid = [{"start": bad_start, "title": "Mở đầu"}]
    with pytest.raises(UserError):
        score_toc(invalid, valid)
    with pytest.raises(UserError):
        score_toc(valid, invalid)
