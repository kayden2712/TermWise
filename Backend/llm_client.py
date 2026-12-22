"""Giao tiếp dịch vụ LLM tương thích OpenAI và bộ nhớ đệm theo chế độ vận hành (FR-48, NFR-07, NFR-08)."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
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
_COOLDOWN_MAX_WAIT_S = 60.0
_COOLDOWN_429_FIRST_S = 60.0
_COOLDOWN_429_REPEAT_S = 120.0


def _sleep(seconds: float) -> None:
    """Tạm dừng thực thi; bọc hàm để dễ kiểm thử bằng monkeypatch."""
    time.sleep(seconds)


def _parse_retry_after(resp: requests.Response | None) -> float | None:
    """Đọc giá trị số giây từ header Retry-After (không phân biệt hoa thường)."""
    if resp is None:
        return None
    headers = getattr(resp, "headers", None)
    if not headers:
        return None
    raw = headers.get("retry-after")
    if raw is None and hasattr(headers, "items"):
        for k, v in headers.items():
            if str(k).lower() == "retry-after":
                raw = v
                break
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return None


def _retry_delay(resp: requests.Response | None, attempt: int) -> float:
    """Độ trễ trước lần thử tiếp theo; ưu tiên header Retry-After nếu có."""
    parsed = _parse_retry_after(resp)
    if parsed is not None:
        return min(_BACKOFF_MAX_S, parsed)
    return min(_BACKOFF_MAX_S, _BACKOFF_BASE_S * (2**attempt))


def _is_permanent_quota(resp: requests.Response) -> bool:
    code, err_type = _extract_error_code_and_type(resp)
    return "insufficient_quota" in code or "insufficient_quota" in err_type or "billing" in code


def _is_model_not_found(resp: requests.Response) -> bool:
    """Kiểm tra phản hồi 404 có báo hiệu mô hình không tồn tại hoặc đã ngừng hỗ trợ hay không."""
    if resp.status_code != 404:
        return False
    code, err_type = _extract_error_code_and_type(resp)
    if (
        "model_not_found" in code
        or "model_decommissioned" in code
        or "model_not_found" in err_type
        or "model_decommissioned" in err_type
        or "decommissioned" in code
        or "decommissioned" in err_type
    ):
        return True

    parts: list[str] = []
    text = getattr(resp, "text", None)
    if isinstance(text, str) and text:
        parts.append(text.lower())
    try:
        parts.append(json.dumps(resp.json(), ensure_ascii=False).lower())
    except (ValueError, TypeError):
        pass
    body = " ".join(parts)

    if "model_not_found" in body or "model_decommissioned" in body:
        return True
    if "decommissioned" in body and ("model" in body or "has been decommissioned" in body):
        return True

    has_model_ctx = "model" in body or "model" in code or "model" in err_type
    if has_model_ctx and (
        "does not exist" in body
        or "not found" in body
        or "not_found" in body
        or "unknown" in body
        or "not_found" in code
        or "not_found" in err_type
    ):
        return True
    return False


def _rate_limit_error() -> UserError:
    return UserError(
        message_vi="Dịch vụ LLM đã vượt giới hạn tần suất hoặc hết hạn mức sử dụng.",
        hint_vi="Kiểm tra hạn mức tài khoản API hoặc đợi một lúc rồi thử lại.",
    )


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


class ModelCooldowns:
    """Bộ theo dõi thời gian chờ (cooldown) và pacing dùng chung an toàn đa luồng theo từng model."""

    def __init__(self, min_interval_s: float = 0.0) -> None:
        self._lock = threading.Lock()
        self._until: dict[str, float] = {}
        self._auth_dead_until: dict[str, float] = {}
        self._rate_limit_strikes: dict[str, int] = {}
        self._next_allowed: dict[str, float] = {}
        self.min_interval_s = max(0.0, float(min_interval_s))

    def wait_pacing(self, bucket: str) -> None:
        """Giữ khoảng nghỉ tối thiểu giữa 2 request cùng provider để tránh burst RPM."""
        if self.min_interval_s <= 0.0:
            return
        with self._lock:
            now = time.monotonic()
            next_at = self._next_allowed.get(bucket, 0.0)
            wait = next_at - now
            self._next_allowed[bucket] = max(now, next_at) + self.min_interval_s
        if wait > 0.0:
            _sleep(wait)

    def mark(self, model: str, seconds: float) -> None:
        """Đánh dấu model đang trong thời gian chờ ít nhất `seconds` giây kể từ hiện tại."""
        if seconds <= 0:
            return
        with self._lock:
            until = time.monotonic() + seconds
            if until > self._until.get(model, 0.0):
                self._until[model] = until

    def mark_rate_limited(self, model: str, retry_after: float | None) -> float:
        """Ưu tiên Retry-After nếu có; không có thì backoff 60s -> 120s theo số lần 429 liên tiếp."""
        with self._lock:
            strikes = self._rate_limit_strikes.get(model, 0) + 1
            self._rate_limit_strikes[model] = strikes
        if retry_after is not None and retry_after > 0.0:
            cooldown_s = retry_after
        else:
            cooldown_s = _COOLDOWN_429_FIRST_S if strikes == 1 else _COOLDOWN_429_REPEAT_S
        self.mark(model, cooldown_s)
        return cooldown_s

    def record_success(self, model: str) -> None:
        """Đặt lại đếm lỗi 429 liên tiếp khi model phản hồi thành công."""
        with self._lock:
            self._rate_limit_strikes.pop(model, None)

    def remaining(self, model: str) -> float:
        """Trả về số giây cooldown còn lại của model (0.0 nếu đã sẵn sàng)."""
        with self._lock:
            until = self._until.get(model)
            if until is None:
                return 0.0
            rem = until - time.monotonic()
            if rem <= 0.0:
                self._until.pop(model, None)
                return 0.0
            return rem

    def mark_auth_failed(self, model: str, seconds: float = 300.0) -> None:
        """Đánh dấu model bị lỗi xác thực (401/403) để bỏ qua ở các lần gọi sau."""
        if seconds <= 0:
            return
        with self._lock:
            until = time.monotonic() + seconds
            if until > self._auth_dead_until.get(model, 0.0):
                self._auth_dead_until[model] = until

    def is_auth_failed(self, model: str) -> bool:
        """Kiểm tra model có đang bị đánh dấu lỗi xác thực hay không."""
        with self._lock:
            until = self._auth_dead_until.get(model)
            if until is None:
                return False
            if until <= time.monotonic():
                self._auth_dead_until.pop(model, None)
                return False
            return True


class OpenAICompatibleLLM:
    """Client gọi endpoint /chat/completions tương thích OpenAI."""

    def __init__(
        self,
        model: str = "gpt-4o-mini",
        timeout_s: float = 60.0,
        temperature: float = 0.0,
        reasoning_effort: str | None = None,
        fallback_models: list[str] | None = None,
        cooldowns: ModelCooldowns | None = None,
    ) -> None:
        self.model = model
        self.timeout_s = timeout_s
        self.temperature = temperature
        self.reasoning_effort = reasoning_effort
        self._local = threading.local()

        candidates: list[str] = []
        seen: set[str] = set()
        for raw_model in [model, *(fallback_models or [])]:
            name = raw_model.strip() if isinstance(raw_model, str) else ""
            if name and name not in seen:
                seen.add(name)
                candidates.append(name)
        if not candidates:
            candidates = [model]
        self._candidates = candidates
        self.fallback_models = list(candidates[1:])
        self.cooldowns = cooldowns if cooldowns is not None else ModelCooldowns()

    def _get_session(self) -> requests.Session:
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            self._local.session = session
        return session

    def _build_payload(self, model_name: str, system_nfc: str, prompt_nfc: str) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_nfc},
                {"role": "user", "content": prompt_nfc},
            ],
            "temperature": self.temperature,
        }
        if self.reasoning_effort is not None and _supports_reasoning(model_name):
            payload["reasoning_effort"] = self.reasoning_effort
        return payload

    def _post_with_retries(
        self,
        endpoint: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        model_name: str | None = None,
        retry_429: bool = True,
    ) -> requests.Response:
        active_model = model_name or self.model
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
                _LOGGER.warning("LLM request timed out (model=%s, timeout_s=%s)", active_model, self.timeout_s)
                if not last:
                    _sleep(_retry_delay(None, attempt))
                    continue
                raise UserError(
                    message_vi="Dịch vụ LLM phản hồi quá thời gian cho phép.",
                    hint_vi="Kiểm tra kết nối mạng hoặc thử lại sau ít phút.",
                ) from None
            except requests.RequestException:
                _LOGGER.warning("LLM request connection failure (model=%s)", active_model)
                if not last:
                    _sleep(_retry_delay(None, attempt))
                    continue
                raise UserError(
                    message_vi="Không thể kết nối tới dịch vụ LLM.",
                    hint_vi="Kiểm tra kết nối mạng và biến môi trường LLM_BASE_URL.",
                ) from None

            transient = (retry_429 and resp.status_code == 429 and not _is_permanent_quota(resp)) or resp.status_code >= 500
            if transient and not last:
                _sleep(_retry_delay(resp, attempt))
                continue
            break
        assert resp is not None
        return resp

    def _request_candidate(
        self,
        endpoint: str,
        headers: dict[str, str],
        candidate: str,
        system_nfc: str,
        prompt_nfc: str,
        *,
        retry_429: bool,
    ) -> requests.Response:
        bucket = "gemini" if candidate.lower().startswith("gemini") else "default"
        self.cooldowns.wait_pacing(bucket)
        if candidate.lower().startswith("gemini"):
            gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
            if not gemini_key:
                env_path = Path(__file__).resolve().parent.parent / ".env"
                if env_path.is_file():
                    for line in env_path.read_text(encoding="utf-8").splitlines():
                        if line.startswith("GEMINI_API_KEY="):
                            gemini_key = line.split("=", 1)[1].strip().strip('"').strip("'")
                            break
            if gemini_key:
                gemini_base = os.environ.get(
                    "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai"
                ).strip()
                endpoint = f"{gemini_base.rstrip('/')}/chat/completions"
                headers = {"Authorization": f"Bearer {gemini_key}", "Content-Type": "application/json"}
        payload = self._build_payload(candidate, system_nfc, prompt_nfc)
        resp = self._post_with_retries(
            endpoint,
            headers,
            payload,
            model_name=candidate,
            retry_429=retry_429,
        )
        if (
            resp.status_code == 400
            and "reasoning_effort" in payload
            and _mentions_reasoning_effort(resp)
        ):
            payload.pop("reasoning_effort", None)
            resp = self._post_with_retries(
                endpoint,
                headers,
                payload,
                model_name=candidate,
                retry_429=retry_429,
            )
        return resp

    def _raise_for_error(self, resp: requests.Response, model_name: str) -> None:
        if resp.status_code == 429:
            _LOGGER.warning("LLM rate limit or quota exceeded (status=429, model=%s)", model_name)
            raise _rate_limit_error()

        if resp.status_code in (401, 403):
            _LOGGER.warning("LLM authentication failed (status=%s, model=%s)", resp.status_code, model_name)
            raise UserError(
                message_vi="Khóa API LLM không hợp lệ hoặc không có quyền truy cập.",
                hint_vi="Kiểm tra lại giá trị biến môi trường LLM_API_KEY.",
            )

        if resp.status_code == 413:
            _LOGGER.warning("LLM request payload too large (status=413, model=%s)", model_name)
            raise UserError(
                message_vi="Yêu cầu gửi tới dịch vụ LLM vượt quá kích thước cho phép (HTTP 413).",
                hint_vi="Giảm kích thước batch hoặc độ dài văn bản đầu vào.",
            )

        code, err_type = _extract_error_code_and_type(resp)
        if "quota" in code or "quota" in err_type or "rate_limit" in code:
            _LOGGER.warning("LLM quota error (status=%s, model=%s)", resp.status_code, model_name)
            raise UserError(
                message_vi="Dịch vụ LLM đã hết hạn mức sử dụng.",
                hint_vi="Kiểm tra hạn mức tài khoản API hoặc chuyển khóa dự phòng.",
            )
        _LOGGER.warning("LLM HTTP error (status=%s, model=%s)", resp.status_code, model_name)
        raise UserError(
            message_vi=f"Dịch vụ LLM trả về lỗi HTTP {resp.status_code}.",
            hint_vi="Kiểm tra lại tên mô hình, LLM_BASE_URL hoặc trạng thái máy chủ API.",
        )

    def _mark_if_cooldown_error(self, resp: requests.Response, candidate: str) -> bool:
        if resp.status_code == 429:
            retry_after = _parse_retry_after(resp)
            cooldown_s = self.cooldowns.mark_rate_limited(candidate, retry_after)
            _LOGGER.warning(
                "LLM rate limited; cooling down (model=%s, status=429, cooldown_s=%.1f)",
                candidate,
                cooldown_s,
            )
            return True
        if _is_model_not_found(resp):
            self.cooldowns.mark(candidate, 3600.0)
            _LOGGER.warning(
                "LLM model not found; cooling down (model=%s, status=404, cooldown_s=3600.0)",
                candidate,
            )
            return True
        return False

    def _complete_with_fallback(
        self,
        endpoint: str,
        headers: dict[str, str],
        system_nfc: str,
        prompt_nfc: str,
    ) -> tuple[requests.Response, str]:
        last_auth_resp: requests.Response | None = None
        for candidate in self._candidates:
            if self.cooldowns.is_auth_failed(candidate) or self.cooldowns.remaining(candidate) > 0:
                continue
            resp = self._request_candidate(
                endpoint,
                headers,
                candidate,
                system_nfc,
                prompt_nfc,
                retry_429=False,
            )
            if resp.status_code in (401, 403):
                _LOGGER.warning("LLM authentication failed (status=%s, model=%s); trying next model", resp.status_code, candidate)
                self.cooldowns.mark_auth_failed(candidate)
                last_auth_resp = resp
                continue
            if self._mark_if_cooldown_error(resp, candidate):
                continue
            if not (200 <= resp.status_code < 300):
                self._raise_for_error(resp, candidate)
            self.cooldowns.record_success(candidate)
            return resp, candidate

        live = [m for m in self._candidates if not self.cooldowns.is_auth_failed(m)]
        if not live:
            if last_auth_resp is not None:
                self._raise_for_error(last_auth_resp, self._candidates[-1])
            raise UserError(
                message_vi="Khóa API LLM không hợp lệ hoặc không có quyền truy cập.",
                hint_vi="Kiểm tra lại giá trị biến môi trường LLM_API_KEY.",
            )
        waits = [(self.cooldowns.remaining(m), m) for m in live]
        min_wait, best_model = min(waits, key=lambda item: item[0])
        if min_wait > _COOLDOWN_MAX_WAIT_S:
            _LOGGER.warning(
                "All LLM models in cooldown; aborting (model=%s, status=429, wait_s=%.1f)",
                best_model,
                min_wait,
            )
            raise _rate_limit_error()

        _LOGGER.warning(
            "All LLM models in cooldown; waiting before retry (model=%s, status=429, wait_s=%.1f)",
            best_model,
            min_wait,
        )
        if min_wait > 0:
            _sleep(min_wait)

        resp = self._request_candidate(
            endpoint,
            headers,
            best_model,
            system_nfc,
            prompt_nfc,
            retry_429=False,
        )
        if self._mark_if_cooldown_error(resp, best_model):
            raise _rate_limit_error()
        if not (200 <= resp.status_code < 300):
            self._raise_for_error(resp, best_model)
        self.cooldowns.record_success(best_model)
        return resp, best_model

    def complete(self, system: str, prompt: str) -> str:
        api_key = os.environ.get("LLM_API_KEY", "").strip()
        if not api_key:
            raise UserError(
                message_vi="Chưa cấu hình khóa API cho dịch vụ LLM (LLM_API_KEY).",
                hint_vi="Hãy đặt biến môi trường LLM_API_KEY trước khi chạy hậu xử lý LLM.",
            )

        base_url = os.environ.get("LLM_BASE_URL", DEFAULT_BASE_URL).strip() or DEFAULT_BASE_URL
        endpoint = f"{base_url.rstrip('/')}/chat/completions"

        system_nfc = unicodedata.normalize("NFC", system)
        prompt_nfc = unicodedata.normalize("NFC", prompt)
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        if not self.fallback_models:
            active_model = self.model
            if self.cooldowns.is_auth_failed(active_model):
                raise UserError(
                    message_vi="Khóa API LLM không hợp lệ hoặc không có quyền truy cập.",
                    hint_vi="Kiểm tra lại giá trị biến môi trường LLM_API_KEY.",
                )
            resp = self._request_candidate(
                endpoint,
                headers,
                active_model,
                system_nfc,
                prompt_nfc,
                retry_429=True,
            )
            if resp.status_code in (401, 403):
                self.cooldowns.mark_auth_failed(active_model)
            if not (200 <= resp.status_code < 300):
                self._raise_for_error(resp, active_model)
        else:
            resp, active_model = self._complete_with_fallback(
                endpoint,
                headers,
                system_nfc,
                prompt_nfc,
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
            _LOGGER.warning("LLM returned malformed response payload (model=%s)", active_model)
            raise UserError(
                message_vi="Phản hồi từ dịch vụ LLM không đúng định dạng mong đợi.",
                hint_vi="Kiểm tra tính tương thích của endpoint /chat/completions với chuẩn OpenAI.",
            ) from None

        return unicodedata.normalize("NFC", content)

    def preflight_auth(self) -> None:
        """Gọi thử nhẹ đầu pipeline: dừng sớm nếu mọi model đều lỗi xác thực (401/403)."""
        try:
            self.complete("Reply OK.", "OK")
        except UserError:
            if all(self.cooldowns.is_auth_failed(m) for m in self._candidates):
                raise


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
        tmp_path: Path | None = None
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            fd, raw_tmp = tempfile.mkstemp(
                dir=self.cache_dir,
                prefix=f".{cache_file.stem}.",
                suffix=".tmp",
            )
            tmp_path = Path(raw_tmp)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps({"model": self.model, "response": response}, ensure_ascii=False))
            os.replace(tmp_path, cache_file)
            tmp_path = None
        except OSError:
            _LOGGER.warning("Unable to write LLM cache entry to disk")
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
        return response
