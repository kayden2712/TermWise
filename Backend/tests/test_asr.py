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

    assert recorded == [("small", "cuda", "default"), ("small", "cpu", "int8")]
