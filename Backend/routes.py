"""Các endpoint FastAPI dưới tiền tố /api (Task 15a: FR-02, FR-05, FR-42–44, NFR-07, NFR-08)."""

from __future__ import annotations

import logging
import re
import threading
import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from api_schemas import (
    APIError,
    ContextDocUploadResponse,
    DeleteContextDocResponse,
    DeleteSessionResponse,
    DetectedTopicDTO,
    DomainItem,
    DomainsResponse,
    EditsRequest,
    EditsResponse,
    ErrorResponse,
    EvalScoreRequest,
    EvalScoreResponse,
    ExperimentRunSummaryDTO,
    ExperimentsListResponse,
    FileUploadResponse,
    JobQueuedResponse,
    ParagraphDTO,
    ReplacementDTO,
    ResultResponse,
    RunRequest,
    SaveGlossaryTermsRequest,
    SaveGlossaryTermsResponse,
    SegmentDTO,
    SessionCreateResponse,
    StatusResponse,
    SummaryDTO,
    SuspiciousItemDTO,
    TermCorrectionSuggestionDTO,
    TermsUploadResponse,
    _nfc_opt,
    normalize_nfc,
)
from config import Config
from dynamic_glossary import (
    extract_context_doc_with_slides,
    extract_correction_suggestions,
    list_clean_domains,
    save_user_corrections,
)
from errors import UserError
from eval.service import (
    list_experiment_runs,
    load_experiment_run,
    parse_subtitle_text,
    parse_terms_csv,
    score_single_evaluation,
)
from export import export_docx, export_txt
from glossary import load_user_terms
from jobs import JobWorker
from preprocess import validate_input
from schemas import validate_segments
from session import SessionManager
from subtitle import build_cues, to_srt, to_vtt

_LOGGER = logging.getLogger(__name__)
_UPLOAD_CHUNK_BYTES = 64 * 1024
_STREAM_CHUNK_BYTES = 64 * 1024
_SAFE_EXT_RE = re.compile(r"^\.[a-z0-9]{1,10}$")

_AUDIO_MEDIA_TYPES: dict[str, str] = {
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".mp4": "video/mp4",
}

_DOWNLOAD_MEDIA_TYPES: dict[str, str] = {
    "txt": "text/plain; charset=utf-8",
    "srt": "application/x-subrip; charset=utf-8",
    "vtt": "text/vtt; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

router = APIRouter()


def _get_manager(request: Request) -> SessionManager:
    return request.app.state.session_manager


def _get_worker(request: Request) -> JobWorker:
    return request.app.state.job_worker


def _get_cfg(request: Request) -> Config:
    return request.app.state.cfg


def _get_glossaries_dir(request: Request) -> Path:
    return request.app.state.glossaries_dir


def _get_results_dir(request: Request) -> Path:
    return request.app.state.results_dir


def _safe_extension(filename: str | None) -> str:
    if not filename:
        return ""
    suffix = Path(filename).suffix.lower()
    if _SAFE_EXT_RE.match(suffix):
        return suffix
    return ""


def _safe_display_filename(filename: str | None, default_name: str) -> str:
    if not filename:
        return default_name
    base = normalize_nfc(Path(filename).name).strip()
    return base if base and base not in (".", "..") else default_name


async def _stream_upload_to_path(
    upload: UploadFile,
    dest: Path,
    max_bytes: int,
    limit_mb: float,
    label_vi: str,
) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    try:
        with dest.open("wb") as out_fh:
            while True:
                chunk = await upload.read(_UPLOAD_CHUNK_BYTES)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise APIError(
                        message_vi=(
                            f"Tệp {label_vi} vượt giới hạn dung lượng cho phép ({limit_mb:g} MB)."
                        ),
                        hint_vi=f"Hãy giảm dung lượng tệp xuống dưới {limit_mb:g} MB rồi tải lên lại.",
                        status_code=413,
                    )
                out_fh.write(chunk)
    except Exception:
        try:
            if dest.exists():
                dest.unlink()
        except OSError:
            pass
        raise
    finally:
        await upload.close()
    return total


def _parse_byte_range(range_header: str, file_size: int) -> tuple[int, int] | None:
    if file_size <= 0:
        return None
    header = range_header.strip()
    if not header.lower().startswith("bytes="):
        return None
    spec = header[6:].strip()
    if not spec or "," in spec or "-" not in spec:
        return None

    start_str, end_str = spec.split("-", 1)
    start_str = start_str.strip()
    end_str = end_str.strip()

    try:
        if start_str == "" and end_str == "":
            return None
        if start_str == "":
            suffix_len = int(end_str)
            if suffix_len <= 0:
                return None
            start = max(0, file_size - suffix_len)
            end = file_size - 1
        elif end_str == "":
            start = int(start_str)
            end = file_size - 1
        else:
            start = int(start_str)
            end = int(end_str)
            if end >= file_size:
                end = file_size - 1
    except ValueError:
        return None

    if start < 0 or end < start or start >= file_size:
        return None
    return (start, end)


def _iter_file_slice(path: Path, start: int, length: int) -> Iterator[bytes]:
    remaining = length
    with path.open("rb") as fh:
        fh.seek(start)
        while remaining > 0:
            chunk = fh.read(min(_STREAM_CHUNK_BYTES, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


@router.get("/domains", response_model=DomainsResponse)
def list_domains(request: Request) -> DomainsResponse:
    glossaries_dir = _get_glossaries_dir(request)
    items = [
        DomainItem(id=domain_id, name=domain_id, term_count=term_count)
        for domain_id, term_count in list_clean_domains(glossaries_dir)
    ]
    return DomainsResponse(domains=items)


_GLOSSARY_WRITE_LOCK = threading.Lock()


@router.post("/glossaries/{domain}/terms", response_model=SaveGlossaryTermsResponse)
def save_glossary_terms(
    domain: str,
    body: SaveGlossaryTermsRequest,
    request: Request,
) -> SaveGlossaryTermsResponse:
    glossaries_dir = _get_glossaries_dir(request)
    items_payload = [
        {
            "original": item.original,
            "term": item.term,
            "keep_english": item.keep_english,
        }
        for item in body.terms
    ]
    try:
        with _GLOSSARY_WRITE_LOCK:
            slug, saved_count, total_terms = save_user_corrections(
                domain, items_payload, glossaries_dir
            )
    except UserError as exc:
        raise APIError(
            message_vi=exc.message_vi,
            hint_vi=exc.hint_vi,
            status_code=400,
        ) from None

    _LOGGER.info(
        "Saved user glossary corrections (saved_count=%d, total_terms=%d)",
        saved_count,
        total_terms,
    )
    return SaveGlossaryTermsResponse(
        domain=slug,
        saved_count=saved_count,
        total_terms=total_terms,
    )


@router.post("/sessions", response_model=SessionCreateResponse)
def create_session(request: Request) -> SessionCreateResponse:
    manager = _get_manager(request)
    session = manager.create_session()
    return SessionCreateResponse(session_id=session.session_id)


@router.post("/sessions/{session_id}/file", response_model=FileUploadResponse)
async def upload_audio_file(
    session_id: str,
    request: Request,
    file: UploadFile = File(...),
) -> FileUploadResponse:
    manager = _get_manager(request)
    cfg = _get_cfg(request)

    session = manager.begin_op(session_id)
    tmp_path: Path | None = None
    try:
        with manager.lock:
            if session.state in ("queued", "running"):
                raise APIError(
                    message_vi="Phiên đang chạy tác vụ xử lý, chưa thể thay tệp âm thanh lúc này.",
                    hint_vi="Vui lòng đợi tác vụ hiện tại kết thúc rồi tải tệp mới.",
                    status_code=409,
                )

        ext = _safe_extension(file.filename)
        display_name = _safe_display_filename(file.filename, f"audio{ext}")
        max_bytes = int(cfg.max_file_mb * 1024 * 1024)
        tmp_path = session.session_dir / f".upload_audio_{uuid.uuid4().hex[:8]}{ext}"

        size_bytes = await _stream_upload_to_path(
            upload=file,
            dest=tmp_path,
            max_bytes=max_bytes,
            limit_mb=cfg.max_file_mb,
            label_vi="âm thanh/video",
        )

        duration = validate_input(tmp_path, cfg)

        with manager.lock:
            if session.deleted:
                raise APIError(
                    message_vi="Phiên làm việc đã bị xóa trong lúc tải tệp.",
                    hint_vi="Hãy tạo phiên làm việc mới và tải lại tệp.",
                    status_code=404,
                )
            manager.clear_audio_and_derived(session)
            final_path = session.session_dir / f"audio{ext}"
            tmp_path.replace(final_path)
            tmp_path = None
            session.audio_path = final_path
            session.audio_filename = display_name
            session.duration = duration

        _LOGGER.info(
            "Uploaded audio for session %s (bytes=%d, duration_s=%.2f)",
            session.session_id,
            size_bytes,
            duration,
        )
        return FileUploadResponse(duration=round(duration, 3), filename=display_name)
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        manager.end_op(session)


@router.post("/sessions/{session_id}/terms", response_model=TermsUploadResponse)
async def upload_user_terms(
    session_id: str,
    request: Request,
    file: UploadFile = File(...),
) -> TermsUploadResponse:
    manager = _get_manager(request)
    cfg = _get_cfg(request)

    session = manager.begin_op(session_id)
    tmp_path: Path | None = None
    try:
        ext = _safe_extension(file.filename)
        max_bytes = int(cfg.transcript.max_doc_mb * 1024 * 1024)
        tmp_path = session.session_dir / f".upload_terms_{uuid.uuid4().hex[:8]}{ext}"

        await _stream_upload_to_path(
            upload=file,
            dest=tmp_path,
            max_bytes=max_bytes,
            limit_mb=cfg.transcript.max_doc_mb,
            label_vi="danh sách thuật ngữ",
        )

        terms = load_user_terms(tmp_path)

        with manager.lock:
            if session.deleted:
                raise APIError(
                    message_vi="Phiên làm việc đã bị xóa trong lúc tải tệp thuật ngữ.",
                    hint_vi="Hãy tạo phiên mới và thử lại.",
                    status_code=404,
                )
            if session.user_terms_path is not None and session.user_terms_path.exists():
                try:
                    session.user_terms_path.unlink()
                except OSError:
                    pass
            final_path = session.session_dir / f"user_terms{ext}"
            tmp_path.replace(final_path)
            tmp_path = None
            session.user_terms_path = final_path
            session.user_terms = terms

        _LOGGER.info(
            "Uploaded user terms for session %s (count=%d)",
            session.session_id,
            len(terms),
        )
        return TermsUploadResponse(count=len(terms))
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        manager.end_op(session)


@router.post("/sessions/{session_id}/context-doc", response_model=ContextDocUploadResponse)
async def upload_context_doc(
    session_id: str,
    request: Request,
    file: UploadFile = File(...),
) -> ContextDocUploadResponse:
    manager = _get_manager(request)
    cfg = _get_cfg(request)

    session = manager.begin_op(session_id)
    tmp_path: Path | None = None
    try:
        with manager.lock:
            if session.state in ("queued", "running"):
                raise APIError(
                    message_vi="Phiên đang chạy tác vụ xử lý, chưa thể cập nhật tài liệu ngữ cảnh lúc này.",
                    hint_vi="Vui lòng đợi tác vụ hiện tại kết thúc rồi tải tài liệu mới.",
                    status_code=409,
                )

        ext = _safe_extension(file.filename)
        display_name = _safe_display_filename(file.filename, f"context_doc{ext}")
        max_bytes = int(cfg.transcript.max_doc_mb * 1024 * 1024)
        tmp_path = session.session_dir / f".upload_context_doc_{uuid.uuid4().hex[:8]}{ext}"

        await _stream_upload_to_path(
            upload=file,
            dest=tmp_path,
            max_bytes=max_bytes,
            limit_mb=cfg.transcript.max_doc_mb,
            label_vi="tài liệu ngữ cảnh",
        )

        extracted_text, extracted_slides = extract_context_doc_with_slides(
            tmp_path, max_chars=cfg.transcript.max_doc_chars
        )
        doc_kind = ext.lstrip(".") or None

        with manager.lock:
            if session.deleted:
                raise APIError(
                    message_vi="Phiên làm việc đã bị xóa trong lúc tải tài liệu ngữ cảnh.",
                    hint_vi="Hãy tạo phiên mới và thử lại.",
                    status_code=404,
                )
            if session.state in ("queued", "running"):
                raise APIError(
                    message_vi="Phiên đang chạy tác vụ xử lý, chưa thể cập nhật tài liệu ngữ cảnh lúc này.",
                    hint_vi="Vui lòng đợi tác vụ hiện tại kết thúc rồi tải tài liệu mới.",
                    status_code=409,
                )
            if session.context_doc_path is not None and session.context_doc_path.exists():
                try:
                    session.context_doc_path.unlink()
                except OSError:
                    pass
            final_path = session.session_dir / f"context_doc{ext}"
            tmp_path.replace(final_path)
            tmp_path = None
            session.context_doc_path = final_path
            session.context_doc_filename = display_name
            session.context_doc_text = extracted_text
            session.context_doc_slides = extracted_slides
            session.context_doc_kind = doc_kind

        _LOGGER.info(
            "Uploaded context document for session %s (chars=%d)",
            session.session_id,
            len(extracted_text),
        )
        return ContextDocUploadResponse(
            filename=display_name,
            char_count=len(extracted_text),
        )
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        manager.end_op(session)


@router.delete("/sessions/{session_id}/context-doc", response_model=DeleteContextDocResponse)
def delete_context_doc(session_id: str, request: Request) -> DeleteContextDocResponse:
    manager = _get_manager(request)
    with manager.lock:
        session = manager.get_session(session_id, touch=True)
        if session.state in ("queued", "running"):
            raise APIError(
                message_vi="Phiên đang chạy tác vụ xử lý, chưa thể gỡ tài liệu ngữ cảnh lúc này.",
                hint_vi="Vui lòng đợi tác vụ hiện tại kết thúc rồi thử lại.",
                status_code=409,
            )
        if session.context_doc_path is not None and session.context_doc_path.exists():
            try:
                session.context_doc_path.unlink()
            except OSError:
                pass
        session.context_doc_path = None
        session.context_doc_filename = None
        session.context_doc_text = None
        session.context_doc_slides = []
        session.context_doc_kind = None

    _LOGGER.info("Deleted context document for session %s", session.session_id)
    return DeleteContextDocResponse(deleted=True)


@router.post("/sessions/{session_id}/run", response_model=JobQueuedResponse, status_code=202)
def start_run(
    session_id: str,
    body: RunRequest,
    request: Request,
) -> JobQueuedResponse:
    worker = _get_worker(request)
    worker.enqueue_run(session_id, body)
    return JobQueuedResponse(status="queued", session_id=session_id.lower())


@router.get("/sessions/{session_id}/status", response_model=StatusResponse)
def get_status(session_id: str, request: Request) -> StatusResponse:
    manager = _get_manager(request)
    with manager.lock:
        session = manager.get_session(session_id, touch=True)
        err_dto = (
            ErrorResponse(message_vi=session.error[0], hint_vi=session.error[1])
            if session.error is not None
            else None
        )
        return StatusResponse(
            stage=session.stage,
            progress=session.progress,
            error=err_dto,
            state=session.state,
            job_type=session.job_type,
        )


@router.get("/sessions/{session_id}/result", response_model=ResultResponse)
def get_result(session_id: str, request: Request) -> ResultResponse:
    manager = _get_manager(request)
    with manager.lock:
        session = manager.get_session(session_id, touch=True)
        if not session.run_done or session.result_processed is None or session.result_paragraphs is None:
            raise APIError(
                message_vi="Chưa có kết quả chuyển đổi cho phiên này.",
                hint_vi="Hãy gọi /run và đợi quá trình chuyển đổi hoàn tất trước khi xem kết quả.",
                status_code=409,
            )
        raw_dtos = [SegmentDTO.from_segment(s) for s in (session.result_raw or [])]
        proc_dtos = [SegmentDTO.from_segment(s) for s in session.result_processed]
        para_dtos = [ParagraphDTO.from_paragraph(p) for p in session.result_paragraphs]
        rep_dtos = [ReplacementDTO.from_replacement(r) for r in session.result_replacements]
        summary_dto = SummaryDTO.from_summary(session.result_summary)
        warnings = list(session.result_warnings)
        duration = round(session.duration, 3)
        available_files = [fmt for fmt in ("srt", "vtt", "txt", "docx") if fmt in session.result_files]
        rtf = dict(session.result_rtf)
        detected_topic_dto = (
            DetectedTopicDTO.from_detected_topic(session.result_detected_topic)
            if session.result_detected_topic is not None
            else None
        )
        suspicious_dtos = [
            SuspiciousItemDTO.from_suspicious_item(item) for item in session.result_suspicious
        ]
        glossary_stats = dict(session.result_glossary_stats)

    return ResultResponse(
        raw=raw_dtos,
        processed=proc_dtos,
        paragraphs=para_dtos,
        replacements=rep_dtos,
        summary=summary_dto,
        warnings=warnings,
        duration=duration,
        files=available_files,
        rtf=rtf,
        detected_topic=detected_topic_dto,
        suspicious=suspicious_dtos,
        glossary_stats=glossary_stats,
    )


@router.get("/sessions/{session_id}/audio")
def stream_audio(session_id: str, request: Request):
    manager = _get_manager(request)
    with manager.lock:
        session = manager.get_session(session_id, touch=True)
        audio_path = session.audio_path

    if audio_path is None or not audio_path.exists():
        raise APIError(
            message_vi="Chưa có tệp âm thanh trong phiên này.",
            hint_vi="Hãy tải lên tệp âm thanh trước khi phát.",
            status_code=404,
        )

    file_size = audio_path.stat().st_size
    media_type = _AUDIO_MEDIA_TYPES.get(audio_path.suffix.lower(), "application/octet-stream")
    range_header = request.headers.get("range")

    if range_header is None:
        return StreamingResponse(
            _iter_file_slice(audio_path, 0, file_size),
            status_code=200,
            media_type=media_type,
            headers={
                "Accept-Ranges": "bytes",
                "Content-Length": str(file_size),
            },
        )

    parsed_range = _parse_byte_range(range_header, file_size)
    if parsed_range is None:
        return JSONResponse(
            status_code=416,
            content={
                "message_vi": "Phạm vi byte (Range) yêu cầu không hợp lệ.",
                "hint_vi": "Hãy tải lại trình phát âm thanh hoặc kiểm tra header Range.",
            },
            headers={
                "Accept-Ranges": "bytes",
                "Content-Range": f"bytes */{file_size}",
            },
        )

    start, end = parsed_range
    chunk_len = end - start + 1
    return StreamingResponse(
        _iter_file_slice(audio_path, start, chunk_len),
        status_code=206,
        media_type=media_type,
        headers={
            "Accept-Ranges": "bytes",
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Content-Length": str(chunk_len),
        },
    )


@router.put("/sessions/{session_id}/edits", response_model=EditsResponse)
def update_edits(
    session_id: str,
    body: EditsRequest,
    request: Request,
) -> EditsResponse:
    manager = _get_manager(request)
    cfg = _get_cfg(request)

    new_segments = [s.to_segment() for s in body.segments]
    new_paragraphs = [p.to_paragraph() for p in body.paragraphs]

    try:
        validate_segments(new_segments)
    except ValueError as exc:
        raise APIError(
            message_vi=f"Dữ liệu phụ đề không hợp lệ: {exc}",
            hint_vi="Đảm bảo mọi đoạn có start >= 0, end > start và mốc start tăng dần.",
            status_code=400,
        ) from None

    for idx, para in enumerate(new_paragraphs):
        if para.start < 0 or para.end < para.start:
            raise APIError(
                message_vi=f"Mốc thời gian đoạn văn thứ {idx + 1} không hợp lệ.",
                hint_vi="Đảm bảo mỗi đoạn văn có start >= 0 và end >= start.",
                status_code=400,
            )

    with manager.lock:
        session = manager.get_session(session_id, touch=True)
        if session.state in ("queued", "running"):
            raise APIError(
                message_vi="Phiên đang chạy tác vụ xử lý, chưa thể lưu chỉnh sửa lúc này.",
                hint_vi="Vui lòng đợi tác vụ hoàn tất rồi lưu lại.",
                status_code=409,
            )
        if not session.run_done:
            raise APIError(
                message_vi="Chưa có kết quả chuyển đổi để chỉnh sửa.",
                hint_vi="Hãy chạy chuyển đổi trước khi lưu chỉnh sửa.",
                status_code=409,
            )

        previous_segments = list(session.result_processed or [])
        suggested_terms_raw = extract_correction_suggestions(previous_segments, new_segments)
        suggested_domain = (
            normalize_nfc(session.result_detected_topic.domain_slug)
            if session.result_detected_topic is not None
            and session.result_detected_topic.domain_slug
            else ""
        )

        out_dir = session.session_dir / "outputs"
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = session.result_title or "transcript"

        srt_path = session.result_files.get("srt", out_dir / f"{stem}.srt")
        vtt_path = session.result_files.get("vtt", out_dir / f"{stem}.vtt")
        txt_path = session.result_files.get("txt", out_dir / f"{stem}.txt")
        docx_path = session.result_files.get("docx", out_dir / f"{stem}.docx")

        cues = build_cues(new_segments, cfg)
        srt_path.write_text(to_srt(cues), encoding="utf-8")
        vtt_path.write_text(to_vtt(cues), encoding="utf-8")
        export_txt(new_paragraphs, txt_path)
        export_docx(new_paragraphs, title=stem, path=docx_path)

        session.result_processed = new_segments
        session.result_paragraphs = new_paragraphs
        session.result_files["srt"] = srt_path
        session.result_files["vtt"] = vtt_path
        session.result_files["txt"] = txt_path
        session.result_files["docx"] = docx_path

    _LOGGER.info(
        "Saved edits for session %s (segments=%d, paragraphs=%d)",
        session.session_id,
        len(new_segments),
        len(new_paragraphs),
    )
    return EditsResponse(
        segments=[SegmentDTO.from_segment(s) for s in new_segments],
        paragraphs=[ParagraphDTO.from_paragraph(p) for p in new_paragraphs],
        updated=True,
        suggested_terms=[
            TermCorrectionSuggestionDTO.from_suggestion(item)
            for item in suggested_terms_raw
        ],
        suggested_domain=suggested_domain,
    )


@router.get("/sessions/{session_id}/files/{fmt}")
def download_output_file(session_id: str, fmt: str, request: Request) -> FileResponse:
    manager = _get_manager(request)
    normalized_fmt = fmt.strip().lower()
    if normalized_fmt not in _DOWNLOAD_MEDIA_TYPES:
        raise APIError(
            message_vi=f"Định dạng tải xuống '{fmt}' không được hỗ trợ.",
            hint_vi="Chỉ hỗ trợ tải các định dạng: txt, docx, srt, vtt.",
            status_code=400,
        )

    with manager.lock:
        session = manager.get_session(session_id, touch=True)
        file_path = session.result_files.get(normalized_fmt)

    if not session.run_done or file_path is None or not file_path.exists():
        raise APIError(
            message_vi=f"Chưa có tệp kết quả định dạng .{normalized_fmt} cho phiên này.",
            hint_vi="Hãy chạy chuyển đổi hoàn tất trước khi tải tệp xuống.",
            status_code=404,
        )

    return FileResponse(
        path=file_path,
        media_type=_DOWNLOAD_MEDIA_TYPES[normalized_fmt],
        filename=file_path.name,
    )


@router.delete("/sessions/{session_id}", response_model=DeleteSessionResponse)
def delete_session(session_id: str, request: Request) -> DeleteSessionResponse:
    manager = _get_manager(request)
    manager.delete_session(session_id)
    return DeleteSessionResponse(deleted=True, session_id=session_id.lower())


@router.post("/eval/score", response_model=EvalScoreResponse)
def evaluate_score(body: EvalScoreRequest, request: Request) -> EvalScoreResponse:
    session_id = _nfc_opt(body.session_id)
    hyp_text = _nfc_opt(body.hyp_text)
    hyp_subtitle = _nfc_opt(body.hyp_subtitle)
    hyp_summary = _nfc_opt(body.hyp_summary)
    hyp_toc = (
        [{"start": float(item.start), "title": normalize_nfc(item.title)} for item in body.hyp_toc]
        if body.hyp_toc is not None
        else None
    )

    ref_text = _nfc_opt(body.ref_text)
    ref_subtitle = _nfc_opt(body.ref_subtitle)
    ref_terms_csv = _nfc_opt(body.ref_terms_csv)
    ref_summary = _nfc_opt(body.ref_summary)
    ref_toc = (
        [{"start": float(item.start), "title": normalize_nfc(item.title)} for item in body.ref_toc]
        if body.ref_toc is not None
        else None
    )

    hyp_segments = None
    resolved_session_id: str | None = None
    if session_id is not None:
        manager = _get_manager(request)
        with manager.lock:
            session = manager.get_session(session_id, touch=True)
            if not session.run_done or session.result_processed is None:
                raise APIError(
                    message_vi="Phiên làm việc chưa hoàn tất chuyển đổi nên chưa thể chấm điểm.",
                    hint_vi="Hãy đợi quá trình xử lý hoàn tất trước khi thực hiện đánh giá.",
                    status_code=400,
                )
            resolved_session_id = session.session_id
            hyp_segments = list(session.result_processed)
            session_summary = session.result_summary
        if hyp_summary is None and session_summary is not None:
            hyp_summary = _nfc_opt(session_summary.overall)
        if hyp_toc is None and session_summary is not None:
            hyp_toc = [
                {"start": float(sec.start), "title": normalize_nfc(sec.title)}
                for sec in session_summary.sections
            ]
    elif not any((hyp_text, hyp_subtitle, hyp_summary, hyp_toc)):
        raise APIError(
            message_vi="Thiếu dữ liệu đầu ra của hệ thống để chấm điểm.",
            hint_vi="Hãy chọn một phiên đã xử lý hoặc nhập văn bản/phụ đề/tóm tắt/mục lục đầu ra.",
            status_code=400,
        )

    if not any((ref_text, ref_subtitle, ref_terms_csv, ref_summary, ref_toc)):
        raise APIError(
            message_vi="Chưa có nhãn chuẩn nào để chấm điểm.",
            hint_vi="Hãy nhập ít nhất một loại nhãn chuẩn (L2 văn bản, L3 phụ đề, L4 thuật ngữ hoặc L5 tóm tắt/mục lục).",
            status_code=400,
        )

    try:
        if hyp_subtitle is not None:
            hyp_segments = parse_subtitle_text(hyp_subtitle)
        ref_segments = parse_subtitle_text(ref_subtitle) if ref_subtitle is not None else None
        ref_terms = parse_terms_csv(ref_terms_csv) if ref_terms_csv is not None else None
        result = score_single_evaluation(
            hyp_text=hyp_text,
            hyp_segments=hyp_segments,
            hyp_summary=hyp_summary,
            hyp_toc=hyp_toc,
            ref_text=ref_text,
            ref_segments=ref_segments,
            ref_terms=ref_terms,
            ref_summary=ref_summary,
            ref_toc=ref_toc,
        )
    except UserError as exc:
        raise APIError(
            message_vi=exc.message_vi,
            hint_vi=exc.hint_vi,
            status_code=400,
        ) from None

    source = "session" if resolved_session_id is not None else "manual"
    _LOGGER.info(
        "Scored evaluation (source=%s, session_id=%s, hyp_segments=%d, ref_segments=%d, ref_terms=%d, warnings=%d)",
        source,
        resolved_session_id or "-",
        len(hyp_segments) if hyp_segments else 0,
        len(ref_segments) if ref_segments else 0,
        len(ref_terms) if ref_terms else 0,
        len(result["label_warnings"]),
    )
    return EvalScoreResponse(
        wer=result["wer"],
        terms=result["terms"],
        timing=result["timing"],
        summary=result["summary"],
        label_warnings=result["label_warnings"],
        meta={
            "source": source,
            "session_id": resolved_session_id,
            "evaluated_at": datetime.now(timezone.utc).isoformat(),
        },
    )


@router.get("/eval/experiments", response_model=ExperimentsListResponse)
def list_experiments(request: Request) -> ExperimentsListResponse:
    results_dir = _get_results_dir(request)
    runs = list_experiment_runs(results_dir)
    _LOGGER.info("Listed experiment runs (count=%d)", len(runs))
    return ExperimentsListResponse(
        runs=[ExperimentRunSummaryDTO(**row) for row in runs]
    )


@router.get("/eval/experiments/{run_id}")
def get_experiment_detail(run_id: str, request: Request) -> dict[str, Any]:
    results_dir = _get_results_dir(request)
    try:
        payload = load_experiment_run(results_dir, run_id)
    except UserError as exc:
        status_code = 404 if "Không tìm thấy" in exc.message_vi else 400
        raise APIError(
            message_vi=exc.message_vi,
            hint_vi=exc.hint_vi,
            status_code=status_code,
        ) from None
    _LOGGER.info("Loaded experiment run %s", run_id)
    return payload
