"""Kiểm thử Task 10: LLM client, Luồng 1 và kiểm tra ràng buộc (FR-10, FR-22, FR-23, FR-25, FR-27, FR-48, NFR-07, NFR-13, AT-08)."""

from __future__ import annotations

import json
import logging
import sys
import threading
import unicodedata
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import llm_client
from config import load_config
from errors import UserError
from llm_client import CachedLLM, OpenAICompatibleLLM
from llm_postprocess import run_flow1, select_terms, validate_batch
from schemas import Segment, Term, Word


@pytest.fixture(autouse=True)
def _reset_llm_rate_limiter() -> Iterator[None]:
    """Đặt lại trạng thái giãn nhịp toàn cục giữa các test để không rò rỉ slot."""
    if hasattr(llm_client, "_last_request_ts"):
        llm_client._last_request_ts = float("-inf")
    yield
    if hasattr(llm_client, "_last_request_ts"):
        llm_client._last_request_ts = float("-inf")


class FakeLLM:
    """LLM giả cho test, không gọi mạng hay cần API key."""

    def __init__(self, responses: list[str | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, prompt: str) -> str:
        idx = len(self.calls)
        self.calls.append((system, prompt))
        if idx < len(self._responses):
            item = self._responses[idx]
        elif self._responses:
            item = self._responses[-1]
        else:
            item = "[]"
        if isinstance(item, Exception):
            raise item
        return item


def _sample_terms() -> list[Term]:
    return [
        Term(
            term="overfitting",
            variants=["ô vơ phít tinh", "over fitting"],
            keep_english=True,
            vi_equivalent="quá khớp",
        ),
        Term(
            term="API",
            variants=["ây pi ai", "a pi ai"],
            keep_english=True,
            vi_equivalent="giao diện lập trình ứng dụng",
        ),
        Term(
            term="Python",
            variants=["pai thon", "py thon"],
            keep_english=True,
        ),
        Term(
            term="học máy",
            variants=["hoc may"],
            keep_english=False,
            vi_equivalent="học máy",
        ),
    ]


def _ten_word_segment(seg_id: int = 0) -> Segment:
    return Segment(
        id=seg_id,
        start=1.25,
        end=5.75,
        text="Một hai ba bốn năm sáu bảy tám chín mười.",
        words=[Word(start=1.25, end=1.8, text="Một")],
    )


def test_missing_segment_falls_back_after_retries() -> None:
    cfg = load_config()
    cfg.llm.max_retries = 2
    cfg.llm.filter_low_confidence = False
    segs = [
        Segment(id=0, start=0.0, end=3.0, text="Đoạn mở đầu bài giảng."),
        Segment(id=1, start=3.0, end=6.0, text="Đoạn tiếp theo về Python."),
    ]
    # Trả về thiếu đoạn id=1 trong cả 3 lần gọi (1 + max_retries=2)
    payload = json.dumps([{"id": 0, "text": "Đoạn mở đầu bài giảng."}], ensure_ascii=False)
    llm = FakeLLM([payload, payload, payload])

    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert len(llm.calls) == 3
    assert [s.text for s in out] == ["Đoạn mở đầu bài giảng.", "Đoạn tiếp theo về Python."]
    assert warnings


def test_wrong_id_falls_back_after_retries() -> None:
    cfg = load_config()
    cfg.llm.max_retries = 2
    cfg.llm.filter_low_confidence = False
    segs = [Segment(id=0, start=0.0, end=3.0, text="Giới thiệu thuật toán tìm kiếm.")]
    payload = json.dumps([{"id": 99, "text": "Giới thiệu thuật toán tìm kiếm."}], ensure_ascii=False)
    llm = FakeLLM([payload])

    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert len(llm.calls) == 3
    assert out[0].id == 0
    assert out[0].text == "Giới thiệu thuật toán tìm kiếm."
    assert warnings


def test_corrupt_json_falls_back_after_retries() -> None:
    cfg = load_config()
    cfg.llm.max_retries = 2
    cfg.llm.filter_low_confidence = False
    segs = [Segment(id=0, start=0.0, end=3.0, text="Nội dung bài học hôm nay.")]
    llm = FakeLLM(["{không phải json hợp lệ", "vẫn lỗi json", "[{id: broken"])

    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert len(llm.calls) == 3
    assert out[0].text == "Nội dung bài học hôm nay."
    assert warnings


def test_10_words_returning_13_words_falls_back() -> None:
    cfg = load_config()
    cfg.llm.max_retries = 2
    cfg.llm.filter_low_confidence = False
    segs = [_ten_word_segment(0)]
    thirteen_words = "Một hai ba bốn năm sáu bảy tám chín mười thêm ba từ"
    payload = json.dumps([{"id": 0, "text": thirteen_words}], ensure_ascii=False)
    llm = FakeLLM([payload])

    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert len(llm.calls) == 3
    assert out[0].text == segs[0].text
    assert warnings


def test_10_words_returning_12_words_accepted() -> None:
    cfg = load_config()
    cfg.llm.max_retries = 2
    cfg.llm.filter_low_confidence = False
    segs = [_ten_word_segment(0)]
    twelve_words = "Một hai ba bốn năm sáu bảy tám chín mười thêm chữ."
    payload = json.dumps([{"id": 0, "text": twelve_words}], ensure_ascii=False)
    llm = FakeLLM([payload])

    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert len(llm.calls) == 1
    assert out[0].text == twelve_words
    assert warnings == []


def test_json_wrapped_in_markdown_fence_is_parsed() -> None:
    cfg = load_config()
    cfg.llm.filter_low_confidence = False
    segs = [Segment(id=0, start=2.0, end=5.5, text="Hôm nay ta học Python cơ bản")]
    fenced = '```json\n[{"id": 0, "text": "Hôm nay ta học Python cơ bản."}]\n```'
    llm = FakeLLM([fenced])

    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert warnings == []
    assert out[0].text == "Hôm nay ta học Python cơ bản."


def test_llm_exception_does_not_crash_and_preserves_asr() -> None:
    cfg = load_config()
    cfg.llm.filter_low_confidence = False
    segs = [
        Segment(id=0, start=0.0, end=2.5, text="Câu một giữ nguyên."),
        Segment(id=1, start=2.5, end=5.0, text="Câu hai giữ nguyên."),
    ]
    llm = FakeLLM([UserError("Lỗi kết nối mạng.", "Kiểm tra mạng.")])

    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert [s.text for s in out] == ["Câu một giữ nguyên.", "Câu hai giữ nguyên."]
    assert [s.start for s in out] == [0.0, 2.5]
    assert [s.end for s in out] == [2.5, 5.0]
    assert warnings


def test_timestamps_and_words_preserved_and_nfc_normalized() -> None:
    cfg = load_config()
    cfg.llm.filter_low_confidence = False
    words = [Word(start=10.0, end=10.5, text="Học")]
    segs = [Segment(id=7, start=10.0, end=14.25, text="Hoc may co ban", words=words)]
    # Trả về dạng NFD để kiểm tra chuẩn hóa NFC
    nfd_text = unicodedata.normalize("NFD", "Học máy cơ bản.")
    llm = FakeLLM([json.dumps([{"id": 7, "text": nfd_text}], ensure_ascii=False)])

    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert warnings == []
    assert out[0].id == 7
    assert out[0].start == 10.0
    assert out[0].end == 14.25
    assert out[0].words == words
    assert out[0].text == unicodedata.normalize("NFC", "Học máy cơ bản.")
    assert unicodedata.is_normalized("NFC", out[0].text)


def test_phonetic_variant_to_canonical_exempted_from_word_count_limit() -> None:
    cfg = load_config()
    cfg.llm.filter_low_confidence = False
    terms = _sample_terms()
    # "ô vơ phít tinh" (4 từ) -> "overfitting" (1 từ) + "ây pi ai" (3 từ) -> "API" (1 từ): giảm 5 từ!
    segs = [
        Segment(
            id=0,
            start=0.0,
            end=4.0,
            text="Chúng ta tránh ô vơ phít tinh khi gọi ây pi ai.",
        )
    ]
    out_text = "Chúng ta tránh overfitting khi gọi API."
    errors = validate_batch(segs, [{"id": 0, "text": out_text}], terms)
    assert errors == {}

    llm = FakeLLM([json.dumps([{"id": 0, "text": out_text}], ensure_ascii=False)])
    out, warnings = run_flow1(segs, terms, llm, cfg)
    assert warnings == []
    assert out[0].text == out_text


def test_vietnamese_number_words_to_digits_exempted() -> None:
    cfg = load_config()
    cfg.llm.filter_low_confidence = False
    terms = _sample_terms()
    # 13 từ -> 7 từ (chênh 6 từ > max(2, ceil(1.3))=2 nếu không miễn trừ)
    segs = [
        Segment(
            id=0,
            start=0.0,
            end=5.0,
            text="Có hai mươi lăm ví dụ một trăm bài tập và ba mươi câu.",
        )
    ]
    out_text = "Có 25 ví dụ 100 bài tập và 30 câu."
    errors = validate_batch(segs, [{"id": 0, "text": out_text}], terms)
    assert errors == {}

    llm = FakeLLM([json.dumps([{"id": 0, "text": out_text}], ensure_ascii=False)])
    out, warnings = run_flow1(segs, terms, llm, cfg)
    assert warnings == []
    assert out[0].text == out_text


def test_keep_english_translated_to_vi_equivalent_is_flagged() -> None:
    cfg = load_config()
    cfg.llm.max_retries = 1
    cfg.llm.filter_low_confidence = False
    terms = _sample_terms()
    segs = [Segment(id=0, start=0.0, end=4.0, text="Mô hình bị overfitting nặng.")]
    bad_out = [{"id": 0, "text": "Mô hình bị quá khớp nặng."}]

    errors = validate_batch(segs, bad_out, terms)
    assert 0 in errors

    llm = FakeLLM([json.dumps(bad_out, ensure_ascii=False)])
    out, warnings = run_flow1(segs, terms, llm, cfg)
    assert len(llm.calls) == 2
    assert out[0].text == segs[0].text
    assert warnings


def test_cached_llm_experiment_caches_and_web_writes_zero_files(tmp_path: Path) -> None:
    inner = FakeLLM(["ket qua 1", "ket qua 2", "ket qua 3"])
    exp_cache_dir = tmp_path / "exp_cache"
    cached_exp = CachedLLM(inner=inner, model="gpt-4o-mini", cache_dir=exp_cache_dir, mode="experiment")

    r1 = cached_exp.complete("sys", "prompt A")
    r2 = cached_exp.complete("sys", "prompt A")
    assert r1 == "ket qua 1"
    assert r2 == "ket qua 1"
    assert len(inner.calls) == 1
    assert any(exp_cache_dir.iterdir())

    # Đổi prompt phải gọi lại inner
    r3 = cached_exp.complete("sys", "prompt B")
    assert r3 == "ket qua 2"
    assert len(inner.calls) == 2

    # mode="web": không đọc từ cache có sẵn và không ghi bất kỳ tệp nào ra đĩa
    web_cache_dir = tmp_path / "web_cache"
    inner_web = FakeLLM(["web 1", "web 2"])
    cached_web = CachedLLM(inner=inner_web, model="gpt-4o-mini", cache_dir=web_cache_dir, mode="web")
    assert cached_web.complete("sys", "prompt A") == "web 1"
    assert cached_web.complete("sys", "prompt A") == "web 2"
    assert len(inner_web.calls) == 2
    assert not web_cache_dir.exists()


def test_select_terms_limit_and_use_llm_false_omits_glossary() -> None:
    many_terms = [
        Term(term=f"Term{i}", variants=[f"tơm {i}"], keep_english=True)
        for i in range(15)
    ]
    text = " ".join(f"Đây là Term{i}" for i in range(15))
    selected = select_terms(text, many_terms, limit=5)
    assert len(selected) <= 5
    assert len(selected) == 5

    # Ưu tiên thuật ngữ xuất hiện trong văn bản
    focused = select_terms("Hôm nay học Term12 và tơm 3.", many_terms, limit=2)
    focused_names = {t.term for t in focused}
    assert {"Term12", "Term3"} == focused_names

    # Khi cfg.glossary.use_llm = False, vẫn gọi LLM nhưng không đưa danh sách thuật ngữ vào prompt
    cfg = load_config()
    cfg.glossary.use_llm = False
    cfg.llm.filter_low_confidence = False
    segs = [Segment(id=0, start=0.0, end=3.0, text="Hôm nay học Python và overfitting.")]
    llm = FakeLLM([json.dumps([{"id": 0, "text": "Hôm nay học Python và overfitting."}], ensure_ascii=False)])
    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)
    assert warnings == []
    assert out[0].text == "Hôm nay học Python và overfitting."
    assert len(llm.calls) == 1
    system_msg, user_msg = llm.calls[0]
    combined = system_msg + "\n" + user_msg
    assert "ô vơ phít tinh" not in combined
    assert "pai thon" not in combined


def test_retry_succeeds_on_second_attempt_and_batching_carries_context() -> None:
    cfg = load_config()
    cfg.llm.max_retries = 2
    cfg.llm.filter_low_confidence = False
    segs = [
        Segment(id=i, start=float(i * 3), end=float(i * 3 + 2.5), text=f"Đoạn số {i} về Python.")
        for i in range(25)
    ]
    # Giả sử batch_size <= 20 nên sẽ chia thành >= 2 batch.
    # Batch 1: lần 1 lỗi JSON, lần 2 thành công. Batch 2: thành công ngay.
    batch1_ok = json.dumps(
        [{"id": i, "text": f"Đoạn số {i} về Python."} for i in range(20)],
        ensure_ascii=False,
    )
    batch2_ok = json.dumps(
        [{"id": i, "text": f"Đoạn số {i} về Python."} for i in range(20, 25)],
        ensure_ascii=False,
    )
    llm = FakeLLM(["corrupt json", batch1_ok, batch2_ok])

    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert warnings == []
    assert len(out) == 25
    assert len(llm.calls) == 3
    # Prompt của batch 2 có ngữ cảnh/tóm tắt từ batch 1
    assert "Đoạn số 19" in llm.calls[2][1] or "Python" in llm.calls[2][1]


def test_openai_compatible_llm_errors_and_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    client = OpenAICompatibleLLM(model="gpt-4o-mini")
    with pytest.raises(UserError) as exc_missing:
        client.complete("sys", "hello")
    assert exc_missing.value.message_vi

    monkeypatch.setenv("LLM_API_KEY", "test-key-123")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setattr("llm_client._sleep", lambda _s: None)

    # Timeout
    monkeypatch.setattr(
        requests,
        "post",
        MagicMock(side_effect=requests.Timeout("timed out")),
    )
    with pytest.raises(UserError):
        client.complete("sys", "hello")

    # Quota 429
    resp_429 = MagicMock()
    resp_429.status_code = 429
    resp_429.text = '{"error": {"code": "insufficient_quota"}}'
    resp_429.json.return_value = {"error": {"code": "insufficient_quota"}}
    monkeypatch.setattr(requests, "post", MagicMock(return_value=resp_429))
    with pytest.raises(UserError):
        client.complete("sys", "hello")

    # Malformed response
    resp_bad = MagicMock()
    resp_bad.status_code = 200
    resp_bad.json.return_value = {"choices": []}
    monkeypatch.setattr(requests, "post", MagicMock(return_value=resp_bad))
    with pytest.raises(UserError):
        client.complete("sys", "hello")

    # Valid response
    resp_ok = MagicMock()
    resp_ok.status_code = 200
    resp_ok.json.return_value = {"choices": [{"message": {"content": "Xin chào!"}}]}
    post_mock = MagicMock(return_value=resp_ok)
    monkeypatch.setattr(requests, "post", post_mock)
    assert client.complete("sys", "hello") == "Xin chào!"
    assert post_mock.call_args.args[0] == "https://example.invalid/v1/chat/completions"


def test_openai_compatible_llm_retries_transient_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.invalid/v1")
    clock = [100.0]
    sleeps: list[float] = []

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr("llm_client._monotonic", lambda: clock[0])
    monkeypatch.setattr("llm_client._sleep", fake_sleep)

    rate = MagicMock(status_code=429, headers={"retry-after": "3"})
    rate.json.return_value = {"error": {"code": "rate_limit_exceeded"}}
    ok = MagicMock(status_code=200, headers={})
    ok.json.return_value = {"choices": [{"message": {"content": "xin chào"}}]}
    post = MagicMock(side_effect=[requests.Timeout("t"), rate, ok])
    monkeypatch.setattr(requests, "post", post)

    assert OpenAICompatibleLLM().complete("s", "p") == "xin chào"
    assert post.call_count == 3
    assert sleeps[1] == 3.0  # tôn trọng Retry-After


def test_openai_compatible_llm_does_not_retry_insufficient_quota(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setattr("llm_client._sleep", lambda _s: None)
    quota = MagicMock(status_code=429, headers={})
    quota.json.return_value = {"error": {"code": "insufficient_quota"}}
    post = MagicMock(return_value=quota)
    monkeypatch.setattr(requests, "post", post)
    with pytest.raises(UserError):
        OpenAICompatibleLLM().complete("s", "p")
    assert post.call_count == 1


def test_openai_compatible_llm_request_interval_validation() -> None:
    assert OpenAICompatibleLLM().request_interval_s == 1.0
    assert OpenAICompatibleLLM(request_interval_s=0.0).request_interval_s == 0.0
    assert OpenAICompatibleLLM(request_interval_s=2.5).request_interval_s == 2.5

    for invalid in (-0.1, -5, float("nan"), float("inf"), float("-inf"), True):
        with pytest.raises(ValueError):
            OpenAICompatibleLLM(request_interval_s=invalid)  # type: ignore[arg-type]


def test_openai_compatible_llm_concurrent_pacing_and_nonblocking_post(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.invalid/v1")

    base_ts = 1000.0
    local_state = threading.local()
    data_lock = threading.Lock()
    send_timestamps: list[float] = []
    recorded_delays: list[float] = []

    slow_entered_post = threading.Event()
    allow_slow_finish = threading.Event()
    fast_workers_done = threading.Event()
    workers_barrier = threading.Barrier(3)

    def fake_monotonic() -> float:
        return base_ts

    def fake_sleep(seconds: float) -> None:
        local_state.slept = getattr(local_state, "slept", 0.0) + seconds
        with data_lock:
            recorded_delays.append(seconds)

    def fake_post(url: str, headers: dict[str, str], json: dict[str, object], timeout: float) -> MagicMock:
        del url, headers, timeout
        send_ts = base_ts + getattr(local_state, "slept", 0.0)
        with data_lock:
            send_timestamps.append(send_ts)
        tag = json["messages"][1]["content"]  # type: ignore[index]
        if tag == "slow":
            slow_entered_post.set()
            assert allow_slow_finish.wait(timeout=3.0), "slow thread timed out waiting to finish"
        resp = MagicMock(status_code=200, headers={})
        resp.json.return_value = {"choices": [{"message": {"content": f"ok:{tag}"}}]}
        return resp

    monkeypatch.setattr("llm_client._monotonic", fake_monotonic)
    monkeypatch.setattr("llm_client._sleep", fake_sleep)
    monkeypatch.setattr(requests, "post", fake_post)

    client_a = OpenAICompatibleLLM(model="model-a", request_interval_s=1.0)
    client_b = OpenAICompatibleLLM(model="model-b", request_interval_s=1.0)

    results: dict[str, str] = {}
    errors: list[BaseException] = []

    def run_slow() -> None:
        try:
            results["slow"] = client_a.complete("sys", "slow")
        except BaseException as exc:  # pragma: no cover - chẩn đoán nếu lỗi
            errors.append(exc)

    def run_fast(idx: int, client: OpenAICompatibleLLM) -> None:
        try:
            workers_barrier.wait(timeout=3.0)
            results[f"fast-{idx}"] = client.complete("sys", f"fast-{idx}")
        except BaseException as exc:  # pragma: no cover - chẩn đoán nếu lỗi
            errors.append(exc)

    slow_thread = threading.Thread(target=run_slow)
    slow_thread.start()
    assert slow_entered_post.wait(timeout=3.0)

    fast_threads = [
        threading.Thread(target=run_fast, args=(0, client_b)),
        threading.Thread(target=run_fast, args=(1, client_a)),
        threading.Thread(target=run_fast, args=(2, client_b)),
    ]
    for t in fast_threads:
        t.start()
    for t in fast_threads:
        t.join(timeout=3.0)
        assert not t.is_alive(), "fast thread blocked by slow requests.post"
    fast_workers_done.set()

    assert fast_workers_done.is_set()
    assert slow_thread.is_alive(), "slow thread should still be inside requests.post until released"
    allow_slow_finish.set()
    slow_thread.join(timeout=3.0)
    assert not slow_thread.is_alive()

    assert errors == []
    assert results == {
        "slow": "ok:slow",
        "fast-0": "ok:fast-0",
        "fast-1": "ok:fast-1",
        "fast-2": "ok:fast-2",
    }
    ordered = sorted(send_timestamps)
    assert ordered == [1000.0, 1001.0, 1002.0, 1003.0]
    for prev, curr in zip(ordered, ordered[1:]):
        assert curr - prev >= 1.0
    assert sorted(recorded_delays) == [1.0, 2.0, 3.0]


def test_openai_compatible_llm_lock_released_before_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.invalid/v1")

    llm_client._last_request_ts = 200.0
    first_in_sleep = threading.Event()
    allow_first_wake = threading.Event()
    local_state = threading.local()
    send_timestamps: list[float] = []
    data_lock = threading.Lock()
    errors: list[BaseException] = []

    def fake_monotonic() -> float:
        return 200.0

    def fake_sleep(seconds: float) -> None:
        local_state.slept = getattr(local_state, "slept", 0.0) + seconds
        if getattr(local_state, "is_first", False):
            first_in_sleep.set()
            assert allow_first_wake.wait(timeout=3.0)

    def fake_post(url: str, headers: dict[str, str], json: dict[str, object], timeout: float) -> MagicMock:
        del url, headers, json, timeout
        with data_lock:
            send_timestamps.append(200.0 + getattr(local_state, "slept", 0.0))
        resp = MagicMock(status_code=200, headers={})
        resp.json.return_value = {"choices": [{"message": {"content": "ok"}}]}
        return resp

    monkeypatch.setattr("llm_client._monotonic", fake_monotonic)
    monkeypatch.setattr("llm_client._sleep", fake_sleep)
    monkeypatch.setattr(requests, "post", fake_post)

    client = OpenAICompatibleLLM(request_interval_s=1.0)

    def run_first() -> None:
        local_state.is_first = True
        try:
            assert client.complete("s", "first") == "ok"
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    def run_second() -> None:
        local_state.is_first = False
        try:
            assert client.complete("s", "second") == "ok"
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    t1 = threading.Thread(target=run_first)
    t1.start()
    assert first_in_sleep.wait(timeout=3.0)

    t2 = threading.Thread(target=run_second)
    t2.start()
    t2.join(timeout=3.0)
    assert not t2.is_alive(), "second thread blocked while first thread was in _sleep"

    allow_first_wake.set()
    t1.join(timeout=3.0)
    assert not t1.is_alive()
    assert errors == []
    assert sorted(send_timestamps) == [201.0, 202.0]


def test_openai_compatible_llm_retries_reserve_new_slot_after_timeout_and_429(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.invalid/v1")

    clock = [500.0]
    events: list[tuple[str, float]] = []

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        assert not llm_client._rate_lock.locked(), "_rate_lock must not be held during _sleep"
        events.append(("sleep", seconds))
        clock[0] += seconds

    rate_short = MagicMock(status_code=429, headers={"retry-after": "1"})
    rate_short.json.return_value = {"error": {"code": "rate_limit_exceeded"}}
    rate_long = MagicMock(status_code=429, headers={"retry-after": "4"})
    rate_long.json.return_value = {"error": {"code": "rate_limit_exceeded"}}
    ok = MagicMock(status_code=200, headers={})
    ok.json.return_value = {"choices": [{"message": {"content": "thành công"}}]}
    outcomes: list[object] = [requests.Timeout("t"), rate_short, rate_long, ok]
    post_idx = [0]

    def fake_post(url: str, headers: dict[str, str], json: dict[str, object], timeout: float) -> MagicMock:
        del url, headers, json, timeout
        assert not llm_client._rate_lock.locked(), "_rate_lock must not be held during requests.post"
        events.append(("post", clock[0]))
        outcome = outcomes[post_idx[0]]
        post_idx[0] += 1
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome  # type: ignore[return-value]

    monkeypatch.setattr("llm_client._monotonic", fake_monotonic)
    monkeypatch.setattr("llm_client._sleep", fake_sleep)
    monkeypatch.setattr(requests, "post", fake_post)

    client = OpenAICompatibleLLM(request_interval_s=2.5)
    assert client.complete("s", "p") == "thành công"

    post_times = [val for kind, val in events if kind == "post"]
    assert post_times == [500.0, 502.5, 505.0, 509.0]
    for prev, curr in zip(post_times, post_times[1:]):
        assert curr - prev >= 2.5
    assert post_times[3] - post_times[2] == 4.0  # tôn trọng Retry-After: 4
    assert events == [
        ("post", 500.0),
        ("sleep", 2.0),  # backoff timeout
        ("sleep", 0.5),  # đặt slot mới tại 502.5
        ("post", 502.5),
        ("sleep", 1.0),  # Retry-After: 1
        ("sleep", 1.5),  # đặt slot mới tại 505.0
        ("post", 505.0),
        ("sleep", 4.0),  # Retry-After: 4
        ("post", 509.0),
    ]


def test_openai_compatible_llm_retry_after_429_respects_intervening_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.invalid/v1")

    clock = [100.0]
    sleeps: list[float] = []
    post_times: list[float] = []

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds
        # Trong lúc luồng này ngủ chờ Retry-After=3, luồng khác đã đặt slot tại 104.5.
        if seconds == 3.0:
            llm_client._last_request_ts = 104.5

    rate = MagicMock(status_code=429, headers={"retry-after": "3"})
    rate.json.return_value = {"error": {"code": "rate_limit_exceeded"}}
    ok = MagicMock(status_code=200, headers={})
    ok.json.return_value = {"choices": [{"message": {"content": "ok"}}]}
    outcomes = [rate, ok]

    def fake_post(url: str, headers: dict[str, str], json: dict[str, object], timeout: float) -> MagicMock:
        del url, headers, json, timeout
        post_times.append(clock[0])
        return outcomes.pop(0)

    monkeypatch.setattr("llm_client._monotonic", fake_monotonic)
    monkeypatch.setattr("llm_client._sleep", fake_sleep)
    monkeypatch.setattr(requests, "post", fake_post)

    assert OpenAICompatibleLLM(request_interval_s=1.0).complete("s", "p") == "ok"
    assert sleeps == [3.0, 2.5]
    assert post_times == [100.0, 105.5]


def test_flow1_noisy_segment_excluded_even_when_filter_disabled_and_logged_safely(
    caplog: pytest.LogCaptureFixture,
) -> None:
    cfg = load_config()
    cfg.llm.filter_low_confidence = False

    secret_noise = "NOI_DUNG_NHIEU_BI_MAT_XYZ"
    segs = [
        Segment(
            id=0,
            start=0.0,
            end=2.5,
            text=secret_noise,
            words=[Word(start=0.0, end=1.0, text=secret_noise, probability=0.15)],
            avg_logprob=-1.2,
            no_speech_prob=0.85,
        ),
        Segment(
            id=1,
            start=2.5,
            end=5.0,
            text="Đoạn bình thường về pai thon.",
            words=[Word(start=2.5, end=3.0, text="Đoạn", probability=0.92)],
            avg_logprob=-0.25,
            no_speech_prob=0.1,
        ),
        # Biên: no_speech_prob > 0.6 nhưng avg_logprob == -0.7 (không < -0.7) -> không phải nhiễu
        Segment(
            id=2,
            start=5.0,
            end=7.0,
            text="Đoạn biên vẫn gửi được.",
            avg_logprob=-0.7,
            no_speech_prob=0.8,
        ),
    ]
    llm = FakeLLM(
        [
            json.dumps(
                [
                    {"id": 1, "text": "Đoạn bình thường về Python."},
                    {"id": 2, "text": "Đoạn biên vẫn gửi được."},
                ],
                ensure_ascii=False,
            )
        ]
    )

    with caplog.at_level(logging.WARNING):
        out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert len(llm.calls) == 1
    combined_prompt = llm.calls[0][0] + "\n" + llm.calls[0][1]
    assert secret_noise not in combined_prompt
    assert out[0].text == secret_noise
    assert out[0].avg_logprob == -1.2
    assert out[0].no_speech_prob == 0.85
    assert out[1].text == "Đoạn bình thường về Python."
    assert out[1].avg_logprob == -0.25
    assert out[1].no_speech_prob == 0.1
    assert out[2].text == "Đoạn biên vẫn gửi được."
    assert any("id=0" in w and "0.00" in w and "2.50" in w for w in warnings)
    assert "id=0" in caplog.text
    assert secret_noise not in caplog.text


def test_flow1_backward_compat_missing_segment_confidence_filters_by_word_prob() -> None:
    cfg = load_config()
    assert cfg.llm.filter_low_confidence is True

    segs = [
        # Segment cũ thiếu avg_logprob và no_speech_prob, toàn từ tin cậy cao -> bỏ qua
        Segment(
            id=0,
            start=0.0,
            end=2.0,
            text="Đoạn cũ tin cậy cao.",
            words=[Word(start=0.0, end=0.8, text="Đoạn", probability=0.91)],
        ),
        # Segment cũ thiếu avg_logprob/no_speech_prob, có 1 từ prob < 0.5 -> gửi LLM
        Segment(
            id=1,
            start=2.0,
            end=4.5,
            text="Đoạn cũ lỗi pai thon.",
            words=[
                Word(start=2.0, end=2.5, text="Đoạn", probability=0.95),
                Word(start=2.5, end=3.2, text="pai", probability=0.35),
            ],
        ),
    ]
    llm = FakeLLM([json.dumps([{"id": 1, "text": "Đoạn cũ lỗi Python."}], ensure_ascii=False)])

    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert warnings == []
    assert len(llm.calls) == 1
    assert "Đoạn cũ tin cậy cao." not in llm.calls[0][1]
    assert "Đoạn cũ lỗi pai thon." in llm.calls[0][1]
    assert out[0].text == "Đoạn cũ tin cậy cao."
    assert out[0].avg_logprob is None and out[0].no_speech_prob is None
    assert out[1].text == "Đoạn cũ lỗi Python."


def test_flow1_skips_llm_when_all_high_confidence_or_disabled(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # 1. Mọi segment đạt ngưỡng -> không gọi LLM
    cfg = load_config()
    high_conf_segs = [
        Segment(
            id=0,
            start=0.0,
            end=2.0,
            text="Câu chuẩn thứ nhất.",
            words=[Word(start=0.0, end=0.5, text="Câu", probability=0.9)],
            avg_logprob=-0.2,
            no_speech_prob=0.05,
        ),
        Segment(
            id=1,
            start=2.0,
            end=4.0,
            text="Câu chuẩn thứ hai.",
            words=[Word(start=2.0, end=2.5, text="Câu", probability=0.85)],
            avg_logprob=-0.7,  # == ngưỡng, không < -0.7
            no_speech_prob=0.1,
        ),
    ]
    llm_unused = FakeLLM([RuntimeError("Không được phép gọi LLM")])
    out, warnings = run_flow1(high_conf_segs, _sample_terms(), llm_unused, cfg)
    assert len(llm_unused.calls) == 0
    assert warnings == []
    assert [s.text for s in out] == ["Câu chuẩn thứ nhất.", "Câu chuẩn thứ hai."]
    assert [s.avg_logprob for s in out] == [-0.2, -0.7]
    assert [s.no_speech_prob for s in out] == [0.05, 0.1]

    # 2. enable_flow1=False: vẫn phân loại nhiễu để phát warning/log, không gọi LLM, bảo toàn trường
    cfg_disabled = load_config()
    cfg_disabled.llm.enable_flow1 = False
    secret = "BAI_GIANG_KHI_TAT_FLOW1"
    segs_with_noise = [
        Segment(
            id=0,
            start=0.0,
            end=1.5,
            text=secret,
            avg_logprob=-1.0,
            no_speech_prob=0.9,
        ),
        Segment(
            id=1,
            start=1.5,
            end=3.0,
            text="Đoạn nghi ngờ không sửa.",
            words=[Word(start=1.5, end=2.0, text="Đoạn", probability=0.2)],
            avg_logprob=-0.9,
            no_speech_prob=0.1,
        ),
    ]
    llm_disabled = FakeLLM([RuntimeError("Không được phép gọi LLM khi tắt flow1")])
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        out_dis, warns_dis = run_flow1(segs_with_noise, _sample_terms(), llm_disabled, cfg_disabled)

    assert len(llm_disabled.calls) == 0
    assert out_dis[0].text == secret
    assert out_dis[0].avg_logprob == -1.0 and out_dis[0].no_speech_prob == 0.9
    assert out_dis[1].text == "Đoạn nghi ngờ không sửa."
    assert out_dis[1].avg_logprob == -0.9 and out_dis[1].no_speech_prob == 0.1
    assert any("id=0" in w and "0.00" in w and "1.50" in w for w in warns_dis)
    assert "id=0" in caplog.text
    assert secret not in caplog.text


def test_flow1_clusters_with_bridge_context_and_ignores_returned_bridge_id() -> None:
    cfg = load_config()
    segs = [
        Segment(
            id=0,
            start=0.0,
            end=2.0,
            text="Đoạn không liên quan đầu.",
            words=[Word(start=0.0, end=0.5, text="Đoạn", probability=0.95)],
            avg_logprob=-0.1,
            no_speech_prob=0.05,
        ),
        Segment(
            id=1,
            start=2.0,
            end=4.0,
            text="Ta dùng pai thon cho bài toán.",
            words=[Word(start=2.0, end=2.5, text="pai", probability=0.35)],
            avg_logprob=-0.5,
            no_speech_prob=0.05,
        ),
        Segment(
            id=2,
            start=4.0,
            end=6.0,
            text="Cầu nối một giữ nguyên.",
            words=[Word(start=4.0, end=4.5, text="Cầu", probability=0.95)],
            avg_logprob=-0.2,
            no_speech_prob=0.05,
        ),
        Segment(
            id=3,
            start=6.0,
            end=8.0,
            text="Cầu nối hai giữ nguyên.",
            words=[Word(start=6.0, end=6.5, text="Cầu", probability=0.92)],
            avg_logprob=-0.25,
            no_speech_prob=0.05,
        ),
        Segment(
            id=4,
            start=8.0,
            end=10.0,
            text="Để gọi ây pi ai nhanh hơn.",
            words=[Word(start=8.0, end=8.5, text="ây", probability=0.9)],
            avg_logprob=-0.85,  # avg_logprob < -0.7 (no_speech_prob thấp) -> nghi ngờ
            no_speech_prob=0.1,
        ),
        Segment(
            id=5,
            start=10.0,
            end=12.0,
            text="Đoạn tin cậy cao cuối.",
            words=[Word(start=10.0, end=10.5, text="Đoạn", probability=0.95)],
            avg_logprob=-0.15,
            no_speech_prob=0.05,
        ),
    ]
    # LLM cố tình trả thêm cả id=2 (cầu nối) với văn bản bị sửa -> phải bị bỏ qua, không fail batch
    llm = FakeLLM(
        [
            json.dumps(
                [
                    {"id": 1, "text": "Ta dùng Python cho bài toán."},
                    {"id": 2, "text": "Cầu nối một đã bị LLM sửa sai!"},
                    {"id": 4, "text": "Để gọi API nhanh hơn."},
                ],
                ensure_ascii=False,
            )
        ]
    )

    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert len(llm.calls) == 1
    user_prompt = llm.calls[0][1]
    assert "Đoạn không liên quan đầu." not in user_prompt
    assert "Đoạn tin cậy cao cuối." not in user_prompt
    # Cầu nối nằm trong block ngữ cảnh chỉ đọc kèm id, KHÔNG nằm trong JSON đầu vào
    assert "id=2" in user_prompt and "Cầu nối một giữ nguyên." in user_prompt
    assert "id=3" in user_prompt and "Cầu nối hai giữ nguyên." in user_prompt
    input_marker = "Các đoạn cần hiệu đính"
    json_part = user_prompt[user_prompt.find("[", user_prompt.find(input_marker)) :]
    sent_items = json.loads(json_part)
    assert [it["id"] for it in sent_items] == [1, 4]

    # Cầu nối không bị sửa; các đoạn target hợp lệ được cập nhật; batch không bị fail
    assert warnings == []
    assert [s.text for s in out] == [
        "Đoạn không liên quan đầu.",
        "Ta dùng Python cho bài toán.",
        "Cầu nối một giữ nguyên.",
        "Cầu nối hai giữ nguyên.",
        "Để gọi API nhanh hơn.",
        "Đoạn tin cậy cao cuối.",
    ]


def test_flow1_does_not_bridge_across_three_high_conf_or_noisy_segments() -> None:
    cfg = load_config()
    segs = [
        Segment(id=0, start=0.0, end=1.0, text="Nghi ngờ không.", avg_logprob=-0.9, no_speech_prob=0.1),
        Segment(id=1, start=1.0, end=2.0, text="Tin cậy một.", avg_logprob=-0.2, no_speech_prob=0.1),
        Segment(id=2, start=2.0, end=3.0, text="Tin cậy hai.", avg_logprob=-0.2, no_speech_prob=0.1),
        Segment(id=3, start=3.0, end=4.0, text="Tin cậy ba.", avg_logprob=-0.2, no_speech_prob=0.1),
        Segment(id=4, start=4.0, end=5.0, text="Nghi ngờ bốn.", avg_logprob=-0.9, no_speech_prob=0.1),
        Segment(id=5, start=5.0, end=6.0, text="NHIEU_BI_MAT", avg_logprob=-1.2, no_speech_prob=0.85),
        Segment(id=6, start=6.0, end=7.0, text="Nghi ngờ sáu.", avg_logprob=-0.9, no_speech_prob=0.1),
    ]
    llm = FakeLLM(
        [
            json.dumps(
                [
                    {"id": 0, "text": "Nghi ngờ không!"},
                    {"id": 4, "text": "Nghi ngờ bốn!"},
                    {"id": 6, "text": "Nghi ngờ sáu!"},
                ],
                ensure_ascii=False,
            )
        ]
    )

    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    all_prompts = "\n".join(p for _, p in llm.calls)
    assert "Tin cậy một." not in all_prompts
    assert "Tin cậy hai." not in all_prompts
    assert "Tin cậy ba." not in all_prompts
    assert "NHIEU_BI_MAT" not in all_prompts
    assert out[0].text == "Nghi ngờ không!"
    assert out[4].text == "Nghi ngờ bốn!"
    assert out[6].text == "Nghi ngờ sáu!"
    assert out[5].text == "NHIEU_BI_MAT"
    assert any("id=5" in w for w in warnings)


def test_flow1_partial_merge_and_fallback_per_segment() -> None:
    cfg = load_config()
    cfg.llm.max_retries = 1
    words_0 = [Word(start=0.0, end=0.5, text="Câu", probability=0.3)]
    words_1 = [Word(start=2.0, end=2.5, text="Một", probability=0.3)]
    words_2 = [Word(start=4.0, end=4.5, text="Câu", probability=0.3)]
    segs = [
        Segment(
            id=0,
            start=0.0,
            end=2.0,
            text="Câu đầu về pai thon",
            words=words_0,
            avg_logprob=-0.9,
            no_speech_prob=0.1,
        ),
        Segment(
            id=1,
            start=2.0,
            end=4.0,
            text="Một hai ba bốn năm sáu bảy tám chín mười.",
            words=words_1,
            avg_logprob=-0.9,
            no_speech_prob=0.1,
        ),
        Segment(
            id=2,
            start=4.0,
            end=6.0,
            text="Câu cuối về ây pi ai",
            words=words_2,
            avg_logprob=-0.9,
            no_speech_prob=0.1,
        ),
    ]
    # Trả về: id=0 hợp lệ, id=1 lệch quá giới hạn số từ (13 từ), id=2 bị thiếu ở phản hồi LLM
    reply = json.dumps(
        [
            {"id": 0, "text": "Câu đầu về Python."},
            {"id": 1, "text": "Một hai ba bốn năm sáu bảy tám chín mười thêm ba từ."},
        ],
        ensure_ascii=False,
    )
    # Kiểm tra validate_batch vẫn trả về lỗi cho riêng id=1, id=2 (và extra id nếu có) nhưng không gắn lỗi cho id=0
    direct_errors = validate_batch(
        segs,
        json.loads(reply) + [{"id": 99, "text": "dư thừa"}],
        _sample_terms(),
    )
    assert 0 not in direct_errors
    assert 1 in direct_errors and 2 in direct_errors and 99 in direct_errors

    llm = FakeLLM([reply, reply])
    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert len(llm.calls) == 2
    assert out[0].text == "Câu đầu về Python."
    assert out[0].start == 0.0 and out[0].end == 2.0 and out[0].words == words_0
    assert out[0].avg_logprob == -0.9 and out[0].no_speech_prob == 0.1
    assert out[1].text == segs[1].text
    assert out[1].avg_logprob == -0.9 and out[1].no_speech_prob == 0.1
    assert out[2].text == segs[2].text
    assert any("id=1" in w for w in warnings)
    assert any("id=2" in w for w in warnings)


def test_flow1_system_prompt_forbids_deleting_fillers_or_rewriting() -> None:
    cfg = load_config()
    segs = [Segment(id=0, start=0.0, end=2.0, text="Ờ thì bài học hôm nay", avg_logprob=-0.9, no_speech_prob=0.1)]
    llm = FakeLLM([json.dumps([{"id": 0, "text": "Ờ thì bài học hôm nay."}], ensure_ascii=False)])

    run_flow1(segs, _sample_terms(), llm, cfg)

    sys_prompt = llm.calls[0][0].lower()
    assert "luồng 1" in sys_prompt
    assert "từ đệm" in sys_prompt or "từ nối" in sys_prompt
    assert "không" in sys_prompt and "viết lại" in sys_prompt


def test_flow1_duplicate_target_id_falls_back_while_valid_target_and_extra_id_ignored() -> None:
    cfg = load_config()
    cfg.llm.max_retries = 0
    segs = [
        Segment(id=10, start=0.0, end=2.0, text="Đoạn mười pai thon.", avg_logprob=-0.9, no_speech_prob=0.1),
        Segment(id=11, start=2.0, end=4.0, text="Đoạn mười một giữ nguyên.", avg_logprob=-0.2, no_speech_prob=0.1),
        Segment(id=12, start=4.0, end=6.0, text="Đoạn mười hai ây pi ai.", avg_logprob=-0.9, no_speech_prob=0.1),
    ]
    # id=10 lặp lại, id=11 cầu nối trả về dư, id=999 dư bất ngờ, id=12 hợp lệ
    reply = json.dumps(
        [
            {"id": 10, "text": "Đoạn mười Python."},
            {"id": 10, "text": "Đoạn mười Python lần hai."},
            {"id": 11, "text": "Cầu nối bị sửa sai."},
            {"id": 999, "text": "ID lạ"},
            {"id": 12, "text": "Đoạn mười hai API."},
        ],
        ensure_ascii=False,
    )
    llm = FakeLLM([reply])
    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert len(llm.calls) == 1
    assert out[0].text == "Đoạn mười pai thon."
    assert out[1].text == "Đoạn mười một giữ nguyên."
    assert out[2].text == "Đoạn mười hai API."
    assert any("id=10" in w for w in warnings)
    assert any("999" in w for w in warnings)
    assert not any("11" in w for w in warnings)


def test_flow1_oversized_bridged_cluster_splits_cleanly_across_batches() -> None:
    cfg = load_config()
    # 22 cặp (nghi ngờ + 1 cầu nối tin cậy cao) = 44 segments, vượt _BATCH_MAX_SEGMENTS=20
    segs: list[Segment] = []
    for i in range(44):
        is_even = i % 2 == 0
        segs.append(
            Segment(
                id=i,
                start=float(i),
                end=float(i) + 0.9,
                text=f"Đoạn {i} {'nghi ngờ' if is_even else 'cầu nối'}.",
                avg_logprob=-0.9 if is_even else -0.2,
                no_speech_prob=0.1,
            )
        )

    batch1_reply = json.dumps(
        [{"id": i, "text": f"Đoạn {i} đã sửa."} for i in range(0, 40, 2)],
        ensure_ascii=False,
    )
    batch2_reply = json.dumps(
        [{"id": i, "text": f"Đoạn {i} đã sửa."} for i in range(40, 44, 2)],
        ensure_ascii=False,
    )
    llm = FakeLLM([batch1_reply, batch2_reply])

    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert warnings == []
    assert len(llm.calls) == 2
    # Đoạn cầu nối giữa ranh giới 2 batch (id=39) có thể xuất hiện ở ngữ cảnh liền trước của batch 2
    assert "id=39" in llm.calls[1][1]
    for i in range(44):
        if i % 2 == 0:
            assert out[i].text == f"Đoạn {i} đã sửa."
        else:
            assert out[i].text == f"Đoạn {i} cầu nối."


def test_low_prob_min_ratio_filters_isolated_filler_word() -> None:
    from llm_postprocess import _is_suspect_segment
    from schemas import Word

    cfg = load_config()
    cfg.asr.low_prob_threshold = 0.5
    cfg.asr.low_prob_min_ratio = 0.10

    # 1 weak word out of 12 (8.3% < 10%) with good avg_logprob -> NOT suspect
    words_one_weak = [Word(text=f"w{i}", start=i * 0.2, end=(i + 1) * 0.2, probability=0.95) for i in range(12)]
    words_one_weak[3] = Word(text="thì", start=0.6, end=0.8, probability=0.3)
    seg_good = Segment(id=0, start=0.0, end=2.4, text=" ".join(w.text for w in words_one_weak), words=words_one_weak, avg_logprob=-0.2)
    assert _is_suspect_segment(seg_good, cfg) is False

    # 2 weak words out of 12 (16.7% >= 10%) -> suspect
    words_two_weak = list(words_one_weak)
    words_two_weak[7] = Word(text="cái", start=1.4, end=1.6, probability=0.2)
    seg_bad = Segment(id=1, start=2.4, end=4.8, text=" ".join(w.text for w in words_two_weak), words=words_two_weak, avg_logprob=-0.2)
    assert _is_suspect_segment(seg_bad, cfg) is True

    # ratio 0.0 keeps legacy any-single-word behavior
    cfg.asr.low_prob_min_ratio = 0.0
    assert _is_suspect_segment(seg_good, cfg) is True
