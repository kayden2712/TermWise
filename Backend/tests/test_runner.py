"""Kiểm thử Task 6: Runner và CLI chạy thông đầu cuối (FR-20, FR-42, FR-47, NFR-01)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from docx import Document

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import load_config
from runner import PipelineCancelled, RunResult, main, run_pipeline, run_raw_pass, run_two_pass_pipeline
from schemas import DetectedTopic, LectureMetadata, Segment, SuspiciousItem, Term, Word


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
    cfg_hw.asr.bias = "hotwords"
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


class _SequenceLLM:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, prompt: str) -> str:
        self.calls.append((system, prompt))
        return self._handler(system, prompt, len(self.calls))


def test_run_two_pass_pipeline_reuses_wav_runs_two_passes_and_marks_suspicious(
    tmp_path: Path, monkeypatch
) -> None:
    """Chạy đủ 2 lượt ASR dùng chung 1 WAV, nhận diện chủ đề, sửa chắc chắn và đánh dấu nghi ngờ."""
    import runner

    src = _create_sample_wav(tmp_path / "logistics_talk.wav", duration_s=4.0)
    cfg = load_config(BACKEND_DIR / "config.yaml")
    cfg.glossary.enable_chunk_analysis = False
    cfg.asr.word_timestamps = False  # Đảm bảo không làm biến đổi cfg gốc
    cfg.llm.use_summary = False

    prepare_calls: list[Path] = []
    real_prepare = runner.prepare_audio

    def _counting_prepare(src_path: Path, out_dir: Path, prep_cfg) -> Path:
        prepare_calls.append(src_path)
        return real_prepare(src_path, out_dir, prep_cfg)

    monkeypatch.setattr(runner, "prepare_audio", _counting_prepare)

    pass1_segments = [
        Segment(
            id=0,
            start=0.0,
            end=2.0,
            text="Hôm nay nói về đúp liu em ét và gamini trong kho vận.",
            words=[
                Word(start=0.0, end=0.5, text="Hôm", probability=0.95),
                Word(start=0.5, end=1.0, text="gamini", probability=0.31),
                Word(start=1.0, end=2.0, text="kho", probability=0.9),
            ],
        ),
        Segment(
            id=1,
            start=2.0,
            end=4.0,
            text="Chúng ta dùng Gamini cùng hệ thống XYZ9.",
            words=[
                Word(start=2.0, end=2.8, text="Gamini", probability=0.35),
                Word(start=2.8, end=4.0, text="XYZ9", probability=0.41),
            ],
        ),
    ]
    pass2_segments = [
        Segment(
            id=0,
            start=0.0,
            end=2.0,
            text="Hôm nay nói về đúp liu em ét và Gamini trong kho vận.",
            words=[
                Word(start=0.0, end=0.8, text="Hôm", probability=0.95),
                Word(start=0.8, end=1.4, text="Gamini", probability=0.33),
                Word(start=1.4, end=2.0, text="vận", probability=0.91),
            ],
        ),
        Segment(
            id=1,
            start=2.0,
            end=4.0,
            text="Hệ thống XYZ9 chưa rõ cần xem lại.",
            words=[
                Word(start=2.0, end=3.0, text="XYZ9", probability=0.42),
                Word(start=3.0, end=4.0, text="lại", probability=0.94),
            ],
        ),
    ]

    asr_calls: list[dict] = []

    class TwoPassFakeASR:
        def transcribe(
            self,
            wav: Path,
            initial_prompt: str | None = None,
            hotwords: str | None = None,
            *,
            pipeline: str | None = None,
        ) -> list[Segment]:
            asr_calls.append(
                {
                    "wav": wav,
                    "initial_prompt": initial_prompt,
                    "hotwords": hotwords,
                    "pipeline": pipeline,
                }
            )
            if len(asr_calls) == 1:
                return list(pass1_segments)
            return list(pass2_segments)

    def _glossary_llm_handler(system: str, prompt: str, idx: int) -> str:
        if "domain_slug" in system:
            return json.dumps(
                {
                    "domain_slug": "logistics",
                    "domain_label": "Logistics và Chuỗi cung ứng",
                    "topic_summary": "Quản lý kho bãi và vận hành giao nhận",
                    "subtopics": ["WMS", "TMS", "3PL"],
                },
                ensure_ascii=False,
            )
        if "raw_form" in system:
            return json.dumps(
                [
                    {
                        "raw_form": "Gamini",
                        "canonical_term": "Gemini",
                        "keep_english": True,
                        "confidence": "high",
                    },
                    {
                        "raw_form": "XYZ9",
                        "canonical_term": "XYZ9",
                        "keep_english": True,
                        "confidence": "low",
                    },
                ],
                ensure_ascii=False,
            )
        if "kiến thức chuyên ngành" in system.lower() or "liệt kê" in system.lower() or "domain_label" in prompt:
            return json.dumps(
                [
                    {"term": "TMS", "keep_english": True, "vi_equivalent": "quản lý vận tải"},
                    {"term": "3PL", "keep_english": True, "vi_equivalent": "logistics bên thứ ba"},
                ],
                ensure_ascii=False,
            )
        return "[]"

    def _flow1_handler(system: str, prompt: str, idx: int) -> str:
        # Chỉ trả id=0 để id=1 rơi về fallback và bị đánh dấu llm_fallback
        return json.dumps(
            [{"id": 0, "text": "Hôm nay nói về WMS và Gemini trong kho vận."}],
            ensure_ascii=False,
        )

    events: list[tuple[str, float]] = []
    metadata = LectureMetadata(
        title="Quản trị kho vận",
        description="Giới thiệu WMS và đối tác 3PL",
        speaker="Trần An",
        company="VNPost",
    )
    user_terms = [Term(term="WMS", variants=["đúp liu em ét"], keep_english=True, source="user")]

    result = run_two_pass_pipeline(
        input_path=src,
        out_dir=tmp_path / "out",
        cfg=cfg,
        metadata=metadata,
        user_terms=user_terms,
        asr_backend=TwoPassFakeASR(),
        llm_flow1=_SequenceLLM(_flow1_handler),
        llm_flow2=None,
        llm_summary=None,
        llm_glossary=_SequenceLLM(_glossary_llm_handler),
        on_progress=lambda stage, pct: events.append((stage, pct)),
        glossaries_dir=tmp_path / "glossaries",
        domain_cache_dir=tmp_path / "domain_cache",
        cache_dir=tmp_path / "asr_cache",
    )

    assert len(prepare_calls) == 1
    assert cfg.asr.word_timestamps is False  # không bị mutate
    assert len(asr_calls) == 2
    assert asr_calls[0]["wav"] == asr_calls[1]["wav"]
    assert asr_calls[0]["pipeline"] == "batched"
    assert asr_calls[0]["initial_prompt"] is None
    assert asr_calls[0]["hotwords"] is None
    assert asr_calls[1]["pipeline"] == "standard"
    assert asr_calls[1]["initial_prompt"] is not None
    assert "Logistics" in asr_calls[1]["initial_prompt"]
    assert asr_calls[1]["hotwords"] is not None
    assert "WMS" in asr_calls[1]["hotwords"]

    assert result.raw == pass2_segments
    assert result.detected_topic is not None
    assert result.detected_topic.domain_slug == "logistics"
    assert result.processed[0].text == "Hôm nay nói về WMS và Gemini trong kho vận."
    assert any(r.replaced == "WMS" for r in result.replacements)

    reasons = {item.reason for item in result.suspicious}
    assert "llm_fallback" in reasons
    assert result.files["suspicious"].exists()
    suspicious_json = json.loads(result.files["suspicious"].read_text(encoding="utf-8"))
    assert len(suspicious_json) == len(result.suspicious)

    meta_text = result.files["metadata"].read_text(encoding="utf-8")
    meta = json.loads(meta_text)
    assert meta["files"]["suspicious"] == "suspicious.json"
    assert meta["detected_topic"] == {
        "domain_slug": "logistics",
        "subtopic_count": 3,
    }
    assert "warnings" not in meta
    assert meta["warnings_count"] == len(result.warnings)
    assert meta["warnings_count"] >= 1
    assert "Hôm nay nói về" not in meta_text  # NFR-08
    assert "Quản trị kho vận" not in meta_text
    assert "Giới thiệu WMS và đối tác 3PL" not in meta_text
    assert "Trần An" not in meta_text
    assert "VNPost" not in meta_text
    for warning in result.warnings:
        assert warning not in meta_text

    stages = [s for s, _ in events]
    assert stages == [
        "tiền xử lý",
        "ASR lượt 1 (thô)",
        "nhận diện chủ đề & glossary",
        "ASR lượt 2",
        "sửa lỗi & đánh dấu nghi ngờ",
        "xuất tệp",
        "hoàn tất",
    ]
    pcts = [p for _, p in events]
    assert pcts == sorted(pcts)
    assert pcts[-1] == 1.0


def test_run_two_pass_pipeline_single_pass_when_use_two_pass_false(tmp_path: Path) -> None:
    """Khi glossary.use_two_pass=False, bỏ qua Pass 1/topic detection/Nguồn 3 và chỉ chạy ASR 1 lần."""
    src = _create_sample_wav(tmp_path / "one_pass.wav", duration_s=2.0)
    cfg = load_config(BACKEND_DIR / "config.yaml")
    cfg.glossary.use_two_pass = False

    glossaries_dir = tmp_path / "glossaries"
    glossaries_dir.mkdir()
    (glossaries_dir / "logistics.json").write_text(
        json.dumps(
            {
                "domain": "logistics",
                "terms": [
                    {"term": "Incoterms", "variants": ["in cô tơm"], "keep_english": True, "source": "builtin"},
                    {"term": "Thomas Malthus", "variants": [], "keep_english": True, "source": "wiki"},
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    fake_asr = FakeASR(
        [
            Segment(
                id=0,
                start=0.0,
                end=1.8,
                text="Hôm nay học in cô tơm trong giao nhận.",
                words=[Word(start=0.0, end=0.5, text="Hôm", probability=0.9)],
            )
        ]
    )
    result = run_two_pass_pipeline(
        input_path=src,
        out_dir=tmp_path / "out_1pass",
        cfg=cfg,
        metadata=LectureMetadata(topic="logistics", title="Vận tải biển"),
        asr_backend=fake_asr,
        glossaries_dir=glossaries_dir,
        domain_cache_dir=tmp_path / "domain_cache",
        cache_dir=tmp_path / "asr_cache",
    )

    assert len(fake_asr.calls) == 1
    initial_prompt, hotwords, pipeline = fake_asr.calls[0]
    assert pipeline == "standard"
    assert hotwords is not None and "Incoterms" in hotwords
    assert "Thomas Malthus" not in (hotwords or "")
    assert "Thomas Malthus" not in (initial_prompt or "")
    assert result.processed[0].text == "Hôm nay học Incoterms trong giao nhận."


def test_run_two_pass_pipeline_offline_warning_and_cancel_check(tmp_path: Path) -> None:
    """Thiếu LLM vẫn hoàn tất kèm cảnh báo; cancel_check=True hủy sạch trước ASR."""
    src = _create_sample_wav(tmp_path / "offline_cancel.wav", duration_s=2.0)
    cfg = load_config(BACKEND_DIR / "config.yaml")

    fake_asr = FakeASR([Segment(id=0, start=0.0, end=1.5, text="Bài giảng thử nghiệm.")])
    result = run_two_pass_pipeline(
        input_path=src,
        out_dir=tmp_path / "out_offline",
        cfg=cfg,
        asr_backend=fake_asr,
        llm_flow1=None,
        llm_glossary=None,
        glossaries_dir=tmp_path / "glossaries",
        domain_cache_dir=tmp_path / "domain_cache",
        cache_dir=tmp_path / "asr_cache_offline",
    )
    assert result.warnings
    assert result.summary is not None
    assert result.summary.overall == ""
    assert [p.text for p in result.paragraphs] == ["Bài giảng thử nghiệm."]

    asr_cancel = FakeASR([Segment(id=0, start=0.0, end=1.5, text="Không nên chạy.")])
    with pytest.raises(PipelineCancelled):
        run_two_pass_pipeline(
            input_path=src,
            out_dir=tmp_path / "out_cancel",
            cfg=cfg,
            asr_backend=asr_cancel,
            cancel_check=lambda: True,
            glossaries_dir=tmp_path / "glossaries",
            domain_cache_dir=tmp_path / "domain_cache",
            cache_dir=tmp_path / "asr_cache_cancel",
        )
    assert asr_cancel.calls == []


def test_runner_cli_accepts_metadata_and_slide_flags(tmp_path: Path, monkeypatch, capsys) -> None:
    """CLI hỗ trợ --description, --speaker, --company, --slide và fallback offline khi thiếu LLM_API_KEY."""
    import asr
    import runner

    src = _create_sample_wav(tmp_path / "cli_talk.wav", duration_s=2.0)
    slide = tmp_path / "slides.txt"
    slide.write_text("Hệ thống WMS và chuẩn Incoterms 2020.", encoding="utf-8")
    out_dir = tmp_path / "cli_out"
    asr_cache_dir = tmp_path / "cli_asr_cache"

    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setattr(asr, "DEFAULT_RESULTS_CACHE_DIR", asr_cache_dir)
    fake_asr = FakeASR([Segment(id=0, start=0.0, end=1.8, text="Giới thiệu WMS.")])
    monkeypatch.setattr(runner, "get_backend", lambda _cfg: fake_asr)

    exit_code = main(
        [
            str(src),
            "--out",
            str(out_dir),
            "--domain",
            "logistics",
            "--title",
            "Kho vận",
            "--description",
            "Vận hành kho hiện đại",
            "--speaker",
            "Nguyễn Lan",
            "--company",
            "ACME",
            "--slide",
            str(slide),
        ]
    )
    captured = capsys.readouterr()

    assert exit_code == 0
    assert (out_dir / "cli_talk.srt").exists()
    assert (out_dir / "suspicious.json").exists()
    assert asr_cache_dir.exists()
    assert "Cảnh báo:" in captured.err

    # NFR-08: metadata.json must not leak raw metadata, warnings, or transcript
    meta_text = (out_dir / "metadata.json").read_text(encoding="utf-8")
    meta = json.loads(meta_text)
    assert "warnings" not in meta
    assert meta["warnings_count"] >= 1
    assert meta["detected_topic"] == {"domain_slug": "logistics", "subtopic_count": 0}
    for secret in ("Kho vận", "Vận hành kho hiện đại", "Nguyễn Lan", "ACME", "Giới thiệu WMS."):
        assert secret not in meta_text


def test_run_two_pass_pipeline_export_stem_override(tmp_path: Path) -> None:
    """export_stem điều khiển tên tệp đầu ra và tiêu đề .docx dự phòng khi thiếu metadata.title."""
    src = _create_sample_wav(tmp_path / "audio.wav", duration_s=2.0)
    cfg = load_config(BACKEND_DIR / "config.yaml")
    cfg.glossary.use_two_pass = False

    fake_asr = FakeASR([Segment(id=0, start=0.0, end=1.5, text="Bài giảng logistics.")])
    result = run_two_pass_pipeline(
        input_path=src,
        out_dir=tmp_path / "out_stem",
        cfg=cfg,
        asr_backend=fake_asr,
        export_stem="Bai giang Logistics 01",
        glossaries_dir=tmp_path / "glossaries",
        domain_cache_dir=tmp_path / "domain_cache",
        cache_dir=tmp_path / "asr_cache_stem",
    )
    assert result.files["srt"].name == "Bai giang Logistics 01.srt"
    assert result.files["docx"].name == "Bai giang Logistics 01.docx"
    doc = Document(str(result.files["docx"]))
    assert doc.paragraphs[0].text == "Bai giang Logistics 01"


def test_run_two_pass_pipeline_smooth_and_summary(tmp_path: Path) -> None:
    """Chạy đầy đủ Luồng 1 + Luồng 2 (smooth) + Tóm tắt khi use_summary=True."""
    src = _create_sample_wav(tmp_path / "summary_talk.wav", duration_s=3.0)
    cfg = load_config(BACKEND_DIR / "config.yaml")
    cfg.glossary.use_two_pass = False

    fake_asr = FakeASR(
        [Segment(id=0, start=0.0, end=2.5, text="Hôm nay học về API và caching.")]
    )
    flow1_llm = _SequenceLLM(
        lambda _s, _p, _i: json.dumps(
            [{"id": 0, "text": "Hôm nay học về API và caching."}], ensure_ascii=False
        )
    )
    flow2_llm = _SequenceLLM(
        lambda _s, _p, _i: json.dumps(
            [{"start": 0.0, "end": 2.5, "text": "Hôm nay chúng ta học về API và caching."}],
            ensure_ascii=False,
        )
    )
    summary_llm = _SequenceLLM(
        lambda _s, _p, _i: json.dumps(
            {
                "overall": "Bài giảng giới thiệu API và caching.",
                "sections": [{"start": 0.0, "title": "Mở đầu", "note": "Tổng quan", "detail": "Giới thiệu API."}],
                "keywords": ["API", "caching"],
                "questions": ["API là gì?", "Caching giúp ích gì?"],
            },
            ensure_ascii=False,
        )
    )

    result = run_two_pass_pipeline(
        input_path=src,
        out_dir=tmp_path / "out_sum",
        cfg=cfg,
        metadata=LectureMetadata(topic="cntt", title="Kỹ thuật API"),
        asr_backend=fake_asr,
        llm_flow1=flow1_llm,
        llm_flow2=flow2_llm,
        llm_summary=summary_llm,
        read_mode="smooth",
        use_summary=True,
        glossaries_dir=tmp_path / "glossaries",
        domain_cache_dir=tmp_path / "domain_cache",
        cache_dir=tmp_path / "asr_cache_sum",
    )

    assert len(flow1_llm.calls) == 1
    assert len(flow2_llm.calls) == 1
    assert len(summary_llm.calls) == 1
    assert result.paragraphs[0].text == "Hôm nay chúng ta học về API và caching."
    assert result.summary is not None
    assert "API" in result.summary.overall
    assert result.summary.keywords == ["API", "caching"]


def test_run_two_pass_pipeline_ablation_modes_a_b_c_and_nfr08_metadata(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm chứng Mode A/B/C, fallback khi tắt chunk analysis, RTF cut_dedup và metadata chuẩn NFR-08."""
    import chunk_glossary
    import numpy as np
    from schemas import SlideEntry

    monkeypatch.setattr(chunk_glossary, "DEFAULT_CHUNK_CACHE_DIR", tmp_path / "chunk_cache")

    src = _create_sample_wav(tmp_path / "ablation_6s.wav", duration_s=6.0)
    pad = " ".join(["nội dung kho bãi"] * 25)
    pass1_segments = [
        Segment(
            id=0,
            start=0.0,
            end=2.5,
            text=f"Chương một nói về wờ mờ ét và {pad}.",
            words=[Word(start=0.2, end=0.8, text="wờ", probability=0.32)],
        ),
        Segment(
            id=1,
            start=3.5,
            end=6.0,
            text=f"Chương hai nói về đối tác XYZ9 và {pad}.",
            words=[Word(start=3.8, end=4.4, text="XYZ9", probability=0.35)],
        ),
    ]

    class ModeAwareASR:
        def __init__(self) -> None:
            self.calls: list[dict[str, object]] = []

        def transcribe(
            self,
            wav,
            initial_prompt: str | None = None,
            hotwords: str | None = None,
            *,
            pipeline: str | None = None,
            word_timestamps: bool | None = None,
        ) -> list[Segment]:
            idx = len(self.calls)
            self.calls.append(
                {
                    "wav": wav,
                    "is_ndarray": isinstance(wav, np.ndarray),
                    "initial_prompt": initial_prompt,
                    "hotwords": hotwords,
                    "pipeline": pipeline,
                }
            )
            if idx == 0:
                return list(pass1_segments)
            return [
                Segment(
                    id=0,
                    start=0.3,
                    end=1.8,
                    text=f"Bản Pass 2 đoạn {idx} dùng WMS và EDI.",
                    words=[
                        Word(start=0.3, end=0.9, text="WMS", probability=0.92),
                        Word(start=1.0, end=1.8, text="EDI", probability=0.91),
                    ],
                )
            ]

    def _ablation_llm_handler(system: str, prompt: str, idx: int) -> str:
        if "domain_slug" in system:
            return json.dumps(
                {
                    "domain_slug": "logistics",
                    "domain_label": "Logistics",
                    "topic_summary": "Kho bãi và giao nhận",
                    "subtopics": ["Quản lý kho", "Vận tải 3PL"],
                },
                ensure_ascii=False,
            )
        if "chunk_id" in system:
            return json.dumps(
                {
                    "chunks": [
                        {
                            "chunk_id": 0,
                            "chunk_topic": "Quản lý kho",
                            "continues_previous": False,
                            "subtopics": ["WMS kho"],
                            "slide_refs": [1],
                            "resolved_terms": [],
                            "related_terms": ["putaway"],
                        },
                        {
                            "chunk_id": 1,
                            "chunk_topic": "Đối tác vận tải",
                            "continues_previous": False,
                            "subtopics": ["EDI giao nhận"],
                            "slide_refs": [2],
                            "resolved_terms": [],
                            "related_terms": ["cross-docking"],
                        },
                    ]
                },
                ensure_ascii=False,
            )
        if "raw_form" in system:
            return json.dumps(
                [
                    {
                        "raw_form": "XYZ9",
                        "canonical_term": "EDI",
                        "keep_english": True,
                        "confidence": "high",
                    }
                ],
                ensure_ascii=False,
            )
        if "liệt kê thuật ngữ chuyên ngành" in system.lower():
            return json.dumps(
                [{"term": "DomainOnlyTerm", "keep_english": True, "vi_equivalent": "thuật ngữ miền"}],
                ensure_ascii=False,
            )
        return "[]"

    metadata = LectureMetadata(
        title="BiMatTieuDe",
        description="BiMatMoTa",
        speaker="BiMatDienGia",
        company="BiMatCongTy",
        slides=[
            SlideEntry(index=1, title_words=["Kho", "bãi"], ranked_terms=["WMS", "FCL"]),
            SlideEntry(index=2, title_words=["Vận", "tải"], ranked_terms=["EDI", "3PL"]),
        ],
        slide_source_kind="pptx",
    )
    user_terms = [Term(term="WMS", variants=["wờ mờ ét"], keep_english=True, source="user")]

    def _run_mode(
        tag: str,
        *,
        enable_chunk: bool,
        enable_chapter: bool,
        use_two_pass: bool = True,
        use_asr: bool = True,
    ) -> tuple[RunResult, ModeAwareASR]:
        cfg = load_config(BACKEND_DIR / "config.yaml")
        cfg.mode = "experiment"
        cfg.asr.bias = "both"
        cfg.glossary.use_two_pass = use_two_pass
        cfg.glossary.use_asr = use_asr
        cfg.glossary.enable_chunk_analysis = enable_chunk
        cfg.glossary.chunk_chars_target = 400
        cfg.asr.enable_chapter_bias = enable_chapter
        cfg.asr.chapter_trigger_min_duration_sec = 1.0
        cfg.asr.chapter_target_sec = 2.0

        backend = ModeAwareASR()
        res = run_two_pass_pipeline(
            input_path=src,
            out_dir=tmp_path / f"out_{tag}",
            cfg=cfg,
            metadata=metadata,
            user_terms=user_terms,
            asr_backend=backend,
            llm_flow1=None,
            llm_glossary=_SequenceLLM(_ablation_llm_handler),
            glossaries_dir=tmp_path / f"glossaries_{tag}",
            domain_cache_dir=tmp_path / f"domain_cache_{tag}",
            cache_dir=tmp_path / f"asr_cache_{tag}",
        )
        return res, backend

    # Mode A: (False, False) -> legacy global Pass 2, hotwords cho phép llm_domain
    res_a, asr_a = _run_mode("a", enable_chunk=False, enable_chapter=False)
    assert res_a.chunk_stats == {"enabled": False}
    assert res_a.chapter_stats["enabled"] is False
    assert res_a.chapter_stats["triggered"] is False
    assert res_a.chapter_stats["skip_reason"] == "chapter_bias_disabled"
    assert "asr_pass2_cut_dedup" not in res_a.rtf
    assert len(asr_a.calls) == 2
    assert asr_a.calls[1]["is_ndarray"] is False
    assert "DomainOnlyTerm" in str(asr_a.calls[1]["hotwords"])

    # Mode B: (True, False) -> Stage 1 bật, global Pass 2, hotwords chỉ nhận evidenced
    res_b, asr_b = _run_mode("b", enable_chunk=True, enable_chapter=False)
    assert res_b.chunk_stats["enabled"] is True
    assert res_b.chunk_stats["chunks_total"] >= 2
    assert res_b.chapter_stats["enabled"] is False
    assert res_b.chapter_stats["triggered"] is False
    assert res_b.chapter_stats["skip_reason"] == "chapter_bias_disabled"
    assert "asr_pass2_cut_dedup" not in res_b.rtf
    assert len(asr_b.calls) == 2
    assert asr_b.calls[1]["is_ndarray"] is False
    assert "DomainOnlyTerm" not in str(asr_b.calls[1]["hotwords"] or "")
    assert "putaway" not in str(asr_b.calls[1]["hotwords"] or "")

    # Mode C: (True, True) -> Stage 2 chapter Pass 2 nhận lát numpy + chẩn đoán RTF & NFR-08
    res_c, asr_c = _run_mode("c", enable_chunk=True, enable_chapter=True)
    assert res_c.chunk_stats["enabled"] is True
    assert res_c.chunk_stats["chunks_total"] >= 2
    assert res_c.chapter_stats["enabled"] is True
    assert res_c.chapter_stats["triggered"] is True
    assert res_c.chapter_stats["skip_reason"] is None
    assert res_c.chapter_stats["chapters_count"] == 2
    assert res_c.chapter_stats["silence_cuts"] == 1
    assert res_c.chapter_stats["rtf_cut_dedup"] >= 0.0
    assert "asr_pass2_cut_dedup" in res_c.rtf
    assert res_c.rtf["asr_pass2_cut_dedup"] >= 0.0
    assert res_c.rtf["asr_pass2"] >= 0.0
    assert len(asr_c.calls) == 3  # 1 Pass 1 + 2 chapter Pass 2
    assert asr_c.calls[0]["is_ndarray"] is False
    assert asr_c.calls[1]["is_ndarray"] is True
    assert asr_c.calls[2]["is_ndarray"] is True

    meta_text = res_c.files["metadata"].read_text(encoding="utf-8")
    meta = json.loads(meta_text)
    assert meta["chunk_stats"] == res_c.chunk_stats
    assert meta["chapter_stats"] == res_c.chapter_stats
    assert "asr_pass2_cut_dedup" in meta["rtf"]
    assert "warnings" not in meta
    for secret in (
        "BiMatTieuDe",
        "BiMatMoTa",
        "BiMatDienGia",
        "BiMatCongTy",
        "Chương một nói về",
        "Bản Pass 2 đoạn",
        "DomainOnlyTerm",
        "putaway",
        "cross-docking",
        "WMS",
        "EDI",
    ):
        assert secret not in meta_text

    # Trường hợp (False, True): ghi cảnh báo tiếng Việt và fallback về Pass 2 toàn cục
    res_fb, asr_fb = _run_mode("fb", enable_chunk=False, enable_chapter=True)
    assert res_fb.chapter_stats["enabled"] is True
    assert res_fb.chapter_stats["triggered"] is False
    assert res_fb.chapter_stats["skip_reason"] == "chunk_analysis_disabled"
    assert "asr_pass2_cut_dedup" not in res_fb.rtf
    assert len(asr_fb.calls) == 2
    assert asr_fb.calls[1]["is_ndarray"] is False
    assert "DomainOnlyTerm" not in str(asr_fb.calls[1]["hotwords"] or "")
    assert any("chunk" in w.lower() or "chương" in w.lower() for w in res_fb.warnings)

    # Single-pass hoặc use_asr=False không phát cảnh báo fallback Pass 2 gây hiểu nhầm
    res_1pass, _ = _run_mode("fb_1pass", enable_chunk=False, enable_chapter=True, use_two_pass=False)
    assert not any("phân tích chunk" in w.lower() for w in res_1pass.warnings)
    res_no_asr, _ = _run_mode("fb_no_asr", enable_chunk=False, enable_chapter=True, use_asr=False)
    assert not any("phân tích chunk" in w.lower() for w in res_no_asr.warnings)
