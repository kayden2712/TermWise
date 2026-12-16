"""Kiểm thử tăng tốc Luồng 1: chỉ retry các đoạn lỗi (Task 4) và chạy song song (Task 5)."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import load_config
from llm_postprocess import _map_ordered, build_verbatim_paragraphs, run_flow1, run_flow2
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


def _extract_prompt_items(prompt: str) -> list[dict]:
    marker = "Các đoạn cần hiệu đính"
    tail = prompt.split(marker, 1)[-1]
    return json.loads(tail.split(":\n", 1)[1])


class DeterministicBatchLLM:
    """LLM giả tất định và an toàn đa luồng, suy ra phản hồi trực tiếp từ prompt."""

    def __init__(self, transform=None, barrier: threading.Barrier | None = None) -> None:
        self._transform = transform or (lambda item: f"{item['text']} [ok]")
        self._barrier = barrier
        self._lock = threading.Lock()
        self.calls: list[tuple[str, str, list[int]]] = []
        self.barrier_broken = False

    def complete(self, system: str, prompt: str) -> str:
        items = _extract_prompt_items(prompt)
        with self._lock:
            self.calls.append((system, prompt, [item["id"] for item in items]))
        if self._barrier is not None:
            try:
                self._barrier.wait()
            except threading.BrokenBarrierError:
                with self._lock:
                    self.barrier_broken = True
                raise
        reply = [{"id": item["id"], "text": self._transform(item)} for item in items]
        return json.dumps(reply, ensure_ascii=False)


def test_map_ordered_keeps_order() -> None:
    out = _map_ordered(lambda d: (time.sleep(d), d)[1], [0.05, 0.0], 2)
    assert out == [0.05, 0.0]


@pytest.mark.parametrize("items", [[], [1]])
def test_map_ordered_small_inputs(items: list[int]) -> None:
    assert _map_ordered(lambda x: x, items, 2) == items


def test_flow1_concurrent_matches_sequential() -> None:
    segs = [
        Segment(
            id=i,
            start=float(i * 3),
            end=float(i * 3 + 2.5),
            text=f"Đoạn bài giảng số {i} về lập trình Python cơ bản",
        )
        for i in range(70)
    ]
    seq_llm = DeterministicBatchLLM()
    par_llm = DeterministicBatchLLM()

    seq_out, seq_warnings = call_flow1(seq_llm, segs, max_concurrency=1)
    par_out, par_warnings = call_flow1(par_llm, segs, max_concurrency=2)

    assert seq_warnings == []
    assert par_warnings == []
    assert [s.id for s in par_out] == [s.id for s in seq_out]
    assert [s.text for s in par_out] == [s.text for s in seq_out]
    assert par_out == seq_out


def test_flow1_batches_overlap() -> None:
    segs = [
        Segment(
            id=i,
            start=float(i * 3),
            end=float(i * 3 + 2.5),
            text=f"Đoạn số {i} kiểm tra chạy song song giữa hai khối",
        )
        for i in range(35)
    ]
    barrier = threading.Barrier(2, timeout=2)
    llm = DeterministicBatchLLM(barrier=barrier)

    out, warnings = call_flow1(llm, segs, max_concurrency=2)

    assert not llm.barrier_broken
    assert not barrier.broken
    assert warnings == []
    assert len(out) == 35
    assert len(llm.calls) == 2


def test_context_uses_previous_input() -> None:
    segs = [
        Segment(
            id=i,
            start=float(i * 3),
            end=float(i * 3 + 2.5),
            text=f"Đoạn số {i} INPUT_TAIL_MARKER" if i in (28, 29) else f"Đoạn số {i} nội dung bình thường",
        )
        for i in range(35)
    ]
    llm = DeterministicBatchLLM(
        transform=lambda item: (
            f"Đoạn số {item['id']} LLM_OUTPUT_MARKER."
            if item["id"] in (28, 29)
            else f"{item['text']}."
        )
    )

    out, warnings = call_flow1(llm, segs, max_concurrency=2)

    assert warnings == []
    assert len(out) == 35
    batch2_prompts = [prompt for _, prompt, ids in llm.calls if 30 in ids]
    assert len(batch2_prompts) == 1
    assert "INPUT_TAIL_MARKER" in batch2_prompts[0]
    assert "LLM_OUTPUT_MARKER" not in batch2_prompts[0]


def seg(text: str, start: float, end: float, seg_id: int = 0) -> Segment:
    return Segment(id=seg_id, start=start, end=end, text=text)


def test_split_on_gap() -> None:
    ps = build_verbatim_paragraphs([seg("a.", 0, 1), seg("b.", 2.5, 3)])
    assert [(p.start, p.end) for p in ps] == [(0, 1), (2.5, 3)]


def test_text_preserved_exactly() -> None:
    segs = [seg("Ờ, à,", 0, 1), seg("thì là vậy.", 1.1, 2)]
    assert build_verbatim_paragraphs(segs)[0].text == "Ờ, à, thì là vậy."


def test_unpunctuated_stream_is_capped() -> None:
    segs = [seg("x" * 100, i, i + 1) for i in range(30)]
    ps = build_verbatim_paragraphs(segs)
    assert len(ps) > 1 and max(len(p.text) for p in ps) <= 900


def test_empty() -> None:
    assert build_verbatim_paragraphs([]) == []


def test_split_on_sentence_end_at_min_chars_threshold() -> None:
    # 3 câu mỗi câu 100 ký tự => 100 + 1 + 100 + 1 + 100 = 302 < 350: chưa tách;
    # câu thứ 4 đưa tổng lên 403 >= 350 và kết thúc bằng '.': tách trước câu thứ 5.
    sent = "a" * 99 + "."
    segs = [seg(sent, i, i + 0.5, seg_id=i) for i in range(5)]
    ps = build_verbatim_paragraphs(segs)
    assert len(ps) == 2
    assert len(ps[0].text) == 403
    assert ps[1].text == sent

    # Kiểm tra sát ranh giới 349 vs 350 ký tự
    below = [seg("b" * 348 + ".", 0, 1, seg_id=0), seg("c.", 1.1, 2, seg_id=1)]
    assert len(build_verbatim_paragraphs(below)) == 1

    at_threshold = [seg("b" * 349 + ".", 0, 1, seg_id=0), seg("c.", 1.1, 2, seg_id=1)]
    ps_at = build_verbatim_paragraphs(at_threshold)
    assert len(ps_at) == 2
    assert len(ps_at[0].text) == 350
    assert ps_at[1].text == "c."


def _extract_flow2_items(prompt: str) -> list[dict]:
    marker = "Các đoạn cần biên tập"
    tail = prompt.split(marker, 1)[-1]
    return json.loads(tail.split(":\n", 1)[1])


class DeterministicFlow2LLM:
    """LLM giả an toàn đa luồng cho Luồng 2, dựng đoạn văn trực tiếp từ prompt."""

    def __init__(self, barrier: threading.Barrier | None = None) -> None:
        self._barrier = barrier
        self._lock = threading.Lock()
        self.calls: list[tuple[str, str, list[int]]] = []
        self.barrier_broken = False

    def complete(self, system: str, prompt: str) -> str:
        items = _extract_flow2_items(prompt)
        with self._lock:
            self.calls.append((system, prompt, [item["id"] for item in items]))
        if self._barrier is not None:
            try:
                self._barrier.wait()
            except threading.BrokenBarrierError:
                with self._lock:
                    self.barrier_broken = True
                raise
        reply = [
            {
                "start_id": items[0]["id"],
                "end_id": items[-1]["id"],
                "text": " ".join(item["text"] for item in items),
            }
        ]
        return json.dumps(reply, ensure_ascii=False)


def test_flow2_concurrent_matches_sequential() -> None:
    segs = [
        Segment(id=0, start=0.0, end=2.0, text="Câu mở đầu của khối thứ nhất."),
        Segment(id=1, start=2.0, end=4.0, text="Câu ranh giới giữa một và hai."),
        Segment(id=2, start=4.0, end=6.0, text="Câu nội dung ở khối thứ hai."),
        Segment(id=3, start=6.0, end=8.0, text="Câu ranh giới giữa hai và ba."),
        Segment(id=4, start=8.0, end=10.0, text="Câu nội dung ở khối thứ ba."),
        Segment(id=5, start=10.0, end=12.0, text="Câu kết thúc của khối cuối."),
    ]
    seq_llm = DeterministicFlow2LLM()
    par_llm = DeterministicFlow2LLM()

    seq_out, seq_warnings = run_flow2(
        segs,
        [],
        seq_llm,
        mode="smooth",
        max_chunk_chars=65,
        overlap_segments=1,
        max_concurrency=1,
    )
    par_out, par_warnings = run_flow2(
        segs,
        [],
        par_llm,
        mode="smooth",
        max_chunk_chars=65,
        overlap_segments=1,
        max_concurrency=2,
    )

    assert len(seq_llm.calls) == 3
    assert len(par_llm.calls) == 3
    assert seq_warnings == []
    assert par_warnings == []
    assert par_out == seq_out

    full_text = " ".join(p.text for p in par_out)
    assert full_text.count("Câu ranh giới giữa một và hai.") == 1
    assert full_text.count("Câu ranh giới giữa hai và ba.") == 1


def test_flow2_chunks_overlap() -> None:
    segs = [
        Segment(id=0, start=0.0, end=2.0, text="Đoạn mở đầu kiểm tra song song."),
        Segment(id=1, start=2.0, end=4.0, text="Đoạn ranh giới giữa hai khối."),
        Segment(id=2, start=4.0, end=6.0, text="Đoạn tiếp theo ở khối thứ hai."),
        Segment(id=3, start=6.0, end=8.0, text="Đoạn kết thúc bài kiểm tra."),
    ]
    barrier = threading.Barrier(2, timeout=2)
    llm = DeterministicFlow2LLM(barrier=barrier)

    out, warnings = run_flow2(
        segs,
        [],
        llm,
        mode="smooth",
        max_chunk_chars=65,
        overlap_segments=1,
        max_concurrency=2,
    )

    assert not llm.barrier_broken
    assert not barrier.broken
    assert warnings == []
    assert len(llm.calls) == 2
    assert len(out) == 2
