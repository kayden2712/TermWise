"""Kiểm thử keep-alive session và reasoning_effort cho OpenAICompatibleLLM."""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import requests

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from errors import UserError
from llm_client import OpenAICompatibleLLM, _supports_reasoning


class _FakePostRecorder:
    def __init__(self) -> None:
        self.sessions: list[requests.Session] = []
        self.payloads: list[dict[str, Any]] = []
        self.calls: list[tuple[requests.Session, dict[str, Any]]] = []
        self._queue: list[SimpleNamespace] = []

    def queue(self, status_code: int, body: str | dict[str, Any] | None = None) -> None:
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
            headers={},
            json=_json,
        )
        self._queue.append(resp)

    def next_response(self) -> SimpleNamespace:
        if not self._queue:
            self.queue(200)
        return self._queue.pop(0)


@pytest.fixture
def fake_post(monkeypatch: pytest.MonkeyPatch) -> _FakePostRecorder:
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setattr("llm_client._sleep", lambda _s: None)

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


def make_llm(model: str = "gpt-4o-mini", **kw: Any) -> OpenAICompatibleLLM:
    return OpenAICompatibleLLM(model=model, **kw)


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
