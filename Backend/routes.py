"""Các endpoint FastAPI dưới tiền tố /api (Task 15a: FR-02, FR-05, FR-42–44, NFR-07, NFR-08)."""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Iterator
from pathlib import Path

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from api_schemas import (
    APIError,
    CandidateDTO,
    CandidatesResponse,
    DeleteSessionResponse,
    DocUploadResponse,
    DomainItem,
    DomainsResponse,
    EditsRequest,
    EditsResponse,
    ErrorResponse,
    FileUploadResponse,
    JobQueuedResponse,
    ParagraphDTO,
    PrepareRequest,
    ReplacementDTO,
    ResultResponse,
    RunRequest,
    SaveGlossaryRequest,
    SaveGlossaryResponse,
    SegmentDTO,
    SessionCreateResponse,
    StatusResponse,
    SummaryDTO,
    TermsUploadResponse,
    normalize_nfc,
)
from config import Config
from errors import UserError
from export import export_docx, export_txt
from glossary import load_glossary, load_user_terms
from jobs import JobWorker
from preprocess import validate_input
from schemas import validate_segments
from session import SessionManager
from subtitle import build_cues, to_srt, to_vtt
from transcript_terms import extract_doc_text
from wiki_terms import save_domain_glossary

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
    items: list[DomainItem] = []
    if glossaries_dir.is_dir():
        for path in sorted(glossaries_dir.glob("*.json"), key=lambda p: p.stem.lower()):
            try:
                terms = load_glossary(path)
            except UserError:
                continue
            domain_id = normalize_nfc(path.stem)
            items.append(
                DomainItem(
                    id=domain_id,
                    name=domain_id,
                    term_count=len(terms),
                )
            )
    return DomainsResponse(domains=items)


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


@router.post("/sessions/{session_id}/doc", response_model=DocUploadResponse)
async def upload_reference_doc(
    session_id: str,
    request: Request,
    file: UploadFile = File(...),
) -> DocUploadResponse:
    manager = _get_manager(request)
    cfg = _get_cfg(request)

    session = manager.begin_op(session_id)
    tmp_path: Path | None = None
    try:
        ext = _safe_extension(file.filename)
        max_bytes = int(cfg.transcript.max_doc_mb * 1024 * 1024)
        tmp_path = session.session_dir / f".upload_doc_{uuid.uuid4().hex[:8]}{ext}"

        await _stream_upload_to_path(
            upload=file,
            dest=tmp_path,
            max_bytes=max_bytes,
            limit_mb=cfg.transcript.max_doc_mb,
            label_vi="tài liệu tham khảo",
        )

        doc_text = extract_doc_text(tmp_path, cfg.transcript.max_doc_chars)

        with manager.lock:
            if session.deleted:
                raise APIError(
                    message_vi="Phiên làm việc đã bị xóa trong lúc tải tài liệu.",
                    hint_vi="Hãy tạo phiên mới và thử lại.",
                    status_code=404,
                )
            if session.doc_path is not None and session.doc_path.exists():
                try:
                    session.doc_path.unlink()
                except OSError:
                    pass
            final_path = session.session_dir / f"doc{ext}"
            tmp_path.replace(final_path)
            tmp_path = None
            session.doc_path = final_path
            session.doc_text = doc_text

        _LOGGER.info(
            "Uploaded reference doc for session %s (chars=%d)",
            session.session_id,
            len(doc_text),
        )
        return DocUploadResponse(chars=len(doc_text))
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        manager.end_op(session)


@router.post("/sessions/{session_id}/prepare", response_model=JobQueuedResponse, status_code=202)
def start_prepare(
    session_id: str,
    body: PrepareRequest,
    request: Request,
) -> JobQueuedResponse:
    worker = _get_worker(request)
    worker.enqueue_prepare(session_id, body)
    return JobQueuedResponse(status="queued", session_id=session_id.lower())


@router.get("/sessions/{session_id}/candidates", response_model=CandidatesResponse)
def get_candidates(session_id: str, request: Request) -> CandidatesResponse:
    manager = _get_manager(request)
    with manager.lock:
        session = manager.get_session(session_id, touch=True)
        if not session.prepare_done:
            raise APIError(
                message_vi="Bước chuẩn bị thuật ngữ chưa hoàn tất nên chưa có danh sách ứng viên.",
                hint_vi="Hãy gọi /prepare và chờ trạng thái hoàn tất trước khi lấy danh sách ứng viên.",
                status_code=409,
            )
        candidates_dto = [CandidateDTO.from_candidate(c) for c in session.candidates]
        warnings = list(session.candidate_warnings)
    return CandidatesResponse(candidates=candidates_dto, warnings=warnings)


@router.post("/sessions/{session_id}/glossary", response_model=SaveGlossaryResponse)
def save_glossary(
    session_id: str,
    body: SaveGlossaryRequest,
    request: Request,
) -> SaveGlossaryResponse:
    manager = _get_manager(request)
    glossaries_dir = _get_glossaries_dir(request)
    manager.get_session(session_id, touch=True)

    approved = [item.to_term() for item in body.approved_terms if item.term.strip()]
    saved_path = save_domain_glossary(body.domain, approved, glossaries_dir)
    _LOGGER.info(
        "Saved domain glossary '%s' from session %s (approved=%d)",
        saved_path.stem,
        session_id.lower(),
        len(approved),
    )
    return SaveGlossaryResponse(
        domain=saved_path.stem,
        saved_count=len(approved),
        filename=saved_path.name,
    )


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
