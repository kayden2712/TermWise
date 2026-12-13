"""Kiểm thử Task 3: ASR, chia chunk chồng lấn, ghép đoạn không lặp và cache thô (FR-16–21, AT-07)."""

from __future__ import annotations

import sys
import unicodedata
import wave
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from asr import ASRBackend, FasterWhisperBackend, PhoWhisperBackend, get_backend, merge_chunks, run_asr
from config import load_config
from errors import UserError
from schemas import Segment, Word, validate_segments


def _write_silent_wav(path: Path, duration_s: float = 2.0, sample_rate: int = 16000) -> Path:
    """Tạo tệp WAV 16 kHz mono PCM 16-bit toàn im lặng không cần FFmpeg hay GPU."""
    n_frames = int(round(duration_s * sample_rate))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)
    return path


class FakeASR:
    """Backend ASR giả cho test không cần GPU, mạng hay mô hình thật."""

    def __init__(self, responses: list[list[Segment]]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[Path, str | None]] = []

    def transcribe(self, wav: Path, initial_prompt: str | None) -> list[Segment]:
        idx = len(self.calls)
        self.calls.append((wav, initial_prompt))
        if idx < len(self._responses):
            return self._responses[idx]
        return self._responses[-1] if self._responses else []


def test_merge_no_duplicate() -> None:
    """Câu nằm ở vùng chồng lấn của 2 chunk chỉ xuất hiện một lần và id liên tục."""
    chunk1 = [
        Segment(id=0, start=0.0, end=4.0, text="Giới thiệu môn học máy."),
        Segment(id=1, start=7.5, end=10.0, text="Hôm nay ta học Python và API."),
    ]
    # Chunk 2 bắt đầu tại offset 7.0s -> đoạn 0.5..3.0s trong chunk 2 tương ứng 7.5..10.0s gốc
    chunk2 = [
        Segment(id=0, start=0.5, end=3.0, text="Hôm nay ta học Python và API."),
        Segment(id=1, start=3.5, end=7.0, text="Tiếp theo là phần tránh overfitting."),
    ]

    merged = merge_chunks([(0.0, chunk1), (7.0, chunk2)])

    validate_segments(merged)
    assert [s.id for s in merged] == [0, 1, 2]
    assert [s.text for s in merged] == [
        "Giới thiệu môn học máy.",
        "Hôm nay ta học Python và API.",
        "Tiếp theo là phần tránh overfitting.",
    ]


def test_merge_offset() -> None:
    """Mốc thời gian của chunk 2 (kèm word timestamps) được cộng đúng offset."""
    chunk1 = [
        Segment(
            id=0,
            start=0.0,
            end=5.0,
            text="Phần một",
            words=[Word(start=0.0, end=2.0, text="Phần"), Word(start=2.1, end=5.0, text="một")],
        )
    ]
    chunk2 = [
        Segment(
            id=0,
            start=1.2,
            end=4.8,
            text=unicodedata.normalize("NFD", "Phần hai về SQL"),
            words=[
                Word(start=1.2, end=2.0, text="Phần"),
                Word(start=2.1, end=3.0, text="hai"),
                Word(start=3.5, end=4.8, text="SQL"),
            ],
        )
    ]

    merged = merge_chunks([(0.0, chunk1), (600.0, chunk2)])

    validate_segments(merged)
    assert len(merged) == 2
    assert [s.id for s in merged] == [0, 1]
    assert merged[1].start == pytest.approx(601.2)
    assert merged[1].end == pytest.approx(604.8)
    assert merged[1].text == unicodedata.normalize("NFC", "Phần hai về SQL")
    assert merged[1].words is not None
    assert merged[1].words[0].start == pytest.approx(601.2)
    assert merged[1].words[-1].end == pytest.approx(604.8)


def test_cache_hit(tmp_path: Path) -> None:
    """Chế độ experiment: lần hai không gọi backend; đổi prompt hoặc mô hình thì gọi lại."""
    wav = _write_silent_wav(tmp_path / "lecture.wav", duration_s=2.0)
    cfg = load_config()
    cfg.mode = "experiment"
    cache_dir = tmp_path / "results"

    fake = FakeASR(
        [
            [Segment(id=0, start=0.0, end=1.5, text="Lần một với Python")],
            [Segment(id=0, start=0.0, end=1.5, text="Lần hai đổi prompt API")],
            [Segment(id=0, start=0.0, end=1.5, text="Lần ba đổi mô hình")],
        ]
    )

    first = run_asr(wav, cfg, initial_prompt="Python", backend=fake, cache_dir=cache_dir)
    second = run_asr(wav, cfg, initial_prompt="Python", backend=fake, cache_dir=cache_dir)

    assert len(fake.calls) == 1
    assert first == second
    assert list(cache_dir.glob("*.json"))

    # Đổi prompt -> cache miss, gọi lại backend
    third = run_asr(wav, cfg, initial_prompt="Python, API", backend=fake, cache_dir=cache_dir)
    assert len(fake.calls) == 2
    assert third[0].text == "Lần hai đổi prompt API"

    # Đổi mô hình -> cache miss, gọi lại backend
    cfg.asr.model = "medium"
    fourth = run_asr(wav, cfg, initial_prompt="Python, API", backend=fake, cache_dir=cache_dir)
    assert len(fake.calls) == 3
    assert fourth[0].text == "Lần ba đổi mô hình"


def test_web_mode_disables_disk_cache(tmp_path: Path) -> None:
    """Quyết định #4 (rule.md): chế độ web tắt cache ASR thô trên đĩa."""
    wav = _write_silent_wav(tmp_path / "web_lecture.wav", duration_s=2.0)
    cfg = load_config()
    cfg.mode = "web"
    cache_dir = tmp_path / "results"

    fake = FakeASR(
        [
            [Segment(id=0, start=0.0, end=1.5, text="Bản web 1")],
            [Segment(id=0, start=0.0, end=1.5, text="Bản web 2")],
        ]
    )

    out1 = run_asr(wav, cfg, initial_prompt="Python", backend=fake, cache_dir=cache_dir)
    out2 = run_asr(wav, cfg, initial_prompt="Python", backend=fake, cache_dir=cache_dir)

    assert len(fake.calls) == 2
    assert out1[0].text == "Bản web 1"
    assert out2[0].text == "Bản web 2"
    assert not cache_dir.exists() or list(cache_dir.glob("*.json")) == []


def test_silent_audio(tmp_path: Path) -> None:
    """Âm thanh toàn im lặng trả về [], không lỗi."""
    wav = _write_silent_wav(tmp_path / "silent.wav", duration_s=3.0)
    cfg = load_config()
    cfg.mode = "experiment"

    fake_empty = FakeASR([[]])
    result = run_asr(wav, cfg, backend=fake_empty, cache_dir=tmp_path / "results")
    assert result == []

    # Cũng không lỗi nếu backend trả đoạn chỉ chứa khoảng trắng
    fake_blank = FakeASR([[Segment(id=0, start=0.0, end=1.0, text="   ")]])
    result_blank = run_asr(wav, cfg, initial_prompt="x", backend=fake_blank, cache_dir=tmp_path / "results")
    assert result_blank == []


def test_chunking_long_audio_and_word_timestamps_flag(tmp_path: Path) -> None:
    """Tệp vượt chunk_duration_s được tách thành các chunk chồng lấn, ghép không lặp và tôn trọng word_timestamps."""
    wav = _write_silent_wav(tmp_path / "long_10s.wav", duration_s=10.0)
    cfg = load_config()
    cfg.mode = "web"
    cfg.asr.chunk_duration_s = 6
    cfg.asr.chunk_overlap_s = 2
    cfg.asr.word_timestamps = True

    # Chunk 1: [0..6s], Chunk 2: [4..10s] (bước nhảy = 6 - 2 = 4s)
    fake = FakeASR(
        [
            [
                Segment(
                    id=0,
                    start=0.5,
                    end=3.0,
                    text="Đoạn mở đầu.",
                    words=[Word(start=0.5, end=3.0, text="Đoạn mở đầu.")],
                ),
                Segment(
                    id=1,
                    start=4.2,
                    end=5.8,
                    text="Câu ở vùng chồng lấn.",
                    words=[Word(start=4.2, end=5.8, text="Câu ở vùng chồng lấn.")],
                ),
            ],
            [
                Segment(
                    id=0,
                    start=0.2,
                    end=1.8,
                    text="Câu ở vùng chồng lấn.",
                    words=[Word(start=0.2, end=1.8, text="Câu ở vùng chồng lấn.")],
                ),
                Segment(
                    id=1,
                    start=2.5,
                    end=5.5,
                    text="Đoạn kết thúc.",
                    words=[Word(start=2.5, end=5.5, text="Đoạn kết thúc.")],
                ),
            ],
        ]
    )

    segs = run_asr(wav, cfg, backend=fake)
    assert len(fake.calls) == 2
    validate_segments(segs)
    assert [s.id for s in segs] == [0, 1, 2]
    assert [s.text for s in segs] == [
        "Đoạn mở đầu.",
        "Câu ở vùng chồng lấn.",
        "Đoạn kết thúc.",
    ]
    assert segs[2].start == pytest.approx(6.5)
    assert segs[2].end == pytest.approx(9.5)
    assert segs[2].words is not None

    # Tắt word_timestamps -> trường words phải là None
    cfg.asr.word_timestamps = False
    fake_no_words = FakeASR(
        [
            [Segment(id=0, start=0.5, end=3.0, text="Đoạn 1", words=[Word(start=0.5, end=3.0, text="Đoạn 1")])],
            [Segment(id=0, start=2.5, end=5.0, text="Đoạn 2", words=[Word(start=2.5, end=5.0, text="Đoạn 2")])],
        ]
    )
    segs_no_words = run_asr(wav, cfg, backend=fake_no_words)
    assert all(s.words is None for s in segs_no_words)


def test_get_backend_switches_by_config() -> None:
    """FR-19: đổi faster-whisper và PhoWhisper chỉ bằng config; backend lạ báo UserError."""
    cfg = load_config()
    cfg.asr.backend = "faster-whisper"
    b1 = get_backend(cfg)
    assert isinstance(b1, FasterWhisperBackend)

    cfg.asr.backend = "PhoWhisper"
    b2 = get_backend(cfg)
    assert isinstance(b2, PhoWhisperBackend)

    cfg.asr.backend = "unknown-asr"
    with pytest.raises(UserError) as exc_info:
        get_backend(cfg)
    assert exc_info.value.message_vi
    assert exc_info.value.hint_vi


def test_faster_whisper_falls_back_to_cpu_when_cuda_runtime_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Khi có driver GPU nhưng thiếu cuBLAS/cuDNN, tự chọn CPU int8 thay vì để CTranslate2 crash."""
    import types
    import asr as asr_mod

    recorded: list[tuple[str, str, str]] = []

    class FakeWhisperModel:
        def __init__(self, model_name: str, *, device: str, compute_type: str) -> None:
            recorded.append((model_name, device, compute_type))

    fake_fw = types.ModuleType("faster_whisper")
    fake_fw.WhisperModel = FakeWhisperModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_fw)
    monkeypatch.setattr(asr_mod, "_is_cuda_runtime_available", lambda: False)

    backend = FasterWhisperBackend(model_name="small")
    backend._load_model()

    assert recorded == [("small", "cpu", "int8")]


def test_faster_whisper_uses_cuda_then_falls_back_to_cpu_on_load_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Khi CUDA runtime khả dụng thì ưu tiên CUDA; nếu khởi tạo CUDA vẫn lỗi thì fallback về CPU."""
    import types
    import asr as asr_mod

    recorded: list[tuple[str, str, str]] = []

    class FlakyCudaWhisperModel:
        def __init__(self, model_name: str, *, device: str, compute_type: str) -> None:
            recorded.append((model_name, device, compute_type))
            if device == "cuda":
                raise RuntimeError("CUDA init failed")

    fake_fw = types.ModuleType("faster_whisper")
    fake_fw.WhisperModel = FlakyCudaWhisperModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_fw)
    monkeypatch.setattr(asr_mod, "_is_cuda_runtime_available", lambda: True)

    backend = FasterWhisperBackend(model_name="small")
    backend._load_model()

    assert recorded == [("small", "cuda", "int8_float16"), ("small", "cpu", "int8")]


class FakeHotwordsASR:
    """Backend ASR giả hỗ trợ hotwords và pipeline cho test Task 3."""

    def __init__(self, responses: list[list[Segment]]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[Path, str | None, str | None, str | None]] = []

    def transcribe(
        self,
        wav: Path,
        initial_prompt: str | None = None,
        hotwords: str | None = None,
        *,
        pipeline: str | None = None,
    ) -> list[Segment]:
        idx = len(self.calls)
        self.calls.append((wav, initial_prompt, hotwords, pipeline))
        if idx < len(self._responses):
            return self._responses[idx]
        return self._responses[-1] if self._responses else []


def test_hotwords_passed_and_word_probability_kept_both_pipelines(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dùng chung 1 WhisperModel cho cả standard và batched; truyền hotwords, giữ Word.probability, không truyền prefix."""
    import types
    import asr as asr_mod

    wav = _write_silent_wav(tmp_path / "sample.wav", duration_s=1.0)
    init_count = 0
    standard_calls: list[dict[str, object]] = []
    batched_calls: list[dict[str, object]] = []

    def _make_fake_segments() -> list[object]:
        w1 = types.SimpleNamespace(start=0.0, end=0.4, word="Python", probability=0.92)
        w2 = types.SimpleNamespace(start=0.5, end=0.9, word="API", probability=0.35)
        seg = types.SimpleNamespace(start=0.0, end=0.9, text="Python API", words=[w1, w2])
        return [seg]

    class FakeWhisperModel:
        def __init__(self, model_name: str, *, device: str, compute_type: str) -> None:
            nonlocal init_count
            init_count += 1

        def transcribe(self, audio: str, **kwargs: object) -> tuple[list[object], object]:
            standard_calls.append({"audio": audio, **kwargs})
            return _make_fake_segments(), types.SimpleNamespace()

    class FakeBatchedInferencePipeline:
        def __init__(self, *, model: object) -> None:
            self.model = model

        def transcribe(self, audio: str, **kwargs: object) -> tuple[list[object], object]:
            batched_calls.append({"audio": audio, **kwargs})
            return _make_fake_segments(), types.SimpleNamespace()

    fake_fw = types.ModuleType("faster_whisper")
    fake_fw.WhisperModel = FakeWhisperModel  # type: ignore[attr-defined]
    fake_fw.BatchedInferencePipeline = FakeBatchedInferencePipeline  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_fw)
    monkeypatch.setattr(asr_mod, "_is_cuda_runtime_available", lambda: False)

    backend = FasterWhisperBackend(model_name="small", word_timestamps=True, vad_filter=True, batch_size=8)
    out_std = backend.transcribe(wav, hotwords="Python, API", pipeline="standard")
    out_bat = backend.transcribe(wav, hotwords="Python, API", pipeline="batched")

    assert init_count == 1
    assert len(standard_calls) == 1
    assert len(batched_calls) == 1

    assert standard_calls[0].get("hotwords") == "Python, API"
    assert standard_calls[0].get("word_timestamps") is True
    assert standard_calls[0].get("prefix") is None

    assert batched_calls[0].get("hotwords") == "Python, API"
    assert batched_calls[0].get("word_timestamps") is True
    assert batched_calls[0].get("prefix") is None
    assert batched_calls[0].get("without_timestamps") is False
    assert batched_calls[0].get("vad_filter") is True
    assert batched_calls[0].get("batch_size") == 8

    for out in (out_std, out_bat):
        assert len(out) == 1
        assert out[0].words is not None
        assert out[0].words[0].probability == pytest.approx(0.92)
        assert out[0].words[1].probability == pytest.approx(0.35)


def test_word_probability_clamped_and_preserved_across_merge_and_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Probability ngoài [0, 1] được kẹp, NaN thành None, và bảo toàn qua merge_chunks + disk cache."""
    import types
    import asr as asr_mod

    wav = _write_silent_wav(tmp_path / "clamp.wav", duration_s=1.0)

    class FakeWhisperModel:
        def __init__(self, model_name: str, *, device: str, compute_type: str) -> None:
            pass

        def transcribe(self, audio: str, **kwargs: object) -> tuple[list[object], object]:
            w1 = types.SimpleNamespace(start=0.0, end=0.3, word="High", probability=1.0002)
            w2 = types.SimpleNamespace(start=0.3, end=0.6, word="Low", probability=-0.0005)
            w3 = types.SimpleNamespace(start=0.6, end=0.9, word="NanWord", probability=float("nan"))
            seg = types.SimpleNamespace(start=0.0, end=0.9, text="High Low NanWord", words=[w1, w2, w3])
            return [seg], types.SimpleNamespace()

    fake_fw = types.ModuleType("faster_whisper")
    fake_fw.WhisperModel = FakeWhisperModel  # type: ignore[attr-defined]
    fake_fw.BatchedInferencePipeline = object  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_fw)
    monkeypatch.setattr(asr_mod, "_is_cuda_runtime_available", lambda: False)

    backend = FasterWhisperBackend(model_name="small", word_timestamps=True)
    raw_segs = backend.transcribe(wav)
    assert raw_segs[0].words is not None
    assert raw_segs[0].words[0].probability == 1.0
    assert raw_segs[0].words[1].probability == 0.0
    assert raw_segs[0].words[2].probability is None

    merged = merge_chunks([(0.0, raw_segs)])
    assert merged[0].words is not None
    assert merged[0].words[0].probability == 1.0
    assert merged[0].words[1].probability == 0.0
    assert merged[0].words[2].probability is None

    cfg = load_config()
    cfg.mode = "experiment"
    cache_dir = tmp_path / "cache"
    first = run_asr(wav, cfg, hotwords="High", backend=backend, cache_dir=cache_dir)
    second = run_asr(wav, cfg, hotwords="High", backend=FakeHotwordsASR([]), cache_dir=cache_dir)
    assert first == second
    assert second[0].words is not None
    assert second[0].words[0].probability == 1.0
    assert second[0].words[1].probability == 0.0
    assert second[0].words[2].probability is None


def test_deserialize_legacy_cache_without_probability(tmp_path: Path) -> None:
    """Cache cũ không có khóa 'probability' trong words vẫn giải tuần tự thành probability=None."""
    import json
    from asr import _deserialize_segments

    legacy_file = tmp_path / "legacy_cache.json"
    legacy_payload = {
        "backend": "faster-whisper",
        "model": "small",
        "word_timestamps": True,
        "segments": [
            {
                "id": 0,
                "start": 0.0,
                "end": 1.0,
                "text": "Python",
                "words": [{"start": 0.0, "end": 0.5, "text": "Python"}],
            }
        ],
    }
    legacy_file.write_text(json.dumps(legacy_payload), encoding="utf-8")
    loaded = json.loads(legacy_file.read_text(encoding="utf-8"))
    segs = _deserialize_segments(loaded["segments"])

    assert segs is not None
    assert len(segs) == 1
    assert segs[0].words == [Word(start=0.0, end=0.5, text="Python", probability=None)]


def test_cache_key_hotwords_and_pipeline(tmp_path: Path) -> None:
    """Đổi hotwords, pipeline hoặc batch_size (khi batched) đều gây cache miss; lặp lại giống hệt thì cache hit."""
    wav = _write_silent_wav(tmp_path / "cache_key.wav", duration_s=1.0)
    cfg = load_config()
    cfg.mode = "experiment"
    cfg.asr.batch_size = 8
    cache_dir = tmp_path / "cache"

    fake = FakeHotwordsASR(
        [
            [Segment(id=0, start=0.0, end=1.0, text="Run 1")],
            [Segment(id=0, start=0.0, end=1.0, text="Run 2")],
            [Segment(id=0, start=0.0, end=1.0, text="Run 3")],
            [Segment(id=0, start=0.0, end=1.0, text="Run 4")],
        ]
    )

    # 1) standard + hotwords="Python"
    r1 = run_asr(wav, cfg, hotwords="Python", pipeline="standard", backend=fake, cache_dir=cache_dir)
    # Lặp lại giống hệt -> cache hit
    r1_hit = run_asr(wav, cfg, hotwords="Python", pipeline="standard", backend=fake, cache_dir=cache_dir)
    assert len(fake.calls) == 1
    assert r1 == r1_hit

    # 2) Đổi hotwords -> cache miss
    r2 = run_asr(wav, cfg, hotwords="Python, API", pipeline="standard", backend=fake, cache_dir=cache_dir)
    assert len(fake.calls) == 2
    assert r2[0].text == "Run 2"

    # 3) Đổi pipeline sang batched -> cache miss
    r3 = run_asr(wav, cfg, hotwords="Python, API", pipeline="batched", backend=fake, cache_dir=cache_dir)
    assert len(fake.calls) == 3
    assert r3[0].text == "Run 3"

    # Lặp lại batched giống hệt -> cache hit
    r3_hit = run_asr(wav, cfg, hotwords="Python, API", pipeline="batched", backend=fake, cache_dir=cache_dir)
    assert len(fake.calls) == 3
    assert r3 == r3_hit

    # 4) Đổi batch_size trên batched -> cache miss
    cfg.asr.batch_size = 4
    r4 = run_asr(wav, cfg, hotwords="Python, API", pipeline="batched", backend=fake, cache_dir=cache_dir)
    assert len(fake.calls) == 4
    assert r4[0].text == "Run 4"


def test_hotwords_token_log_no_leak(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """NFR-08: log chỉ ghi số lượng token hotwords (số nguyên), tuyệt đối không ghi nội dung hotwords."""
    import logging
    import types
    import asr as asr_mod

    wav = _write_silent_wav(tmp_path / "log.wav", duration_s=1.0)

    class FakeTokenizer:
        def encode(self, text: str) -> object:
            return types.SimpleNamespace(ids=[1, 2, 3, 4])

    class FakeWhisperModel:
        def __init__(self, model_name: str, *, device: str, compute_type: str) -> None:
            self.hf_tokenizer = FakeTokenizer()

        def transcribe(self, audio: str, **kwargs: object) -> tuple[list[object], object]:
            return [], types.SimpleNamespace()

    fake_fw = types.ModuleType("faster_whisper")
    fake_fw.WhisperModel = FakeWhisperModel  # type: ignore[attr-defined]
    fake_fw.BatchedInferencePipeline = object  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_fw)
    monkeypatch.setattr(asr_mod, "_is_cuda_runtime_available", lambda: False)

    backend = FasterWhisperBackend(model_name="small")
    with caplog.at_level(logging.INFO):
        backend.transcribe(wav, hotwords="SECRET_TERM_XYZ")

    assert "4" in caplog.text
    assert "SECRET_TERM_XYZ" not in caplog.text


def test_shared_backend_respects_per_call_word_timestamps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Backend dùng chung (word_timestamps=False) vẫn trả Word.probability khi cfg.asr.word_timestamps=True và words=None khi False."""
    import types
    import asr as asr_mod

    wav = _write_silent_wav(tmp_path / "wt_override.wav", duration_s=1.0)
    init_count = 0
    recorded_wt: list[tuple[str, object]] = []

    def _fake_segments() -> list[object]:
        w = types.SimpleNamespace(start=0.0, end=0.5, word="Python", probability=0.88)
        return [types.SimpleNamespace(start=0.0, end=0.5, text="Python", words=[w])]

    class FakeWhisperModel:
        def __init__(self, model_name: str, *, device: str, compute_type: str) -> None:
            nonlocal init_count
            init_count += 1

        def transcribe(self, audio: str, **kwargs: object) -> tuple[list[object], object]:
            recorded_wt.append(("standard", kwargs.get("word_timestamps")))
            return _fake_segments(), types.SimpleNamespace()

    class FakeBatchedInferencePipeline:
        def __init__(self, *, model: object) -> None:
            self.model = model

        def transcribe(self, audio: str, **kwargs: object) -> tuple[list[object], object]:
            recorded_wt.append(("batched", kwargs.get("word_timestamps")))
            return _fake_segments(), types.SimpleNamespace()

    fake_fw = types.ModuleType("faster_whisper")
    fake_fw.WhisperModel = FakeWhisperModel  # type: ignore[attr-defined]
    fake_fw.BatchedInferencePipeline = FakeBatchedInferencePipeline  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_fw)
    monkeypatch.setattr(asr_mod, "_is_cuda_runtime_available", lambda: False)

    backend = FasterWhisperBackend(model_name="small", word_timestamps=False)

    cfg_true = load_config()
    cfg_true.mode = "web"
    cfg_true.asr.word_timestamps = True
    out_true = run_asr(wav, cfg_true, pipeline="batched", backend=backend)
    assert len(out_true) == 1
    assert out_true[0].words is not None
    assert out_true[0].words[0].probability == pytest.approx(0.88)

    cfg_false = load_config()
    cfg_false.mode = "web"
    cfg_false.asr.word_timestamps = False
    out_false = run_asr(wav, cfg_false, pipeline="standard", backend=backend)
    assert len(out_false) == 1
    assert out_false[0].words is None

    assert init_count == 1
    assert recorded_wt == [("batched", True), ("standard", False)]


def test_transcribe_retries_with_pyav_compat_on_metadata_errors_typeerror(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Khi PyAV mới từ chối metadata_errors, backend tự giải mã float32 16kHz và thử lại."""
    import types
    import numpy as np
    import asr as asr_mod

    wav = _write_silent_wav(tmp_path / "compat.wav", duration_s=0.5)
    seen_audios: list[object] = []

    def _fake_segments() -> list[object]:
        w = types.SimpleNamespace(start=0.0, end=0.4, word="Python", probability=0.88)
        return [types.SimpleNamespace(start=0.0, end=0.4, text="Python", words=[w])]

    class FakeWhisperModel:
        def __init__(self, model_name: str, *, device: str, compute_type: str) -> None:
            pass

        def transcribe(self, audio: object, **kwargs: object) -> tuple[list[object], object]:
            seen_audios.append(audio)
            if isinstance(audio, str):
                raise TypeError("open() got an unexpected keyword argument 'metadata_errors'")
            return _fake_segments(), types.SimpleNamespace()

    class FakeBatchedInferencePipeline:
        def __init__(self, *, model: object) -> None:
            self.model = model

        def transcribe(self, audio: object, **kwargs: object) -> tuple[list[object], object]:
            return _fake_segments(), types.SimpleNamespace()

    fake_fw = types.ModuleType("faster_whisper")
    fake_fw.WhisperModel = FakeWhisperModel  # type: ignore[attr-defined]
    fake_fw.BatchedInferencePipeline = FakeBatchedInferencePipeline  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_fw)
    monkeypatch.setattr(asr_mod, "_is_cuda_runtime_available", lambda: False)

    backend = FasterWhisperBackend(model_name="small", word_timestamps=True)
    out = backend.transcribe(wav, hotwords="Python", pipeline="standard")

    assert len(seen_audios) == 2
    assert isinstance(seen_audios[0], str)
    assert isinstance(seen_audios[1], np.ndarray)
    assert seen_audios[1].dtype == np.float32
    assert seen_audios[1].ndim == 1
    assert len(out) == 1
    assert out[0].words is not None
    assert out[0].words[0].probability == pytest.approx(0.88)


def test_transcribe_extracts_segment_confidence_and_preserves_across_merge_word_ts_and_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Trích xuất avg_logprob/no_speech_prob, giữ vad_filter=True, bảo toàn qua merge_chunks, word_timestamps=False và cache."""
    import types
    import asr as asr_mod

    wav = _write_silent_wav(tmp_path / "confidence.wav", duration_s=1.0)
    std_kwargs: list[dict[str, object]] = []
    bat_kwargs: list[dict[str, object]] = []

    def _make_raw_segments() -> list[object]:
        w1 = types.SimpleNamespace(start=0.0, end=0.4, word="Python", probability=0.91)
        return [
            types.SimpleNamespace(
                start=0.0,
                end=0.5,
                text="Python",
                words=[w1],
                avg_logprob=-0.42,
                no_speech_prob=0.12,
            ),
            types.SimpleNamespace(
                start=0.5,
                end=0.9,
                text="API",
                words=[],
                avg_logprob=float("nan"),
                no_speech_prob=1.25,
            ),
            types.SimpleNamespace(
                start=0.9,
                end=1.3,
                text="SQL",
                words=[],
                avg_logprob=-0.85,
                no_speech_prob=-0.2,
            ),
        ]

    class FakeWhisperModel:
        def __init__(self, model_name: str, *, device: str, compute_type: str) -> None:
            pass

        def transcribe(self, audio: object, **kwargs: object) -> tuple[list[object], object]:
            std_kwargs.append(dict(kwargs))
            return _make_raw_segments(), types.SimpleNamespace()

    class FakeBatchedInferencePipeline:
        def __init__(self, *, model: object) -> None:
            self.model = model

        def transcribe(self, audio: object, **kwargs: object) -> tuple[list[object], object]:
            bat_kwargs.append(dict(kwargs))
            return _make_raw_segments(), types.SimpleNamespace()

    fake_fw = types.ModuleType("faster_whisper")
    fake_fw.WhisperModel = FakeWhisperModel  # type: ignore[attr-defined]
    fake_fw.BatchedInferencePipeline = FakeBatchedInferencePipeline  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake_fw)
    monkeypatch.setattr(asr_mod, "_is_cuda_runtime_available", lambda: False)

    backend = FasterWhisperBackend(model_name="small", word_timestamps=True)
    out_std = backend.transcribe(wav, pipeline="standard")
    out_bat = backend.transcribe(wav, pipeline="batched")

    assert std_kwargs[0].get("vad_filter") is True
    assert bat_kwargs[0].get("vad_filter") is True

    for out in (out_std, out_bat):
        assert len(out) == 3
        assert out[0].avg_logprob == pytest.approx(-0.42)
        assert out[0].no_speech_prob == pytest.approx(0.12)
        assert out[1].avg_logprob is None
        assert out[1].no_speech_prob == 1.0
        assert out[2].avg_logprob == pytest.approx(-0.85)
        assert out[2].no_speech_prob == 0.0

    merged = merge_chunks([(10.0, out_std)])
    assert merged[0].start == pytest.approx(10.0)
    assert merged[0].avg_logprob == pytest.approx(-0.42)
    assert merged[0].no_speech_prob == pytest.approx(0.12)
    assert merged[1].avg_logprob is None
    assert merged[1].no_speech_prob == 1.0

    # Nhánh word_timestamps=False trong run_asr vẫn phải giữ avg_logprob và no_speech_prob
    cfg = load_config()
    cfg.mode = "experiment"
    cfg.asr.word_timestamps = False
    cache_dir = tmp_path / "cache"
    first = run_asr(wav, cfg, pipeline="standard", backend=backend, cache_dir=cache_dir)
    assert all(s.words is None for s in first)
    assert first[0].avg_logprob == pytest.approx(-0.42)
    assert first[0].no_speech_prob == pytest.approx(0.12)

    second = run_asr(wav, cfg, pipeline="standard", backend=FakeHotwordsASR([]), cache_dir=cache_dir)
    assert second == first
    assert second[0].avg_logprob == pytest.approx(-0.42)
    assert second[0].no_speech_prob == pytest.approx(0.12)
    assert second[1].avg_logprob is None
    assert second[1].no_speech_prob == 1.0


def test_deserialize_legacy_cache_without_segment_confidence() -> None:
    """Cache cũ thiếu avg_logprob và no_speech_prob vẫn deserialize thành công với None."""
    from asr import _deserialize_segments

    legacy_segments = [
        {
            "id": 0,
            "start": 0.0,
            "end": 1.5,
            "text": "Python",
            "words": [{"start": 0.0, "end": 0.5, "text": "Python", "probability": 0.9}],
        }
    ]
    segs = _deserialize_segments(legacy_segments)

    assert segs is not None
    assert len(segs) == 1
    assert segs[0].avg_logprob is None
    assert segs[0].no_speech_prob is None
