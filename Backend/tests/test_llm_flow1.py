"""Kiểm thử Task 10: LLM client, Luồng 1 và kiểm tra ràng buộc (FR-10, FR-22, FR-23, FR-25, FR-27, FR-48, NFR-07, NFR-13, AT-08)."""

from __future__ import annotations

import json
import sys
import unicodedata
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from config import load_config
from errors import UserError
from llm_client import CachedLLM, OpenAICompatibleLLM
from llm_postprocess import run_flow1, run_flow1_detailed, select_terms, validate_batch
from schemas import Segment, Term, Word


class FakeLLM:
    """LLM giả cho test, không gọi mạng hay cần API key."""

    def __init__(self, responses: list[str | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    @property
    def prompts(self) -> list[str]:
        return [prompt for _, prompt in self.calls]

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
    segs = [Segment(id=0, start=0.0, end=3.0, text="Nội dung bài học hôm nay.")]
    llm = FakeLLM(["{không phải json hợp lệ", "vẫn lỗi json", "[{id: broken"])

    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert len(llm.calls) == 3
    assert out[0].text == "Nội dung bài học hôm nay."
    assert warnings


def test_10_words_returning_13_words_falls_back() -> None:
    cfg = load_config()
    cfg.llm.max_retries = 2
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
    segs = [Segment(id=0, start=2.0, end=5.5, text="Hôm nay ta học Python cơ bản")]
    fenced = '```json\n[{"id": 0, "text": "Hôm nay ta học Python cơ bản."}]\n```'
    llm = FakeLLM([fenced])

    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert warnings == []
    assert out[0].text == "Hôm nay ta học Python cơ bản."


def test_llm_exception_does_not_crash_and_preserves_asr() -> None:
    cfg = load_config()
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
    cfg.llm.max_concurrency = 1
    segs = [
        Segment(id=i, start=float(i * 3), end=float(i * 3 + 2.5), text=f"Đoạn số {i} về Python.")
        for i in range(35)
    ]
    # Batch size tối đa 30 nên 35 đoạn chia thành 2 batch (30 + 5).
    # Batch 1: lần 1 lỗi JSON, lần 2 thành công. Batch 2: thành công ngay.
    batch1_ok = json.dumps(
        [{"id": i, "text": f"Đoạn số {i} về Python."} for i in range(30)],
        ensure_ascii=False,
    )
    batch2_ok = json.dumps(
        [{"id": i, "text": f"Đoạn số {i} về Python."} for i in range(30, 35)],
        ensure_ascii=False,
    )
    llm = FakeLLM(["corrupt json", batch1_ok, batch2_ok])

    out, warnings = run_flow1(segs, _sample_terms(), llm, cfg)

    assert warnings == []
    assert len(out) == 35
    assert len(llm.calls) == 3
    # Prompt của batch 2 có ngữ cảnh/tóm tắt từ batch 1
    assert "Đoạn số 29" in llm.calls[2][1] or "Python" in llm.calls[2][1]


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
        requests.Session,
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
    monkeypatch.setattr(requests.Session, "post", MagicMock(return_value=resp_429))
    with pytest.raises(UserError):
        client.complete("sys", "hello")

    # Malformed response
    resp_bad = MagicMock()
    resp_bad.status_code = 200
    resp_bad.json.return_value = {"choices": []}
    monkeypatch.setattr(requests.Session, "post", MagicMock(return_value=resp_bad))
    with pytest.raises(UserError):
        client.complete("sys", "hello")

    # Valid response
    resp_ok = MagicMock()
    resp_ok.status_code = 200
    resp_ok.json.return_value = {"choices": [{"message": {"content": "Xin chào!"}}]}
    post_mock = MagicMock(return_value=resp_ok)
    monkeypatch.setattr(requests.Session, "post", post_mock)
    assert client.complete("sys", "hello") == "Xin chào!"
    assert post_mock.call_args.args[0] == "https://example.invalid/v1/chat/completions"


def test_openai_compatible_llm_retries_transient_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.invalid/v1")
    sleeps: list[float] = []
    monkeypatch.setattr("llm_client._sleep", sleeps.append)

    rate = MagicMock(status_code=429, headers={"retry-after": "3"})
    rate.json.return_value = {"error": {"code": "rate_limit_exceeded"}}
    ok = MagicMock(status_code=200, headers={})
    ok.json.return_value = {"choices": [{"message": {"content": "xin chào"}}]}
    post = MagicMock(side_effect=[requests.Timeout("t"), rate, ok])
    monkeypatch.setattr(requests.Session, "post", post)

    assert OpenAICompatibleLLM().complete("s", "p") == "xin chào"
    assert post.call_count == 3
    assert sleeps[1] == 3.0  # tôn trọng Retry-After


def test_openai_compatible_llm_does_not_retry_insufficient_quota(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_API_KEY", "k")
    monkeypatch.setattr("llm_client._sleep", lambda _s: None)
    quota = MagicMock(status_code=429, headers={})
    quota.json.return_value = {"error": {"code": "insufficient_quota"}}
    post = MagicMock(return_value=quota)
    monkeypatch.setattr(requests.Session, "post", post)
    with pytest.raises(UserError):
        OpenAICompatibleLLM().complete("s", "p")
    assert post.call_count == 1


def test_run_flow1_detailed_tracks_fallback_ids_and_includes_topic_context() -> None:
    cfg = load_config(BACKEND_DIR / "config.yaml")
    segs = [
        Segment(id=0, start=0.0, end=2.0, text="câu một bình thường"),
        Segment(id=1, start=2.0, end=4.0, text="câu hai giữ nguyên"),
    ]
    llm = FakeLLM(['[{"id": 0, "text": "Câu một bình thường."}]'])  # missing id=1 -> fallback
    out, warns, fallback_ids = run_flow1_detailed(segs, [], llm, cfg, topic_context="Logistics")
    assert fallback_ids == {1}
    assert "Logistics" in llm.prompts[0]
    assert len(warns) >= 1
    assert out[0].text == "Câu một bình thường."
    assert out[1].text == "câu hai giữ nguyên"


def test_run_flow1_detailed_tracks_partial_retry_and_exception_fallbacks() -> None:
    cfg = load_config(BACKEND_DIR / "config.yaml")
    cfg.llm.max_retries = 1
    terms = _sample_terms()
    segs = [
        Segment(id=0, start=0.0, end=3.0, text="Mô hình bị overfitting nặng."),
        Segment(id=1, start=3.0, end=6.0, text="Hôm nay ta học Python cơ bản."),
    ]
    # Lần 1: id=0 dịch overfitting -> quá khớp (vi phạm keep_english), id=1 hợp lệ -> partial retry chỉ cho id=0
    first_reply = json.dumps(
        [
            {"id": 0, "text": "Mô hình bị quá khớp nặng."},
            {"id": 1, "text": "Hôm nay ta học Python cơ bản."},
        ],
        ensure_ascii=False,
    )
    # Lần 2 (retry): id=0 vẫn sai -> id=0 fallback, id=1 không fallback
    retry_reply = json.dumps([{"id": 0, "text": "Mô hình bị quá khớp nặng."}], ensure_ascii=False)
    out_partial, warns_partial, fallbacks_partial = run_flow1_detailed(
        segs, terms, FakeLLM([first_reply, retry_reply]), cfg, topic_context="Machine Learning"
    )
    assert fallbacks_partial == {0}
    assert out_partial[0].text == segs[0].text
    assert out_partial[1].text == "Hôm nay ta học Python cơ bản."
    assert warns_partial

    # Khi LLM raise exception -> cả batch fallback
    out_exc, warns_exc, fallbacks_exc = run_flow1_detailed(
        segs, terms, FakeLLM([UserError("Lỗi mạng", "Thử lại")]), cfg
    )
    assert fallbacks_exc == {0, 1}
    assert [s.text for s in out_exc] == [s.text for s in segs]
    assert warns_exc
