"""Hàng đợi chạy nền thống nhất một luồng ('mỗi lúc một việc') cho /run (Task 7)."""

from __future__ import annotations

import copy
import logging
import os
import queue
import re
import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from api_schemas import APIError, RunRequest, _nfc_opt, normalize_nfc
from asr import ASRBackend, get_backend
from config import Config
from errors import UserError
from llm_client import CachedLLM, LLMClient, ModelCooldowns, OpenAICompatibleLLM
from runner import PipelineCancelled, RunResult, run_two_pass_pipeline
from schemas import LectureMetadata
from session import SessionData, SessionManager

_LOGGER = logging.getLogger(__name__)


@dataclass
class _RunJob:
    session_id: str
    request: RunRequest


_Job = _RunJob


def _safe_stem(filename: str | None) -> str:
    if not filename:
        return "transcript"
    raw = normalize_nfc(Path(filename).stem).strip()
    cleaned = re.sub(r'[\\/:*?"<>|\x00]+', "_", raw).strip(" .")
    return cleaned or "transcript"


class JobWorker:
    """Bộ điều phối hàng đợi nền điều khiển pipeline 2 lượt cho các phiên Web."""

    def __init__(
        self,
        session_manager: SessionManager,
        cfg: Config,
        glossaries_dir: Path,
        *,
        asr_backend: ASRBackend | None = None,
        llm_client: LLMClient | None = None,
        wiki_session: Any = None,
        wiki_cache_dir: Path | None = None,
        domain_cache_dir: Path | None = None,
    ) -> None:
        self.session_manager = session_manager
        self.cfg = copy.deepcopy(cfg)
        self.cfg.mode = "web"
        self.glossaries_dir = Path(glossaries_dir)
        self.asr_backend = asr_backend
        self.llm_client = llm_client
        self.wiki_session = wiki_session
        self.wiki_cache_dir = wiki_cache_dir
        self.domain_cache_dir = (
            Path(domain_cache_dir)
            if domain_cache_dir is not None
            else (
                Path(wiki_cache_dir).parent / "_domain_llm_cache"
                if wiki_cache_dir is not None
                else None
            )
        )

        self._queue: queue.Queue[_Job | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._running = False
        self._model_cooldowns = ModelCooldowns(min_interval_s=1.5)

    def start(self) -> None:
        with self._lock:
            if self._running and self._thread is not None and self._thread.is_alive():
                return
            self._running = True
            self._thread = threading.Thread(
                target=self._worker_loop,
                name="termwise-job-worker",
                daemon=True,
            )
            self._thread.start()

    def stop(self, timeout_s: float = 5.0) -> None:
        with self._lock:
            if not self._running:
                return
            self._running = False
            thread = self._thread
        self._queue.put(None)
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout_s)

    def _get_asr_backend(self, cfg: Config) -> ASRBackend:
        """Khởi tạo lười và dùng chung một ASRBackend (một WhisperModel) giữa /prepare và /run."""
        with self._lock:
            if self.asr_backend is None:
                self.asr_backend = get_backend(cfg)
            return self.asr_backend

    def _get_llm_client(
        self, web_cfg: Config, model_override: str | None = None
    ) -> LLMClient:
        model = model_override or web_cfg.llm.model
        inner: LLMClient = (
            self.llm_client
            if self.llm_client is not None
            else OpenAICompatibleLLM(
                model=model,
                reasoning_effort=web_cfg.llm.reasoning_effort,
                fallback_models=list(web_cfg.llm.fallback_models),
                cooldowns=self._model_cooldowns,
            )
        )
        return CachedLLM(inner, model=model, mode="web")

    def enqueue_run(self, session_id: str, req: RunRequest) -> None:
        self.start()
        with self.session_manager.lock:
            session = self.session_manager.get_session(session_id, touch=True)
            if session.state in ("queued", "running"):
                raise APIError(
                    message_vi="Phiên hiện đang có tác vụ chờ hoặc đang chạy.",
                    hint_vi="Vui lòng đợi tác vụ hiện tại hoàn tất trước khi chạy chuyển đổi.",
                    status_code=409,
                )
            if session.audio_path is None:
                raise APIError(
                    message_vi="Chưa tải tệp âm thanh lên phiên làm việc này.",
                    hint_vi="Hãy tải lên tệp .mp3, .wav, .m4a hoặc .mp4 trước khi chạy chuyển đổi.",
                    status_code=400,
                )

            session.active = True
            session.state = "queued"
            session.job_type = "run"
            session.stage = "đang chờ"
            session.progress = 0.0
            session.error = None
            session.run_done = False
            session.last_accessed = time.time()

        _LOGGER.info("Enqueued run job for session %s", session.session_id)
        self._queue.put(_RunJob(session_id=session.session_id, request=req))

    def _update_status(
        self,
        session: SessionData,
        *,
        stage: str,
        progress: float,
        state: str = "running",
    ) -> None:
        with self.session_manager.lock:
            if session.deleted:
                return
            session.stage = stage
            session.progress = progress
            session.state = state
            session.last_accessed = time.time()

    def _mark_error(self, session: SessionData, message_vi: str, hint_vi: str) -> None:
        with self.session_manager.lock:
            if session.deleted:
                return
            session.stage = "lỗi"
            session.state = "error"
            session.error = (message_vi, hint_vi)
            session.last_accessed = time.time()

    def _worker_loop(self) -> None:
        while True:
            job = self._queue.get()
            if job is None:
                self._queue.task_done()
                break
            try:
                self._execute_run(job)
            except Exception as exc:
                _LOGGER.error("Unhandled job worker exception (%s)", type(exc).__name__)
            finally:
                self._queue.task_done()

    def _execute_run(self, job: _RunJob) -> None:
        try:
            session = self.session_manager.get_session(job.session_id, touch=True)
        except APIError:
            return

        req = job.request
        web_cfg = copy.deepcopy(self.cfg)
        web_cfg.mode = "web"

        try:
            with self.session_manager.lock:
                if session.deleted:
                    return
                audio_path = session.audio_path
                audio_filename = session.audio_filename
                user_terms = list(session.user_terms)
                session_dir = session.session_dir
                context_doc_text = session.context_doc_text
                context_doc_filename = session.context_doc_filename
                context_doc_slides = list(session.context_doc_slides)
                context_doc_kind = session.context_doc_kind

            if audio_path is None or not audio_path.exists():
                raise UserError(
                    message_vi="Không tìm thấy tệp âm thanh trong phiên.",
                    hint_vi="Hãy tải lên tệp âm thanh/video trước khi chạy chuyển đổi.",
                )

            topic = _nfc_opt(req.topic)
            if topic is not None and (
                "/" in topic or "\\" in topic or ".." in topic or "\x00" in topic
            ):
                raise UserError(
                    message_vi="Tên đề tài chứa ký tự đường dẫn không hợp lệ.",
                    hint_vi="Không dùng '/', '\\\\' hoặc '..' trong tên đề tài.",
                )

            title = _nfc_opt(req.title)
            metadata = LectureMetadata(
                topic=topic,
                title=title,
                description=_nfc_opt(req.description),
                speaker=_nfc_opt(req.speaker),
                company=_nfc_opt(req.company),
                slide_text=context_doc_text,
                slide_filename=context_doc_filename,
                slides=context_doc_slides,
                slide_source_kind=context_doc_kind,
            )

            out_dir = session_dir / "outputs"
            if out_dir.exists():
                shutil.rmtree(out_dir, ignore_errors=True)

            export_stem = _safe_stem(audio_filename)
            has_llm = self.llm_client is not None or bool(
                os.environ.get("LLM_API_KEY", "").strip()
            )
            llm_flow1 = (
                self._get_llm_client(
                    web_cfg, model_override=web_cfg.llm.model_for("flow1")
                )
                if has_llm
                else None
            )
            llm_flow2 = (
                self._get_llm_client(
                    web_cfg, model_override=web_cfg.llm.model_for("flow2")
                )
                if has_llm and req.read_mode != "verbatim"
                else None
            )
            llm_summary = (
                self._get_llm_client(
                    web_cfg, model_override=web_cfg.llm.model_for("summary")
                )
                if has_llm and web_cfg.llm.use_summary
                else None
            )
            llm_glossary = (
                self._get_llm_client(
                    web_cfg, model_override=web_cfg.llm.model
                )
                if has_llm
                else None
            )

            def _on_progress(stage: str, progress: float) -> None:
                # Chỉ đặt progress=1.0 và state="done" sau khi đã gán đủ kết quả dưới lock
                if progress >= 1.0 or stage == "hoàn tất":
                    self._update_status(session, stage="hoàn tất", progress=0.99)
                else:
                    self._update_status(session, stage=stage, progress=progress)

            result: RunResult = run_two_pass_pipeline(
                audio_path,
                out_dir,
                web_cfg,
                metadata=metadata,
                user_terms=user_terms,
                asr_backend=self._get_asr_backend(web_cfg),
                llm_flow1=llm_flow1,
                llm_flow2=llm_flow2,
                llm_summary=llm_summary,
                llm_glossary=llm_glossary,
                on_progress=_on_progress,
                cancel_check=lambda: session.deleted,
                glossaries_dir=self.glossaries_dir,
                domain_cache_dir=self.domain_cache_dir,
                keep_original=req.keep_original,
                read_mode=req.read_mode,
                use_summary=web_cfg.llm.use_summary,
                export_stem=export_stem,
            )

            doc_title = title or export_stem
            with self.session_manager.lock:
                if session.deleted:
                    return
                session.result_raw = result.raw
                session.result_processed = result.processed
                session.result_paragraphs = result.paragraphs
                session.result_replacements = result.replacements
                session.result_summary = result.summary
                session.result_warnings = result.warnings
                session.result_rtf = result.rtf
                session.result_files = result.files
                session.result_title = doc_title
                session.result_detected_topic = result.detected_topic
                session.result_suspicious = result.suspicious
                session.result_glossary_stats = result.glossary_stats
                session.run_done = True
                session.stage = "hoàn tất"
                session.progress = 1.0
                session.state = "done"
                session.error = None
                session.last_accessed = time.time()

            _LOGGER.info(
                "Run job finished for session %s (segments=%d, paragraphs=%d)",
                session.session_id,
                len(result.processed),
                len(result.paragraphs),
            )
        except PipelineCancelled:
            _LOGGER.info("Run job cancelled for session %s", session.session_id)
            return
        except UserError as exc:
            _LOGGER.warning("Run job UserError for session %s", session.session_id)
            self._mark_error(session, exc.message_vi, exc.hint_vi)
        except Exception as exc:
            _LOGGER.error(
                "Run job failed for session %s (%s)",
                session.session_id,
                type(exc).__name__,
            )
            self._mark_error(
                session,
                "Đã xảy ra lỗi không mong muốn trong quá trình chuyển đổi bài giảng.",
                "Vui lòng kiểm tra lại tệp đầu vào hoặc thử chạy lại.",
            )
        finally:
            with self.session_manager.lock:
                session.active = False
                deleted = session.deleted
                sdir = session.session_dir
            if deleted:
                shutil.rmtree(sdir, ignore_errors=True)
