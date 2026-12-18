"""Quản lý vòng đời phiên làm việc, thư mục tạm và quét dọn phiên quá hạn (Task 15a)."""

from __future__ import annotations

import logging
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from api_schemas import APIError
from schemas import DetectedTopic, Paragraph, Replacement, Segment, SlideEntry, SuspiciousItem, Term
from summarize import Summary

_LOGGER = logging.getLogger(__name__)


def _is_valid_uuid4(value: str) -> bool:
    if not isinstance(value, str):
        return False
    if "/" in value or "\\" in value or ".." in value or "\x00" in value:
        return False
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError):
        return False
    return parsed.version == 4 and str(parsed) == value.lower()


def validate_session_id(session_id: str) -> str:
    """Xác thực session_id phải là UUID4 chuẩn, chặn mọi đường dẫn vượt cấp."""
    if not _is_valid_uuid4(session_id):
        raise APIError(
            message_vi="Mã phiên làm việc không hợp lệ hoặc không tồn tại.",
            hint_vi="Hãy tạo phiên làm việc mới và thử lại.",
            status_code=404,
        )
    return session_id.lower()


@dataclass
class SessionData:
    session_id: str
    session_dir: Path
    created_at: float
    last_accessed: float
    active: bool = False
    active_ops: int = 0
    deleted: bool = False

    audio_path: Path | None = None
    audio_filename: str | None = None
    duration: float = 0.0

    user_terms_path: Path | None = None
    user_terms: list[Term] = field(default_factory=list)
    context_doc_path: Path | None = None
    context_doc_filename: str | None = None
    context_doc_text: str | None = None
    context_doc_slides: list[SlideEntry] = field(default_factory=list)
    context_doc_kind: str | None = None

    stage: str = "chờ xử lý"
    progress: float = 0.0
    state: str = "idle"  # idle | queued | running | done | error
    job_type: str | None = None  # run
    error: tuple[str, str] | None = None

    result_raw: list[Segment] | None = None
    result_processed: list[Segment] | None = None
    result_paragraphs: list[Paragraph] | None = None
    result_replacements: list[Replacement] = field(default_factory=list)
    result_summary: Summary | None = None
    result_warnings: list[str] = field(default_factory=list)
    result_rtf: dict[str, float] = field(default_factory=dict)
    result_files: dict[str, Path] = field(default_factory=dict)
    result_title: str = ""
    result_detected_topic: DetectedTopic | None = None
    result_suspicious: list[SuspiciousItem] = field(default_factory=list)
    result_glossary_stats: dict[str, int] = field(default_factory=dict)
    run_done: bool = False

    def is_in_use(self) -> bool:
        return self.active or self.active_ops > 0 or self.state in ("queued", "running")


class SessionManager:
    """Kho phiên làm việc an toàn đa luồng với thư mục riêng và dọn dẹp theo TTL."""

    def __init__(self, sessions_dir: Path, ttl_s: float = 3600.0) -> None:
        self.sessions_dir = Path(sessions_dir)
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self.ttl_s = max(1.0, float(ttl_s))
        self._lock = threading.RLock()
        self._sessions: dict[str, SessionData] = {}

    @property
    def lock(self) -> threading.RLock:
        return self._lock

    def _safe_session_dir(self, session_id: str) -> Path:
        root_resolved = self.sessions_dir.resolve()
        target = self.sessions_dir / session_id
        if target.resolve().parent != root_resolved:
            raise APIError(
                message_vi="Đường dẫn phiên làm việc không hợp lệ.",
                hint_vi="Hãy tạo phiên làm việc mới và thử lại.",
                status_code=400,
            )
        return target

    def create_session(self) -> SessionData:
        now = time.time()
        session_id = str(uuid.uuid4())
        session_dir = self._safe_session_dir(session_id)
        session_dir.mkdir(parents=True, exist_ok=True)
        session = SessionData(
            session_id=session_id,
            session_dir=session_dir,
            created_at=now,
            last_accessed=now,
        )
        with self._lock:
            self._sessions[session_id] = session
        _LOGGER.info("Created session %s", session_id)
        return session

    def get_session(self, session_id: str, *, touch: bool = True) -> SessionData:
        valid_id = validate_session_id(session_id)
        with self._lock:
            session = self._sessions.get(valid_id)
            if session is None or session.deleted:
                raise APIError(
                    message_vi="Không tìm thấy phiên làm việc yêu cầu hoặc phiên đã kết thúc.",
                    hint_vi="Hãy tạo phiên làm việc mới và tải lại tệp nếu cần.",
                    status_code=404,
                )
            if touch:
                session.last_accessed = time.time()
            return session

    def begin_op(self, session_id: str) -> SessionData:
        with self._lock:
            session = self.get_session(session_id, touch=True)
            session.active_ops += 1
            return session

    def end_op(self, session: SessionData) -> None:
        with self._lock:
            session.active_ops = max(0, session.active_ops - 1)
            session.last_accessed = time.time()

    def clear_audio_and_derived(self, session: SessionData) -> None:
        """Xóa tệp âm thanh cũ, cache ASR thô, ứng viên và kết quả cũ khi tải tệp mới."""
        with self._lock:
            if session.audio_path is not None and session.audio_path.exists():
                try:
                    session.audio_path.unlink()
                except OSError:
                    pass

            if session.session_dir.exists():
                for raw_cache in session.session_dir.glob("raw_pass_*.json*"):
                    try:
                        raw_cache.unlink()
                    except OSError:
                        pass

                outputs_dir = session.session_dir / "outputs"
                if outputs_dir.exists():
                    shutil.rmtree(outputs_dir, ignore_errors=True)

            session.audio_path = None
            session.audio_filename = None
            session.duration = 0.0
            session.result_raw = None
            session.result_processed = None
            session.result_paragraphs = None
            session.result_replacements = []
            session.result_summary = None
            session.result_warnings = []
            session.result_rtf = {}
            session.result_files = {}
            session.result_title = ""
            session.result_detected_topic = None
            session.result_suspicious = []
            session.result_glossary_stats = {}
            session.run_done = False
            session.stage = "chờ xử lý"
            session.progress = 0.0
            session.state = "idle"
            session.job_type = None
            session.error = None
            session.last_accessed = time.time()

    def delete_session(self, session_id: str) -> None:
        valid_id = validate_session_id(session_id)
        with self._lock:
            session = self._sessions.pop(valid_id, None)
            if session is None:
                raise APIError(
                    message_vi="Không tìm thấy phiên làm việc cần xóa.",
                    hint_vi="Phiên có thể đã được xóa trước đó hoặc đã hết hạn.",
                    status_code=404,
                )
            session.deleted = True
            target_dir = session.session_dir

        shutil.rmtree(target_dir, ignore_errors=True)
        _LOGGER.info("Deleted session %s", valid_id)

    def _dir_latest_mtime(self, directory: Path) -> float:
        latest = directory.stat().st_mtime
        try:
            for item in directory.rglob("*"):
                try:
                    mtime = item.stat().st_mtime
                    if mtime > latest:
                        latest = mtime
                except OSError:
                    continue
        except OSError:
            pass
        return latest

    def cleanup_expired(self, now: float | None = None) -> list[str]:
        """Quét và xóa các phiên nhàn rỗi quá hạn TTL; tuyệt đối không xóa phiên đang dùng."""
        current = time.time() if now is None else float(now)
        removed_ids: list[str] = []
        dirs_to_delete: list[Path] = []

        with self._lock:
            for sid, session in list(self._sessions.items()):
                if session.is_in_use():
                    continue
                if (current - session.last_accessed) > self.ttl_s:
                    session.deleted = True
                    self._sessions.pop(sid, None)
                    dirs_to_delete.append(session.session_dir)
                    removed_ids.append(sid)

            active_ids = set(self._sessions.keys())

        for target_dir in dirs_to_delete:
            shutil.rmtree(target_dir, ignore_errors=True)

        # Dọn thêm các thư mục phiên mồ côi trên đĩa (từ lần chạy trước của máy chủ)
        if self.sessions_dir.exists():
            for entry in self.sessions_dir.iterdir():
                if not entry.is_dir():
                    continue
                if not _is_valid_uuid4(entry.name):
                    continue
                if entry.name in active_ids:
                    continue
                try:
                    latest_mtime = self._dir_latest_mtime(entry)
                except OSError:
                    continue
                if (current - latest_mtime) > self.ttl_s:
                    shutil.rmtree(entry, ignore_errors=True)
                    if entry.name not in removed_ids:
                        removed_ids.append(entry.name)

        if removed_ids:
            _LOGGER.info("Cleaned up %d expired session(s)", len(removed_ids))
        return removed_ids
