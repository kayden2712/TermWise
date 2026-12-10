from __future__ import annotations

import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import load_config
from schemas import Segment, Word
from subtitle import Cue, build_cues, format_timestamp, to_srt, to_vtt


def test_format_timestamp_exact_and_rollover() -> None:
    assert format_timestamp(3661.5, ",") == "01:01:01,500"
    assert format_timestamp(3661.5, ".") == "01:01:01.500"
    assert format_timestamp(0.0, ",") == "00:00:00,000"
    # Review Focus #1: sub-millisecond rollover must carry into next second/minute
    assert format_timestamp(59.9999, ",") == "00:01:00,000"


def test_to_srt_and_to_vtt_formatting() -> None:
    cues = [
        Cue(start=0.0, end=2.5, lines=["Xin chào lớp học", "hôm nay học Python."]),
        Cue(start=2.5, end=5.125, lines=["Gọi API qua HTTP."]),
    ]
    srt = to_srt(cues)
    assert srt.startswith("1\n00:00:00,000 --> 00:00:02,500\n")
    assert "Xin chào lớp học\nhôm nay học Python." in srt
    assert "2\n00:00:02,500 --> 00:00:05,125\n" in srt

    vtt = to_vtt(cues)
    assert vtt.startswith("WEBVTT\n\n")
    assert "00:00:00.000 --> 00:00:02.500" in vtt
    assert "00:00:02.500 --> 00:00:05.125" in vtt
    assert "," not in vtt.splitlines()[2]


def test_build_cues_splits_300_char_segment_preserving_text() -> None:
    cfg = load_config()
    text = (
        "Trong bài giảng hôm nay chúng ta tìm hiểu cách xây dựng hệ thống nhận dạng "
        "giọng nói tiếng Việt có giữ nguyên các thuật ngữ chuyên ngành như Python, "
        "API, HTTP, SQL và overfitting để tạo phụ đề đồng bộ thời gian chính xác "
        "trên trình phát video và hỗ trợ sinh viên ôn tập hiệu quả hơn rất nhiều trong môn học này."
    )
    assert len(text) >= 300
    cues = build_cues([Segment(id=0, start=0.0, end=18.0, text=text)], cfg)

    assert len(cues) >= 4
    rejoined_words: list[str] = []
    for i, cue in enumerate(cues):
        assert 1 <= len(cue.lines) <= 2
        for line in cue.lines:
            assert len(line) <= 42
        assert cue.end > cue.start
        if i > 0:
            assert cue.start >= cues[i - 1].end
        rejoined_words.extend(" ".join(cue.lines).split())

    assert " ".join(rejoined_words) == " ".join(text.split())


def test_build_cues_resolves_overlapping_input_segments() -> None:
    cfg = load_config()
    segments = [
        Segment(id=0, start=0.0, end=4.0, text="Đoạn thứ nhất nói về Python."),
        Segment(id=1, start=3.0, end=6.5, text="Đoạn thứ hai bị chồng mốc."),
    ]
    cues = build_cues(segments, cfg)

    assert len(cues) == 2
    assert cues[0].end <= cues[1].start
    assert cues[0].end > cues[0].start
    assert cues[1].end > cues[1].start


def test_build_cues_single_word_over_42_chars_no_infinite_loop() -> None:
    cfg = load_config()
    long_url = "https://example.com/very/long/lecture/resource/path/over_forty_two_chars"
    assert len(long_url) > 42
    cues = build_cues([Segment(id=0, start=0.0, end=4.0, text=f"Xem {long_url} nhé.")], cfg)

    all_lines = [line for cue in cues for line in cue.lines]
    assert long_url in all_lines
    assert " ".join(" ".join(c.lines) for c in cues) == f"Xem {long_url} nhé."


def test_build_cues_uses_word_timestamps_and_skips_blank_segments() -> None:
    """Review Focus #1 & #2: skip empty segments, normalize NFC, split using Word timestamps."""
    cfg = load_config()
    words = [
        Word(start=float(i), end=float(i) + 0.9, text=w)
        for i, w in enumerate(
            [
                "Hôm", "nay", "chúng", "ta", "tìm", "hiểu", "kỹ", "về",
                "Python", "API", "SQL", "HTTP", "Docker", "và", "overfitting",
                "trong", "bài", "giảng", "môn", "học", "máy", "ứng", "dụng.",
            ]
        )
    ]
    nfd_text = unicodedata.normalize("NFD", " ".join(w.text for w in words))
    segments = [
        Segment(id=0, start=0.0, end=1.0, text="   "),
        Segment(id=1, start=0.0, end=23.0, text=nfd_text, words=words),
    ]
    cues = build_cues(segments, cfg)

    assert len(cues) >= 2
    assert cues[0].start == pytest.approx(0.0, abs=0.01)
    assert cues[-1].end == pytest.approx(22.9, abs=0.15)
    for cue in cues:
        for line in cue.lines:
            assert line == unicodedata.normalize("NFC", line)
            assert len(line) <= 42
    for prev, curr in zip(cues, cues[1:]):
        assert prev.end <= curr.start


def test_build_cues_rejects_non_segment_and_handles_empty_output() -> None:
    @dataclass
    class FakeParagraph:
        start: float = 0.0
        end: float = 1.0
        text: str = "Đoạn văn"

    cfg = load_config()
    with pytest.raises(TypeError):
        build_cues([FakeParagraph()], cfg)  # type: ignore[list-item]

    assert build_cues([], cfg) == []
    assert to_srt([]) == ""
    assert to_vtt([]) == "WEBVTT\n\n"
