"""Nhận dạng giọng nói (ASR), chia chunk chồng lấn không lặp câu và cache kết quả thô.

Đáp ứng Task 3 (FR-16–21, AT-07):
- Hỗ trợ faster-whisper và PhoWhisper (dùng chung CTranslate2) đổi qua config.
- Bật vad_filter của faster-whisper để giữ mốc thời gian theo âm thanh gốc.
- Chia chunk chồng lấn cho tệp dài và ghép lại không lặp câu, đánh id liên tục.
- Lưu cache ASR thô vào results/ chỉ khi mode == "experiment" (tắt hoàn toàn ở mode == "web").
"""

from __future__ import annotations

import ctypes
import hashlib
import importlib.metadata
import inspect
import io
import json
import logging
import math
import os
import re
import sys
import tempfile
import unicodedata
import wave
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Protocol

from config import Config
from errors import UserError
from schemas import Segment, Word, validate_segments

DEFAULT_RESULTS_CACHE_DIR = Path(__file__).resolve().parent / "results" / "asr_cache"
_NON_WORD_RE = re.compile(r"[^\w\s]+", re.UNICODE)
_OVERLAP_TIME_TOLERANCE_S = 2.0
_OVERLAP_TEXT_SIMILARITY = 0.78
_VALID_PIPELINES = {"standard", "batched"}
_LOGGER = logging.getLogger(__name__)


class ASRBackend(Protocol):
    def transcribe(
        self,
        wav: Path | Any,
        initial_prompt: str | None = None,
        hotwords: str | None = None,
        *,
        pipeline: str | None = None,
        word_timestamps: bool | None = None,
    ) -> list[Segment]: ...


def _invoke_backend_transcribe(
    backend: ASRBackend,
    wav: Path | Any,
    initial_prompt: str | None,
    hotwords: str | None,
    pipeline: str | None,
    word_timestamps: bool | None = None,
) -> list[Segment]:
    """Gọi backend.transcribe tương thích cả stub 2 tham số cũ lẫn chữ ký có hotwords/pipeline/word_timestamps."""
    try:
        params = inspect.signature(backend.transcribe).parameters
        accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        return backend.transcribe(wav, initial_prompt)

    kwargs: dict[str, Any] = {}
    if accepts_var_kw or "hotwords" in params:
        kwargs["hotwords"] = hotwords
    if accepts_var_kw or "pipeline" in params:
        kwargs["pipeline"] = pipeline
    if accepts_var_kw or "word_timestamps" in params:
        kwargs["word_timestamps"] = word_timestamps
    return backend.transcribe(wav, initial_prompt, **kwargs)


def _clamp_probability(raw_prob: Any) -> float | None:
    """Chuẩn hóa xác suất mức từ về [0.0, 1.0]; trả None nếu thiếu hoặc không hữu hạn."""
    if raw_prob is None or isinstance(raw_prob, bool):
        return None
    try:
        val = float(raw_prob)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val):
        return None
    return max(0.0, min(1.0, val))


def _get_faster_whisper_version() -> str:
    try:
        return importlib.metadata.version("faster-whisper")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _decode_audio_compat(wav: Path, sampling_rate: int = 16000) -> Any:
    """Giải mã âm thanh thành mảng float32 16 kHz mono không truyền metadata_errors (tương thích PyAV 19+)."""
    import av  # type: ignore[import-not-found]
    import numpy as np  # type: ignore[import-not-found]

    resampler = av.audio.resampler.AudioResampler(
        format="s16",
        layout="mono",
        rate=sampling_rate,
    )
    raw_buffer = io.BytesIO()
    with av.open(str(Path(wav)), mode="r") as container:
        for frame in container.decode(audio=0):
            for resampled in resampler.resample(frame):
                raw_buffer.write(resampled.to_ndarray().tobytes())
        for resampled in resampler.resample(None):
            raw_buffer.write(resampled.to_ndarray().tobytes())

    data = raw_buffer.getvalue()
    if not data:
        return np.zeros(0, dtype=np.float32)
    return np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0


def _call_with_audio_compat(runner: Any, wav: Path | Any, **kwargs: Any) -> Any:
    """Gọi runner.transcribe trực tiếp nếu wav là mảng âm thanh, ngược lại truyền str(wav) + fallback PyAV."""
    if not isinstance(wav, (str, Path)):
        return runner.transcribe(wav, **kwargs)
    wav_path = Path(wav)
    try:
        return runner.transcribe(str(wav_path), **kwargs)
    except TypeError as exc:
        if "metadata_errors" not in str(exc):
            raise
        audio_arr = _decode_audio_compat(wav_path)
        return runner.transcribe(audio_arr, **kwargs)


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _norm_for_dedup(text: str) -> str:
    cleaned = _NON_WORD_RE.sub(" ", _nfc(text).lower())
    return " ".join(cleaned.split())


_CUDA_LIBS_REGISTERED = False


def _register_cuda_libs() -> None:
    """Nạp thư viện CUDA 12 / cuDNN 9 từ gói pip nvidia-* trong .venv trước khi gọi CTranslate2."""
    global _CUDA_LIBS_REGISTERED
    if _CUDA_LIBS_REGISTERED:
        return
    _CUDA_LIBS_REGISTERED = True

    if sys.platform == "win32":
        nvidia_root = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
        for pkg in ("cublas", "cudnn"):
            bin_dir = nvidia_root / pkg / "bin"
            if bin_dir.is_dir():
                if hasattr(os, "add_dll_directory"):
                    try:
                        os.add_dll_directory(str(bin_dir))
                    except OSError:
                        pass
                os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
        return

    nvidia_roots: list[Path] = [
        Path(sys.prefix)
        / "lib"
        / f"python{sys.version_info.major}.{sys.version_info.minor}"
        / "site-packages"
        / "nvidia"
    ]
    for entry in sys.path:
        cand = Path(entry) / "nvidia"
        if cand.is_dir() and cand not in nvidia_roots:
            nvidia_roots.append(cand)

    rel_libs = (
        "cublas/lib/libcublasLt.so.12",
        "cublas/lib/libcublas.so.12",
        "cudnn/lib/libcudnn_ops.so.9",
        "cudnn/lib/libcudnn_cnn.so.9",
        "cudnn/lib/libcudnn.so.9",
    )
    rtld_global = getattr(ctypes, "RTLD_GLOBAL", 0)
    for root in nvidia_roots:
        if not root.is_dir():
            continue
        for rel in rel_libs:
            lib_path = root / rel
            if lib_path.is_file():
                try:
                    ctypes.CDLL(str(lib_path), mode=rtld_global)
                except OSError:
                    pass


def _can_load_any_library(candidates: tuple[str, ...]) -> bool:
    rtld_global = getattr(ctypes, "RTLD_GLOBAL", 0)
    for lib_name in candidates:
        try:
            ctypes.CDLL(lib_name, mode=rtld_global)
            return True
        except OSError:
            continue
    return False


def _is_cuda_runtime_available() -> bool:
    """Kiểm tra CUDA + cuBLAS + cuDNN thật sự nạp được trước khi chọn GPU (tránh crash CTranslate2)."""
    _register_cuda_libs()
    try:
        import ctranslate2  # type: ignore[import-not-found]

        if ctranslate2.get_cuda_device_count() <= 0:
            return False
    except Exception:
        return False

    if sys.platform == "win32":
        cublas_libs = ("cublas64_12.dll",)
        cudnn_libs = ("cudnn_ops64_9.dll", "cudnn_ops_infer64_8.dll")
    else:
        cublas_libs = ("libcublas.so.12",)
        cudnn_libs = ("libcudnn_ops.so.9", "libcudnn_ops_infer64_8.so", "libcudnn_ops_infer.so.8")

    return _can_load_any_library(cublas_libs) and _can_load_any_library(cudnn_libs)


class FasterWhisperBackend:
    """Backend ASR dùng faster-whisper (CTranslate2) hỗ trợ pipeline standard và batched dùng chung model (FR-16, FR-19)."""

    def __init__(
        self,
        model_name: str,
        word_timestamps: bool = True,
        vad_filter: bool = True,
        language: str = "vi",
        batch_size: int = 8,
        default_pipeline: str = "standard",
        compute_type: str = "default",
        beam_size: int = 5,
    ) -> None:
        if default_pipeline not in _VALID_PIPELINES:
            raise UserError(
                message_vi=f"Pipeline ASR '{default_pipeline}' không hợp lệ.",
                hint_vi="Chọn 'standard' hoặc 'batched' cho default_pipeline.",
            )
        if batch_size <= 0:
            raise UserError(
                message_vi="Tham số batch_size phải lớn hơn 0.",
                hint_vi="Đặt batch_size là số nguyên dương (mặc định 8).",
            )
        self.model_name = model_name
        self.word_timestamps = word_timestamps
        self.vad_filter = vad_filter
        self.language = language
        self.batch_size = batch_size
        self.default_pipeline = default_pipeline
        self.compute_type = compute_type
        self.beam_size = beam_size
        self._model: Any = None
        self._batched_model: Any = None
        self._device: str = "cpu"

    def _load_model(self) -> Any:
        if self._model is not None:
            return self._model
        try:
            from faster_whisper import WhisperModel  # type: ignore[import-not-found]
        except ImportError:
            raise UserError(
                message_vi="Chưa cài đặt thư viện 'faster-whisper' để chạy nhận dạng giọng nói.",
                hint_vi="Cài đặt faster-whisper trong môi trường ảo (pip install faster-whisper) rồi thử lại.",
            ) from None

        if _is_cuda_runtime_available():
            try:
                self._model = WhisperModel(self.model_name, device="cuda", compute_type=self.compute_type)
                self._device = "cuda"
                _LOGGER.info(
                    "ASR đã nạp mô hình '%s' trên device=cuda (compute_type=%s).",
                    self.model_name,
                    self.compute_type,
                )
                return self._model
            except Exception as exc:
                _LOGGER.warning("Không thể nạp ASR trên CUDA (%s), fallback về CPU int8.", exc)
                pass

        try:
            self._model = WhisperModel(self.model_name, device="cpu", compute_type="int8")
            self._device = "cpu"
        except Exception:
            raise UserError(
                message_vi=f"Không thể nạp mô hình ASR '{self.model_name}'.",
                hint_vi="Kiểm tra lại tên/đường dẫn mô hình trong config.yaml hoặc định dạng CTranslate2.",
            ) from None
        return self._model

    def _load_batched_model(self) -> Any:
        if self._batched_model is not None:
            return self._batched_model
        model = self._load_model()
        try:
            from faster_whisper import BatchedInferencePipeline  # type: ignore[import-not-found]
        except ImportError:
            raise UserError(
                message_vi="Không thể khởi tạo BatchedInferencePipeline từ 'faster-whisper'.",
                hint_vi="Kiểm tra lại phiên bản faster-whisper==1.2.1 trong môi trường ảo.",
            ) from None
        self._batched_model = BatchedInferencePipeline(model=model)
        return self._batched_model

    def _log_hotwords_token_count(self, model: Any, hotwords: str | None, pipeline: str) -> None:
        if not hotwords or not hotwords.strip():
            return
        tokenizer = getattr(model, "hf_tokenizer", None)
        if tokenizer is None:
            return
        try:
            encoded = tokenizer.encode(" " + hotwords.strip())
            ids = getattr(encoded, "ids", encoded)
            token_count = len(ids)
            _LOGGER.info("ASR hotwords token_count=%d pipeline=%s", token_count, pipeline)
        except Exception:
            _LOGGER.info("ASR hotwords tokenizer_unavailable pipeline=%s", pipeline)

    def transcribe(
        self,
        wav: Path | Any,
        initial_prompt: str | None = None,
        hotwords: str | None = None,
        *,
        pipeline: str | None = None,
        word_timestamps: bool | None = None,
    ) -> list[Segment]:
        active_pipeline = pipeline if pipeline is not None else self.default_pipeline
        if active_pipeline not in _VALID_PIPELINES:
            raise UserError(
                message_vi=f"Pipeline ASR '{active_pipeline}' không hợp lệ.",
                hint_vi="Chỉ chấp nhận 'standard' hoặc 'batched'.",
            )
        active_wt = self.word_timestamps if word_timestamps is None else word_timestamps

        model = self._load_model()
        prompt = _nfc(initial_prompt) if initial_prompt else None
        hw = _nfc(hotwords) if hotwords else None
        self._log_hotwords_token_count(model, hw, active_pipeline)

        if active_pipeline == "batched":
            if self._device == "cpu" and self.batch_size > 1:
                _LOGGER.info(
                    "Đang chạy ASR pipeline=batched trên CPU với batch_size=%d.",
                    self.batch_size,
                )
            batched_model = self._load_batched_model()
            raw_segments, _ = _call_with_audio_compat(
                batched_model,
                wav,
                language=self.language,
                initial_prompt=prompt,
                hotwords=hw,
                vad_filter=True,
                without_timestamps=False,
                word_timestamps=active_wt,
                batch_size=self.batch_size,
                beam_size=self.beam_size,
            )
        else:
            raw_segments, _ = _call_with_audio_compat(
                model,
                wav,
                language=self.language,
                initial_prompt=prompt,
                hotwords=hw,
                vad_filter=self.vad_filter,
                word_timestamps=active_wt,
                beam_size=self.beam_size,
            )

        segments: list[Segment] = []
        for item in raw_segments:
            text = _nfc(str(getattr(item, "text", ""))).strip()
            if not text:
                continue
            start = max(0.0, float(getattr(item, "start", 0.0)))
            end = float(getattr(item, "end", start))
            if end <= start:
                end = round(start + 0.01, 4)

            words: list[Word] | None = None
            raw_words = getattr(item, "words", None)
            if active_wt and raw_words:
                parsed_words: list[Word] = []
                for rw in raw_words:
                    w_text = _nfc(str(getattr(rw, "word", ""))).strip()
                    if not w_text:
                        continue
                    w_start = max(0.0, float(getattr(rw, "start", start)))
                    w_end = max(w_start, float(getattr(rw, "end", w_start)))
                    w_prob = _clamp_probability(getattr(rw, "probability", None))
                    parsed_words.append(Word(start=w_start, end=w_end, text=w_text, probability=w_prob))
                words = parsed_words or None

            segments.append(
                Segment(
                    id=len(segments),
                    start=start,
                    end=end,
                    text=text,
                    words=words,
                )
            )
        return segments


class PhoWhisperBackend(FasterWhisperBackend):
    """Backend PhoWhisper chạy trên CTranslate2 dùng chung lõi với faster-whisper (FR-19)."""

    def __init__(
        self,
        model_name: str,
        word_timestamps: bool = True,
        vad_filter: bool = True,
        language: str = "vi",
        batch_size: int = 8,
        default_pipeline: str = "standard",
        compute_type: str = "default",
        beam_size: int = 5,
    ) -> None:
        resolved = model_name if model_name else "vinai/PhoWhisper-small"
        super().__init__(
            model_name=resolved,
            word_timestamps=word_timestamps,
            vad_filter=vad_filter,
            language=language,
            batch_size=batch_size,
            default_pipeline=default_pipeline,
            compute_type=compute_type,
            beam_size=beam_size,
        )


def get_backend(cfg: Config) -> ASRBackend:
    """Khởi tạo backend ASR dựa trên cfg.asr.backend (faster-whisper hoặc PhoWhisper)."""
    name = _nfc(cfg.asr.backend).strip().lower()
    if name == "faster-whisper":
        return FasterWhisperBackend(
            model_name=cfg.asr.model,
            word_timestamps=cfg.asr.word_timestamps,
            vad_filter=True,
            batch_size=cfg.asr.batch_size,
            default_pipeline=cfg.asr.main_pipeline,
            compute_type=cfg.asr.compute_type,
            beam_size=cfg.asr.beam_size,
        )
    if name in {"phowhisper", "pho-whisper"}:
        return PhoWhisperBackend(
            model_name=cfg.asr.model,
            word_timestamps=cfg.asr.word_timestamps,
            vad_filter=True,
            batch_size=cfg.asr.batch_size,
            default_pipeline=cfg.asr.main_pipeline,
            compute_type=cfg.asr.compute_type,
            beam_size=cfg.asr.beam_size,
        )
    raise UserError(
        message_vi=f"Mô hình/backend ASR '{cfg.asr.backend}' không được hỗ trợ.",
        hint_vi="Chọn 'faster-whisper' hoặc 'PhoWhisper' ở mục asr.backend trong config.yaml.",
    )


def _shift_segment(seg: Segment, offset_s: float) -> Segment:
    shifted_words: list[Word] | None = None
    if seg.words is not None:
        shifted_words = [
            Word(
                start=round(max(0.0, w.start + offset_s), 4),
                end=round(max(w.start + offset_s, w.end + offset_s), 4),
                text=_nfc(w.text).strip(),
                probability=w.probability,
            )
            for w in seg.words
            if w.text.strip()
        ] or None

    start = round(max(0.0, seg.start + offset_s), 4)
    end = round(seg.end + offset_s, 4)
    if end <= start:
        end = round(start + 0.001, 4)

    return Segment(
        id=seg.id,
        start=start,
        end=end,
        text=_nfc(seg.text).strip(),
        words=shifted_words,
    )


def _is_overlap_duplicate(existing: Segment, candidate: Segment) -> bool:
    if (
        existing.end < candidate.start - _OVERLAP_TIME_TOLERANCE_S
        or existing.start > candidate.end + _OVERLAP_TIME_TOLERANCE_S
    ):
        return False

    norm_a = _norm_for_dedup(existing.text)
    norm_b = _norm_for_dedup(candidate.text)
    if not norm_a or not norm_b:
        return False
    if norm_a == norm_b:
        return True
    if min(len(norm_a), len(norm_b)) >= 6 and (norm_a in norm_b or norm_b in norm_a):
        return True
    return SequenceMatcher(None, norm_a, norm_b).ratio() >= _OVERLAP_TEXT_SIMILARITY


def merge_chunks(chunks: list[tuple[float, list[Segment]]]) -> list[Segment]:
    """Ghép danh sách (offset, segments) từ các chunk chồng lấn: cộng offset, khử lặp câu, đánh id liên tục."""
    if not chunks:
        return []

    ordered_chunks = sorted(chunks, key=lambda item: item[0])
    merged: list[Segment] = []

    for offset_s, raw_segs in ordered_chunks:
        prior_count = len(merged)
        for seg in raw_segs:
            if not seg.text or not seg.text.strip():
                continue
            cand = _shift_segment(seg, offset_s)

            # Kiểm tra trùng lặp với các đoạn đã chấp nhận từ chunk trước trong vùng chồng lấn
            dup_index: int | None = None
            for idx in range(prior_count - 1, -1, -1):
                existing = merged[idx]
                if existing.end < cand.start - _OVERLAP_TIME_TOLERANCE_S:
                    break
                if _is_overlap_duplicate(existing, cand):
                    dup_index = idx
                    break

            if dup_index is not None:
                # Nếu câu ở chunk sau đầy đủ hơn (câu ở cuối chunk trước bị cắt dở), thay bằng bản đầy đủ
                existing = merged[dup_index]
                if len(_norm_for_dedup(cand.text)) > len(_norm_for_dedup(existing.text)) and cand.end > existing.end:
                    merged[dup_index] = cand
                continue

            merged.append(cand)

    # Bảo đảm start tăng dần đơn điệu, end > start và id liên tục 0..N-1
    final: list[Segment] = []
    for idx, seg in enumerate(merged):
        start = seg.start
        end = seg.end
        if final and start < final[-1].start:
            start = final[-1].end
        if end <= start:
            end = round(start + 0.001, 4)

        words = seg.words
        if words is not None:
            fixed_words: list[Word] = []
            for w in words:
                w_start = max(start, w.start)
                w_end = max(w_start, w.end)
                fixed_words.append(
                    Word(start=w_start, end=w_end, text=w.text, probability=w.probability)
                )
            words = fixed_words

        final.append(Segment(id=idx, start=start, end=end, text=seg.text, words=words))

    validate_segments(final)
    return final


def _hash_file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            block = fh.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _build_cache_key(
    wav: Path,
    cfg: Config,
    initial_prompt: str | None,
    hotwords: str | None = None,
    pipeline: str | None = None,
) -> str:
    active_pipeline = pipeline if pipeline is not None else cfg.asr.main_pipeline
    payload = {
        "audio_sha256": _hash_file_sha256(wav),
        "backend": cfg.asr.backend,
        "model": cfg.asr.model,
        "pipeline": active_pipeline,
        "batch_size": cfg.asr.batch_size if active_pipeline == "batched" else None,
        "initial_prompt": _nfc(initial_prompt) if initial_prompt else "",
        "hotwords": _nfc(hotwords) if hotwords else "",
        "word_timestamps": cfg.asr.word_timestamps,
        "chunk_duration_s": cfg.asr.chunk_duration_s,
        "chunk_overlap_s": cfg.asr.chunk_overlap_s,
        "faster_whisper_version": _get_faster_whisper_version(),
        "seed": cfg.seed,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _serialize_segments(segments: list[Segment]) -> list[dict[str, Any]]:
    data: list[dict[str, Any]] = []
    for seg in segments:
        entry: dict[str, Any] = {
            "id": seg.id,
            "start": seg.start,
            "end": seg.end,
            "text": seg.text,
            "words": None,
        }
        if seg.words is not None:
            entry["words"] = [
                {
                    "start": w.start,
                    "end": w.end,
                    "text": w.text,
                    "probability": w.probability,
                }
                for w in seg.words
            ]
        data.append(entry)
    return data


def _deserialize_segments(items: Any) -> list[Segment] | None:
    if not isinstance(items, list):
        return None
    segments: list[Segment] = []
    try:
        for item in items:
            raw_words = item.get("words")
            words: list[Word] | None = None
            if isinstance(raw_words, list):
                parsed_words: list[Word] = []
                for w in raw_words:
                    raw_prob = w.get("probability")
                    if raw_prob is None:
                        prob = None
                    elif isinstance(raw_prob, bool):
                        raise ValueError("Invalid boolean word probability")
                    else:
                        prob = float(raw_prob)
                    parsed_words.append(
                        Word(
                            start=float(w["start"]),
                            end=float(w["end"]),
                            text=_nfc(str(w["text"])),
                            probability=prob,
                        )
                    )
                words = parsed_words
            segments.append(
                Segment(
                    id=int(item["id"]),
                    start=float(item["start"]),
                    end=float(item["end"]),
                    text=_nfc(str(item["text"])),
                    words=words,
                )
            )
        validate_segments(segments)
    except (KeyError, TypeError, ValueError):
        return None
    return segments


def _read_wav_duration(wav: Path) -> float | None:
    try:
        with wave.open(str(wav), "rb") as wf:
            rate = wf.getframerate()
            frames = wf.getnframes()
            return frames / rate if rate > 0 else 0.0
    except (wave.Error, OSError):
        return None


def _transcribe_with_chunking(
    wav: Path,
    cfg: Config,
    backend: ASRBackend,
    initial_prompt: str | None,
    hotwords: str | None = None,
    pipeline: str | None = None,
    word_timestamps: bool | None = None,
) -> list[Segment]:
    duration_s = _read_wav_duration(wav)
    chunk_dur = cfg.asr.chunk_duration_s
    overlap = min(cfg.asr.chunk_overlap_s, max(0, chunk_dur - 1))
    active_wt = cfg.asr.word_timestamps if word_timestamps is None else word_timestamps

    if duration_s is None or chunk_dur <= 0 or duration_s <= chunk_dur:
        raw = _invoke_backend_transcribe(
            backend, wav, initial_prompt, hotwords, pipeline, word_timestamps=active_wt
        )
        return merge_chunks([(0.0, raw)])

    step_s = max(1.0, float(chunk_dur - overlap))
    chunks_out: list[tuple[float, list[Segment]]] = []

    with wave.open(str(wav), "rb") as wf:
        params = wf.getparams()
        rate = wf.getframerate()
        total_frames = wf.getnframes()

        with tempfile.TemporaryDirectory(prefix="termwise_asr_chunks_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            chunk_idx = 0
            offset_s = 0.0

            while True:
                start_frame = int(round(offset_s * rate))
                if start_frame >= total_frames:
                    break
                end_frame = min(total_frames, int(round((offset_s + chunk_dur) * rate)))
                if end_frame <= start_frame:
                    break

                wf.setpos(start_frame)
                frames_bytes = wf.readframes(end_frame - start_frame)
                chunk_wav = tmp_path / f"chunk_{chunk_idx:04d}.wav"
                with wave.open(str(chunk_wav), "wb") as out_wf:
                    out_wf.setparams(params)
                    out_wf.setnframes(end_frame - start_frame)
                    out_wf.writeframes(frames_bytes)

                segs = _invoke_backend_transcribe(
                    backend, chunk_wav, initial_prompt, hotwords, pipeline, word_timestamps=active_wt
                )
                chunks_out.append((offset_s, segs))

                if end_frame >= total_frames:
                    break
                offset_s += step_s
                chunk_idx += 1

    return merge_chunks(chunks_out)


def run_asr(
    wav: Path,
    cfg: Config,
    initial_prompt: str | None = None,
    hotwords: str | None = None,
    *,
    pipeline: str | None = None,
    backend: ASRBackend | None = None,
    cache_dir: Path | None = None,
) -> list[Segment]:
    """Chạy ASR trên tệp WAV (có chunk chồng lấn và cache thô ở mode='experiment')."""
    wav_path = Path(wav)
    if not wav_path.exists() or not wav_path.is_file():
        raise UserError(
            message_vi=f"Không tìm thấy tệp âm thanh '{wav_path.name}' để chạy ASR.",
            hint_vi="Chạy bước tiền xử lý (prepare_audio) trước khi gọi run_asr.",
        )

    active_pipeline = pipeline if pipeline is not None else cfg.asr.main_pipeline
    if active_pipeline not in _VALID_PIPELINES:
        raise UserError(
            message_vi=f"Pipeline ASR '{active_pipeline}' không hợp lệ.",
            hint_vi="Chỉ chấp nhận 'standard' hoặc 'batched'.",
        )

    prompt = _nfc(initial_prompt) if initial_prompt else None
    hw = _nfc(hotwords) if hotwords else None
    use_cache = cfg.mode == "experiment"
    cache_file: Path | None = None

    if use_cache:
        cache_root = Path(cache_dir) if cache_dir is not None else DEFAULT_RESULTS_CACHE_DIR
        cache_key = _build_cache_key(wav_path, cfg, prompt, hw, active_pipeline)
        cache_file = cache_root / f"asr_{cache_key[:24]}.json"
        if cache_file.exists():
            try:
                cached_json = json.loads(cache_file.read_text(encoding="utf-8"))
                cached_segments = _deserialize_segments(cached_json.get("segments"))
                if cached_segments is not None:
                    return cached_segments
            except (OSError, json.JSONDecodeError, AttributeError):
                pass

    asr_backend = backend if backend is not None else get_backend(cfg)
    segments = _transcribe_with_chunking(
        wav_path,
        cfg,
        asr_backend,
        prompt,
        hw,
        active_pipeline,
        word_timestamps=cfg.asr.word_timestamps,
    )

    if not cfg.asr.word_timestamps:
        segments = [
            Segment(id=s.id, start=s.start, end=s.end, text=s.text, words=None)
            for s in segments
        ]

    if use_cache and cache_file is not None:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "backend": cfg.asr.backend,
            "model": cfg.asr.model,
            "pipeline": active_pipeline,
            "batch_size": cfg.asr.batch_size if active_pipeline == "batched" else None,
            "hotwords": hw,
            "word_timestamps": cfg.asr.word_timestamps,
            "faster_whisper_version": _get_faster_whisper_version(),
            "segments": _serialize_segments(segments),
        }
        tmp_cache = cache_file.with_suffix(".json.tmp")
        tmp_cache.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_cache.replace(cache_file)

    return segments
