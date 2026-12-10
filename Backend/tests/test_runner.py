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
from runner import RunResult, main, run_pipeline
from schemas import Segment, Term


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
        self.received_prompts: list[str | None] = []

    def transcribe(self, wav: Path, initial_prompt: str | None) -> list[Segment]:
        self.received_prompts.append(initial_prompt)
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
    assert len(result.paragraphs) == len(fake_segments)
    assert [p.text for p in result.paragraphs] == [s.text for s in fake_segments]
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
    assert len(doc_texts) == 1 + len(fake_segments)

    # Kiểm tra metadata.json đủ trường FR-47 & RTF từng giai đoạn (NFR-01)
    meta = json.loads(result.files["metadata"].read_text(encoding="utf-8"))
    assert meta["seed"] == cfg.seed
    assert meta["mode"] == cfg.mode
    assert "created_at" in meta and meta["created_at"]
    assert "config" in meta and meta["config"]["max_file_mb"] == cfg.max_file_mb
    assert meta["models"]["asr_backend"] == cfg.asr.backend
    assert meta["models"]["asr_model"] == cfg.asr.model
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
    """Nối Task 7 vào runner: use_asr bật thì truyền prompt vào run_asr, tắt thì truyền None."""
    src = _create_sample_wav(tmp_path / "prompt.wav", duration_s=2.0)
    terms = [Term(term="Python", variants=["pai thon"]), Term(term="API", variants=["ây pi ai"])]

    cfg_on = load_config()
    cfg_on.mode = "web"
    cfg_on.glossary.use_asr = True
    fake_on = FakeASR([Segment(id=0, start=0.0, end=1.5, text="Python")])
    run_pipeline(src, tmp_path / "out_on", cfg_on, terms=terms, asr_backend=fake_on)
    assert fake_on.received_prompts == ["Python, API"]

    cfg_off = load_config()
    cfg_off.mode = "web"
    cfg_off.glossary.use_asr = False
    fake_off = FakeASR([Segment(id=0, start=0.0, end=1.5, text="Python")])
    run_pipeline(src, tmp_path / "out_off", cfg_off, terms=terms, asr_backend=fake_off)
    assert fake_off.received_prompts == [None]


def test_runner_cli_handles_user_error_without_traceback(tmp_path: Path, capsys) -> None:
    """CLI báo lỗi tiếng Việt thân thiện khi đầu vào không tồn tại, không lộ traceback."""
    exit_code = main([str(tmp_path / "khong_ton_tai.mp4"), "--out", str(tmp_path / "out")])
    captured = capsys.readouterr()

    assert exit_code == 1
    assert "Không tìm thấy" in captured.err
    assert "Traceback" not in captured.err
