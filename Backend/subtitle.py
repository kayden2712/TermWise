"""Tạo khối phụ đề (cue) và xuất định dạng .srt / .vtt (FR-28–32, AT-09)."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from config import Config
from schemas import Segment

_MIN_CUE_DURATION_S = 0.001


@dataclass
class Cue:
    start: float
    end: float
    lines: list[str]


def format_timestamp(seconds: float, sep: str) -> str:
    """Định dạng mốc thời gian thành HH:MM:SS<sep>mmm, xử lý làm tròn tràn mili-giây."""
    clamped = max(0.0, float(seconds))
    total_ms = round(clamped * 1000)
    total_seconds, ms = divmod(total_ms, 1000)
    total_minutes, secs = divmod(total_seconds, 60)
    hours, minutes = divmod(total_minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{sep}{ms:03d}"


def _wrap_tokens(tokens: list[str], max_chars: int) -> list[list[str]]:
    """Ngắt danh sách từ thành các dòng không vượt quá max_chars (không cắt giữa từ)."""
    lines: list[list[str]] = []
    current: list[str] = []
    current_len = 0

    for token in tokens:
        if not current:
            current.append(token)
            current_len = len(token)
        elif current_len + 1 + len(token) <= max_chars:
            current.append(token)
            current_len += 1 + len(token)
        else:
            lines.append(current)
            current = [token]
            current_len = len(token)

    if current:
        lines.append(current)
    return lines


def _allocate_proportional_timings(
    blocks: list[list[str]],
    seg_start: float,
    seg_end: float,
) -> list[tuple[float, float]]:
    """Phân bổ mốc thời gian theo tỉ lệ số ký tự của từng khối cue."""
    start = max(0.0, float(seg_start))
    end = max(start + _MIN_CUE_DURATION_S, float(seg_end))
    duration = end - start

    weights = [max(1, sum(len(line) for line in block)) for block in blocks]
    total_weight = sum(weights)

    timings: list[tuple[float, float]] = []
    cursor = start
    for idx, weight in enumerate(weights):
        if idx == len(weights) - 1:
            block_end = end
        else:
            block_end = cursor + duration * (weight / total_weight)
        timings.append((cursor, block_end))
        cursor = block_end
    return timings


def build_cues(segments: list[Segment], cfg: Config) -> list[Cue]:
    """Chuyển danh sách Segment thành các Cue phụ đề đạt chuẩn độ dài dòng và thời gian đơn điệu."""
    max_chars = cfg.subtitle.max_chars
    max_lines = cfg.subtitle.max_lines
    cues: list[Cue] = []

    for seg in segments:
        if not isinstance(seg, Segment):
            raise TypeError(
                f"build_cues chỉ chấp nhận Segment, nhận được {type(seg).__name__}."
            )

        normalized_text = unicodedata.normalize("NFC", seg.text)
        tokens = normalized_text.split()
        if not tokens:
            continue

        wrapped_token_lines = _wrap_tokens(tokens, max_chars)
        token_blocks = [
            wrapped_token_lines[i : i + max_lines]
            for i in range(0, len(wrapped_token_lines), max_lines)
        ]
        line_blocks = [[" ".join(line_tokens) for line_tokens in block] for block in token_blocks]

        use_word_timestamps = seg.words is not None and len(seg.words) == len(tokens)
        if use_word_timestamps and seg.words is not None:
            word_idx = 0
            timings: list[tuple[float, float]] = []
            for block in token_blocks:
                block_word_count = sum(len(line_tokens) for line_tokens in block)
                first_word = seg.words[word_idx]
                last_word = seg.words[word_idx + block_word_count - 1]
                timings.append((float(first_word.start), float(last_word.end)))
                word_idx += block_word_count
        else:
            timings = _allocate_proportional_timings(line_blocks, seg.start, seg.end)

        for lines, (start, end) in zip(line_blocks, timings):
            cues.append(Cue(start=start, end=end, lines=lines))

    # Đảm bảo thời gian dương và đơn điệu không chồng lấn giữa các cue (FR-31).
    for idx, cue in enumerate(cues):
        cue.start = max(0.0, cue.start)
        cue.end = max(cue.end, cue.start + _MIN_CUE_DURATION_S)
        if idx > 0:
            prev = cues[idx - 1]
            if prev.end > cue.start:
                prev.end = max(prev.start + _MIN_CUE_DURATION_S, cue.start)
                cue.start = max(cue.start, prev.end)
                cue.end = max(cue.end, cue.start + _MIN_CUE_DURATION_S)

    return cues


def _format_blocks(cues: list[Cue], sep: str, *, numbered: bool) -> list[str]:
    """Định dạng từng cue thành khối văn bản phụ đề chuẩn NFC."""
    blocks: list[str] = []
    for idx, cue in enumerate(cues, start=1):
        header = f"{format_timestamp(cue.start, sep)} --> {format_timestamp(cue.end, sep)}"
        body = "\n".join(unicodedata.normalize("NFC", line) for line in cue.lines)
        prefix = f"{idx}\n" if numbered else ""
        blocks.append(f"{prefix}{header}\n{body}")
    return blocks


def to_srt(cues: list[Cue]) -> str:
    """Xuất danh sách Cue ra chuỗi định dạng SubRip (.srt)."""
    if not cues:
        return ""
    return "\n\n".join(_format_blocks(cues, ",", numbered=True)) + "\n"


def to_vtt(cues: list[Cue]) -> str:
    """Xuất danh sách Cue ra chuỗi định dạng WebVTT (.vtt)."""
    if not cues:
        return "WEBVTT\n\n"
    return "WEBVTT\n\n" + "\n\n".join(_format_blocks(cues, ".", numbered=False)) + "\n"
