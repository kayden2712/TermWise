"""Kiểm thử Task 6: Runner và CLI chạy thông đầu cuối (FR-20, FR-42, FR-47, NFR-01)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from docx import Document

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import load_config
from runner import RunResult, main, run_pipeline, run_raw_pass
from schemas import Segment, Term, Word


def _create_sample_wav(out_path: Path, duration_s: float = 3.0) -> Path:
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
            f"sine=frequency=440:sample_rate=44100:duration={duration_s}",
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
    def __init__(self, segments: list[Segment]) -> None:
        self._segments = segments
        self.calls: list[tuple[str | None, str | None, str | None]] = []

    def transcribe(
        self,
        wav: Path,
        initial_prompt: str | None = None,
        hotwords: str | None = None,
        *,
        pipeline: str | None = None,
    ) -> list[Segment]:
        self.calls.append((initial_prompt, hotwords, pipeline))
        return list(self._segments)


def test_run_pipeline_generates_all_outputs_and_metadata(tmp_path: Path) -> None:
    """Chạy với FakeASR sinh đủ .srt, .vtt, .txt, .docx và metadata.json; processed == raw."""
    src = _create_sample_wav(tmp_path / "bai_giang.wav", duration_s=3.0)
    out_dir = tmp_path / "out"
    cfg = load_config()
    cfg.mode = "experiment"

    fake_segments = [
        Segment(id=0, start=0.0, end=1.4, text="Xin chào bài giảng Python và API."),
        Segment(id=1, start=1.5, end=2.9, text="Đệ quy và ngăn xếp trong lập trình."),
    ]
    fake_asr = FakeASR(fake_segments)
    terms = [
        Term(term="Python", variants=["pai thon"], keep_english=True),
        Term(term="API", variants=["ây pi ai"], keep_english=True),
    ]

    result = run_pipeline(
        input_path=src,
        out_dir=out_dir,
        cfg=cfg,
        terms=terms,
        asr_backend=fake_asr,
        cache_dir=tmp_path / "cache_asr",
    )

    assert isinstance(result, RunResult)
    assert result.raw == fake_segments
    assert result.processed == result.raw
    assert len(result.paragraphs) == 1
    assert result.paragraphs[0].start == 0.0
    assert result.paragraphs[0].end == 2.9
    assert result.paragraphs[0].text == " ".join(s.text for s in fake_segments)
    assert result.replacements == []

    # Kiểm tra đủ 5 tệp đầu ra: srt, vtt, txt, docx, metadata
    for key in ("srt", "vtt", "txt", "docx", "metadata"):
        assert key in result.files
        assert result.files[key].exists()

    srt_text = result.files["srt"].read_text(encoding="utf-8")
    assert "00:00:00,000 --> 00:00:01,400" in srt_text
    assert "Python và API." in srt_text

    vtt_text = result.files["vtt"].read_text(encoding="utf-8")
    assert vtt_text.startswith("WEBVTT\n\n")
    assert "00:00:00.000 --> 00:00:01.400" in vtt_text

    txt_text = result.files["txt"].read_text(encoding="utf-8")
    assert "Đệ quy và ngăn xếp trong lập trình." in txt_text

    doc = Document(str(result.files["docx"]))
    doc_texts = [p.text for p in doc.paragraphs if p.text.strip()]
    assert len(doc_texts) == 1 + len(result.paragraphs)
    assert doc_texts[1] == " ".join(s.text for s in fake_segments)

    # Kiểm tra metadata.json đủ trường FR-47 & RTF từng giai đoạn (NFR-01)
    meta = json.loads(result.files["metadata"].read_text(encoding="utf-8"))
    assert meta["seed"] == cfg.seed
    assert meta["mode"] == cfg.mode
    assert "created_at" in meta and meta["created_at"]
    assert "config" in meta and meta["config"]["max_file_mb"] == cfg.max_file_mb
    assert meta["models"]["asr_backend"] == cfg.asr.backend
    assert meta["models"]["asr_model"] == cfg.asr.model
    assert meta["models"]["llm_model"] == cfg.llm.model
    assert meta["models"]["fast_llm_model"] == cfg.llm.model
    assert meta["glossary"]["term_count"] == 2
    for stage_key in ("preprocess", "asr", "rule_matching", "llm", "export", "total"):
        assert stage_key in meta["rtf"]
        assert stage_key in result.rtf
        assert result.rtf[stage_key] >= 0.0
    # NFR-08: không ghi nội dung bài giảng vào metadata
    assert "Xin chào bài giảng Python" not in result.files["metadata"].read_text(encoding="utf-8")


def test_run_pipeline_reports_progress_for_all_five_stages(tmp_path: Path) -> None:
    """on_progress được gọi đầy đủ cho 5 giai đoạn theo đúng thứ tự."""
    src = _create_sample_wav(tmp_path / "progress.wav", duration_s=2.0)
    cfg = load_config()
    cfg.mode = "web"

    fake_asr = FakeASR([Segment(id=0, start=0.0, end=1.8, text="Kiểm thử tiến độ.")])
    events: list[tuple[str, float]] = []

    run_pipeline(
        input_path=src,
        out_dir=tmp_path / "out",
        cfg=cfg,
        on_progress=lambda stage, pct: events.append((stage, pct)),
        asr_backend=fake_asr,
    )

    stages = [stage for stage, _ in events]
    assert stages == ["tiền xử lý", "ASR", "khớp luật", "LLM", "xuất tệp"]
    pcts = [pct for _, pct in events]
    assert pcts == sorted(pcts)
    assert pcts[-1] == 1.0


def test_run_pipeline_passes_asr_prompt_only_when_use_asr_enabled(tmp_path: Path) -> None:
    """Nối Task 7 vào runner: use_asr bật thì truyền bias vào run_asr, tắt thì truyền None."""
    src = _create_sample_wav(tmp_path / "prompt.wav", duration_s=2.0)
    terms = [Term(term="Python", variants=["pai thon"]), Term(term="API", variants=["ây pi ai"])]

    cfg_on = load_config()
    cfg_on.mode = "web"
    cfg_on.glossary.use_asr = True
    cfg_on.asr.bias = "initial_prompt"
    fake_on = FakeASR([Segment(id=0, start=0.0, end=1.5, text="Python")])
    run_pipeline(src, tmp_path / "out_on", cfg_on, terms=terms, asr_backend=fake_on)
    assert fake_on.calls == [("Python, API", None, "standard")]

    cfg_off = load_config()
    cfg_off.mode = "web"
    cfg_off.glossary.use_asr = False
    fake_off = FakeASR([Segment(id=0, start=0.0, end=1.5, text="Python")])
    run_pipeline(src, tmp_path / "out_off", cfg_off, terms=terms, asr_backend=fake_off)
    assert fake_off.calls == [(None, None, "standard")]


def test_run_pipeline_routes_bias_hotwords_and_initial_prompt(tmp_path: Path) -> None:
    """Định tuyến bias theo asr.bias='hotwords' | 'initial_prompt' và tắt khi use_asr=False."""
    src = _create_sample_wav(tmp_path / "bias.wav", duration_s=2.0)
    terms = [
        Term(term="Python", variants=["pai thon"], source="user"),
        Term(term="API", variants=["ây pi ai"], source="user"),
    ]

    cfg_hw = load_config()
    cfg_hw.mode = "web"
    assert cfg_hw.asr.bias == "hotwords"
    fake_hw = FakeASR([Segment(id=0, start=0.0, end=1.5, text="Python")])
    run_pipeline(src, tmp_path / "out_hw", cfg_hw, terms=terms, asr_backend=fake_hw)
    assert fake_hw.calls == [(None, "Python, API", "standard")]

    cfg_ip = load_config()
    cfg_ip.mode = "web"
    cfg_ip.asr.bias = "initial_prompt"
    fake_ip = FakeASR([Segment(id=0, start=0.0, end=1.5, text="Python")])
    run_pipeline(src, tmp_path / "out_ip", cfg_ip, terms=terms, asr_backend=fake_ip)
    assert fake_ip.calls == [("Python, API", None, "standard")]

    cfg_off = load_config()
    cfg_off.mode = "web"
    cfg_off.glossary.use_asr = False
    fake_off = FakeASR([Segment(id=0, start=0.0, end=1.5, text="Python")])
    run_pipeline(src, tmp_path / "out_off", cfg_off, terms=terms, asr_backend=fake_off)
    assert fake_off.calls == [(None, None, "standard")]


def test_pipeline_selection_and_no_raw_reuse_across_pipelines(tmp_path: Path) -> None:
    """raw_pass chạy raw_pipeline='batched', main chạy main_pipeline='standard', cấm tái dùng khác pipeline."""
    src = _create_sample_wav(tmp_path / "pipelines.wav", duration_s=2.0)
    raw_segs = [Segment(id=0, start=0.0, end=1.5, text="Giới thiệu.")]
    terms = [Term(term="Python", variants=["pai thon"], source="user")]

    cfg_cross = load_config()
    cfg_cross.mode = "web"
    assert cfg_cross.asr.raw_pipeline == "batched"
    assert cfg_cross.asr.main_pipeline == "standard"

    fake_raw = FakeASR(raw_segs)
    raw_out = run_raw_pass(src, tmp_path / "sess_cross", cfg_cross, asr_backend=fake_raw)
    assert fake_raw.calls == [(None, None, "batched")]

    # Khác pipeline (batched != standard): không tái sử dụng precomputed_raw dù terms=None
    fake_no_terms = FakeASR(raw_segs)
    run_pipeline(
        src,
        tmp_path / "out_cross_no_terms",
        cfg_cross,
        terms=None,
        asr_backend=fake_no_terms,
        precomputed_raw=raw_out,
    )
    assert fake_no_terms.calls == [(None, None, "standard")]

    # Khác pipeline (batched != standard): không tái sử dụng precomputed_raw dù use_asr=False
    cfg_cross_no_asr = load_config()
    cfg_cross_no_asr.mode = "web"
    cfg_cross_no_asr.glossary.use_asr = False
    fake_no_asr = FakeASR(raw_segs)
    run_pipeline(
        src,
        tmp_path / "out_cross_no_asr",
        cfg_cross_no_asr,
        terms=terms,
        asr_backend=fake_no_asr,
        precomputed_raw=raw_out,
    )
    assert fake_no_asr.calls == [(None, None, "standard")]

    # Cùng pipeline (standard == standard): tái sử dụng precomputed_raw khi terms=None hoặc use_asr=False
    cfg_same = load_config()
    cfg_same.mode = "web"
    cfg_same.asr.raw_pipeline = "standard"
    cfg_same.asr.main_pipeline = "standard"

    fake_same_no_terms = FakeASR(raw_segs)
    res_same = run_pipeline(
        src,
        tmp_path / "out_same_no_terms",
        cfg_same,
        terms=None,
        asr_backend=fake_same_no_terms,
        precomputed_raw=raw_out,
    )
    assert res_same.raw == raw_out
    assert fake_same_no_terms.calls == []

    cfg_same.glossary.use_asr = False
    fake_same_no_asr = FakeASR(raw_segs)
    res_same_disabled = run_pipeline(
        src,
        tmp_path / "out_same_no_asr",
        cfg_same,
        terms=terms,
        asr_backend=fake_same_no_asr,
        precomputed_raw=raw_out,
    )
    assert res_same_disabled.raw == raw_out
    assert fake_same_no_asr.calls == []


def test_run_raw_pass_forces_word_timestamps_without_mutating_cfg(tmp_path: Path) -> None:
    """run_raw_pass ép word_timestamps=True trên bản sao để giữ words/probability mà không sửa cfg gốc."""
    src = _create_sample_wav(tmp_path / "raw_wt.wav", duration_s=2.0)
    cfg = load_config()
    cfg.mode = "web"
    cfg.asr.word_timestamps = False

    fake_asr = FakeASR(
        [
            Segment(
                id=0,
                start=0.0,
                end=1.5,
                text="Python cơ bản",
                words=[
                    Word(start=0.0, end=0.5, text="Python", probability=0.42),
                    Word(start=0.5, end=1.0, text="cơ", probability=0.9),
                    Word(start=1.0, end=1.5, text="bản", probability=0.95),
                ],
            )
        ]
    )

    segments = run_raw_pass(src, tmp_path / "sess_wt", cfg, asr_backend=fake_asr)
    assert cfg.asr.word_timestamps is False
    assert fake_asr.calls == [(None, None, cfg.asr.raw_pipeline)]
    assert segments[0].words is not None
    assert segments[0].words[0].probability == 0.42


def test_runner_cli_handles_user_error_without_traceback(tmp_path: Path, capsys) -> None:
    """CLI báo lỗi tiếng Việt thân thiện khi đầu vào không tồn tại, không lộ traceback."""
    exit_code = main([str(tmp_path / "khong_ton_tai.mp4"), "--out", str(tmp_path / "out")])
    captured = capsys.readouterr()

    assert exit_code == 1
    assert "Không tìm thấy" in captured.err
    assert "Traceback" not in captured.err


def test_run_pipeline_groups_paragraphs_by_gap_and_records_fast_model(tmp_path: Path) -> None:
    """runner.run_pipeline dùng segments_to_paragraphs để gom đoạn theo gap/độ dài và ghi fast_llm_model vào metadata."""
    src = _create_sample_wav(tmp_path / "gap_group.wav", duration_s=5.5)
    out_dir = tmp_path / "out_gap"
    cfg = load_config()
    cfg.mode = "experiment"
    cfg.llm.model = "openai/gpt-oss-120b"
    cfg.llm.fast_model = "openai/gpt-oss-20b"

    fake_asr = FakeASR(
        [
            Segment(id=0, start=0.0, end=1.0, text="Mở đầu bài giảng."),
            Segment(id=1, start=1.2, end=2.2, text="Nội dung liên tiếp."),
            Segment(id=2, start=4.5, end=5.3, text="Phần sau khoảng lặng."),
        ]
    )

    result = run_pipeline(
        input_path=src,
        out_dir=out_dir,
        cfg=cfg,
        asr_backend=fake_asr,
    )

    assert len(result.paragraphs) == 2
    assert result.paragraphs[0].start == 0.0
    assert result.paragraphs[0].end == 2.2
    assert result.paragraphs[0].text == "Mở đầu bài giảng. Nội dung liên tiếp."
    assert result.paragraphs[1].start == 4.5
    assert result.paragraphs[1].end == 5.3
    assert result.paragraphs[1].text == "Phần sau khoảng lặng."

    meta = json.loads(result.files["metadata"].read_text(encoding="utf-8"))
    assert meta["models"]["llm_model"] == "openai/gpt-oss-120b"
    assert meta["models"]["fast_llm_model"] == "openai/gpt-oss-20b"
    assert meta["models"]["asr_backend"] == cfg.asr.backend
    assert meta["models"]["asr_model"] == cfg.asr.model
    assert "versions" in meta["models"]
