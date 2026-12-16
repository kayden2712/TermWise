"""Hàng đợi chạy nền thống nhất một luồng ('mỗi lúc một việc') cho /prepare và /run (Task 15a)."""

from __future__ import annotations

import copy
import importlib.metadata
import json
import logging
import queue
import re
import shutil
import tempfile
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from api_schemas import APIError, RunRequest, normalize_nfc
from asr import ASRBackend, get_backend, run_asr
from config import Config
from errors import UserError
from export import export_docx, export_txt
from glossary import (
    apply_rules,
    build_asr_bias_inputs,
    load_domain_terms,
    merge_terms,
    save_replacements,
    strip_diacritics,
)
from llm_client import CachedLLM, LLMClient, ModelCooldowns, OpenAICompatibleLLM
from llm_postprocess import build_verbatim_paragraphs, run_flow1, run_flow2
from preprocess import prepare_audio, validate_input
from schemas import Paragraph, Replacement, Segment, Term
from session import SessionData, SessionManager
from subtitle import build_cues, to_srt, to_vtt
from summarize import Summary, summarize
from wiki_terms import fetch_candidates, save_domain_glossary

_LOGGER = logging.getLogger(__name__)
_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


@dataclass
class _RunJob:
    session_id: str
    request: RunRequest


_Job = _RunJob


def _pkg_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "not-installed"


def _calc_rtf(elapsed_s: float, duration_s: float) -> float:
    if duration_s <= 0.0:
        return 0.0
    return round(elapsed_s / duration_s, 6)


def _safe_stem(filename: str | None) -> str:
    if not filename:
        return "transcript"
    raw = normalize_nfc(Path(filename).stem).strip()
    cleaned = re.sub(r'[\\/:*?"<>|\x00]+', "_", raw).strip(" .")
    return cleaned or "transcript"


def _domain_slug(domain: str) -> str:
    ascii_lower = strip_diacritics(normalize_nfc(domain).strip()).lower()
    return _SLUG_NON_ALNUM_RE.sub("_", ascii_lower).strip("_")


def _load_existing_glossary_safe(topic: str, glossaries_dir: Path) -> tuple[list[Term], str | None]:
    """Đọc gói thuật ngữ đã lưu nếu có (theo tên chính xác hoặc slug); không sinh cảnh báo nếu chưa có."""
    normalized = normalize_nfc(topic).strip()
    if "/" in normalized or "\\" in normalized or ".." in normalized or "\x00" in normalized:
        raise UserError(
            message_vi="Tên đề tài chứa ký tự đường dẫn không hợp lệ.",
            hint_vi="Không dùng '/', '\\\\' hoặc '..' trong tên đề tài.",
        )

    exact_file = glossaries_dir / f"{normalized}.json"
    if exact_file.exists():
        terms, _ = load_domain_terms(normalized, glossaries_dir)
        return terms, exact_file.name

    slug = _domain_slug(normalized)
    if slug and (glossaries_dir / f"{slug}.json").exists():
        terms, _ = load_domain_terms(slug, glossaries_dir)
        return terms, f"{slug}.json"

    return [], None


def _has_new_glossary_entries(existing: list[Term], merged: list[Term]) -> bool:
    """Kiểm tra danh sách đã gộp có thêm thuật ngữ mới hoặc biến thể mới so với gói cũ hay không."""
    existing_map: dict[str, set[str]] = {}
    for item in existing:
        key = normalize_nfc(item.term).strip().lower()
        if not key:
            continue
        existing_map[key] = {
            normalize_nfc(v).strip().lower()
            for v in item.variants
            if isinstance(v, str) and normalize_nfc(v).strip()
        }

    for item in merged:
        key = normalize_nfc(item.term).strip().lower()
        if not key:
            continue
        if key not in existing_map:
            return True
        merged_variants = {
            normalize_nfc(v).strip().lower()
            for v in item.variants
            if isinstance(v, str) and normalize_nfc(v).strip()
        }
        if not merged_variants.issubset(existing_map[key]):
            return True
    return False


def _clone_term_keep_flag(term: Term, keep_original: bool) -> Term:
    return Term(
        term=normalize_nfc(term.term).strip(),
        variants=[normalize_nfc(v).strip() for v in term.variants if v.strip()],
        keep_english=term.keep_english if keep_original else False,
        vi_equivalent=term.vi_equivalent,
        source=term.source,
        source_title=term.source_title,
        source_page=term.source_page,
        retrieved_at=term.retrieved_at,
        score=term.score,
    )


class JobWorker:
    """Bộ điều phối hàng đợi nền dùng chung cho cả /prepare và /run."""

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
    ) -> None:
        self.session_manager = session_manager
        self.cfg = copy.deepcopy(cfg)
        self.cfg.mode = "web"
        self.glossaries_dir = Path(glossaries_dir)
        self.asr_backend = asr_backend
        self.llm_client = llm_client
        self.wiki_session = wiki_session
        self.wiki_cache_dir = wiki_cache_dir

        self._queue: queue.Queue[_Job | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._running = False
        self._model_cooldowns = ModelCooldowns()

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
                audio_path = session.audio_path
                audio_filename = session.audio_filename
                user_terms = list(session.user_terms)
                session_dir = session.session_dir

            if audio_path is None or not audio_path.exists():
                raise UserError(
                    message_vi="Không tìm thấy tệp âm thanh trong phiên.",
                    hint_vi="Hãy tải lên tệp âm thanh/video trước khi chạy chuyển đổi.",
                )

            warnings: list[str] = []
            glossary_sources: list[str] = []
            topic = normalize_nfc(req.topic).strip() if req.topic else ""
            domain_terms: list[Term] = []

            if topic:
                existing_terms, existing_filename = _load_existing_glossary_safe(
                    topic, self.glossaries_dir
                )
                if existing_filename:
                    glossary_sources.append(f"glossaries/{existing_filename}")

                if session.deleted:
                    return
                self._update_status(session, stage="tra cứu thuật ngữ", progress=0.08)
                wiki_terms, wiki_warns = fetch_candidates(
                    topic,
                    web_cfg,
                    session=self.wiki_session,
                    cache_dir=self.wiki_cache_dir,
                )
                warnings.extend(wiki_warns)

                merged_domain = merge_terms(user=[], builtin=existing_terms, wiki=wiki_terms)
                if merged_domain and (
                    existing_filename is None
                    or _has_new_glossary_entries(existing_terms, merged_domain)
                ):
                    saved_path = save_domain_glossary(topic, merged_domain, self.glossaries_dir)
                    saved_ref = f"glossaries/{saved_path.name}"
                    if saved_ref not in glossary_sources:
                        glossary_sources.append(saved_ref)
                    if wiki_terms:
                        glossary_sources.append("wiki")
                domain_terms = merged_domain

            combined_terms = merge_terms(user=user_terms, builtin=domain_terms, wiki=[])
            active_terms = [
                _clone_term_keep_flag(t, req.keep_original) for t in combined_terms
            ]

            if user_terms:
                glossary_sources.append("user_terms")

            rtf: dict[str, float] = {}
            t_total = time.perf_counter()

            # 1. Tiền xử lý
            if session.deleted:
                return
            self._update_status(session, stage="tiền xử lý", progress=0.18)
            t0 = time.perf_counter()
            duration_s = validate_input(audio_path, web_cfg)

            with tempfile.TemporaryDirectory(prefix="termwise_web_prep_") as prep_tmp:
                wav_path = prepare_audio(audio_path, Path(prep_tmp), web_cfg)
                rtf["preprocess"] = _calc_rtf(time.perf_counter() - t0, duration_s)

                if session.deleted:
                    return
                self._update_status(session, stage="ASR", progress=0.35)
                t1 = time.perf_counter()
                initial_prompt, hotwords = build_asr_bias_inputs(active_terms, web_cfg)

                raw = run_asr(
                    wav_path,
                    web_cfg,
                    initial_prompt=initial_prompt,
                    hotwords=hotwords,
                    pipeline=web_cfg.asr.main_pipeline,
                    backend=self._get_asr_backend(web_cfg),
                )
                rtf["asr"] = _calc_rtf(time.perf_counter() - t1, duration_s)

            # 3. Khớp luật
            if session.deleted:
                return
            self._update_status(session, stage="khớp luật", progress=0.55)
            t2 = time.perf_counter()
            if web_cfg.glossary.use_rule and active_terms:
                rule_segments, replacements = apply_rules(
                    raw,
                    active_terms,
                    threshold=web_cfg.glossary.fuzzy_threshold,
                )
            else:
                rule_segments = [
                    Segment(
                        id=s.id,
                        start=s.start,
                        end=s.end,
                        text=unicodedata.normalize("NFC", s.text),
                        words=s.words,
                    )
                    for s in raw
                ]
                replacements = []
            rtf["rule_matching"] = _calc_rtf(time.perf_counter() - t2, duration_s)

            # 4. Hậu xử lý LLM (Luồng 1, Luồng 2, Tóm tắt) – fallback an toàn nếu LLM lỗi
            if session.deleted:
                return
            self._update_status(session, stage="LLM", progress=0.75)
            t3 = time.perf_counter()
            llm_terms = active_terms if web_cfg.glossary.use_llm else []

            try:
                llm_flow1 = self._get_llm_client(
                    web_cfg, model_override=web_cfg.llm.model_for("flow1")
                )
                processed, f1_warnings = run_flow1(
                    rule_segments, active_terms, llm_flow1, web_cfg
                )
                warnings.extend(f1_warnings)

                if req.read_mode == "verbatim":
                    paragraphs = build_verbatim_paragraphs(processed)
                    if web_cfg.llm.use_summary:
                        llm_summary = self._get_llm_client(
                            web_cfg, model_override=web_cfg.llm.model_for("summary")
                        )
                        summary = summarize(paragraphs, duration_s, llm_terms, llm_summary)
                        warnings.extend(summary.warnings)
                    else:
                        summary = Summary(
                            overall="", sections=[], keywords=[], questions=[], warnings=[]
                        )
                else:
                    llm_flow2 = self._get_llm_client(
                        web_cfg, model_override=web_cfg.llm.model_for("flow2")
                    )
                    if web_cfg.llm.use_summary:
                        llm_summary = self._get_llm_client(
                            web_cfg, model_override=web_cfg.llm.model_for("summary")
                        )
                        verbatim_paragraphs = build_verbatim_paragraphs(processed)
                        with ThreadPoolExecutor(max_workers=2) as pool:
                            f2_future = pool.submit(
                                run_flow2,
                                processed,
                                llm_terms,
                                llm_flow2,
                                mode="smooth",
                                max_concurrency=web_cfg.llm.max_concurrency,
                            )
                            sum_future = pool.submit(
                                summarize,
                                verbatim_paragraphs,
                                duration_s,
                                llm_terms,
                                llm_summary,
                            )
                            paragraphs, f2_warnings = f2_future.result()
                            summary = sum_future.result()
                        warnings.extend(f2_warnings)
                        warnings.extend(summary.warnings)
                    else:
                        paragraphs, f2_warnings = run_flow2(
                            processed,
                            llm_terms,
                            llm_flow2,
                            mode="smooth",
                            max_concurrency=web_cfg.llm.max_concurrency,
                        )
                        warnings.extend(f2_warnings)
                        summary = Summary(
                            overall="", sections=[], keywords=[], questions=[], warnings=[]
                        )
            except Exception as exc:
                _LOGGER.warning("LLM pipeline fallback triggered (%s)", type(exc).__name__)
                processed = list(rule_segments)
                paragraphs = [
                    Paragraph(start=seg.start, end=seg.end, text=seg.text)
                    for seg in processed
                ]
                summary = Summary(overall="", sections=[], keywords=[], questions=[], warnings=[])
                warnings.append(
                    "Không thể chạy hậu xử lý LLM; hệ thống đã giữ nguyên kết quả trước LLM."
                )
            rtf["llm"] = _calc_rtf(time.perf_counter() - t3, duration_s)

            # 5. Xuất tệp vào thư mục outputs của phiên
            if session.deleted:
                return
            self._update_status(session, stage="xuất tệp", progress=0.9)
            t4 = time.perf_counter()
            out_dir = session_dir / "outputs"
            if out_dir.exists():
                shutil.rmtree(out_dir, ignore_errors=True)
            out_dir.mkdir(parents=True, exist_ok=True)

            stem = _safe_stem(audio_filename)
            doc_title = stem

            cues = build_cues(processed, web_cfg)
            srt_path = out_dir / f"{stem}.srt"
            vtt_path = out_dir / f"{stem}.vtt"
            txt_path = out_dir / f"{stem}.txt"
            docx_path = out_dir / f"{stem}.docx"
            replacements_path = out_dir / "replacements.json"
            metadata_path = out_dir / "metadata.json"

            srt_path.write_text(to_srt(cues), encoding="utf-8")
            vtt_path.write_text(to_vtt(cues), encoding="utf-8")
            export_txt(paragraphs, txt_path)
            export_docx(paragraphs, title=doc_title, path=docx_path)
            save_replacements(replacements, replacements_path)

            files: dict[str, Path] = {
                "srt": srt_path,
                "vtt": vtt_path,
                "txt": txt_path,
                "docx": docx_path,
                "replacements": replacements_path,
                "metadata": metadata_path,
            }
            rtf["export"] = _calc_rtf(time.perf_counter() - t4, duration_s)
            rtf["total"] = _calc_rtf(time.perf_counter() - t_total, duration_s)

            metadata = {
                "created_at": datetime.now(timezone.utc).isoformat(),
                "input_file": audio_filename or audio_path.name,
                "duration_s": round(duration_s, 3),
                "seed": web_cfg.seed,
                "mode": web_cfg.mode,
                "read_mode": req.read_mode,
                "config": asdict(web_cfg),
                "models": {
                    "asr_backend": web_cfg.asr.backend,
                    "asr_model": web_cfg.asr.model,
                    "llm_model": web_cfg.llm.model,
                    "versions": {
                        "faster_whisper": _pkg_version("faster-whisper"),
                        "python_docx": _pkg_version("python-docx"),
                        "pyyaml": _pkg_version("PyYAML"),
                    },
                },
                "glossary": {
                    "term_count": len(active_terms),
                    "sources": glossary_sources,
                    "keep_original": req.keep_original,
                },
                "rtf": rtf,
                "warnings_count": len(warnings),
                "files": {k: v.name for k, v in files.items()},
            }
            metadata_path.write_text(
                json.dumps(metadata, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            with self.session_manager.lock:
                if session.deleted:
                    return
                session.duration = duration_s
                session.result_raw = raw
                session.result_processed = processed
                session.result_paragraphs = paragraphs
                session.result_replacements = replacements
                session.result_summary = summary
                session.result_warnings = warnings
                session.result_rtf = rtf
                session.result_files = files
                session.result_title = doc_title
                session.run_done = True
                session.stage = "hoàn tất"
                session.progress = 1.0
                session.state = "done"
                session.error = None
                session.last_accessed = time.time()

            _LOGGER.info(
                "Run job finished for session %s (segments=%d, paragraphs=%d)",
                session.session_id,
                len(processed),
                len(paragraphs),
            )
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
