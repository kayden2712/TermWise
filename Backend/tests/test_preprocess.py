"""Kiểm thử Task 2: Kiểm tra đầu vào và tiền xử lý âm thanh (FR-01–04, FR-14, FR-15, AT-01, AT-02)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import load_config
from errors import UserError
from preprocess import prepare_audio, validate_input

_LOUDNORM_JSON_RE = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}", re.DOTALL)


def _run_ffmpeg(args: list[str]) -> None:
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, f"FFmpeg tạo tệp mẫu thất bại: {proc.stderr}"


def _create_media(
    out_path: Path,
    duration_s: float = 3.0,
    sample_rate: int = 48000,
    channels: int = 2,
    volume_db: float = -12.0,
    with_video: bool = False,
) -> Path:
    if with_video:
        _run_ffmpeg(
            [
                "-f",
                "lavfi",
                "-i",
                f"color=c=black:s=160x120:r=10:d={duration_s}",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=440:sample_rate={sample_rate}:duration={duration_s}",
                "-filter:a",
                f"volume={volume_db}dB",
                "-ac",
                str(channels),
                "-c:v",
                "mpeg4",
                "-c:a",
                "aac",
                "-shortest",
                str(out_path),
            ]
        )
        return out_path

    ext = out_path.suffix.lower()
    if ext == ".wav":
        codec = ["-c:a", "pcm_s16le"]
    elif ext == ".mp3":
        codec = ["-c:a", "libmp3lame", "-b:a", "128k"]
    elif ext == ".m4a":
        codec = ["-c:a", "aac", "-b:a", "128k"]
    else:
        codec = []

    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate={sample_rate}:duration={duration_s}",
            "-filter:a",
            f"volume={volume_db}dB",
            "-ac",
            str(channels),
            *codec,
            str(out_path),
        ]
    )
    return out_path


def _probe_audio_stream(wav_path: Path) -> dict[str, object]:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_streams",
            str(wav_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    data = json.loads(proc.stdout)
    audio_streams = [s for s in data.get("streams", []) if s.get("codec_type") == "audio"]
    assert len(audio_streams) == 1
    return audio_streams[0]


def _measure_lufs(wav_path: Path, target_lufs: float = -16.0) -> float:
    proc = subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-nostats",
            "-i",
            str(wav_path),
            "-af",
            f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    matches = _LOUDNORM_JSON_RE.findall(proc.stderr)
    assert matches, f"Không đo được loudnorm JSON: {proc.stderr}"
    stats = json.loads(matches[-1])
    return float(stats["input_i"])


@pytest.mark.parametrize(
    ("filename", "with_video"),
    [
        ("lecture.mp3", False),
        ("lecture.WAV", False),  # kiểm tra không phân biệt hoa thường
        ("lecture.m4a", False),
        ("lecture.mp4", True),
    ],
)
def test_prepare_audio_supported_formats_16khz_mono(
    tmp_path: Path,
    filename: str,
    with_video: bool,
) -> None:
    """AT-01 / FR-01 / FR-04 / FR-14: 4 định dạng đều ra WAV 16000 Hz, 1 kênh."""
    src = _create_media(
        tmp_path / filename,
        duration_s=3.0,
        sample_rate=48000,
        channels=2,
        with_video=with_video,
    )
    cfg = load_config()

    duration = validate_input(src, cfg)
    assert duration == pytest.approx(3.0, abs=0.2)

    out_wav = prepare_audio(src, tmp_path / "out", cfg)
    assert out_wav.exists()
    assert out_wav.suffix.lower() == ".wav"

    stream = _probe_audio_stream(out_wav)
    assert int(stream["sample_rate"]) == 16000
    assert int(stream["channels"]) == 1


def test_validate_input_distinct_user_errors(tmp_path: Path) -> None:
    """AT-02 / FR-01–03: mỗi loại lỗi ra một UserError tiếng Việt riêng biệt."""
    cfg = load_config()
    messages: dict[str, str] = {}

    # 1. Định dạng không hỗ trợ (.txt) -> liệt kê 4 định dạng hỗ trợ
    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("không phải âm thanh", encoding="utf-8")
    with pytest.raises(UserError) as exc_txt:
        validate_input(txt_file, cfg)
    assert exc_txt.value.hint_vi
    for ext in (".mp3", ".wav", ".m4a", ".mp4"):
        assert ext in f"{exc_txt.value.message_vi} {exc_txt.value.hint_vi}"
    messages["txt"] = exc_txt.value.message_vi

    # 2. Tệp rác đổi tên .mp3 -> "không đọc được âm thanh"
    garbage_mp3 = tmp_path / "corrupt.mp3"
    garbage_mp3.write_bytes(b"NOT_REAL_MP3_BYTES_1234567890" * 16)
    with pytest.raises(UserError) as exc_corrupt:
        validate_input(garbage_mp3, cfg)
    assert "không đọc được âm thanh" in exc_corrupt.value.message_vi.lower()
    assert exc_corrupt.value.hint_vi
    messages["corrupt"] = exc_corrupt.value.message_vi

    # 3. Video .mp4 không có luồng âm thanh -> "không đọc được âm thanh"
    silent_mp4 = tmp_path / "video_only.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=160x120:r=10:d=2",
            "-an",
            "-c:v",
            "mpeg4",
            str(silent_mp4),
        ]
    )
    with pytest.raises(UserError) as exc_no_audio:
        validate_input(silent_mp4, cfg)
    assert "không đọc được âm thanh" in exc_no_audio.value.message_vi.lower()
    assert exc_no_audio.value.hint_vi
    messages["no_audio"] = exc_no_audio.value.message_vi

    # 4. Tệp vượt dung lượng (nêu rõ giới hạn MB)
    sample_wav = _create_media(tmp_path / "sample.wav", duration_s=3.0)
    small_mb_cfg = load_config()
    small_mb_cfg.max_file_mb = 0.01
    with pytest.raises(UserError) as exc_size:
        validate_input(sample_wav, small_mb_cfg)
    assert "MB" in exc_size.value.message_vi
    assert "0.01" in exc_size.value.message_vi
    messages["size"] = exc_size.value.message_vi

    # 5. Tệp vượt độ dài khi đặt giới hạn, và hợp lệ khi max_duration_min=None
    assert validate_input(sample_wav, cfg) >= 2.5
    short_dur_cfg = load_config()
    short_dur_cfg.max_duration_min = 0.02  # 1.2 giây
    with pytest.raises(UserError) as exc_dur:
        validate_input(sample_wav, short_dur_cfg)
    assert "phút" in exc_dur.value.message_vi
    assert "0.02" in exc_dur.value.message_vi
    messages["duration"] = exc_dur.value.message_vi

    # 6. Tệp không tồn tại
    with pytest.raises(UserError) as exc_missing:
        validate_input(tmp_path / "missing.wav", cfg)
    assert exc_missing.value.hint_vi
    messages["missing"] = exc_missing.value.message_vi

    # Mỗi loại lỗi có thông báo tiếng Việt khác nhau, không lộ traceback
    assert len(set(messages.values())) == len(messages)
    for msg in messages.values():
        assert "Traceback" not in msg


@pytest.mark.parametrize("input_volume_db", [-32.0, -4.0])
def test_prepare_audio_loudness_within_minus_16_plus_minus_2_lufs(
    tmp_path: Path,
    input_volume_db: float,
) -> None:
    """FR-15: âm lượng tích hợp của đầu ra nằm trong -16 ± 2 LUFS."""
    src = _create_media(
        tmp_path / f"vol_{int(abs(input_volume_db))}.wav",
        duration_s=4.0,
        sample_rate=44100,
        channels=2,
        volume_db=input_volume_db,
    )
    cfg = load_config()

    out_wav = prepare_audio(src, tmp_path / "out", cfg)
    measured = _measure_lufs(out_wav, target_lufs=cfg.loudness_lufs)

    assert abs(measured - cfg.loudness_lufs) <= 2.0, (
        f"LUFS sau loudnorm ({measured:.2f}) lệch khỏi {cfg.loudness_lufs} ± 2 dB"
    )
