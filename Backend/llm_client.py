"""Giao tiếp dịch vụ LLM tương thích OpenAI và bộ nhớ đệm theo chế độ vận hành (FR-48, NFR-07, NFR-08)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any, Protocol

import requests

from errors import UserError

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_LLM_CACHE_DIR = Path(__file__).resolve().parent / "cache" / "llm"

_LOGGER = logging.getLogger(__name__)

# Thử lại khi lỗi tạm thời (mạng, timeout, 429 giới hạn tần suất, 5xx).
_MAX_ATTEMPTS = 4
_BACKOFF_BASE_S = 2.0
_BACKOFF_MAX_S = 30.0
_sleep = time.sleep


def _retry_delay(resp: requests.Response | None, attempt: int) -> float:
    """Độ trễ trước lần thử tiếp theo; ưu tiên header Retry-After nếu có."""
    if resp is not None:
        raw = resp.headers.get("retry-after") if getattr(resp, "headers", None) else None
        try:
            if raw is not None:
                return min(_BACKOFF_MAX_S, max(0.0, float(raw)))
        except (TypeError, ValueError):
            pass
    return min(_BACKOFF_MAX_S, _BACKOFF_BASE_S * (2**attempt))


def _is_permanent_quota(resp: requests.Response) -> bool:
    code, err_type = _extract_error_code_and_type(resp)
    return "insufficient_quota" in code or "insufficient_quota" in err_type or "billing" in code


_REASONING_MODEL_TOKENS = ("gpt-oss", "o1", "o3", "o4", "qwq", "r1", "qwen3")


def _supports_reasoning(model: str) -> bool:
    """Kiểm tra tên mô hình có thuộc nhóm hỗ trợ reasoning_effort hay không."""
    lowered = model.lower()
    return any(token in lowered for token in _REASONING_MODEL_TOKENS)


def _mentions_reasoning_effort(resp: requests.Response) -> bool:
    """Kiểm tra phản hồi lỗi 400 có nhắc tới tham số reasoning_effort hay không."""
    text = getattr(resp, "text", None)
    if isinstance(text, str) and "reasoning_effort" in text.lower():
        return True
    try:
        data = resp.json()
    except (ValueError, TypeError):
        return False
    try:
        return "reasoning_effort" in json.dumps(data, ensure_ascii=False).lower()
    except TypeError:
        return False


class LLMClient(Protocol):
    """Giao diện chuẩn cho mọi client gọi LLM."""

    def complete(self, system: str, prompt: str) -> str: ...


def _extract_error_code_and_type(resp: requests.Response) -> tuple[str, str]:
    """Trích mã lỗi cấu trúc từ phản hồi JSON của dịch vụ LLM (không ghi nội dung bài giảng)."""
    try:
        data = resp.json()
    except ValueError:
        return ("", "")
    if not isinstance(data, dict):
        return ("", "")
    err = data.get("error")
    if not isinstance(err, dict):
        return ("", "")
    code = str(err.get("code") or "").lower()
    err_type = str(err.get("type") or "").lower()
    return (code, err_type)


class OpenAICompatibleLLM:
    """Client gọi endpoint /chat/completions tương thích OpenAI."""

    def __init__(
        self,
        model: str = "gpt-4o-mini",
        timeout_s: float = 60.0,
        temperature: float = 0.0,
        reasoning_effort: str | None = None,
    ) -> None:
        self.model = model
        self.timeout_s = timeout_s
        self.temperature = temperature
        self.reasoning_effort = reasoning_effort
        self._local = threading.local()

    def _get_session(self) -> requests.Session:
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            self._local.session = session
        return session

    def _post_with_retries(
        self,
        endpoint: str,
        headers: dict[str, str],
        payload: dict[str, Any],
    ) -> requests.Response:
        session = self._get_session()
        resp: requests.Response | None = None
        for attempt in range(_MAX_ATTEMPTS):
            last = attempt == _MAX_ATTEMPTS - 1
            try:
                resp = session.post(
                    endpoint,
                    headers=headers,
                    json=payload,
                    timeout=self.timeout_s,
                )
            except requests.Timeout:
                _LOGGER.warning("LLM request timed out (model=%s, timeout_s=%s)", self.model, self.timeout_s)
                if not last:
                    _sleep(_retry_delay(None, attempt))
                    continue
                raise UserError(
                    message_vi="Dịch vụ LLM phản hồi quá thời gian cho phép.",
                    hint_vi="Kiểm tra kết nối mạng hoặc thử lại sau ít phút.",
                ) from None
            except requests.RequestException:
                _LOGGER.warning("LLM request connection failure (model=%s)", self.model)
                if not last:
                    _sleep(_retry_delay(None, attempt))
                    continue
                raise UserError(
                    message_vi="Không thể kết nối tới dịch vụ LLM.",
                    hint_vi="Kiểm tra kết nối mạng và biến môi trường LLM_BASE_URL.",
                ) from None

            transient = (resp.status_code == 429 and not _is_permanent_quota(resp)) or resp.status_code >= 500
            if transient and not last:
                _sleep(_retry_delay(resp, attempt))
                continue
            break
        assert resp is not None
        return resp

    def complete(self, system: str, prompt: str) -> str:
        api_key = os.environ.get("LLM_API_KEY", "").strip()
        if not api_key:
            raise UserError(
                message_vi="Chưa cấu hình khóa API cho dịch vụ LLM (LLM_API_KEY).",
                hint_vi="Hãy đặt biến môi trường LLM_API_KEY trước khi chạy hậu xử lý LLM.",
            )

        base_url = os.environ.get("LLM_BASE_URL", DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL
        endpoint = f"{base_url.rstrip('/')}/chat/completions"

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": unicodedata.normalize("NFC", system)},
                {"role": "user", "content": unicodedata.normalize("NFC", prompt)},
            ],
            "temperature": self.temperature,
        }
        if self.reasoning_effort is not None and _supports_reasoning(self.model):
            payload["reasoning_effort"] = self.reasoning_effort
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        resp = self._post_with_retries(endpoint, headers, payload)
        if (
            resp.status_code == 400
            and "reasoning_effort" in payload
            and _mentions_reasoning_effort(resp)
        ):
            payload.pop("reasoning_effort", None)
            resp = self._post_with_retries(endpoint, headers, payload)

        if resp.status_code == 429:
            _LOGGER.warning("LLM rate limit or quota exceeded (status=429, model=%s)", self.model)
            raise UserError(
                message_vi="Dịch vụ LLM đã vượt giới hạn tần suất hoặc hết hạn mức sử dụng.",
                hint_vi="Kiểm tra hạn mức tài khoản API hoặc đợi một lúc rồi thử lại.",
            )

        if resp.status_code in (401, 403):
            _LOGGER.warning("LLM authentication failed (status=%s, model=%s)", resp.status_code, self.model)
            raise UserError(
                message_vi="Khóa API LLM không hợp lệ hoặc không có quyền truy cập.",
                hint_vi="Kiểm tra lại giá trị biến môi trường LLM_API_KEY.",
            )

        if not (200 <= resp.status_code < 300):
            code, err_type = _extract_error_code_and_type(resp)
            if "quota" in code or "quota" in err_type or "rate_limit" in code:
                _LOGGER.warning("LLM quota error (status=%s, model=%s)", resp.status_code, self.model)
                raise UserError(
                    message_vi="Dịch vụ LLM đã hết hạn mức sử dụng.",
                    hint_vi="Kiểm tra hạn mức tài khoản API hoặc chuyển khóa dự phòng.",
                )
            _LOGGER.warning("LLM HTTP error (status=%s, model=%s)", resp.status_code, self.model)
            raise UserError(
                message_vi=f"Dịch vụ LLM trả về lỗi HTTP {resp.status_code}.",
                hint_vi="Kiểm tra lại tên mô hình, LLM_BASE_URL hoặc trạng thái máy chủ API.",
            )

        try:
            body = resp.json()
            choices = body["choices"]
            if not isinstance(choices, list) or not choices:
                raise KeyError("choices")
            content = choices[0]["message"]["content"]
            if not isinstance(content, str):
                raise TypeError("content")
        except (ValueError, KeyError, IndexError, TypeError):
            _LOGGER.warning("LLM returned malformed response payload (model=%s)", self.model)
            raise UserError(
                message_vi="Phản hồi từ dịch vụ LLM không đúng định dạng mong đợi.",
                hint_vi="Kiểm tra tính tương thích của endpoint /chat/completions với chuẩn OpenAI.",
            ) from None

        return unicodedata.normalize("NFC", content)


class CachedLLM:
    """Lớp bọc bộ nhớ đệm trên đĩa cho LLMClient. Tắt hoàn toàn khi mode == 'web'."""

    def __init__(
        self,
        inner: LLMClient,
        model: str = "gpt-4o-mini",
        cache_dir: Path | None = None,
        mode: str = "experiment",
    ) -> None:
        self.inner = inner
        self.model = model
        self.cache_dir = Path(cache_dir) if cache_dir is not None else DEFAULT_LLM_CACHE_DIR
        self.mode = mode

    def _cache_key(self, system: str, prompt: str) -> str:
        raw = (system + prompt + self.model).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def complete(self, system: str, prompt: str) -> str:
        if self.mode == "web":
            return self.inner.complete(system, prompt)

        cache_file = self.cache_dir / f"{self._cache_key(system, prompt)}.json"
        if cache_file.exists():
            try:
                data = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("response"), str):
                    return unicodedata.normalize("NFC", data["response"])
            except (OSError, ValueError):
                pass

        response = self.inner.complete(system, prompt)
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps({"model": self.model, "response": response}, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            _LOGGER.warning("Unable to write LLM cache entry to disk")
        return response
