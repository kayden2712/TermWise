"""Kiểm tra đầu vào và tiền xử lý âm thanh/video (Task 2: FR-01–04, FR-14, FR-15, AT-01, AT-02)."""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from pathlib import Path

from config import Config
from errors import UserError

SUPPORTED_EXTENSIONS: tuple[str, ...] = (".mp3", ".wav", ".m4a", ".mp4", ".webm")
TARGET_SAMPLE_RATE = 16000
TARGET_CHANNELS = 1
_FFPROBE_TIMEOUT_S = 30
_FFMPEG_TIMEOUT_S = 300
_LOUDNORM_TP = -1.5
_LOUDNORM_LRA = 11.0
_LOUDNORM_JSON_RE = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}", re.DOTALL)


def _require_binary(name: str) -> str:
    binary = shutil.which(name)
    if not binary:
        raise UserError(
            message_vi=f"Không tìm thấy công cụ '{name}' trên hệ thống.",
            hint_vi="Cài đặt FFmpeg (gồm ffmpeg và ffprobe) và thêm vào biến môi trường PATH.",
        )
    return binary


def _run_cmd(
    cmd: list[str],
    timeout_s: int,
    message_vi: str,
    hint_vi: str,
) -> subprocess.CompletedProcess[str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise UserError(
            message_vi=f"{message_vi} (quá thời gian chờ {timeout_s} giây).",
            hint_vi=hint_vi,
        ) from None
    except OSError:
        raise UserError(message_vi=message_vi, hint_vi=hint_vi) from None

    if proc.returncode != 0:
        raise UserError(message_vi=message_vi, hint_vi=hint_vi)
    return proc


def _safe_float(value: object) -> float:
    try:
        num = float(value)  # type: ignore[arg-type]
        return num if math.isfinite(num) else 0.0
    except (TypeError, ValueError):
        return 0.0


def _probe_json(path: Path) -> dict[str, object]:
    ffprobe = _require_binary("ffprobe")
    proc = _run_cmd(
        cmd=[
            ffprobe,
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        timeout_s=_FFPROBE_TIMEOUT_S,
        message_vi=f"Tệp '{path.name}' bị hỏng, không đọc được âm thanh.",
        hint_vi="Kiểm tra tệp nguồn có phát được bình thường không hoặc chuyển đổi lại sang .wav/.mp3.",
    )
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        raise UserError(
            message_vi=f"Tệp '{path.name}' bị hỏng, không đọc được âm thanh.",
            hint_vi="Kiểm tra tính toàn vẹn của tệp nguồn và tải lên lại.",
        ) from None
    if not isinstance(data, dict):
        raise UserError(
            message_vi=f"Tệp '{path.name}' bị hỏng, không đọc được âm thanh.",
            hint_vi="Kiểm tra tính toàn vẹn của tệp nguồn và tải lên lại.",
        )
    return data


def validate_input(path: Path, cfg: Config) -> float:
    """Kiểm tra định dạng, dung lượng, tính toàn vẹn và độ dài tệp; trả về độ dài (giây)."""
    src = Path(path)

    if not src.exists() or not src.is_file():
        raise UserError(
            message_vi=f"Không tìm thấy tệp đầu vào '{src.name}'.",
            hint_vi="Kiểm tra lại đường dẫn tệp và thử lại.",
        )

    ext = src.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        supported_str = ", ".join(SUPPORTED_EXTENSIONS)
        raise UserError(
            message_vi=f"Định dạng tệp '{ext or '(không có đuôi)'}' không được hỗ trợ.",
            hint_vi=f"Vui lòng chọn tệp thuộc các định dạng hỗ trợ: {supported_str}.",
        )

    size_bytes = src.stat().st_size
    if size_bytes == 0:
        raise UserError(
            message_vi=f"Tệp '{src.name}' rỗng (0 byte), không đọc được âm thanh.",
            hint_vi="Kiểm tra lại tệp nguồn và tải lên tệp hợp lệ.",
        )

    max_bytes = cfg.max_file_mb * 1024 * 1024
    if size_bytes > max_bytes:
        actual_mb = round(size_bytes / (1024 * 1024), 2)
        raise UserError(
            message_vi=(
                f"Tệp '{src.name}' có dung lượng {actual_mb:g} MB, "
                f"vượt giới hạn cho phép hiện hành là {cfg.max_file_mb:g} MB."
            ),
            hint_vi="Hãy nén nhẹ tệp, chia nhỏ bài giảng hoặc tăng max_file_mb trong config.yaml.",
        )

    probe_data = _probe_json(src)
    streams = probe_data.get("streams") or []
    fmt = probe_data.get("format") or {}

    audio_streams = [
        s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"
    ]
    if not audio_streams:
        raise UserError(
            message_vi=f"Tệp '{src.name}' không chứa luồng âm thanh, không đọc được âm thanh.",
            hint_vi="Đảm bảo video hoặc bản ghi có luồng âm thanh trước khi tải lên.",
        )

    primary = audio_streams[0]
    duration_s = _safe_float(primary.get("duration"))
    if duration_s <= 0.0 and isinstance(fmt, dict):
        duration_s = _safe_float(fmt.get("duration"))

    if duration_s <= 0.0:
        raise UserError(
            message_vi=f"Không xác định được độ dài của '{src.name}', không đọc được âm thanh.",
            hint_vi="Kiểm tra lại tệp nguồn hoặc chuyển đổi lại sang .wav/.mp3 chuẩn.",
        )

    if cfg.max_duration_min is not None:
        max_duration_s = cfg.max_duration_min * 60.0
        if duration_s > max_duration_s:
            actual_min = round(duration_s / 60.0, 2)
            raise UserError(
                message_vi=(
                    f"Tệp '{src.name}' có độ dài {actual_min:g} phút, "
                    f"vượt giới hạn cho phép hiện hành là {cfg.max_duration_min:g} phút."
                ),
                hint_vi="Hãy cắt bài giảng thành các đoạn ngắn hơn hoặc tăng max_duration_min trong config.yaml.",
            )

    return duration_s


def _measure_mono_loudness(src: Path, target_lufs: float) -> dict[str, str] | None:
    """Đo thông số loudnorm pass 1 trên tín hiệu đã gộp mono để tránh hụt ~3 dB khi downmix."""
    ffmpeg = _require_binary("ffmpeg")
    filter_expr = (
        f"aformat=channel_layouts=mono,"
        f"loudnorm=I={target_lufs}:TP={_LOUDNORM_TP}:LRA={_LOUDNORM_LRA}:print_format=json"
    )
    proc = _run_cmd(
        cmd=[
            ffmpeg,
            "-hide_banner",
            "-nostats",
            "-i",
            str(src),
            "-vn",
            "-af",
            filter_expr,
            "-f",
            "null",
            "-",
        ],
        timeout_s=_FFMPEG_TIMEOUT_S,
        message_vi=f"Không thể đo mức âm lượng của tệp '{src.name}'.",
        hint_vi="Kiểm tra lại tính toàn vẹn của tệp nguồn và thử lại.",
    )
    matches = _LOUDNORM_JSON_RE.findall(proc.stderr or "")
    if not matches:
        return None
    try:
        parsed = json.loads(matches[-1])
        return {str(k): str(v) for k, v in parsed.items()}
    except json.JSONDecodeError:
        return None


def _stats_are_finite(stats: dict[str, str] | None) -> bool:
    if not stats:
        return False
    required = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    for key in required:
        if key not in stats:
            return False
        try:
            if not math.isfinite(float(stats[key])):
                return False
        except (TypeError, ValueError):
            return False
    return True


def prepare_audio(path: Path, out_dir: Path, cfg: Config) -> Path:
    """Tách âm thanh (nếu .mp4), chuẩn hóa loudnorm và xuất tệp WAV 16 kHz mono."""
    src = Path(path)
    validate_input(src, cfg)

    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    out_wav = target_dir / f"{src.stem}_16k_mono.wav"

    ffmpeg = _require_binary("ffmpeg")
    loudnorm_mode = getattr(cfg, "loudnorm_mode", "2pass")
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-y",
        "-i",
        str(src),
        "-vn",
    ]
    if loudnorm_mode == "off":
        pass
    elif loudnorm_mode == "1pass":
        target_lufs = cfg.loudness_lufs
        loudnorm_expr = f"loudnorm=I={target_lufs}:TP={_LOUDNORM_TP}:LRA={_LOUDNORM_LRA}"
        cmd.extend(["-af", f"aformat=channel_layouts=mono,{loudnorm_expr}"])
    else:
        target_lufs = cfg.loudness_lufs
        measured = _measure_mono_loudness(src, target_lufs)

        if _stats_are_finite(measured):
            assert measured is not None
            loudnorm_expr = (
                f"loudnorm=I={target_lufs}:TP={_LOUDNORM_TP}:LRA={_LOUDNORM_LRA}:"
                f"measured_I={measured['input_i']}:measured_TP={measured['input_tp']}:"
                f"measured_LRA={measured['input_lra']}:measured_thresh={measured['input_thresh']}:"
                f"offset={measured['target_offset']}:linear=true"
            )
        else:
            loudnorm_expr = f"loudnorm=I={target_lufs}:TP={_LOUDNORM_TP}:LRA={_LOUDNORM_LRA}"

        cmd.extend(["-af", f"aformat=channel_layouts=mono,{loudnorm_expr}"])

    cmd.extend([
        "-ar",
        str(TARGET_SAMPLE_RATE),
        "-ac",
        str(TARGET_CHANNELS),
        "-c:a",
        "pcm_s16le",
        str(out_wav),
    ])
    _run_cmd(
        cmd=cmd,
        timeout_s=_FFMPEG_TIMEOUT_S,
        message_vi=f"Không thể tách hoặc chuẩn hóa âm thanh từ tệp '{src.name}'.",
        hint_vi="Kiểm tra tệp nguồn có bị lỗi mã hóa không và thử lại.",
    )

    out_probe = _probe_json(out_wav)
    out_streams = [
        s for s in (out_probe.get("streams") or [])
        if isinstance(s, dict) and s.get("codec_type") == "audio"
    ]
    if (
        not out_streams
        or int(out_streams[0].get("sample_rate", 0)) != TARGET_SAMPLE_RATE
        or int(out_streams[0].get("channels", 0)) != TARGET_CHANNELS
    ):
        raise UserError(
            message_vi="Âm thanh sau xử lý không đạt chuẩn 16000 Hz, 1 kênh (mono).",
            hint_vi="Kiểm tra lại bản cài đặt FFmpeg và tệp nguồn.",
        )

    return out_wav
