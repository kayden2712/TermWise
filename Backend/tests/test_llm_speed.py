"""Kiểm thử tăng tốc Luồng 1: chỉ retry các đoạn lỗi (Task 4)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import load_config
from llm_postprocess import run_flow1
from schemas import Segment, Term


class RecordingLLM:
    """LLM giả ghi lại danh sách id đoạn trong từng prompt và trả JSON theo kịch bản."""

    def __init__(self, responses: list[str | Exception]) -> None:
        self._responses = list(responses)
        self.ids: list[list[int]] = []
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, prompt: str) -> str:
        idx = len(self.calls)
        self.calls.append((system, prompt))
        marker = "Các đoạn cần hiệu đính"
        tail = prompt.split(marker, 1)[-1]
        items = json.loads(tail.split(":\n", 1)[1])
        self.ids.append([item["id"] for item in items])

        if idx < len(self._responses):
            item = self._responses[idx]
        elif self._responses:
            item = self._responses[-1]
        else:
            item = "[]"
        if isinstance(item, Exception):
            raise item
        return item


def call_flow1(
    llm: RecordingLLM,
    segments: list[Segment],
    terms: list[Term] | None = None,
    **cfg: object,
) -> tuple[list[Segment], list[str]]:
    """Gọi `run_flow1` với cấu hình mặc định trộn các tuỳ chọn truyền vào."""
    config = load_config()
    for key, value in cfg.items():
        if hasattr(config.llm, key):
            setattr(config.llm, key, value)
        elif hasattr(config.glossary, key):
            setattr(config.glossary, key, value)
        elif hasattr(config, key):
            setattr(config, key, value)
        else:
            raise ValueError(f"Unknown config key: {key}")
    return run_flow1(segments, terms or [], llm, config)


def _make_three_segments() -> list[Segment]:
    return [
        Segment(id=1, start=0.0, end=3.0, text="Hôm nay chúng ta học bài mở đầu"),
        Segment(id=2, start=3.0, end=6.0, text="Một hai ba bốn năm sáu bảy tám chín mười"),
        Segment(id=3, start=6.0, end=9.0, text="Phần tiếp theo nói về ví dụ thực tế"),
    ]


def test_only_failed_ids_are_resent() -> None:
    segs = _make_three_segments()
    edited_1 = "Hôm nay, chúng ta học bài mở đầu."
    bad_2 = "Một hai ba bốn năm sáu bảy tám chín mười thêm ba từ nữa"
    good_2 = "Một hai ba bốn năm sáu bảy tám chín mười."
    edited_3 = "Phần tiếp theo nói về ví dụ thực tế."

    first_reply = json.dumps(
        [
            {"id": 1, "text": edited_1},
            {"id": 2, "text": bad_2},
            {"id": 3, "text": edited_3},
        ],
        ensure_ascii=False,
    )
    retry_reply = json.dumps([{"id": 2, "text": good_2}], ensure_ascii=False)
    llm = RecordingLLM([first_reply, retry_reply])

    out, warnings = call_flow1(llm, segs, max_retries=2)

    assert llm.ids == [[1, 2, 3], [2]]
    assert [s.text for s in out] == [edited_1, good_2, edited_3]
    assert warnings == []


def test_still_failing_segment_falls_back_alone() -> None:
    segs = _make_three_segments()
    edited_1 = "Hôm nay, chúng ta học bài mở đầu."
    bad_2 = "Một hai ba bốn năm sáu bảy tám chín mười thêm ba từ nữa"
    edited_3 = "Phần tiếp theo nói về ví dụ thực tế."

    first_reply = json.dumps(
        [
            {"id": 1, "text": edited_1},
            {"id": 2, "text": bad_2},
            {"id": 3, "text": edited_3},
        ],
        ensure_ascii=False,
    )
    retry_reply = json.dumps([{"id": 2, "text": bad_2}], ensure_ascii=False)
    llm = RecordingLLM([first_reply, retry_reply, retry_reply])

    out, warnings = call_flow1(llm, segs, max_retries=2)

    assert llm.ids == [[1, 2, 3], [2]]
    assert [s.text for s in out] == [edited_1, segs[1].text, edited_3]
    assert len(warnings) == 1
    assert "id=2" in warnings[0]
    assert "id=1" not in warnings[0]
    assert "id=3" not in warnings[0]


def test_no_retry_when_max_retries_zero() -> None:
    segs = _make_three_segments()
    edited_1 = "Hôm nay, chúng ta học bài mở đầu."
    bad_2 = "Một hai ba bốn năm sáu bảy tám chín mười thêm ba từ nữa"
    edited_3 = "Phần tiếp theo nói về ví dụ thực tế."

    first_reply = json.dumps(
        [
            {"id": 1, "text": edited_1},
            {"id": 2, "text": bad_2},
            {"id": 3, "text": edited_3},
        ],
        ensure_ascii=False,
    )
    llm = RecordingLLM([first_reply])

    out, warnings = call_flow1(llm, segs, max_retries=0)

    assert llm.ids == [[1, 2, 3]]
    assert [s.text for s in out] == [edited_1, segs[1].text, edited_3]
    assert len(warnings) == 1
    assert "id=2" in warnings[0]
