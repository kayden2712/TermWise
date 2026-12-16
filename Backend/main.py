"""Điểm khởi chạy FastAPI backend (Task 15a: chỉ lắng nghe 127.0.0.1, chế độ web)."""

from __future__ import annotations

import copy
import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from asr import ASRBackend
from config import Config, load_config
from errors import UserError
from jobs import JobWorker
from llm_client import LLMClient
from routes import router as api_router
from session import SessionManager

_LOGGER = logging.getLogger(__name__)
_BACKEND_DIR = Path(__file__).resolve().parent
_DEFAULT_SESSIONS_DIR = _BACKEND_DIR / "cache" / "sessions"
_DEFAULT_GLOSSARIES_DIR = _BACKEND_DIR / "glossaries"
_DEFAULT_RESULTS_DIR = _BACKEND_DIR / "results"
_FRONTEND_DIST_DIR = _BACKEND_DIR.parent / "Frontend" / "dist"


def _http_status_message_vi(status_code: int) -> tuple[str, str]:
    if status_code == 404:
        return (
            "Không tìm thấy tài nguyên hoặc đường dẫn yêu cầu.",
            "Kiểm tra lại mã phiên hoặc địa chỉ API.",
        )
    if status_code == 405:
        return (
            "Phương thức HTTP không được hỗ trợ cho đường dẫn này.",
            "Kiểm tra lại phương thức GET/POST/PUT/DELETE.",
        )
    if status_code == 413:
        return (
            "Dữ liệu tải lên vượt quá dung lượng cho phép.",
            "Hãy giảm kích thước tệp và thử tải lại.",
        )
    return (
        f"Yêu cầu không thể thực hiện (mã HTTP {status_code}).",
        "Kiểm tra lại dữ liệu gửi lên và thử lại.",
    )


def create_app(
    cfg: Config | None = None,
    *,
    sessions_dir: Path | None = None,
    glossaries_dir: Path | None = None,
    results_dir: Path | None = None,
    asr_backend: ASRBackend | None = None,
    llm_client: LLMClient | None = None,
    wiki_session: Any = None,
    session_ttl_s: float = 3600.0,
    sweep_interval_s: float = 300.0,
) -> FastAPI:
    """Khởi tạo ứng dụng FastAPI với DI cho kiểm thử và ép chế độ mode='web'."""
    app_cfg = copy.deepcopy(cfg) if cfg is not None else load_config()
    app_cfg.mode = "web"

    resolved_sessions_dir = (
        Path(sessions_dir) if sessions_dir is not None else _DEFAULT_SESSIONS_DIR
    )
    resolved_glossaries_dir = (
        Path(glossaries_dir) if glossaries_dir is not None else _DEFAULT_GLOSSARIES_DIR
    )
    resolved_results_dir = (
        Path(results_dir) if results_dir is not None else _DEFAULT_RESULTS_DIR
    )
    wiki_cache_dir = (
        resolved_sessions_dir / "_wiki_cache" if sessions_dir is not None else None
    )

    session_manager = SessionManager(resolved_sessions_dir, ttl_s=session_ttl_s)
    job_worker = JobWorker(
        session_manager=session_manager,
        cfg=app_cfg,
        glossaries_dir=resolved_glossaries_dir,
        asr_backend=asr_backend,
        llm_client=llm_client,
        wiki_session=wiki_session,
        wiki_cache_dir=wiki_cache_dir,
    )

    stop_sweep_event = threading.Event()
    sweep_interval = max(1.0, float(sweep_interval_s))

    def _sweeper_loop() -> None:
        while not stop_sweep_event.wait(timeout=sweep_interval):
            try:
                session_manager.cleanup_expired()
            except Exception as exc:
                _LOGGER.warning("Periodic session sweep failed (%s)", type(exc).__name__)

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI):
        stop_sweep_event.clear()
        session_manager.cleanup_expired()
        job_worker.start()
        sweeper_thread = threading.Thread(
            target=_sweeper_loop,
            name="termwise-session-sweeper",
            daemon=True,
        )
        sweeper_thread.start()
        try:
            yield
        finally:
            stop_sweep_event.set()
            sweeper_thread.join(timeout=3.0)
            job_worker.stop(timeout_s=5.0)

    fastapi_app = FastAPI(
        title="Termwise Backend API",
        version="1.0.0",
        lifespan=lifespan,
    )

    fastapi_app.state.cfg = app_cfg
    fastapi_app.state.session_manager = session_manager
    fastapi_app.state.job_worker = job_worker
    fastapi_app.state.glossaries_dir = resolved_glossaries_dir
    fastapi_app.state.results_dir = resolved_results_dir

    @fastapi_app.exception_handler(UserError)
    async def handle_user_error(_request: Request, exc: UserError) -> JSONResponse:
        status_code = int(getattr(exc, "status_code", 400))
        return JSONResponse(
            status_code=status_code,
            content={"message_vi": exc.message_vi, "hint_vi": exc.hint_vi},
        )

    @fastapi_app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        if isinstance(exc.detail, dict) and "message_vi" in exc.detail:
            return JSONResponse(
                status_code=exc.status_code,
                content={
                    "message_vi": str(exc.detail["message_vi"]),
                    "hint_vi": str(exc.detail.get("hint_vi", "")),
                },
            )
        msg, hint = _http_status_message_vi(exc.status_code)
        return JSONResponse(
            status_code=exc.status_code,
            content={"message_vi": msg, "hint_vi": hint},
        )

    @fastapi_app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, _exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "message_vi": "Dữ liệu gửi lên không đúng định dạng hoặc thiếu trường bắt buộc.",
                "hint_vi": "Kiểm tra lại nội dung biểu mẫu/JSON theo tài liệu API và thử lại.",
            },
        )

    @fastapi_app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
        _LOGGER.error("Unhandled API exception (%s)", type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content={
                "message_vi": "Hệ thống gặp sự cố không mong muốn khi xử lý yêu cầu.",
                "hint_vi": "Vui lòng thử lại sau ít phút.",
            },
        )

    fastapi_app.include_router(api_router, prefix="/api")

    if _FRONTEND_DIST_DIR.is_dir():
        fastapi_app.mount(
            "/",
            StaticFiles(directory=str(_FRONTEND_DIST_DIR), html=True),
            name="frontend",
        )

    return fastapi_app


app = create_app()


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
