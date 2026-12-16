"""Kiểm thử Task 18: Thực nghiệm C0–C5 (FR-11, FR-45–47, FR-66, NFR-09, NFR-16, AT-06, AT-12, AT-19)."""

from __future__ import annotations

import csv
import inspect
import json
import logging
import re
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import transcript_terms
from config import load_config
from schemas import Segment

CONFIGS_DIR = BACKEND_DIR / "configs"
EXPECTED_MATRIX: dict[str, dict[str, bool]] = {
    "c0": {
        "use_asr": False,
        "use_rule": False,
        "use_llm": False,
        "use_wiki": False,
        "use_transcript": False,
        "auto_approve": False,
    },
    "c1": {
        "use_asr": True,
        "use_rule": False,
        "use_llm": False,
        "use_wiki": False,
        "use_transcript": False,
        "auto_approve": False,
    },
    "c2": {
        "use_asr": True,
        "use_rule": True,
        "use_llm": False,
        "use_wiki": False,
        "use_transcript": False,
        "auto_approve": False,
    },
    "c3": {
        "use_asr": True,
        "use_rule": True,
        "use_llm": True,
        "use_wiki": False,
        "use_transcript": False,
        "auto_approve": False,
    },
    "c4": {
        "use_asr": True,
        "use_rule": True,
        "use_llm": True,
        "use_wiki": True,
        "use_transcript": False,
        "auto_approve": False,
    },
    "c5": {
        "use_asr": True,
        "use_rule": True,
        "use_llm": True,
        "use_wiki": False,
        "use_transcript": True,
        "auto_approve": True,
    },
}


def _create_sample_wav(out_path: Path, duration_s: float = 2.5, freq: int = 440) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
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
            f"sine=frequency={freq}:sample_rate=44100:duration={duration_s}",
            "-filter:a",
            "volume=-14dB",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(out_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"FFmpeg tạo mẫu thất bại: {proc.stderr}"
    return out_path


class FakeASR:
    """Fake ASR trả kết quả xác định theo audio stem và bias (hotwords/initial_prompt)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None, str | None, str | None]] = []

    def transcribe(
        self,
        wav: Path,
        initial_prompt: str | None = None,
        hotwords: str | None = None,
        *,
        pipeline: str | None = None,
    ) -> list[Segment]:
        name = wav.name
        self.calls.append((name, initial_prompt, hotwords, pipeline))
        bias_text = hotwords or initial_prompt or ""

        if "cntt" in name:
            if "Transformer" in bias_text:
                return [
                    Segment(id=0, start=0.0, end=1.2, text="Hôm nay học Python và Transformer trong học máy"),
                    Segment(id=1, start=1.2, end=2.4, text="Tránh ô vơ phít tinh bằng kiểm thử chéo"),
                ]
            if "Python" in bias_text:
                return [
                    Segment(id=0, start=0.0, end=1.2, text="Hôm nay học Python và chan pho mơ trong học máy"),
                    Segment(id=1, start=1.2, end=2.4, text="Tránh ô vơ phít tinh bằng kiểm thử chéo"),
                ]
            return [
                Segment(id=0, start=0.0, end=1.2, text="Hôm nay học pai thon và chan pho mơ trong học máy"),
                Segment(id=1, start=1.2, end=2.4, text="Tránh ô vơ phít tinh bằng kiểm thử chéo"),
            ]

        # Bài ngoài CNTT (kinh tế): chưa có gói dựng sẵn
        if "EBITDA" in bias_text:
            return [
                Segment(id=0, start=0.0, end=1.2, text="Phân tích chỉ số EBITDA của doanh nghiệp niêm yết"),
                Segment(id=1, start=1.2, end=2.4, text="So sánh dòng tiền tự do và biên lợi nhuận"),
            ]
        return [
            Segment(id=0, start=0.0, end=1.2, text="Phân tích chỉ số i bít đa của doanh nghiệp niêm yết"),
            Segment(id=1, start=1.2, end=2.4, text="So sánh dòng tiền tự do và biên lợi nhuận"),
        ]


class FakeLLM:
    """Fake LLM xử lý đủ 4 vai trò: trích ứng viên, Luồng 1, Luồng 2 và tóm tắt."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, prompt: str) -> str:
        self.calls.append((system, prompt))

        if "trích xuất thuật ngữ chuyên ngành" in system:
            proposals: list[dict[str, Any]] = []
            if "i bít đa" in prompt:
                proposals.append(
                    {
                        "term": "EBITDA",
                        "keep_english": True,
                        "variants": [{"text": "i bít đa", "segment_id": 0}],
                    }
                )
            if "chan pho mơ" in prompt:
                proposals.append(
                    {
                        "term": "Transformer",
                        "keep_english": True,
                        "variants": [{"text": "chan pho mơ", "segment_id": 0}],
                    }
                )
            return json.dumps(proposals, ensure_ascii=False)

        if "Luồng 1" in system:
            match = re.search(r"(\[\s*\{.*\}\s*\])\s*$", prompt, re.DOTALL)
            assert match is not None, "Không tìm thấy JSON segments trong prompt Luồng 1"
            items = json.loads(match.group(1))
            has_glossary = "Danh sách thuật ngữ tham khảo:" in prompt
            updated: list[dict[str, Any]] = []
            for item in items:
                text = str(item["text"])
                if has_glossary:
                    if "Transformer" in prompt:
                        text = text.replace("chan pho mơ", "Transformer")
                    if "overfitting" in prompt:
                        text = text.replace("ô vơ phít tinh", "overfitting")
                    if "EBITDA" in prompt:
                        text = text.replace("i bít đa", "EBITDA")
                if not text.endswith("."):
                    text = text + "."
                updated.append({"id": item["id"], "text": text})
            return json.dumps(updated, ensure_ascii=False)

        if "Luồng 2" in system:
            match = re.search(r"(\[\s*\{.*\}\s*\])\s*$", prompt, re.DOTALL)
            assert match is not None, "Không tìm thấy JSON segments trong prompt Luồng 2"
            items = json.loads(match.group(1))
            joined = " ".join(str(item["text"]).strip() for item in items)
            return json.dumps(
                [
                    {
                        "start_id": items[0]["id"],
                        "end_id": items[-1]["id"],
                        "text": joined,
                    }
                ],
                ensure_ascii=False,
            )

        if "tóm tắt bài giảng" in system:
            if "doanh nghiệp" in prompt:
                overall = "Bài giảng phân tích chỉ số EBITDA và dòng tiền tự do của doanh nghiệp."
            else:
                overall = "Bài giảng giới thiệu Python, Transformer và cách tránh overfitting trong học máy."
            return json.dumps(
                {
                    "overall": overall,
                    "sections": [
                        {
                            "start": 0.0,
                            "title": "Nội dung chính",
                            "note": "Tổng quan",
                            "detail": overall,
                        }
                    ],
                    "keywords": ["bài giảng"],
                    "questions": [
                        "Khái niệm chính trong bài là gì?",
                        "Thuật ngữ quan trọng được dùng như thế nào?",
                        "Ứng dụng thực tế của nội dung bài học là gì?",
                    ],
                },
                ensure_ascii=False,
            )

        raise AssertionError(f"Prompt không xác định cho FakeLLM: {system[:80]!r}")


def _setup_synthetic_workspace(
    tmp_path: Path,
    *,
    leak_sentinel_ref: str = "SENTINEL_REF_ONLY_XYZ",
    leak_sentinel_gold: str = "SENTINEL_GOLD_TERM_XYZ",
    leak_sentinel_summary: str = "SENTINEL_SUMMARY_XYZ",
) -> tuple[Path, Path]:
    """Tạo splits.json + glossaries (cntt.json và wiki_hoc_may.json) + 2 tệp WAV mẫu."""
    data_dir = tmp_path / "data"
    audio_dir = data_dir / "audio"
    glossaries_dir = tmp_path / "glossaries"
    glossaries_dir.mkdir(parents=True, exist_ok=True)

    _create_sample_wav(audio_dir / "cntt_01.wav", duration_s=2.5, freq=440)
    _create_sample_wav(audio_dir / "kinh_te_01.wav", duration_s=2.5, freq=520)

    # Gói dựng sẵn CNTT (không có Transformer để C4/C5 thể hiện sự khác biệt)
    cntt_glossary = {
        "domain": "cntt",
        "terms": [
            {
                "term": "Python",
                "variants": ["pai thon"],
                "keep_english": True,
                "vi_equivalent": None,
                "source": "builtin",
            },
            {
                "term": "overfitting",
                "variants": ["ô vơ phít tinh"],
                "keep_english": True,
                "vi_equivalent": "quá khớp",
                "source": "builtin",
            },
        ],
    }
    (glossaries_dir / "cntt.json").write_text(
        json.dumps(cntt_glossary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # Gói Wikipedia đã duyệt lưu cố định trên đĩa cho đề tài học máy (chỉ C4 dùng)
    wiki_glossary = {
        "domain": "wiki_hoc_may",
        "terms": [
            {
                "term": "Transformer",
                "variants": ["chan pho mơ"],
                "keep_english": True,
                "vi_equivalent": None,
                "source": "wiki",
                "source_title": "Học máy",
                "source_page": "https://vi.wikipedia.org/wiki/H%E1%BB%8Dc_m%C3%A1y (CC BY-SA 4.0)",
                "retrieved_at": "2026-01-01T00:00:00Z",
                "score": 5.0,
            }
        ],
    }
    (glossaries_dir / "wiki_hoc_may.json").write_text(
        json.dumps(wiki_glossary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    splits = {
        "dev": [],
        "test": [
            {
                "id": "bai_cntt_01",
                "audio": "audio/cntt_01.wav",
                "domain": "cntt",
                "topic": "Học máy",
                "ref_segments": [
                    {
                        "id": 0,
                        "start": 0.0,
                        "end": 1.2,
                        "text": f"Hôm nay học Python và Transformer trong học máy {leak_sentinel_ref}",
                    },
                    {
                        "id": 1,
                        "start": 1.2,
                        "end": 2.4,
                        "text": "Tránh overfitting bằng kiểm thử chéo",
                    },
                ],
                "gold_terms": ["Python", "Transformer", "overfitting", leak_sentinel_gold],
                "vocabulary": ["Python", "Transformer", "overfitting", "EBITDA", leak_sentinel_gold],
                "ref_summary": f"Bài giảng giới thiệu Python, Transformer và cách tránh overfitting trong học máy. {leak_sentinel_summary}",
            },
            {
                "id": "bai_kinh_te_01",
                "audio": "audio/kinh_te_01.wav",
                "domain": "kinh_te",
                "topic": None,
                "ref_segments": [
                    {
                        "id": 0,
                        "start": 0.0,
                        "end": 1.2,
                        "text": "Phân tích chỉ số EBITDA của doanh nghiệp niêm yết",
                    },
                    {
                        "id": 1,
                        "start": 1.2,
                        "end": 2.4,
                        "text": "So sánh dòng tiền tự do và biên lợi nhuận",
                    },
                ],
                "gold_terms": ["EBITDA"],
                "ref_summary": "Bài giảng phân tích chỉ số EBITDA và dòng tiền tự do của doanh nghiệp.",
            },
        ],
    }
    splits_file = data_dir / "splits.json"
    splits_file.write_text(json.dumps(splits, ensure_ascii=False, indent=2), encoding="utf-8")
    return splits_file, glossaries_dir


def test_c0_to_c5_yaml_configs_match_spec_matrix() -> None:
    """Nạp configs/c0.yaml..c5.yaml qua load_config và xác nhận đúng bảng ma trận spec.md Task 18."""
    for name, expected in EXPECTED_MATRIX.items():
        cfg_path = CONFIGS_DIR / f"{name}.yaml"
        assert cfg_path.exists(), f"Thiếu tệp cấu hình {cfg_path}"

        cfg = load_config(cfg_path)
        assert cfg.mode == "experiment", f"{name}.yaml phải đặt mode='experiment'"
        assert cfg.glossary.use_asr is expected["use_asr"], f"{name}.yaml sai use_asr"
        assert cfg.glossary.use_rule is expected["use_rule"], f"{name}.yaml sai use_rule"
        assert cfg.glossary.use_llm is expected["use_llm"], f"{name}.yaml sai use_llm"
        assert cfg.glossary.use_wiki is expected["use_wiki"], f"{name}.yaml sai use_wiki"
        assert cfg.glossary.use_transcript is expected["use_transcript"], f"{name}.yaml sai use_transcript"
        assert cfg.wiki.auto_approve is expected["auto_approve"], f"{name}.yaml sai wiki.auto_approve"


def test_run_experiments_generates_six_rows_csv_and_json(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Chạy giả sinh đủ 6 dòng C0–C5 trong summary.csv & results.json kèm đủ chỉ số, metadata và chi phí."""
    from eval.run_experiments import run_experiments

    splits_file, glossaries_dir = _setup_synthetic_workspace(
        tmp_path,
        leak_sentinel_ref="",
        leak_sentinel_gold="Python",
        leak_sentinel_summary="",
    )
    out_dir = tmp_path / "out"
    cache_dir = tmp_path / "cache"

    fake_asr = FakeASR()
    fake_llm = FakeLLM()

    with caplog.at_level(logging.DEBUG):
        results = run_experiments(
            split="test",
            splits_file=splits_file,
            configs_dir=CONFIGS_DIR,
            glossaries_dir=glossaries_dir,
            out_dir=out_dir,
            cache_dir=cache_dir,
            asr_backend=fake_asr,
            llm=fake_llm,
        )

    csv_path = out_dir / "summary.csv"
    json_path = out_dir / "results.json"
    assert csv_path.exists()
    assert json_path.exists()

    # Kiểm tra đủ 6 dòng trong CSV và đủ cột chỉ số
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert [row["config"] for row in rows] == ["C0", "C1", "C2", "C3", "C4", "C5"]

    required_fields = {
        "wer",
        "term_wrong",
        "term_precision",
        "term_recall",
        "term_f1",
        "timing_error_s",
        "rouge1",
        "rougeL",
        "rtf_total",
        "rtf_asr_raw",
        "estimated_cost_usd",
    }
    for row in rows:
        assert required_fields.issubset(set(row.keys()))
        assert float(row["estimated_cost_usd"]) > 0.0
        assert float(row["rtf_total"]) >= 0.0
        if row["config"] != "C5":
            assert float(row["rtf_asr_raw"]) == 0.0
        else:
            assert float(row["rtf_asr_raw"]) >= 0.0

    # Kiểm tra JSON đầy đủ metadata, ghi chú C5 tự duyệt và chi tiết từng mục
    loaded = json.loads(json_path.read_text(encoding="utf-8"))
    assert loaded == results
    assert len(loaded["summary_rows"]) == 6
    assert [r["config"] for r in loaded["summary_rows"]] == ["C0", "C1", "C2", "C3", "C4", "C5"]

    meta = loaded["metadata"]
    assert meta["split"] == "test"
    assert meta["seed"] == 42
    assert "models" in meta and "asr_model" in meta["models"] and "llm_model" in meta["models"]
    assert meta["created_at"]
    assert "tự duyệt" in meta["c5_note"].lower()
    assert meta["total_estimated_cost_usd"] > 0.0

    # Kiểm tra C5 ghi riêng giai đoạn "ASR thô" trong dict RTF từng bài và tự dựng gói cho bài kinh_te
    c3_kinh_te = next(it for it in loaded["items"]["C3"] if it["id"] == "bai_kinh_te_01")
    c5_kinh_te = next(it for it in loaded["items"]["C5"] if it["id"] == "bai_kinh_te_01")
    assert c3_kinh_te["glossary_term_count"] == 0
    assert c5_kinh_te["glossary_term_count"] >= 1
    assert c5_kinh_te["term_wrong"] < c3_kinh_te["term_wrong"]
    assert "ASR thô" in c5_kinh_te["rtf"]
    assert c5_kinh_te["rtf"]["ASR thô"] >= 0.0

    # NFR-08: không ghi nội dung bài giảng vào results.json hoặc log ứng dụng
    json_raw = json_path.read_text(encoding="utf-8")
    assert "doanh nghiệp niêm yết" not in json_raw
    assert "doanh nghiệp niêm yết" not in caplog.text
    assert "Hôm nay học" not in json_raw
    assert "Hôm nay học" not in caplog.text


def test_run_experiments_deterministic_across_two_runs(tmp_path: Path) -> None:
    """Chạy hai lần trên cùng đầu vào và seed cho kết quả chỉ số và chi phí giống hệt nhau."""
    from eval.run_experiments import run_experiments

    splits_file, glossaries_dir = _setup_synthetic_workspace(
        tmp_path,
        leak_sentinel_ref="",
        leak_sentinel_gold="Python",
        leak_sentinel_summary="",
    )
    shared_cache = tmp_path / "shared_cache"

    run1 = run_experiments(
        split="test",
        splits_file=splits_file,
        configs_dir=CONFIGS_DIR,
        glossaries_dir=glossaries_dir,
        out_dir=tmp_path / "out_1",
        cache_dir=shared_cache,
        asr_backend=FakeASR(),
        llm=FakeLLM(),
    )
    run2 = run_experiments(
        split="test",
        splits_file=splits_file,
        configs_dir=CONFIGS_DIR,
        glossaries_dir=glossaries_dir,
        out_dir=tmp_path / "out_2",
        cache_dir=shared_cache,
        asr_backend=FakeASR(),
        llm=FakeLLM(),
    )

    deterministic_keys = (
        "config",
        "num_items",
        "wer",
        "term_wrong",
        "term_precision",
        "term_recall",
        "term_f1",
        "timing_error_s",
        "rouge1",
        "rougeL",
        "estimated_cost_usd",
    )
    rows1 = [{k: row[k] for k in deterministic_keys} for row in run1["summary_rows"]]
    rows2 = [{k: row[k] for k in deterministic_keys} for row in run2["summary_rows"]]
    assert rows1 == rows2
    assert run1["metadata"]["total_estimated_cost_usd"] == run2["metadata"]["total_estimated_cost_usd"]


def test_c4_runs_completely_offline_with_socket_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C4 đọc gói wiki_<đề tài>.json từ đĩa và chạy thành công khi chặn hoàn toàn socket mạng."""
    from eval.run_experiments import run_experiments

    splits_file, glossaries_dir = _setup_synthetic_workspace(
        tmp_path,
        leak_sentinel_ref="",
        leak_sentinel_gold="Python",
        leak_sentinel_summary="",
    )

    def _blocked_socket(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Không được mở kết nối mạng khi chạy thực nghiệm C4!")

    monkeypatch.setattr(socket, "socket", _blocked_socket)

    fake_asr = FakeASR()
    fake_llm = FakeLLM()
    results = run_experiments(
        split="test",
        splits_file=splits_file,
        configs_dir=CONFIGS_DIR,
        glossaries_dir=glossaries_dir,
        out_dir=tmp_path / "out_c4",
        cache_dir=tmp_path / "cache_c4",
        asr_backend=fake_asr,
        llm=fake_llm,
        config_names=["c3", "c4"],
    )

    assert [r["config"] for r in results["summary_rows"]] == ["C3", "C4"]
    c3_cntt = next(it for it in results["items"]["C3"] if it["id"] == "bai_cntt_01")
    c4_cntt = next(it for it in results["items"]["C4"] if it["id"] == "bai_cntt_01")
    assert c4_cntt["glossary_term_count"] > c3_cntt["glossary_term_count"]
    assert c4_cntt["term_wrong"] < c3_cntt["term_wrong"]
    assert any(hw and "Transformer" in hw and p is None and pipe == "standard" for _, p, hw, pipe in fake_asr.calls)


def test_c5_offline_shares_raw_asr_with_c0_and_zero_gold_leakage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C5 chạy offline (chặn socket), dùng chung ASR thô với C0, chia cache C1-C3, và tuyệt đối không rò rỉ dữ liệu chuẩn vào extract_candidates."""
    import eval.run_experiments as exp_mod

    # 1. Kiểm tra chữ ký hàm extract_candidates không có tham số tham chiếu chuẩn
    sig_params = set(inspect.signature(transcript_terms.extract_candidates).parameters.keys())
    forbidden_param_names = {
        "ref",
        "ref_text",
        "ref_segments",
        "gold",
        "gold_terms",
        "vocabulary",
        "ref_summary",
    }
    assert sig_params.isdisjoint(forbidden_param_names)

    sentinel_ref = "SENTINEL_REF_ONLY_999"
    sentinel_gold = "SENTINEL_GOLD_TERM_999"
    sentinel_summary = "SENTINEL_SUMMARY_999"
    splits_file, glossaries_dir = _setup_synthetic_workspace(
        tmp_path,
        leak_sentinel_ref=sentinel_ref,
        leak_sentinel_gold=sentinel_gold,
        leak_sentinel_summary=sentinel_summary,
    )

    # Chặn toàn bộ socket mạng
    def _blocked_socket(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Không được mở kết nối mạng khi chạy thực nghiệm C5!")

    monkeypatch.setattr(socket, "socket", _blocked_socket)

    # Ghi nhận toàn bộ lời gọi tới extract_candidates
    captured_extract_calls: list[dict[str, Any]] = []
    real_extract = transcript_terms.extract_candidates

    def _spy_extract_candidates(
        raw: list[Segment],
        topic: str | None,
        doc_text: str | None,
        existing: list[Any],
        llm: Any,
        cfg: Any,
        *,
        cache_dir: Path | None = None,
    ) -> Any:
        captured_extract_calls.append(
            {
                "raw_texts": [seg.text for seg in raw],
                "topic": topic,
                "doc_text": doc_text,
                "existing_terms": [t.term for t in existing],
            }
        )
        return real_extract(
            raw=raw,
            topic=topic,
            doc_text=doc_text,
            existing=existing,
            llm=llm,
            cfg=cfg,
            cache_dir=cache_dir,
        )

    monkeypatch.setattr(exp_mod, "extract_candidates", _spy_extract_candidates)

    fake_asr = FakeASR()
    fake_llm = FakeLLM()
    results = exp_mod.run_experiments(
        split="test",
        splits_file=splits_file,
        configs_dir=CONFIGS_DIR,
        glossaries_dir=glossaries_dir,
        out_dir=tmp_path / "out_c5",
        cache_dir=tmp_path / "cache_c5",
        asr_backend=fake_asr,
        llm=fake_llm,
    )

    # 2. Kiểm tra extract_candidates được gọi cho từng bài ở C5 và tuyệt đối không chứa dữ liệu chuẩn
    assert len(captured_extract_calls) == 2
    for call in captured_extract_calls:
        assert call["topic"] is None
        assert call["doc_text"] is None
        joined_inputs = " ".join(call["raw_texts"] + call["existing_terms"])
        assert sentinel_ref not in joined_inputs
        assert sentinel_gold not in joined_inputs
        assert sentinel_summary not in joined_inputs
        # C5 không nạp gói Wikipedia nên Transformer không nằm trong existing
        assert "Transformer" not in call["existing_terms"]

    # 3. Kiểm tra tách cache theo pipeline (C0 dùng standard, C5 raw dùng batched) và C1-C3 dùng chung cache hotwords CNTT
    c0_calls_by_audio: dict[str, int] = {}
    c5_raw_calls_by_audio: dict[str, int] = {}
    cntt_domain_bias_calls = 0
    for wav_name, prompt, hotwords, pipeline in fake_asr.calls:
        bias_text = hotwords or prompt or ""
        if not bias_text:
            if pipeline == "standard":
                c0_calls_by_audio[wav_name] = c0_calls_by_audio.get(wav_name, 0) + 1
            elif pipeline == "batched":
                c5_raw_calls_by_audio[wav_name] = c5_raw_calls_by_audio.get(wav_name, 0) + 1
        elif (
            "cntt" in wav_name
            and pipeline == "standard"
            and prompt is None
            and hotwords is not None
            and "Python" in hotwords
            and "Transformer" not in hotwords
        ):
            cntt_domain_bias_calls += 1

    assert len(c0_calls_by_audio) == 2
    assert all(count == 1 for count in c0_calls_by_audio.values())
    assert len(c5_raw_calls_by_audio) == 2
    assert all(count == 1 for count in c5_raw_calls_by_audio.values())
    # C1, C2, C3 dùng chung hotwords lĩnh vực CNTT trên standard -> chỉ gọi backend 1 lần
    assert cntt_domain_bias_calls == 1

    # C5 không nạp nguồn wiki trong glossary_sources
    for item_res in results["items"]["C5"]:
        assert "wiki" not in item_res["glossary_sources"]


def test_c0_uses_main_pipeline_not_raw_cache(tmp_path: Path) -> None:
    """C0 chạy trên main_pipeline='standard' và tuyệt đối không dùng chung cache raw_pipeline='batched' của C5."""
    from eval.run_experiments import run_experiments

    splits_file, glossaries_dir = _setup_synthetic_workspace(
        tmp_path,
        leak_sentinel_ref="",
        leak_sentinel_gold="Python",
        leak_sentinel_summary="",
    )

    fake_asr = FakeASR()
    fake_llm = FakeLLM()
    run_experiments(
        split="test",
        splits_file=splits_file,
        configs_dir=CONFIGS_DIR,
        glossaries_dir=glossaries_dir,
        out_dir=tmp_path / "out_c0_c5",
        cache_dir=tmp_path / "cache_c0_c5",
        asr_backend=fake_asr,
        llm=fake_llm,
        config_names=["c5", "c0"],
    )

    unbiased_calls = [
        (wav_name, pipeline)
        for wav_name, prompt, hotwords, pipeline in fake_asr.calls
        if prompt is None and hotwords is None
    ]
    batched_raw_calls = [wav for wav, pipe in unbiased_calls if pipe == "batched"]
    standard_c0_calls = [wav for wav, pipe in unbiased_calls if pipe == "standard"]

    assert len(batched_raw_calls) == 2
    assert len(standard_c0_calls) == 2


def test_cli_missing_splits_file_reports_vietnamese_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI báo lỗi tiếng Việt rõ ràng khi thiếu splits.json, không lộ traceback."""
    from eval.run_experiments import main

    code = main(
        [
            "--split",
            "test",
            "--splits-file",
            str(tmp_path / "missing_splits.json"),
            "--out-dir",
            str(tmp_path / "out"),
        ]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert "Không tìm thấy" in captured.err
    assert "Traceback" not in captured.err


def test_run_experiments_lazy_caches_single_asr_backend_across_c0_and_c5(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Khi asr_backend=None, run_experiments chỉ gọi get_backend 1 lần cho cả C0 và C5 (raw batched + main standard)."""
    import eval.run_experiments as exp_mod

    splits_file, glossaries_dir = _setup_synthetic_workspace(
        tmp_path,
        leak_sentinel_ref="",
        leak_sentinel_gold="Python",
        leak_sentinel_summary="",
    )

    fake_asr = FakeASR()
    get_backend_calls: list[tuple[str, str, int]] = []

    def _fake_get_backend(cfg: Any) -> FakeASR:
        get_backend_calls.append((cfg.asr.backend, cfg.asr.model, cfg.asr.batch_size))
        return fake_asr

    monkeypatch.setattr(exp_mod, "get_backend", _fake_get_backend)

    exp_mod.run_experiments(
        split="test",
        splits_file=splits_file,
        configs_dir=CONFIGS_DIR,
        glossaries_dir=glossaries_dir,
        out_dir=tmp_path / "out_lazy",
        cache_dir=tmp_path / "cache_lazy",
        asr_backend=None,
        llm=FakeLLM(),
        config_names=["c0", "c5"],
    )

    assert len(get_backend_calls) == 1
    pipelines_seen = {pipe for _, _, _, pipe in fake_asr.calls}
    assert pipelines_seen == {"batched", "standard"}


def test_cost_tracking_llm_thread_safe_counts(tmp_path: Path) -> None:
    import threading
    from eval.run_experiments import _CostTrackingLLM

    class _EchoLLM:
        def complete(self, system: str, prompt: str) -> str:
            return f"{system}|{prompt}"

    tracked = _CostTrackingLLM(
        inner=_EchoLLM(),
        model="gpt-4o-mini",
        cache_dir=tmp_path / "cache",
        mode="web",
    )
    n_threads = 8
    n_per_thread = 25
    barrier = threading.Barrier(n_threads)
    errors: list[BaseException] = []

    def _worker(tid: int) -> None:
        try:
            barrier.wait()
            for idx in range(n_per_thread):
                tracked.complete("sys", f"p-{tid}-{idx}")
        except BaseException as exc:  # pragma: no cover - diagnostic only
            errors.append(exc)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    expected_calls = n_threads * n_per_thread
    expected_prompt_chars = sum(
        len("sys") + len(f"p-{tid}-{idx}")
        for tid in range(n_threads)
        for idx in range(n_per_thread)
    )
    expected_completion_chars = sum(
        len(f"sys|p-{tid}-{idx}")
        for tid in range(n_threads)
        for idx in range(n_per_thread)
    )
    assert tracked.call_count == expected_calls
    assert tracked.prompt_chars == expected_prompt_chars
    assert tracked.completion_chars == expected_completion_chars
