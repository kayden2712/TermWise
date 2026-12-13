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
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from api_schemas import APIError, PrepareRequest, RunRequest, normalize_nfc
from asr import ASRBackend, get_backend, run_asr
from config import Config
from errors import UserError
from export import export_docx, export_txt
from glossary import (
    apply_rules,
    build_asr_bias_inputs,
    can_reuse_raw_pass,
    load_domain_terms,
    merge_terms,
    save_replacements,
    strip_diacritics,
)
from llm_client import CachedLLM, LLMClient, OpenAICompatibleLLM
from llm_postprocess import run_flow1, run_flow2, segments_to_paragraphs
from preprocess import prepare_audio, validate_input
from runner import run_raw_pass
from schemas import Candidate, Replacement, Segment, Term
from session import SessionData, SessionManager
from subtitle import build_cues, to_srt, to_vtt
from summarize import Summary, summarize
from transcript_terms import extract_candidates
from wiki_terms import fetch_candidates, merge_candidates

_LOGGER = logging.getLogger(__name__)
_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


@dataclass
class _PrepareJob:
    session_id: str
    request: PrepareRequest


@dataclass
class _RunJob:
    session_id: str
    request: RunRequest


_Job = _PrepareJob | _RunJob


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


def _load_domain_glossary_safe(domain: str, glossaries_dir: Path) -> tuple[list[Term], list[str], str | None]:
    normalized = normalize_nfc(domain).strip()
    if "/" in normalized or "\\" in normalized or ".." in normalized or "\x00" in normalized:
        raise UserError(
            message_vi="Tên lĩnh vực chứa ký tự đường dẫn không hợp lệ.",
            hint_vi="Không dùng '/', '\\\\' hoặc '..' trong tên lĩnh vực.",
        )

    exact_file = glossaries_dir / f"{normalized}.json"
    if exact_file.exists():
        terms, warns = load_domain_terms(normalized, glossaries_dir)
        return terms, warns, exact_file.name

    slug = _domain_slug(normalized)
    if slug and (glossaries_dir / f"{slug}.json").exists():
        terms, warns = load_domain_terms(slug, glossaries_dir)
        return terms, warns, f"{slug}.json"

    terms, warns = load_domain_terms(normalized, glossaries_dir)
    return terms, warns, None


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

    def _get_llm_client(self, web_cfg: Config, *, model_name: str | None = None) -> LLMClient:
        resolved_model = (model_name or "").strip() or web_cfg.llm.model
        inner: LLMClient = (
            self.llm_client
            if self.llm_client is not None
            else OpenAICompatibleLLM(
                model=resolved_model,
                request_interval_s=web_cfg.llm.request_interval_s,
            )
        )
        return CachedLLM(inner, model=resolved_model, mode="web")

    def enqueue_prepare(self, session_id: str, req: PrepareRequest) -> None:
        self.start()
        with self.session_manager.lock:
            session = self.session_manager.get_session(session_id, touch=True)
            if session.state in ("queued", "running"):
                raise APIError(
                    message_vi="Phiên hiện đang có tác vụ chờ hoặc đang chạy.",
                    hint_vi="Vui lòng đợi tác vụ hiện tại hoàn tất trước khi gửi yêu cầu mới.",
                    status_code=409,
                )
            if req.use_transcript and session.audio_path is None:
                raise APIError(
                    message_vi="Chưa có tệp âm thanh trong phiên để trích xuất thuật ngữ từ bản ghi.",
                    hint_vi="Hãy tải lên tệp âm thanh/video trước khi bật phát hiện thuật ngữ từ bản ghi.",
                    status_code=400,
                )

            session.active = True
            session.state = "queued"
            session.job_type = "prepare"
            session.stage = "đang chờ"
            session.progress = 0.0
            session.error = None
            session.prepare_done = False
            session.candidates = []
            session.candidate_warnings = []
            session.last_accessed = time.time()

        _LOGGER.info("Enqueued prepare job for session %s", session.session_id)
        self._queue.put(_PrepareJob(session_id=session.session_id, request=req))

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

            has_domain = bool(req.domain and req.domain.strip())
            has_approved = bool(req.approved_terms)
            if not has_domain and not has_approved and not req.skip:
                raise APIError(
                    message_vi="Chưa chọn lĩnh vực, chưa duyệt thuật ngữ và chưa bật chế độ bỏ qua.",
                    hint_vi="Hãy chọn một lĩnh vực có sẵn, gửi approved_terms hoặc đặt skip=true để tiếp tục.",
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
                if isinstance(job, _PrepareJob):
                    self._execute_prepare(job)
                else:
                    self._execute_run(job)
            except Exception as exc:
                _LOGGER.error("Unhandled job worker exception (%s)", type(exc).__name__)
            finally:
                self._queue.task_done()

    def _execute_prepare(self, job: _PrepareJob) -> None:
        try:
            session = self.session_manager.get_session(job.session_id, touch=True)
        except APIError:
            return

        req = job.request
        web_cfg = copy.deepcopy(self.cfg)
        web_cfg.mode = "web"

        try:
            topic = normalize_nfc(req.topic).strip() if req.topic else ""
            wiki_terms: list[Term] = []
            raw_candidates: list[Candidate] = []
            warnings: list[str] = []

            if req.use_wiki and topic:
                if session.deleted:
                    return
                self._update_status(session, stage="tra cứu Wikipedia", progress=0.2)
                fetched, wiki_warns = fetch_candidates(
                    topic,
                    web_cfg,
                    session=self.wiki_session,
                    cache_dir=self.wiki_cache_dir,
                )
                wiki_terms = fetched
                warnings.extend(wiki_warns)

            if req.use_transcript:
                if session.deleted:
                    return
                with self.session_manager.lock:
                    audio_path = session.audio_path
                    doc_text = session.doc_text
                    existing_user_terms = list(session.user_terms)
                    duration_s = session.duration

                if audio_path is None or not audio_path.exists():
                    raise UserError(
                        message_vi="Không tìm thấy tệp âm thanh trong phiên để chạy ASR thô.",
                        hint_vi="Hãy tải lại tệp âm thanh/video và thử lại.",
                    )

                self._update_status(session, stage="ASR thô", progress=0.45)
                t_raw = time.perf_counter()
                raw_segments = run_raw_pass(
                    audio_path,
                    session.session_dir,
                    web_cfg,
                    asr_backend=self._get_asr_backend(web_cfg),
                )
                raw_rtf = _calc_rtf(time.perf_counter() - t_raw, duration_s)

                with self.session_manager.lock:
                    if session.deleted:
                        return
                    session.raw_segments = raw_segments
                    session.raw_pass_rtf = raw_rtf

                if session.deleted:
                    return
                self._update_status(session, stage="trích thuật ngữ", progress=0.75)
                llm = self._get_llm_client(web_cfg)
                extracted, ext_warns = extract_candidates(
                    raw_segments,
                    topic or None,
                    doc_text,
                    existing_user_terms,
                    llm,
                    web_cfg,
                )
                raw_candidates = extracted
                warnings.extend(ext_warns)

            merged = merge_candidates(wiki_terms, raw_candidates)

            with self.session_manager.lock:
                if session.deleted:
                    return
                session.candidates = merged
                session.candidate_warnings = warnings
                session.prepare_done = True
                session.stage = "hoàn tất"
                session.progress = 1.0
                session.state = "done"
                session.error = None
                session.last_accessed = time.time()

            _LOGGER.info(
                "Prepare job finished for session %s (candidates=%d, warnings=%d)",
                session.session_id,
                len(merged),
                len(warnings),
            )
        except UserError as exc:
            _LOGGER.warning("Prepare job UserError for session %s", session.session_id)
            self._mark_error(session, exc.message_vi, exc.hint_vi)
        except Exception as exc:
            _LOGGER.error(
                "Prepare job failed for session %s (%s)",
                session.session_id,
                type(exc).__name__,
            )
            self._mark_error(
                session,
                "Đã xảy ra lỗi trong bước chuẩn bị thuật ngữ.",
                "Vui lòng kiểm tra lại đầu vào và thử lại.",
            )
        finally:
            with self.session_manager.lock:
                session.active = False
                deleted = session.deleted
                sdir = session.session_dir
            if deleted:
                shutil.rmtree(sdir, ignore_errors=True)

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
                precomputed_raw = (
                    list(session.raw_segments) if session.raw_segments is not None else None
                )
                raw_pass_rtf = session.raw_pass_rtf
                session_dir = session.session_dir

            if audio_path is None or not audio_path.exists():
                raise UserError(
                    message_vi="Không tìm thấy tệp âm thanh trong phiên.",
                    hint_vi="Hãy tải lên tệp âm thanh/video trước khi chạy chuyển đổi.",
                )

            warnings: list[str] = []
            glossary_sources: list[str] = []
            builtin_terms: list[Term] = []
            approved_terms: list[Term] = []

            if not req.skip:
                if req.domain and req.domain.strip():
                    dom_terms, dom_warns, dom_filename = _load_domain_glossary_safe(
                        req.domain, self.glossaries_dir
                    )
                    builtin_terms = dom_terms
                    warnings.extend(dom_warns)
                    if dom_filename:
                        glossary_sources.append(f"glossaries/{dom_filename}")

                if req.approved_terms:
                    approved_terms = [t.to_term() for t in req.approved_terms if t.term.strip()]
                    if approved_terms:
                        glossary_sources.append("approved_terms")

                merged_raw_terms = merge_terms(
                    user=user_terms,
                    builtin=approved_terms,
                    wiki=builtin_terms,
                )
                active_terms = [
                    _clone_term_keep_flag(t, req.keep_original) for t in merged_raw_terms
                ]
            else:
                active_terms = [
                    _clone_term_keep_flag(t, req.keep_original) for t in user_terms
                ]

            if user_terms:
                glossary_sources.append("user_terms")

            rtf: dict[str, float] = {}
            if raw_pass_rtf is not None:
                rtf["ASR thô"] = raw_pass_rtf
            t_total = time.perf_counter()

            # 1. Tiền xử lý
            if session.deleted:
                return
            self._update_status(session, stage="tiền xử lý", progress=0.15)
            t0 = time.perf_counter()
            duration_s = validate_input(audio_path, web_cfg)

            use_precomputed = precomputed_raw is not None and can_reuse_raw_pass(
                web_cfg, active_terms
            )

            if use_precomputed:
                assert precomputed_raw is not None
                rtf["preprocess"] = _calc_rtf(time.perf_counter() - t0, duration_s)
                if session.deleted:
                    return
                self._update_status(session, stage="ASR", progress=0.35)
                raw = precomputed_raw
                rtf["asr"] = 0.0
            else:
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
                        avg_logprob=s.avg_logprob,
                        no_speech_prob=s.no_speech_prob,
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
            fast_model_name = web_cfg.llm.fast_model.strip() or web_cfg.llm.model

            try:
                llm = self._get_llm_client(web_cfg)
                fast_llm = (
                    llm
                    if fast_model_name == web_cfg.llm.model
                    else self._get_llm_client(web_cfg, model_name=fast_model_name)
                )

                processed, f1_warnings = run_flow1(rule_segments, active_terms, llm, web_cfg)
                warnings.extend(f1_warnings)

                if web_cfg.llm.enable_flow2:
                    paragraphs, f2_warnings = run_flow2(
                        processed, llm_terms, fast_llm, mode=req.read_mode
                    )
                else:
                    paragraphs = segments_to_paragraphs(processed)
                    f2_warnings = []
                warnings.extend(f2_warnings)

                summary = summarize(paragraphs, duration_s, llm_terms, fast_llm)
                warnings.extend(summary.warnings)
            except Exception as exc:
                _LOGGER.warning("LLM pipeline fallback triggered (%s)", type(exc).__name__)
                processed = list(rule_segments)
                paragraphs = segments_to_paragraphs(processed)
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
                    "fast_llm_model": fast_model_name,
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
