"""Kiểm thử keep-alive session và reasoning_effort cho OpenAICompatibleLLM."""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import requests

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from errors import UserError
from llm_client import CachedLLM, ModelCooldowns, OpenAICompatibleLLM, _supports_reasoning


class _FakePostRecorder:
    def __init__(self) -> None:
        self.sessions: list[requests.Session] = []
        self.payloads: list[dict[str, Any]] = []
        self.calls: list[tuple[requests.Session, dict[str, Any]]] = []
        self._queue: list[SimpleNamespace] = []

    def queue(
        self,
        status_code: int,
        body: str | dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        if body is None:
            if 200 <= status_code < 300:
                data: Any = {"choices": [{"message": {"content": "ok"}}]}
                text = json.dumps(data)
            else:
                data = None
                text = ""
        elif isinstance(body, dict):
            data = body
            text = json.dumps(body)
        else:
            text = body
            try:
                data = json.loads(body)
            except ValueError:
                data = None

        def _json(parsed: Any = data) -> Any:
            if parsed is None:
                raise ValueError("No JSON body")
            return parsed

        resp = SimpleNamespace(
            status_code=status_code,
            text=text,
            headers=requests.structures.CaseInsensitiveDict(headers or {}),
            json=_json,
        )
        self._queue.append(resp)

    def next_response(self) -> SimpleNamespace:
        if not self._queue:
            self.queue(200)
        return self._queue.pop(0)


@pytest.fixture
def fake_post(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> _FakePostRecorder:
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.invalid/v1")
    if "slept" not in request.fixturenames:
        monkeypatch.setattr(time, "sleep", lambda _s: None)

    recorder = _FakePostRecorder()

    def _post(
        session: requests.Session,
        url: str,
        headers: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
        timeout: float | None = None,
        **kwargs: Any,
    ) -> SimpleNamespace:
        payload_copy = dict(json or {})
        recorder.sessions.append(session)
        recorder.payloads.append(payload_copy)
        recorder.calls.append((session, payload_copy))
        return recorder.next_response()

    monkeypatch.setattr(requests.Session, "post", _post)
    return recorder


@pytest.fixture
def slept(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    recorded: list[float] = []
    monkeypatch.setattr(time, "sleep", recorded.append)
    return recorded


def make_llm(model: str = "gpt-4o-mini", **kw: Any) -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(model=model, **kw)


def fb(**kw: Any) -> OpenAICompatibleLLM:
    return make_llm("a", fallback_models=["b"], **kw)


def test_effort_only_for_reasoning_models(fake_post: _FakePostRecorder) -> None:
    make_llm("openai/gpt-oss-120b", reasoning_effort="low").complete("s", "p")
    make_llm("plain-model", reasoning_effort="low").complete("s", "p")
    assert fake_post.payloads[0]["reasoning_effort"] == "low"
    assert "reasoning_effort" not in fake_post.payloads[1]


def test_400_on_effort_retries_once_without_it(fake_post: _FakePostRecorder) -> None:
    fake_post.queue(400, body="unsupported reasoning_effort")
    fake_post.queue(200)
    make_llm("openai/gpt-oss-120b", reasoning_effort="low").complete("s", "p")
    assert len(fake_post.payloads) == 2
    assert "reasoning_effort" not in fake_post.payloads[1]


def test_unrelated_400_does_not_retry(fake_post: _FakePostRecorder) -> None:
    fake_post.queue(400, body="invalid syntax in prompt")
    with pytest.raises(UserError):
        make_llm("openai/gpt-oss-120b", reasoning_effort="low").complete("s", "p")
    assert len(fake_post.payloads) == 1


def test_400_on_effort_only_retries_once(fake_post: _FakePostRecorder) -> None:
    fake_post.queue(400, body="unsupported reasoning_effort")
    fake_post.queue(400, body="still failing reasoning_effort")
    with pytest.raises(UserError):
        make_llm("openai/gpt-oss-120b", reasoning_effort="low").complete("s", "p")
    assert len(fake_post.payloads) == 2
    assert "reasoning_effort" not in fake_post.payloads[1]


def test_session_reused_within_thread(fake_post: _FakePostRecorder) -> None:
    llm = make_llm("m")
    llm.complete("s", "p")
    llm.complete("s", "p")
    assert fake_post.sessions[0] is fake_post.sessions[1]


def test_session_isolated_across_threads(fake_post: _FakePostRecorder) -> None:
    llm = make_llm("m")
    llm.complete("s", "p")

    err: list[BaseException] = []

    def _worker() -> None:
        try:
            llm.complete("s", "p")
        except BaseException as exc:  # pragma: no cover - diagnostic only
            err.append(exc)

    t = threading.Thread(target=_worker)
    t.start()
    t.join()
    assert not err
    assert len(fake_post.sessions) == 2
    assert fake_post.sessions[0] is not fake_post.sessions[1]


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("openai/gpt-oss-120b", True),
        ("o1-mini", True),
        ("openai/o3-mini", True),
        ("O4-Mini", True),
        ("qwq-32b", True),
        ("deepseek/deepseek-r1", True),
        ("qwen/qwen3-32b", True),
        ("gpt-4o-mini", False),
        ("llama-3.3-70b", False),
    ],
)
def test_supports_reasoning_tokens(model: str, expected: bool) -> None:
    assert _supports_reasoning(model) is expected


def test_400_json_error_on_effort_retries_once(fake_post: _FakePostRecorder) -> None:
    fake_post.queue(400, body={"error": {"message": "Unknown parameter: REASONING_EFFORT"}})
    fake_post.queue(200)
    make_llm("qwen3-32b", reasoning_effort="medium").complete("s", "p")
    assert len(fake_post.payloads) == 2
    assert fake_post.payloads[0]["reasoning_effort"] == "medium"
    assert "reasoning_effort" not in fake_post.payloads[1]


def test_429_switches_without_sleep(fake_post: _FakePostRecorder, slept: list[float]) -> None:
    fake_post.queue(429)
    fake_post.queue(200)
    fb().complete("s", "p")
    assert [p["model"] for p in fake_post.payloads] == ["a", "b"]
    assert slept == []


def test_cooldown_shared_between_clients(fake_post: _FakePostRecorder) -> None:
    cd = ModelCooldowns()
    fake_post.queue(429)
    fake_post.queue(200)
    fake_post.queue(200)
    fb(cooldowns=cd).complete("s", "p")
    fb(cooldowns=cd).complete("s", "p")
    assert fake_post.payloads[-1]["model"] == "b"


def test_404_moves_to_fallback(fake_post: _FakePostRecorder) -> None:
    fake_post.queue(404, body="model does not exist")
    fake_post.queue(200)
    fb().complete("s", "p")
    assert fake_post.payloads[-1]["model"] == "b"


def test_long_exhaustion_raises_without_hanging(fake_post: _FakePostRecorder, slept: list[float]) -> None:
    for _ in range(2):
        fake_post.queue(429, headers={"Retry-After": "400"})
    with pytest.raises(UserError):
        fb().complete("s", "p")
    assert sum(slept) <= 30


@pytest.mark.parametrize("code", [413])
def test_no_fallback(fake_post: _FakePostRecorder, code: int) -> None:
    cd = ModelCooldowns()
    fake_post.queue(code)
    with pytest.raises(UserError):
        fb(cooldowns=cd).complete("s", "p")
    assert len(fake_post.payloads) == 1 and cd.remaining("a") == 0


@pytest.mark.parametrize("code", [401, 403])
def test_auth_error_tries_next_model_then_raises_and_trips_breaker(fake_post: _FakePostRecorder, code: int) -> None:
    cd = ModelCooldowns()
    client = fb(cooldowns=cd)
    sibling = fb(cooldowns=cd)
    fake_post.queue(code)
    fake_post.queue(code)
    with pytest.raises(UserError):
        client.preflight_auth()
    n = len(fake_post.payloads)
    assert n >= 2
    with pytest.raises(UserError):
        sibling.complete("s", "p")
    assert len(fake_post.payloads) == n  # circuit breaker dùng chung: không gọi mạng nữa


def test_short_cooldown_sleeps_once_and_succeeds(fake_post: _FakePostRecorder, slept: list[float]) -> None:
    cd = ModelCooldowns()
    cd.mark("a", 5.0)
    cd.mark("b", 12.0)
    fake_post.queue(200)
    assert fb(cooldowns=cd).complete("s", "p") == "ok"
    assert len(slept) == 1
    assert 0.0 < slept[0] <= 5.0
    assert [p["model"] for p in fake_post.payloads] == ["a"]


def test_short_exhaustion_429_sleeps_once_then_retries_once(
    fake_post: _FakePostRecorder, slept: list[float]
) -> None:
    fake_post.queue(429, headers={"Retry-After": "15"})
    fake_post.queue(429, headers={"Retry-After": "45"})
    fake_post.queue(200)
    assert fb().complete("s", "p") == "ok"
    assert len(slept) == 1
    assert 0.0 < slept[0] <= 15.0
    assert [p["model"] for p in fake_post.payloads] == ["a", "b", "a"]


def test_429_prefers_retry_after_and_escalates_60_to_120_when_absent(
    fake_post: _FakePostRecorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    cd = ModelCooldowns()

    # Có Retry-After: dùng đúng giá trị header (không ép lên 60s)
    fake_post.queue(429, headers={"Retry-After": "12"})
    fake_post.queue(200)
    fb(cooldowns=cd).complete("s", "p")
    assert cd.remaining("a") == pytest.approx(12.0)

    # Hết cooldown; 429 lần 1 không có Retry-After -> 60s (đã reset sau lần trước chưa thành công? strikes=2 -> 120s)
    # Kiểm tra riêng model "c" mới hoàn toàn: 60s -> 120s -> reset sau 200 -> 60s
    cd2 = ModelCooldowns()
    assert cd2.mark_rate_limited("c", None) == 60.0
    assert cd2.mark_rate_limited("c", None) == 120.0
    cd2.record_success("c")
    assert cd2.mark_rate_limited("c", None) == 60.0


def test_pacing_sleeps_between_consecutive_requests_per_bucket(
    fake_post: _FakePostRecorder, slept: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [500.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    cd = ModelCooldowns(min_interval_s=1.5)
    client = make_llm("a", cooldowns=cd)
    fake_post.queue(200)
    fake_post.queue(200)
    client.complete("s", "p1")
    client.complete("s", "p2")
    assert slept == [pytest.approx(1.5)]


def test_reasoning_effort_adapts_per_fallback_model(fake_post: _FakePostRecorder) -> None:
    fake_post.queue(429)
    fake_post.queue(200)
    make_llm("plain-model", fallback_models=["openai/gpt-oss-120b"], reasoning_effort="low").complete("s", "p")
    assert "reasoning_effort" not in fake_post.payloads[0]
    assert fake_post.payloads[1]["reasoning_effort"] == "low"

    fake_post.queue(429)
    fake_post.queue(200)
    make_llm("openai/gpt-oss-120b", fallback_models=["plain-model"], reasoning_effort="low").complete("s", "p")
    assert fake_post.payloads[2]["reasoning_effort"] == "low"
    assert "reasoning_effort" not in fake_post.payloads[3]


def test_model_cooldowns_preserves_longer_and_cleans_expired(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    cd = ModelCooldowns()
    assert cd.remaining("a") == 0.0
    cd.mark("a", 400.0)
    cd.mark("a", 30.0)
    assert cd.remaining("a") == 400.0
    now[0] = 505.0
    assert cd.remaining("a") == 0.0


def test_short_exhaustion_429_retries_only_once_then_raises(
    fake_post: _FakePostRecorder, slept: list[float]
) -> None:
    for _ in range(3):
        fake_post.queue(429)
    with pytest.raises(UserError):
        fb().complete("s", "p")
    assert len(slept) == 1
    assert [p["model"] for p in fake_post.payloads] == ["a", "b", "a"]


def test_candidate_deduplication_and_404_endpoint_error(fake_post: _FakePostRecorder) -> None:
    llm = make_llm("a", fallback_models=["a", " ", "b", "b"])
    assert llm.fallback_models == ["b"]

    cd = ModelCooldowns()
    fake_post.queue(404, body="route not found")
    with pytest.raises(UserError):
        make_llm("a", fallback_models=["b"], cooldowns=cd).complete("s", "p")
    assert len(fake_post.payloads) == 1
    assert cd.remaining("a") == 0.0


def test_warning_logs_omit_prompt_and_response_body(
    fake_post: _FakePostRecorder, caplog: pytest.LogCaptureFixture
) -> None:
    fake_post.queue(429, body={"error": {"message": "SECRET_BODY_TOKEN"}})
    fake_post.queue(200)
    with caplog.at_level("WARNING", logger="llm_client"):
        fb().complete("SECRET_SYSTEM_TEXT", "SECRET_PROMPT_TEXT")
    joined = "\n".join(r.getMessage() for r in caplog.records)
    assert "a" in joined and "429" in joined and "60.0" in joined
    assert "SECRET_SYSTEM_TEXT" not in joined
    assert "SECRET_PROMPT_TEXT" not in joined
    assert "SECRET_BODY_TOKEN" not in joined


@pytest.mark.parametrize(
    "body",
    [
        {"error": {"code": "model_decommissioned", "message": "deprecated"}},
        {"error": {"message": "The model `a` has been decommissioned"}},
    ],
)
def test_404_model_decommissioned_falls_back_with_cooldown(
    fake_post: _FakePostRecorder, body: dict[str, Any]
) -> None:
    cd = ModelCooldowns()
    fake_post.queue(404, body=body)
    fake_post.queue(200)
    assert fb(cooldowns=cd).complete("s", "p") == "ok"
    assert [p["model"] for p in fake_post.payloads] == ["a", "b"]
    assert 3500.0 <= cd.remaining("a") <= 3600.0


def test_404_generic_json_not_found_does_not_fallback(fake_post: _FakePostRecorder) -> None:
    cd = ModelCooldowns()
    fake_post.queue(404, body={"error": {"code": "not_found", "message": "route not found"}})
    with pytest.raises(UserError):
        fb(cooldowns=cd).complete("s", "p")
    assert len(fake_post.payloads) == 1
    assert cd.remaining("a") == 0.0


def test_cached_llm_concurrent_writes_are_atomic(tmp_path: Path) -> None:
    class _SlowEchoLLM:
        def complete(self, system: str, prompt: str) -> str:
            time.sleep(0.01)
            return f"{system}:{prompt}"

    cache_dir = tmp_path / "llm_cache"
    cached = CachedLLM(inner=_SlowEchoLLM(), model="m", cache_dir=cache_dir, mode="experiment")
    barrier = threading.Barrier(2)
    results: list[str] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def _worker() -> None:
        try:
            barrier.wait()
            out = cached.complete("sys", "prompt")
            with lock:
                results.append(out)
        except BaseException as exc:  # pragma: no cover - diagnostic only
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=_worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    assert results == ["sys:prompt", "sys:prompt"]
    files = list(cache_dir.iterdir())
    assert len(files) == 1
    assert files[0].suffix == ".json"
    data = json.loads(files[0].read_text(encoding="utf-8"))
    assert data == {"model": "m", "response": "sys:prompt"}
